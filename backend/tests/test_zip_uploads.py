"""ZIP bundles of PDFs: the happy path end-to-end (including OCR across the entries) and every rejection.

A ZIP is attacker-controlled input, so each unsafe shape has its own test, and every rejection must leave nothing behind:
no application, no stored file, no temporary folder.
"""
import glob
import io
import tempfile
import zipfile
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas
from sqlalchemy import select

from app.core.config import settings
from app.models import UploadedDocument
from app.services import ocr, uploads
from tests.conftest import PDF_BYTES, PNG_BYTES
from tests.test_applications import submit
from tests.test_eligibility import doc_type_id, register_seeded, full_flow
from tests.test_admin import admin_h  # noqa: F401  (fixture)


def pdf_with_text(*lines: str) -> bytes:
    """A real one-page PDF whose text OCR can read (large type)."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(595, 842))
    c.setFont("Helvetica-Bold", 30)
    for i, line in enumerate(lines):
        c.drawString(40, 780 - i * 50, line)
    c.save()
    return buf.getvalue()


def make_zip(entries: dict[str, bytes], compression=zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, data in entries.items():
            zf.writestr(zipfile.ZipInfo(name), data, compress_type=compression)
    return buf.getvalue()


def ocr_tmp_dirs():
    return set(glob.glob(str(Path(tempfile.gettempdir()) / "sdp-ocr-*")))


def stored_files(upload_dir):
    return [p for p in upload_dir.rglob("*") if p.is_file()]


def submit_zip(api, headers, data, code_id, name="bundle.zip", srn=None):
    return submit(api, headers, code_id, [(name, data, "application/zip")], srn=srn)


# ------------------------------------------------------------------------------------------ inspect_zip (unit)
def test_inspect_lists_the_pdfs():
    entries = uploads.inspect_zip(make_zip({"a.pdf": PDF_BYTES, "sub/b.pdf": PDF_BYTES}))
    assert [(e.name, e.size) for e in entries] == [("a.pdf", len(PDF_BYTES)), ("b.pdf", len(PDF_BYTES))]


def test_directory_entries_are_ignored():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("folder/"), b"")
        zf.writestr("folder/a.pdf", PDF_BYTES)
    assert [e.name for e in uploads.inspect_zip(buf.getvalue())] == ["a.pdf"]


@pytest.mark.parametrize("name", ["../evil.pdf", "a/../../evil.pdf", "/etc/passwd.pdf", "C:\\evil.pdf", "c:/evil.pdf", "..\\evil.pdf", "\\abs.pdf"])
def test_unsafe_entry_paths_are_rejected(name):
    """Mutation target (ii): the entry path check."""
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(make_zip({name: PDF_BYTES}))
    assert e.value.status_code == 400 and "unsafe path" in e.value.detail


def test_non_pdf_entry_is_rejected_by_content_not_by_name():
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(make_zip({"notes.txt": b"hello"}))
    assert "not a PDF" in e.value.detail
    with pytest.raises(Exception) as e:  # a .pdf name does not make it a PDF
        uploads.inspect_zip(make_zip({"fake.pdf": b"MZ\x90\x00 not a pdf"}))
    assert "not a PDF" in e.value.detail


def test_nested_zip_is_rejected_by_name_and_by_content():
    inner = make_zip({"a.pdf": PDF_BYTES})
    for name in ("inner.zip", "disguised.pdf"):
        with pytest.raises(Exception) as e:
            uploads.inspect_zip(make_zip({name: inner}))
        assert e.value.status_code == 400 and ("another ZIP" in e.value.detail or "not a PDF" in e.value.detail)


def test_empty_zip_is_rejected():
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(make_zip({}))
    assert "empty" in e.value.detail


def test_encrypted_zip_is_rejected():
    data = bytearray(make_zip({"a.pdf": PDF_BYTES}))
    data[6] |= 1  # local header general-purpose flags: the 'encrypted' bit
    data[data.rfind(b"PK\x01\x02") + 8] |= 1  # and the central directory's copy
    assert zipfile.ZipFile(io.BytesIO(bytes(data))).infolist()[0].flag_bits & 1  # the fixture really is flagged encrypted
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(bytes(data))
    assert "password-protected" in e.value.detail


def test_twenty_entries_are_fine_twenty_one_are_not():
    assert len(uploads.inspect_zip(make_zip({f"{i}.pdf": PDF_BYTES for i in range(20)}))) == 20
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(make_zip({f"{i}.pdf": PDF_BYTES for i in range(21)}))
    assert "more than 20 files" in e.value.detail


def test_zip_bomb_total_size_is_rejected():
    """Mutation target (iii): the unpacked-size limit. 60 MB of zeros compresses to ~60 KB."""
    bomb = make_zip({"big.pdf": b"%PDF-" + b"\x00" * (60 * 1024 * 1024)})
    assert len(bomb) < settings.max_zip_upload_bytes  # small enough to be uploaded at all
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(bomb)
    assert "too large when unpacked" in e.value.detail


def test_zip_bomb_compression_ratio_is_rejected():
    """A ZIP under the size cap but compressing better than 100:1 (10 MB of zeros -> ~10 KB)."""
    bomb = make_zip({"big.pdf": b"%PDF-" + b"\x00" * (10 * 1024 * 1024)})
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(bomb)
    assert "suspiciously well" in e.value.detail


def test_a_lying_header_does_not_defeat_the_size_check():
    """The declared size in the header is forged to look small; the REAL bytes are counted."""
    data = bytearray(make_zip({"big.pdf": b"%PDF-" + b"\x00" * (60 * 1024 * 1024)}))
    # forge file_size (uncompressed size) in the local header (offset 22) and the central directory entry
    cd = data.rfind(b"PK\x01\x02")
    data[22:26] = (100).to_bytes(4, "little")
    data[cd + 24:cd + 28] = (100).to_bytes(4, "little")
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(bytes(data))
    assert e.value.status_code == 400


def test_not_a_zip_at_all():
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(b"PK\x03\x04 this is not really a zip")
    assert "not a valid ZIP" in e.value.detail


# ------------------------------------------------------------------------------------------ over HTTP: rejections save nothing
@pytest.mark.parametrize("label,data", [
    ("fake zip", b"hello this is not a zip"),
    ("txt inside", make_zip({"a.txt": b"hello"})),
    ("nested", make_zip({"inner.zip": make_zip({"a.pdf": PDF_BYTES})})),
    ("dotdot", make_zip({"../x.pdf": PDF_BYTES})),
    ("absolute", make_zip({"/x.pdf": PDF_BYTES})),
    ("empty", make_zip({})),
    ("21 files", make_zip({f"{i}.pdf": PDF_BYTES for i in range(21)})),
    ("bomb", make_zip({"big.pdf": b"%PDF-" + b"\x00" * (60 * 1024 * 1024)})),
])
def test_rejected_zip_leaves_nothing_behind(api, db_session, student_auth, upload_dir, label, data):
    from tests.test_request_forms import app_count
    student, headers = student_auth
    before = ocr_tmp_dirs()
    r = submit_zip(api, headers, data, doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    assert r.status_code == 400, (label, r.text)
    assert app_count(db_session, student) == 0
    assert stored_files(upload_dir) == []
    assert ocr_tmp_dirs() == before


def test_zip_over_the_size_limit_is_413(api, db_session, student_auth, upload_dir, monkeypatch):
    monkeypatch.setattr(settings, "max_zip_upload_mb", 1)
    big = make_zip({"a.pdf": b"%PDF-" + (b"x" * 1024 * 1024)}, compression=zipfile.ZIP_STORED)
    r = submit_zip(api, student_auth[1], big, doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    assert r.status_code == 413 and "larger than 1 MB" in r.json()["detail"]
    assert stored_files(upload_dir) == []


def test_zip_limit_is_larger_than_the_plain_file_limit():
    assert settings.max_zip_upload_mb > settings.max_upload_mb


# ------------------------------------------------------------------------------------------ end to end with OCR
def test_valid_zip_is_ocrd_across_entries_and_the_usn_is_found_in_one_of_them(api, db_session, upload_dir):
    usn = "01FE23BCS001"
    headers = register_seeded(api, usn)
    data = make_zip({"cover.pdf": pdf_with_text("Cover letter", "Grade card bundle"), "gradecard.pdf": pdf_with_text("Grade Card", f"USN: {usn}", "Aggregate: 8.37")})
    before = ocr_tmp_dirs()
    r = submit_zip(api, headers, data, doc_type_id(db_session, "MIGRATION_CERTIFICATE"), srn=usn)
    assert r.status_code == 201, r.text
    app_id = r.json()["id"]
    assert r.json()["documents"][0]["content_type"] == "application/zip"
    p = api.post(f"/api/applications/{app_id}/process", headers=headers).json()
    assert p["status"] == "ELIGIBLE", p["history"][-1]["note"]
    container, *members = p["documents"]
    assert container["processing_status"] == "EXTRACTED" and container["ocr_result"] is None  # the ZIP itself is not read
    assert [m["original_filename"] for m in members] == ["cover.pdf", "gradecard.pdf"]
    assert all(m["parent_document_id"] == container["id"] and m["ocr_result"]["status"] == "SUCCESS" for m in members)
    assert usn in members[1]["ocr_result"]["extracted_fields"]["detected_usns"]
    assert "Cover letter" in members[0]["ocr_result"]["raw_text"] and "Grade Card" in members[1]["ocr_result"]["raw_text"]
    assert ocr_tmp_dirs() == before  # nothing is left in temporary folders


def test_a_zip_without_the_usn_goes_to_manual_review(api, db_session, upload_dir):
    headers = register_seeded(api, "01FE23BCS001")
    data = make_zip({"a.pdf": pdf_with_text("Grade Card", "No registration number here")})
    r = submit_zip(api, headers, data, doc_type_id(db_session, "MIGRATION_CERTIFICATE"), srn="01FE23BCS001")
    p = api.post(f"/api/applications/{r.json()['id']}/process", headers=headers).json()
    assert p["status"] == "MANUAL_REVIEW" and "could not be found" in p["eligibility_result"]["reasons"][0]["message"]


def test_transcript_accepts_a_zip(api, db_session, upload_dir):
    usn = "01FE23BCS001"
    headers = register_seeded(api, usn)
    data = make_zip({"b.pdf": pdf_with_text(f"USN: {usn}", "SSLC grade card")})
    r = submit_zip(api, headers, data, doc_type_id(db_session, "TRANSCRIPT"), srn=usn)
    assert r.status_code == 201, r.text
    assert api.post(f"/api/applications/{r.json()['id']}/process", headers=headers).json()["status"] == "ELIGIBLE"


def test_ocr_page_cap_skips_the_rest_of_a_large_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr, "MAX_BUNDLE_PAGES", 1)
    z = tmp_path / "b.zip"
    z.write_bytes(make_zip({"one.pdf": pdf_with_text("First"), "two.pdf": pdf_with_text("Second")}))
    out = ocr.run_ocr_on_file(z, "application/zip")
    assert out.status == "SUCCESS" and [e["status"] for e in out.extracted_fields["entries"]] == ["SUCCESS", "SKIPPED"]
    assert "Second" not in out.raw_text


def test_ocr_of_a_corrupt_stored_zip_is_a_failed_result_not_a_crash(tmp_path):
    z = tmp_path / "b.zip"
    z.write_bytes(b"PK\x03\x04garbage")
    out = ocr.run_ocr_on_file(z, "application/zip")
    assert out.status == "FAILED"


# ------------------------------------------------------------------------------------------ admin: viewing inner files
def _zip_application(api, db_session, headers, usn):
    data = make_zip({"first.pdf": pdf_with_text("First file"), "second.pdf": pdf_with_text("Second file")})
    r = submit_zip(api, headers, data, doc_type_id(db_session, "MIGRATION_CERTIFICATE"), srn=usn)
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["documents"][0]["id"]


def test_admin_lists_and_streams_zip_entries(api, db_session, admin_h, upload_dir):
    headers = register_seeded(api, "01FE23BCS001")
    app_id, doc_id = _zip_application(api, db_session, headers, "01FE23BCS001")
    base = f"/api/admin/applications/{app_id}/documents/{doc_id}"
    listing = api.get(f"{base}/entries", headers=admin_h).json()
    assert [e["name"] for e in listing["entries"]] == ["first.pdf", "second.pdf"]
    r = api.get(f"{base}/entries/{listing['entries'][1]['n']}", headers=admin_h)
    assert r.status_code == 200 and r.content.startswith(b"%PDF-") and r.headers["content-type"] == "application/pdf"
    assert r.headers["x-content-type-options"] == "nosniff"
    whole = api.get(f"{base}/file", headers=admin_h)  # the ZIP itself downloads
    assert whole.status_code == 200 and whole.content.startswith(b"PK")


def test_zip_entry_endpoints_are_admin_only_and_bounded(api, db_session, admin_h, upload_dir):
    headers = register_seeded(api, "01FE23BCS001")
    app_id, doc_id = _zip_application(api, db_session, headers, "01FE23BCS001")
    base = f"/api/admin/applications/{app_id}/documents/{doc_id}"
    assert api.get(f"{base}/entries", headers=headers).status_code == 403  # a student
    assert api.get(f"{base}/entries").status_code == 401
    for n in (-1, 2, 99):
        assert api.get(f"{base}/entries/{n}", headers=admin_h).status_code == 404
    assert api.get(f"/api/admin/applications/{app_id}/documents/999999/entries", headers=admin_h).status_code == 404


def test_entries_of_a_non_zip_document_is_404(api, db_session, admin_h, upload_dir):
    headers = register_seeded(api, "01FE23BCS001")
    r = submit(api, headers, doc_type_id(db_session, "MIGRATION_CERTIFICATE"), [("a.png", PNG_BYTES, "image/png")], srn="01FE23BCS001")
    doc = r.json()["documents"][0]["id"]
    assert api.get(f"/api/admin/applications/{r.json()['id']}/documents/{doc}/entries", headers=admin_h).status_code == 404


def test_a_tampered_stored_zip_path_is_never_served(api, db_session, admin_h, upload_dir):
    headers = register_seeded(api, "01FE23BCS001")
    app_id, doc_id = _zip_application(api, db_session, headers, "01FE23BCS001")
    db_session.get(UploadedDocument, doc_id).stored_path = "../../../../etc/hostname"
    db_session.flush()
    assert api.get(f"/api/admin/applications/{app_id}/documents/{doc_id}/entries", headers=admin_h).status_code == 404
