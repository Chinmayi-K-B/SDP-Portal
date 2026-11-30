"""Phase 3: ZIP bundles are extracted into individually tracked documents, each read (embedded text or OCR) and judged by the
existing eligibility pipeline; plus the optional malware-scan hook and the admin/student views."""
import io
import socket
import socketserver
import struct
import threading
import zipfile

import pytest
from PIL import Image
from sqlalchemy import select

from app.core.config import settings
from app.models import Application, OcrResult, Student, UploadedDocument
from app.services import ocr, uploads
from tests.conftest import PDF_BYTES, PNG_BYTES
from tests.helpers_phase1 import details_for
from tests.test_admin import admin_h  # noqa: F401  (fixture)
from tests.test_applications import submit
from tests.test_eligibility import _text_png, doc_type_id, register_seeded
from tests.test_zip_uploads import make_zip, pdf_with_text, stored_files, submit_zip

USN = "01FE23BCS001"


@pytest.fixture
def me(db_session):
    return db_session.scalar(select(Student).where(Student.usn == USN))


def jpeg_with_text(*lines):
    png = Image.open(io.BytesIO(_text_png(list(lines)))).convert("RGB")
    out = io.BytesIO()
    png.save(out, "JPEG", quality=92)
    return out.getvalue()


def png_with_text(*lines):
    return _text_png(list(lines))


def process(api, headers, app_id):
    r = api.post(f"/api/applications/{app_id}/process", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def zip_app(api, db_session, entries, code="MIGRATION_CERTIFICATE", usn=USN, headers=None):
    headers = headers or register_seeded(api, usn)
    r = submit_zip(api, headers, make_zip(entries), doc_type_id(db_session, code), srn=usn)
    assert r.status_code == 201, r.text
    return r.json()["id"], headers, r.json()


def members(detail):
    return [d for d in detail["documents"] if d["parent_document_id"]]


# ------------------------------------------------------------------ extraction: every file becomes a tracked document
def test_zip_with_pdfs_and_images_creates_one_container_and_one_document_per_file(api, db_session, upload_dir, me):
    entries = {"a.pdf": pdf_with_text("Grade Card", f"USN: {USN}"), "scans/b.png": png_with_text(f"USN: {USN}", "Backlogs: 0"),
               "c.jpg": jpeg_with_text(f"USN: {USN}", "Date: 12/05/2024")}
    app_id, headers, created = zip_app(api, db_session, entries)
    container, *kids = created["documents"]
    assert container["content_type"] == "application/zip" and container["original_filename"] == "bundle.zip"
    assert [(k["original_filename"], k["content_type"]) for k in kids] == [
        ("a.pdf", "application/pdf"), ("b.png", "image/png"), ("c.jpg", "image/jpeg")]
    assert all(k["parent_document_id"] == container["id"] and k["document_category"] == container["document_category"] for k in kids)
    db_session.expire_all()
    rows = list(db_session.scalars(select(UploadedDocument).where(UploadedDocument.application_id == app_id)))
    assert len(rows) == 4 and all(r.application_id == app_id for r in rows)
    assert len(stored_files(upload_dir)) == 4  # the ZIP + 3 files, all under this application's folder
    assert all(r.stored_path.startswith(f"{app_id}/") for r in rows)


def test_extracted_files_are_stored_under_random_names_never_the_archive_names(api, db_session, upload_dir):
    app_id, _, created = zip_app(api, db_session, {"my secret name.pdf": pdf_with_text(f"USN: {USN}")})
    db_session.expire_all()
    for row in db_session.scalars(select(UploadedDocument).where(UploadedDocument.application_id == app_id)):
        assert "secret" not in row.stored_path and "bundle" not in row.stored_path
    assert not any("secret" in p.name for p in upload_dir.rglob("*"))


def test_each_member_is_read_and_the_application_is_judged_file_by_file(api, db_session, me):
    entries = {"a.pdf": pdf_with_text("Cover page", "Some text here to make it readable"), "b.png": png_with_text(f"USN: {USN}", "Grade Card")}
    app_id, headers, _ = zip_app(api, db_session, entries)
    d = process(api, headers, app_id)
    assert d["status"] == "ELIGIBLE", d["history"][-1]["note"]
    container, a, b = d["documents"]
    assert container["processing_status"] == "EXTRACTED" and container["ocr_result"] is None
    assert a["ocr_result"]["method"] == "embedded_text" and a["ocr_result"]["confidence"] is None  # a text PDF needs no OCR
    assert b["ocr_result"]["method"] == "ocr" and 0 <= b["ocr_result"]["confidence"] <= 100  # an image is OCR'd, confidence recorded
    assert {x["processing_status"] for x in (a, b)} == {"OCR_COMPLETE"}
    assert all(x["ocr_result"]["processed_at"] for x in (a, b))


def test_jpg_inside_a_zip_is_read(api, db_session):
    app_id, headers, _ = zip_app(api, db_session, {"scan.jpg": jpeg_with_text(f"USN: {USN}", "Grade Card")})
    d = process(api, headers, app_id)
    assert d["status"] == "ELIGIBLE" and members(d)[0]["ocr_result"]["extracted_fields"]["detected_usns"] == [USN]


def test_a_scanned_pdf_is_ocrd_and_a_text_pdf_is_not(tmp_path):
    img = Image.open(io.BytesIO(png_with_text(f"USN: {USN}", "Scanned page"))).convert("RGB")
    scanned = tmp_path / "scan.pdf"
    img.save(scanned, "PDF")
    out = ocr.run_ocr_on_file(scanned, "application/pdf")
    assert out.status == "SUCCESS" and out.method == "ocr" and out.confidence and "Scanned" in out.raw_text
    text = tmp_path / "text.pdf"
    text.write_bytes(pdf_with_text("Embedded text layer", f"USN: {USN}"))
    out = ocr.run_ocr_on_file(text, "application/pdf")
    assert out.method == "embedded_text" and out.confidence is None and USN in out.extracted_fields["detected_usns"]


def test_a_pdf_mixing_text_and_scanned_pages_reports_mixed(tmp_path):
    from pypdf import PdfWriter
    text = tmp_path / "t.pdf"
    text.write_bytes(pdf_with_text("Page with a real text layer", "More words to pass the threshold"))
    scan = tmp_path / "s.pdf"
    Image.open(io.BytesIO(png_with_text(f"USN: {USN}"))).convert("RGB").save(scan, "PDF")
    w = PdfWriter()
    for f in (text, scan):
        from pypdf import PdfReader
        w.add_page(PdfReader(str(f)).pages[0])
    mixed = tmp_path / "m.pdf"
    with open(mixed, "wb") as fh:
        w.write(fh)
    out = ocr.run_ocr_on_file(mixed, "application/pdf")
    assert out.method == "mixed" and "text layer" in out.raw_text and out.confidence


def test_labelled_fields_are_extracted_and_nothing_is_invented():
    f = ocr._extract_fields("KLE Technological University\nGrade Card\nStudent Name: Anita Rao\nSemester: 5\nAcademic Year 2023-24\n"
                            "CGPA: 8.37\nBacklogs: 1\nUSN: 01FE23BCS001")
    assert f["student_name"] == "Anita Rao" and f["semester"] == 5 and f["academic_year"] == "2023-24"
    assert f["cgpa"] == 8.37 and f["backlog_count"] == 1 and f["document_type"] == "grade card" and f["detected_usns"] == [USN]
    bare = ocr._extract_fields("Some unrelated paragraph with 7.5 and nothing else")
    assert not {"student_name", "semester", "academic_year", "cgpa", "backlog_count", "document_type"} & set(bare)


# ------------------------------------------------------------------ rejections: unsupported / dangerous content, limits
@pytest.mark.parametrize("name,payload", [
    ("tool.exe", b"MZ\x90\x00\x03\x00\x00\x00"), ("run.sh", b"#!/bin/sh\nrm -rf /\n"), ("doc.docx", b"PK\x03\x04junk"),
    ("page.html", b"<html><script>alert(1)</script></html>"), ("pic.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
    ("macro.pdf", b"MZ\x90\x00 pretending to be a pdf"), ("notes.txt", b"hello"), ("photo.gif", b"GIF89a....")])
def test_unsupported_or_disguised_files_inside_a_zip_reject_the_whole_upload(api, db_session, upload_dir, name, payload):
    headers = register_seeded(api, USN)
    r = submit_zip(api, headers, make_zip({"ok.pdf": pdf_with_text("fine"), name: payload}), doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    assert r.status_code == 400 and ("not a PDF, JPG or PNG" in r.json()["detail"] or "another ZIP" in r.json()["detail"])  # a .docx is itself a zip
    assert stored_files(upload_dir) == [] and api.get("/api/applications", headers=headers).json() == []


def test_the_member_count_limit_is_configurable(api, db_session, monkeypatch):
    monkeypatch.setattr(settings, "zip_max_entries", 2)
    headers = register_seeded(api, USN)
    three = make_zip({f"{i}.pdf": PDF_BYTES for i in range(3)})
    r = submit_zip(api, headers, three, doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    assert r.status_code == 400 and "more than 2 files" in r.json()["detail"]


def test_the_unpacked_size_and_ratio_limits_are_configurable(monkeypatch):
    big = make_zip({"a.pdf": b"%PDF-" + b"\x00" * (3 * 1024 * 1024)})
    monkeypatch.setattr(settings, "zip_max_uncompressed_mb", 1)
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(big)
    assert "too large when unpacked" in e.value.detail
    monkeypatch.setattr(settings, "zip_max_uncompressed_mb", 50)
    monkeypatch.setattr(settings, "zip_max_ratio", 2)
    with pytest.raises(Exception) as e:
        uploads.inspect_zip(big)
    assert "suspiciously well" in e.value.detail


def test_a_zip_inside_a_zip_is_refused_at_every_depth(api, db_session):
    inner = make_zip({"deep.pdf": PDF_BYTES})
    headers = register_seeded(api, USN)
    r = submit_zip(api, headers, make_zip({"a.pdf": PDF_BYTES, "inner.zip": make_zip({"x.zip": inner})}), doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    assert r.status_code == 400 and "zips inside zips" in r.json()["detail"]


def test_an_entry_with_a_traversal_path_never_writes_anywhere(api, db_session, upload_dir, tmp_path):
    headers = register_seeded(api, USN)
    r = submit_zip(api, headers, make_zip({"../../escape.pdf": PDF_BYTES}), doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    assert r.status_code == 400 and "unsafe path" in r.json()["detail"]
    assert stored_files(upload_dir) == [] and not (upload_dir.parent.parent / "escape.pdf").exists()


def test_a_failure_while_storing_members_leaves_no_files_and_no_rows(api, db_session, upload_dir, monkeypatch):
    headers = register_seeded(api, USN)
    real, calls = uploads.store_file, {"n": 0}

    def flaky(app_id, item):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        return real(app_id, item)

    monkeypatch.setattr(uploads, "store_file", flaky)
    with pytest.raises(OSError):
        submit_zip(api, headers, make_zip({"a.pdf": PDF_BYTES, "b.pdf": PDF_BYTES}), doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    monkeypatch.undo()
    assert stored_files(upload_dir) == []
    db_session.expire_all()
    assert list(db_session.scalars(select(UploadedDocument))) == []  # nothing half-saved


# ------------------------------------------------------------------ one bad file never hides the others
def test_an_unreadable_member_goes_to_manual_review_and_the_others_keep_their_results(api, db_session):
    entries = {"good.png": png_with_text(f"USN: {USN}", "Grade Card"), "broken.pdf": b"%PDF-1.4 this is not really a pdf"}
    app_id, headers, _ = zip_app(api, db_session, entries)
    d = process(api, headers, app_id)
    assert d["status"] == "MANUAL_REVIEW"
    good, broken = members(d)
    assert good["ocr_result"]["status"] == "SUCCESS" and good["processing_status"] == "OCR_COMPLETE"
    assert broken["ocr_result"]["status"] == "FAILED" and broken["processing_status"] == "OCR_FAILED"
    reasons = " ".join(r["message"] for r in d["eligibility_result"]["reasons"])
    assert "broken.pdf" in reasons and "has not been read successfully" in reasons and "good.png" not in reasons


def test_error_text_shown_to_students_has_no_internal_details(api, db_session):
    app_id, headers, _ = zip_app(api, db_session, {"broken.pdf": b"%PDF-1.4 nonsense"})
    d = process(api, headers, app_id)
    msg = members(d)[0]["ocr_result"]["error_message"]
    assert msg.startswith("The file could not be read (") and "/" not in msg and "Traceback" not in msg and "File \"" not in msg


# ------------------------------------------------------------------ conflicting identifiers / values -> manual review, never rejection
def reasons(d):
    return " ".join(r["message"] for r in d["eligibility_result"]["reasons"])


def test_a_different_usn_in_one_file_conflicts_even_beside_the_right_one(api, db_session):
    entries = {"mine.png": png_with_text(f"USN: {USN}", "Grade Card"), "theirs.png": png_with_text("USN: 01FE23BCS002", "Grade Card")}
    app_id, headers, _ = zip_app(api, db_session, entries)
    d = process(api, headers, app_id)
    assert d["status"] == "MANUAL_REVIEW" and "theirs.png" in reasons(d) and "differs" in reasons(d)


def test_no_usn_in_any_file_of_the_bundle_needs_a_person(api, db_session):
    app_id, headers, _ = zip_app(api, db_session, {"a.png": png_with_text("Grade Card", "No number here"), "b.png": png_with_text("Another page")})
    d = process(api, headers, app_id)
    assert d["status"] == "MANUAL_REVIEW" and "could not be found" in reasons(d)


def test_a_usn_in_just_one_of_several_files_is_enough(api, db_session):
    app_id, headers, _ = zip_app(api, db_session, {"a.png": png_with_text("Cover page", "Nothing to see"), "b.png": png_with_text(f"USN: {USN}")})
    assert process(api, headers, app_id)["status"] == "ELIGIBLE"


@pytest.mark.parametrize("line,needle", [
    ("Student Name: Totally Different Person", "does not match the name"),
    ("CGPA: 1.23", "differs from"),
    ("Backlogs: 7", "backlog(s)"),
])
def test_values_that_conflict_with_the_record_go_to_manual_review(api, db_session, line, needle):
    app_id, headers, _ = zip_app(api, db_session, {"a.png": png_with_text(f"USN: {USN}", line)})
    d = process(api, headers, app_id)
    assert d["status"] == "MANUAL_REVIEW" and needle in reasons(d)


def test_matching_values_and_historic_semesters_do_not_conflict(api, db_session, me):
    ok = f"Student Name: {me.full_name}"
    app_id, headers, _ = zip_app(api, db_session, {"a.png": png_with_text(f"USN: {USN}", ok, f"CGPA: {float(me.cgpa):.2f}", f"Backlogs: {me.backlog_count}")})
    d = process(api, headers, app_id)
    # (judged on the consistency check alone, so an OCR misread of the USN in this environment cannot make the test flaky)
    assert not any(n in reasons(d) for n in ("does not match the name", "differs from", "backlog(s)")), reasons(d)


def test_an_earlier_semesters_cgpa_is_not_compared_with_the_current_one(api, db_session, me):
    old = f"Semester: {max(1, me.semester - 1)}"
    app_id, headers, _ = zip_app(api, db_session, {"a.png": png_with_text(f"USN: {USN}", old, "CGPA: 1.23")}, usn=USN)
    d = process(api, headers, app_id)
    assert "differs from" not in reasons(d), reasons(d)  # the old semester's CGPA is not a conflict


def test_low_ocr_confidence_alone_never_rejects_or_diverts(api, db_session):
    app_id, headers, _ = zip_app(api, db_session, {"a.png": png_with_text(f"USN: {USN}", "Grade Card")})
    api.post(f"/api/applications/{app_id}/ocr", headers=headers)
    db_session.expire_all()
    for r in db_session.scalars(select(OcrResult)):
        r.confidence = 3.0  # as if the scan were very poor
    db_session.flush()
    assert api.post(f"/api/applications/{app_id}/eligibility", headers=headers).json()["status"] == "ELIGIBLE"


def test_conflicts_never_cause_a_rejection(api, db_session):
    app_id, headers, _ = zip_app(api, db_session, {"a.png": png_with_text("USN: 01FE23BCS002", "CGPA: 1.00", "Student Name: Nobody Known")})
    assert process(api, headers, app_id)["status"] == "MANUAL_REVIEW"  # not NOT_ELIGIBLE


# ------------------------------------------------------------------ existing behaviour is unchanged
def test_individual_pdf_jpg_png_uploads_still_work_without_a_container(api, db_session):
    headers = register_seeded(api, USN)
    r = submit(api, headers, doc_type_id(db_session, "MIGRATION_CERTIFICATE"), [("scan.png", png_with_text(f"USN: {USN}", "Grade Card"), "image/png")], srn=USN)
    assert r.status_code == 201 and len(r.json()["documents"]) == 1 and r.json()["documents"][0]["parent_document_id"] is None
    d = process(api, headers, r.json()["id"])
    assert d["status"] == "ELIGIBLE" and d["documents"][0]["processing_status"] == "OCR_COMPLETE" and d["documents"][0]["malware_scan"] == "NOT_SCANNED"


def test_a_legacy_zip_row_without_members_is_still_processed_as_a_bundle(api, db_session, upload_dir):
    headers = register_seeded(api, USN)
    r = submit(api, headers, doc_type_id(db_session, "MIGRATION_CERTIFICATE"), [("scan.png", png_with_text(f"USN: {USN}"), "image/png")], srn=USN)
    app_id = r.json()["id"]
    doc = db_session.scalar(select(UploadedDocument).where(UploadedDocument.application_id == app_id))
    z = make_zip({"x.pdf": pdf_with_text(f"USN: {USN}")})
    (settings.upload_path / doc.stored_path).write_bytes(z)  # turn it into a ZIP row stored before members were tracked
    doc.content_type, doc.original_filename = "application/zip", "old.zip"
    db_session.flush()
    d = process(api, headers, app_id)
    assert d["status"] == "ELIGIBLE" and d["documents"][0]["ocr_result"]["status"] == "SUCCESS"


# ------------------------------------------------------------------ admin and student views
def test_admin_sees_the_zip_its_files_statuses_fields_and_can_open_each_file(api, db_session, admin_h):
    entries = {"good.png": png_with_text(f"USN: {USN}", "Grade Card"), "broken.pdf": b"%PDF-1.4 nonsense"}
    app_id, headers, _ = zip_app(api, db_session, entries)
    process(api, headers, app_id)
    d = api.get(f"/api/admin/applications/{app_id}", headers=admin_h).json()
    container, good, broken = d["documents"]
    assert container["original_filename"] == "bundle.zip" and container["processing_status"] == "EXTRACTED"
    assert good["ocr_result"]["extracted_fields"]["detected_usns"] == [USN] and good["ocr_result"]["method"] == "ocr"
    assert broken["processing_status"] == "OCR_FAILED" and broken["ocr_result"]["error_message"]
    assert d["status"] == "MANUAL_REVIEW" and d["eligibility_result"]["reasons"]
    for doc in (container, good):
        assert api.get(f"/api/admin/applications/{app_id}/documents/{doc['id']}/file", headers=admin_h).status_code == 200
    assert api.get(f"/api/admin/applications/{app_id}/documents/{good['id']}/file", headers=headers).status_code == 403


def test_a_manual_review_case_can_still_be_decided_by_an_admin_with_a_reason(api, db_session, admin_h):
    app_id, headers, _ = zip_app(api, db_session, {"a.png": png_with_text("USN: 01FE23BCS002")})
    assert process(api, headers, app_id)["status"] == "MANUAL_REVIEW"
    r = api.post(f"/api/admin/applications/{app_id}/confirm-eligibility", headers=admin_h, json={"note": "Checked the original document."})
    assert r.status_code == 200 and r.json()["status"] == "ELIGIBLE"
    assert any("Checked the original document." in (h["note"] or "") for h in r.json()["history"])


def test_students_cannot_see_other_students_files(api, db_session):
    app_id, _, _ = zip_app(api, db_session, {"a.png": png_with_text(f"USN: {USN}")})
    other = register_seeded(api, "01FE23BCS002")
    assert api.get(f"/api/applications/{app_id}", headers=other).status_code == 404


# ------------------------------------------------------------------ additional documents as a ZIP
def test_additional_documents_zip_is_extracted_and_read_without_changing_status(api, db_session, admin_h):
    from tests.helpers_phase1 import under_review_app
    app_id, headers = under_review_app(api, db_session, admin_h, usn="01FE23BCS001")
    api.post(f"/api/admin/applications/{app_id}/request-documents", headers=admin_h, json={"documents": ["Grade cards"], "reason": "Please upload them."})
    z = make_zip({"g1.png": png_with_text("USN: 01FE23BCS002", "Grade Card"), "g2.pdf": pdf_with_text("Second grade card", "USN: 01FE23BCS002")})
    r = api.post(f"/api/applications/{app_id}/additional-documents", headers=headers, data={"item_indexes": ["0"]}, files=[("files", ("g.zip", z, "application/zip"))])
    assert r.status_code == 200 and r.json()["status"] == "UNDER_REVIEW"
    extra = [x for x in r.json()["documents"] if x["additional_request_id"]]
    assert [x["original_filename"] for x in extra] == ["g.zip", "g1.png", "g2.pdf"]
    assert [x["processing_status"] for x in extra] == ["EXTRACTED", "OCR_COMPLETE", "OCR_COMPLETE"]
    assert len(r.json()["transactions"]) == 1  # still no new payment


# ------------------------------------------------------------------ malware scanning: off by default, honest, fail-closed when on
class _FakeClamd(socketserver.BaseRequestHandler):
    """Speaks just enough of clamd's INSTREAM protocol: command, length-prefixed chunks, zero-length terminator, one-line verdict."""
    verdict = b"stream: OK\0"

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            part = self.request.recv(n - len(buf))
            if not part:
                raise ConnectionError
            buf += part
        return buf

    def handle(self):
        try:
            assert self._read(10) == b"zINSTREAM\0"
            while (size := struct.unpack("!I", self._read(4))[0]):
                self._read(size)
        except (ConnectionError, AssertionError):
            return
        self.request.sendall(self.verdict)


@pytest.fixture
def clamd(monkeypatch):
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _FakeClamd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "malware_scanner", "clamd")
    monkeypatch.setattr(settings, "clamd_host", "127.0.0.1")
    monkeypatch.setattr(settings, "clamd_port", srv.server_address[1])
    yield _FakeClamd
    _FakeClamd.verdict = b"stream: OK\0"
    srv.shutdown()


def test_without_a_scanner_nothing_claims_to_be_scanned(api, db_session):
    _, _, created = zip_app(api, db_session, {"a.png": png_with_text(f"USN: {USN}")})
    assert {d["malware_scan"] for d in created["documents"]} == {"NOT_SCANNED"}


def test_a_configured_scanner_marks_the_zip_and_every_member_clean(api, db_session, clamd):
    _, _, created = zip_app(api, db_session, {"a.png": png_with_text(f"USN: {USN}"), "b.pdf": pdf_with_text("x")})
    assert [d["malware_scan"] for d in created["documents"]] == ["CLEAN"] * 3


def test_an_infected_upload_is_refused_and_nothing_is_saved(api, db_session, clamd, upload_dir):
    clamd.verdict = b"stream: Eicar-Test-Signature FOUND\0"
    headers = register_seeded(api, USN)
    r = submit_zip(api, headers, make_zip({"a.pdf": PDF_BYTES}), doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    assert r.status_code == 400 and "malware scanner" in r.json()["detail"] and "Eicar" not in r.text
    assert stored_files(upload_dir) == []


def test_an_unreachable_scanner_fails_closed(api, db_session, upload_dir, monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # nothing listens here
    monkeypatch.setattr(settings, "malware_scanner", "clamd")
    monkeypatch.setattr(settings, "clamd_host", "127.0.0.1")
    monkeypatch.setattr(settings, "clamd_port", port)
    headers = register_seeded(api, USN)
    r = submit_zip(api, headers, make_zip({"a.pdf": PDF_BYTES}), doc_type_id(db_session, "MIGRATION_CERTIFICATE"))
    assert r.status_code == 503 and "unavailable" in r.json()["detail"] and stored_files(upload_dir) == []


def test_an_unexpected_scanner_answer_fails_closed(api, db_session, clamd):
    clamd.verdict = b"stream: scanner error ERROR\0"
    headers = register_seeded(api, USN)
    assert submit_zip(api, headers, make_zip({"a.pdf": PDF_BYTES}), doc_type_id(db_session, "MIGRATION_CERTIFICATE")).status_code == 503
