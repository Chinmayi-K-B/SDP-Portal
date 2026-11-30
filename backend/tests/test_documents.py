"""Phase 7.2 document generation: a verified application produces a real, downloadable, correct PDF."""
import io
import subprocess
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

from app.core.config import settings
from app.core.statuses import ApplicationStatus as S
from app.models import Application, ApplicationStatusHistory, GeneratedDocument
from app.services import applications as applications_service
from app.services import documents
from tests.test_admin import NOW, admin_h, make_app, student  # noqa: F401  (fixtures reused)
from tests.test_review import trail

from app.core.request_types import REQUEST_TYPES
from tests.conftest import PDF_BYTES, PNG_BYTES, valid_details

CODES = sorted(REQUEST_TYPES)  # all 11 request types
TITLES = {c: documents.TEMPLATES[c]["title"] for c in CODES}


def form_for(code, student):
    """What a stored application of this type holds: the student's entries plus the prefilled snapshot."""
    snapshot = {f["name"]: str(getattr(student, f["prefill"])) for f in REQUEST_TYPES[code]["fields"] if f["type"] == "readonly"}
    return {**snapshot, **{k: v for k, v in valid_details(code, srn=student.usn).items() if REQUEST_TYPES[code]["fields"] and k != "confirm_srn"}}


def verified(db, student, code="MIGRATION_CERTIFICATE", form=None):
    app = make_app(db, student, status=S.VERIFIED.value, code=code)
    app.form_data = form_for(code, student) if form is None else form
    app.fee_amount = Decimal("2000.00")
    db.flush()
    return app


def pdf_text(path) -> str:
    out = subprocess.run(["pdftotext", "-raw", str(path), "-"], capture_output=True, text=True, check=True).stdout
    return " ".join(out.split())


def generate(api, headers, app_id):
    return api.post(f"/api/admin/applications/{app_id}/generate-document", headers=headers)


def upload_issued(api, headers, app_id, filename="issued.pdf", content=PDF_BYTES):
    return api.post(f"/api/admin/applications/{app_id}/upload-document", headers=headers,
                    files={"file": (filename, content, "application/pdf")})


def files_for(app_id):
    folder = settings.upload_path / str(app_id)
    return sorted(p.name for p in folder.glob("document-*.pdf")) if folder.exists() else []


# ------------------------------------------------------------------ content (no PDF parsing needed)
@pytest.mark.parametrize("code", CODES)
def test_content_has_the_right_data_for_each_type(db_session, student, code):
    app = verified(db_session, student, code)
    issued = datetime(2026, 10, 24, tzinfo=timezone.utc)
    ref = documents.reference_number(code, app.id, issued)
    c = documents.build_content(app, student, issued, ref)
    assert c["title"] == TITLES[code] and c["issued"] == "24 October 2026"
    assert ref == f"SDP/{documents.TEMPLATES[code]['abbr']}/2026/{app.id:06d}"
    assert student.full_name in c["statement"] and student.usn in c["statement"]
    rows = dict(c["student_rows"])
    assert rows["Name"] == student.full_name and rows["USN"] == student.usn
    assert not any(w in label.lower() for label, _ in c["request_rows"] for w in ("phone", "mobile", "e-mail", "email"))  # never printed
    assert all(v for _, v in c["request_rows"])  # empty answers are omitted
    import re
    assert c["filename"] == re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{TITLES[code].replace(' ', '_')}_{student.usn}") + ".pdf"


def test_only_the_records_own_numbers_are_printed(db_session, student):
    app = verified(db_session, student, "TRANSCRIPT")
    rows = dict(documents.build_content(app, student, NOW, "R")["student_rows"])
    assert rows["CGPA"] == "7.45" and rows["Pending backlogs"] == "1" and rows["Current semester"] == str(student.semester)


# ------------------------------------------------------------------ the real PDF, opened and inspected
@pytest.mark.parametrize("code", CODES)
def test_generated_pdf_is_valid_and_contains_the_right_text(api, admin_h, db_session, student, upload_dir, code):
    app = verified(db_session, student, code)
    r = generate(api, admin_h, app.id)
    assert r.status_code == 200 and r.json()["status"] == "DOCUMENT_GENERATED"
    gd = db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id))
    path = settings.upload_path / gd.stored_path
    data = path.read_bytes()
    assert data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF") and gd.size_bytes == len(data) == path.stat().st_size
    info = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, check=True).stdout
    assert "A4" in info and int(next(l for l in info.splitlines() if l.startswith("Pages:")).split()[1]) >= 1
    text = pdf_text(path)
    for needle in (TITLES[code].upper(), student.full_name, student.usn, gd.reference_number, "KLE Technological University",
                   "not an official document", "Placeholder: not signed", "SAMPLE"):
        assert needle in text, f"{needle!r} missing from the PDF text"
    content = documents.build_content(app, student, NOW, gd.reference_number)
    for label, value in content["request_rows"]:
        assert value in text, f"{label}: {value!r} missing"
    for block in content["tables"]:  # tables are real tables: every cell is on the page
        for row in block["rows"]:
            for cell in row:
                assert cell in text, f"table cell {cell!r} missing"
    assert "9876543210" not in text and "student@example.com" not in text  # phone and e-mail are never printed
    # render to pixels: not blank, not corrupt, red header band present
    png = subprocess.run(["pdftoppm", "-r", "40", "-png", str(path)], capture_output=True, check=True).stdout
    img = Image.open(io.BytesIO(png)).convert("RGB")
    assert img.size == (331, 468)
    reds = sum(1 for x in range(0, img.width, 4) if img.getpixel((x, 10))[0] > 150 and img.getpixel((x, 10))[1] < 60)
    dark = sum(1 for px in img.getdata() if sum(px) < 200)
    assert reds > 50 and dark > 150  # header band is red, and there is real text on the page


def test_user_text_is_escaped_and_unsupported_characters_do_not_crash(api, admin_h, db_session, make_student, upload_dir):
    stu = make_student(full_name="Ṧam <b>Student</b> & Co ✓")
    app = verified(db_session, stu, "MIGRATION_CERTIFICATE", {**form_for("MIGRATION_CERTIFICATE", stu),
                   "institute_address": "A <font color='red'>B</font> & <unknown> C"})
    assert generate(api, admin_h, app.id).status_code == 200
    gd = db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id))
    text = pdf_text(settings.upload_path / gd.stored_path)
    assert "<b>Student</b> & Co" in text  # markup in a name is printed literally, never interpreted
    assert "A <font color='red'>B</font> & <unknown> C" in text
    assert "?am" in text and "Co ?" in text  # characters the built-in font lacks become '?', not boxes or crashes


def test_long_request_text_still_produces_a_valid_pdf(api, admin_h, db_session, student, upload_dir):
    app = verified(db_session, student, "MIGRATION_CERTIFICATE", {**form_for("MIGRATION_CERTIFICATE", student), "institute_address": "word " * 90})
    assert generate(api, admin_h, app.id).status_code == 200
    gd = db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id))
    assert subprocess.run(["pdfinfo", str(settings.upload_path / gd.stored_path)], capture_output=True, text=True).returncode == 0


# ------------------------------------------------------------------ status, audit trail, one document per application
def test_generation_records_the_status_change_and_the_reference(api, admin_h, db_session, student, upload_dir):
    app = verified(db_session, student)
    admin_id = api.get("/api/auth/me", headers=admin_h).json()["id"]
    r = generate(api, admin_h, app.id).json()
    gd = db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id))
    last = trail(db_session, app.id)[-1]
    assert last[0] == "DOCUMENT_GENERATED" and last[1] == admin_id and gd.reference_number in last[2]
    assert gd.generated_by == admin_id and r["generated_document"]["reference_number"] == gd.reference_number
    assert "stored_path" not in r["generated_document"]  # the server-side location is never exposed
    assert files_for(app.id) == [Path(gd.stored_path).name]


@pytest.mark.parametrize("status", [s.value for s in S])
def test_generation_is_only_possible_from_verified(api, admin_h, db_session, student, upload_dir, status):
    app = make_app(db_session, student, status=status)
    app.form_data = form_for("TRANSCRIPT", student)
    db_session.flush()
    before = trail(db_session, app.id)
    r = generate(api, admin_h, app.id)
    assert r.status_code == (200 if status == "VERIFIED" else 409), r.text
    if status != "VERIFIED":
        assert trail(db_session, app.id) == before and files_for(app.id) == []


def test_a_second_generation_is_refused_and_makes_no_second_file(api, admin_h, db_session, student, upload_dir):
    app = verified(db_session, student)
    assert generate(api, admin_h, app.id).status_code == 200
    assert generate(api, admin_h, app.id).status_code == 409
    assert len(files_for(app.id)) == 1
    assert [h[0] for h in trail(db_session, app.id)].count("DOCUMENT_GENERATED") == 1


def test_a_rendering_failure_leaves_the_application_untouched(api, admin_h, db_session, student, upload_dir, monkeypatch):
    app = verified(db_session, student)
    before = trail(db_session, app.id)
    monkeypatch.setattr(documents, "render_pdf", lambda c: (_ for _ in ()).throw(RuntimeError("boom")))
    r = generate(api, admin_h, app.id)
    assert r.status_code == 500 and "unchanged" in r.json()["detail"]
    db_session.expire_all()
    assert db_session.get(Application, app.id).status == "VERIFIED" and trail(db_session, app.id) == before
    assert db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id)) is None and files_for(app.id) == []


def test_a_failure_after_the_file_is_written_removes_the_file(api, admin_h, db_session, student, upload_dir, monkeypatch):
    app = verified(db_session, student)
    monkeypatch.setattr(applications_service, "set_status", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    with pytest.raises(RuntimeError):
        generate(api, admin_h, app.id)
    assert files_for(app.id) == []  # no orphaned PDF for a record that was never saved


def test_every_request_type_has_a_template():
    assert set(documents.TEMPLATES) == set(REQUEST_TYPES)


def test_a_type_without_a_template_is_refused_cleanly(api, admin_h, db_session, student, upload_dir, monkeypatch):
    app = verified(db_session, student)
    monkeypatch.delitem(documents.TEMPLATES, "MIGRATION_CERTIFICATE")
    assert generate(api, admin_h, app.id).status_code == 422
    assert files_for(app.id) == []


def test_students_cannot_generate(api, student_auth, db_session, upload_dir):
    owner, headers = student_auth
    app = verified(db_session, owner)
    assert api.post(f"/api/admin/applications/{app.id}/generate-document", headers=headers).status_code == 403
    assert api.post(f"/api/admin/applications/{app.id}/generate-document").status_code == 401


# ------------------------------------------------------------------ administrator-supplied issued documents
def test_admin_uploads_pdf_for_a_verified_application(api, admin_h, db_session, student_auth, upload_dir):
    owner, student_h = student_auth
    app = verified(db_session, owner)
    admin_id = api.get("/api/auth/me", headers=admin_h).json()["id"]

    response = upload_issued(api, admin_h, app.id)

    assert response.status_code == 200 and response.json()["status"] == "DOCUMENT_GENERATED"
    issued = db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id))
    path = settings.upload_path / issued.stored_path
    assert path.read_bytes() == PDF_BYTES
    assert issued.filename == "issued.pdf" and issued.reference_number == "" and issued.generated_by == admin_id
    assert trail(db_session, app.id)[-1][2] == "Document uploaded by an administrator."
    download = api.get(f"/api/applications/{app.id}/document", headers=student_h)
    assert download.status_code == 200 and download.content == PDF_BYTES
    preview = api.get(f"/api/admin/applications/{app.id}/document", headers=admin_h)
    assert preview.status_code == 200 and preview.content == PDF_BYTES


def test_admin_upload_requires_a_pdf_and_a_verified_application(api, admin_h, db_session, student, upload_dir):
    app = make_app(db_session, student, status=S.UNDER_REVIEW.value)
    response = upload_issued(api, admin_h, app.id)
    assert response.status_code == 409
    assert db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id)) is None

    app = verified(db_session, student)
    response = upload_issued(api, admin_h, app.id, filename="issued.png", content=PNG_BYTES)
    assert response.status_code == 400
    assert db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id)) is None


# ------------------------------------------------------------------ the student downloads it
def test_owner_downloads_the_exact_file_once_generated(api, admin_h, db_session, student_auth, upload_dir):
    owner, student_h = student_auth
    app = verified(db_session, owner)
    assert api.get(f"/api/applications/{app.id}/document", headers=student_h).status_code == 404  # verified, not generated yet
    assert api.get(f"/api/applications/{app.id}", headers=student_h).json()["generated_document"] is None
    assert generate(api, admin_h, app.id).status_code == 200
    r = api.get(f"/api/applications/{app.id}/document", headers=student_h)
    gd = db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id))
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("attachment") and gd.filename in r.headers["content-disposition"]
    assert r.content == (settings.upload_path / gd.stored_path).read_bytes() and r.content.startswith(b"%PDF-")
    detail = api.get(f"/api/applications/{app.id}", headers=student_h).json()
    assert detail["status"] == "DOCUMENT_GENERATED" and detail["generated_document"]["filename"] == gd.filename
    assert set(detail["generated_document"]) == {"filename", "reference_number", "size_bytes", "generated_at"}


def test_nobody_else_can_download_it(api, admin_h, db_session, student_auth, make_student, register, upload_dir):
    owner, owner_h = student_auth
    app = verified(db_session, owner)
    assert generate(api, admin_h, app.id).status_code == 200
    other = make_student()
    other_token = register(other.usn, email="other@example.com").json()["access_token"]
    assert api.get(f"/api/applications/{app.id}/document", headers={"Authorization": f"Bearer {other_token}"}).status_code == 404
    assert api.get(f"/api/applications/{app.id}/document").status_code == 401
    assert api.get(f"/api/applications/{app.id}/document", headers=admin_h).status_code == 403  # student route, not for admins


def test_a_tampered_stored_path_is_never_served(api, admin_h, db_session, student_auth, upload_dir):
    owner, student_h = student_auth
    app = verified(db_session, owner)
    generate(api, admin_h, app.id)
    gd = db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id))
    gd.stored_path = "../../../../etc/passwd"
    db_session.flush()
    assert api.get(f"/api/applications/{app.id}/document", headers=student_h).status_code == 404
    assert api.get(f"/api/admin/applications/{app.id}/document", headers=admin_h).status_code == 404


def test_admin_can_preview_the_generated_document(api, admin_h, db_session, student_auth, upload_dir):
    owner, student_h = student_auth
    app = verified(db_session, owner)
    assert api.get(f"/api/admin/applications/{app.id}/document", headers=admin_h).status_code == 404
    generate(api, admin_h, app.id)
    r = api.get(f"/api/admin/applications/{app.id}/document", headers=admin_h)
    assert r.status_code == 200 and r.content.startswith(b"%PDF-") and r.headers["content-disposition"].startswith("inline")
    assert api.get(f"/api/admin/applications/{app.id}/document", headers=student_h).status_code == 403


def test_a_document_is_only_served_while_the_application_is_in_the_issued_state(api, admin_h, db_session, student_auth, upload_dir):
    """Defence in depth: if the data were ever inconsistent (a PDF exists but the application is no longer 'Document ready'),
    the student route must not hand the file out."""
    owner, student_h = student_auth
    app = verified(db_session, owner)
    generate(api, admin_h, app.id)
    assert api.get(f"/api/applications/{app.id}/document", headers=student_h).status_code == 200
    db_session.get(Application, app.id).status = S.REJECTED.value  # simulated inconsistency, not a reachable transition
    db_session.flush()
    assert api.get(f"/api/applications/{app.id}/document", headers=student_h).status_code == 404


# ------------------------------------------------------------------ the new templates' specifics
def test_name_correction_prints_current_and_requested_names_and_says_it_is_a_request(db_session, student):
    form = {**form_for("NAME_CORRECTION_GRADE_CARD", student), "corrected_name": "Renamed Student", "corrected_father_name": "New Father"}
    app = verified(db_session, student, "NAME_CORRECTION_GRADE_CARD", form)
    c = documents.build_content(app, student, NOW, "R")
    assert "is not a corrected grade card" in c["statement"]
    correction = c["tables"][0]
    assert correction["heading"] == "Requested correction"
    assert correction["rows"] == [["Student name", student.full_name, "Renamed Student"], ["Father name", student.father_name, "New Father"]]  # mother unchanged: not listed


def test_payment_acknowledgements_print_the_amount_and_are_not_certificates(db_session, student):
    app = verified(db_session, student, "MPC_FORM", {"total_amount": "1500.00", "remarks": "Resolution 7"})
    app.fee_amount = Decimal("1500.00")
    c = documents.build_content(app, student, NOW, "R")
    assert c["title"] == "Payment Acknowledgement - MPC" and "not a certificate" in c["statement"]
    assert c["request_rows"] == [("Amount paid (sandbox)", "Rs. 1,500.00"), ("Remarks", "Resolution 7")]


def test_a_long_table_spans_pages_with_a_valid_pdf(api, admin_h, db_session, student, upload_dir):
    rows = [{"selected": True, "course_code": f"C{i:02d}", "course_title": f"Course title number {i}", "course_type": "Core",
             "exam_date": "2024-05-30", "grade": "A"} for i in range(1, 21)]
    form = {**form_for("PHD_COURSEWORK_COMPLETION", student), "courses": rows}
    app = verified(db_session, student, "PHD_COURSEWORK_COMPLETION", form)
    assert generate(api, admin_h, app.id).status_code == 200
    gd = db_session.scalar(select(GeneratedDocument).where(GeneratedDocument.application_id == app.id))
    path = settings.upload_path / gd.stored_path
    pages = int(next(l for l in subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, check=True).stdout.splitlines() if l.startswith("Pages:")).split()[1])
    assert pages >= 2
    text = pdf_text(path)
    assert "C01" in text and "C20" in text and text.count("Course title number") == 20
