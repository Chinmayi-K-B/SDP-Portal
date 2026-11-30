"""OCR tests run the *real* Tesseract/poppler pipeline against real generated files - no mocking
of the OCR library itself, per the guide's rule that every "tested and working" claim needs a
real command/run behind it.
"""
import io

from PIL import Image, ImageDraw, ImageFont

FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _text_png(lines: list[str], font_size: int = 28, width: int = 900) -> bytes:
    font = ImageFont.truetype(FONT_PATH, font_size)
    img = Image.new("RGB", (width, 60 * len(lines) + 40), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((20, 20 + i * 60), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _text_pdf(lines: list[str]) -> bytes:
    """A real, rasterizable single-page PDF: build the page as an image and save it as PDF."""
    font = ImageFont.truetype(FONT_PATH, 28)
    img = Image.new("RGB", (900, 60 * len(lines) + 40), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((20, 20 + i * 60), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PDF")
    return buf.getvalue()


def _blank_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), "white").save(buf, "PNG")
    return buf.getvalue()


SAMPLE_LINES = ["KLE Technological University", "USN: 01FE23BCS001", "CGPA: 8.37", "Date: 12/05/2024"]


from app.services.applications import create_application  # noqa: E402
from tests.test_applications import submit  # noqa: E402  (shared helper: maps files onto document slots)


def test_ocr_extracts_text_and_fields_from_image(api, student_auth, doc_type, upload_dir):
    _, headers = student_auth
    png = _text_png(SAMPLE_LINES)
    r = submit(api, headers, doc_type.id, [("marks_card.png", png, "image/png")])
    application_id = r.json()["id"]

    r = api.post(f"/api/applications/{application_id}/ocr", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "OCR_COMPLETED"
    assert body["history"][-1]["status"] == "OCR_COMPLETED"

    doc = body["documents"][0]
    ocr = doc["ocr_result"]
    assert ocr["status"] == "SUCCESS"
    assert "01FE23BCS001" in ocr["raw_text"]
    assert ocr["extracted_fields"]["detected_usns"] == ["01FE23BCS001"]
    assert ocr["extracted_fields"]["detected_cgpa_like_numbers"] == ["8.37"]
    assert ocr["extracted_fields"]["detected_dates"] == ["12/05/2024"]
    assert ocr["extracted_fields"]["word_count"] > 0


def test_ocr_extracts_text_from_pdf(api, student_auth, doc_type, upload_dir):
    _, headers = student_auth
    pdf = _text_pdf(SAMPLE_LINES)
    r = submit(api, headers, doc_type.id, [("marks_card.pdf", pdf, "application/pdf")])
    application_id = r.json()["id"]

    r = api.post(f"/api/applications/{application_id}/ocr", headers=headers)
    assert r.status_code == 200
    doc = r.json()["documents"][0]
    assert doc["ocr_result"]["status"] == "SUCCESS"
    assert "KLE Technological University" in doc["ocr_result"]["raw_text"]


def test_ocr_handles_blank_image_gracefully(api, student_auth, doc_type, upload_dir):
    _, headers = student_auth
    r = submit(api, headers, doc_type.id, [("blank.png", _blank_png(), "image/png")])
    application_id = r.json()["id"]

    r = api.post(f"/api/applications/{application_id}/ocr", headers=headers)
    assert r.status_code == 200
    doc = r.json()["documents"][0]
    assert doc["ocr_result"]["status"] == "SUCCESS"
    assert doc["ocr_result"]["raw_text"] == ""
    assert doc["ocr_result"]["extracted_fields"]["word_count"] == 0


def test_ocr_handles_corrupt_pdf_without_crashing(api, student_auth, doc_type, upload_dir):
    _, headers = student_auth
    # Passes upload validation (starts with %PDF-) but has no real page content - real Tesseract
    # error path, not a mock.
    corrupt = b"%PDF-1.4\n" + (b"\x00\x01\x02garbage" * 30)
    r = submit(api, headers, doc_type.id, [("corrupt.pdf", corrupt, "application/pdf")])
    application_id = r.json()["id"]

    r = api.post(f"/api/applications/{application_id}/ocr", headers=headers)
    assert r.status_code == 200  # request itself must not crash / 500
    body = r.json()
    assert body["status"] == "OCR_COMPLETED"  # still advances; a bad file doesn't block the app
    doc = body["documents"][0]
    assert doc["ocr_result"]["status"] == "FAILED"
    assert doc["ocr_result"]["error_message"]
    assert doc["ocr_result"]["raw_text"] is None


def test_ocr_with_no_files_still_completes(api, student_auth, doc_type, db_session):
    # The API now requires the request's mandatory documents, so build a file-less (older-style)
    # application directly through the service layer.
    student, headers = student_auth
    application_id = create_application(db_session, student, doc_type, []).id

    r = api.post(f"/api/applications/{application_id}/ocr", headers=headers)
    assert r.status_code == 200
    assert r.json()["status"] == "OCR_COMPLETED"
    assert r.json()["documents"] == []


def test_ocr_rerun_replaces_result_not_duplicates(api, student_auth, two_slot_type, upload_dir):
    _, headers = student_auth
    png = _text_png(SAMPLE_LINES)
    r = submit(api, headers, two_slot_type.id, [("affidavit.png", png, "image/png")])
    application_id = r.json()["id"]

    r1 = api.post(f"/api/applications/{application_id}/ocr", headers=headers)
    r2 = api.post(f"/api/applications/{application_id}/ocr", headers=headers)
    assert r1.status_code == 200 and r2.status_code == 200
    docs = r2.json()["documents"]
    assert len(docs) == 2 and all(d["ocr_result"] for d in docs)  # one OCR result per document, not appended
    history_statuses = [h["status"] for h in r2.json()["history"]]
    assert history_statuses.count("OCR_COMPLETED") == 2  # but each run IS logged in history


def test_ocr_requires_login(api, doc_type):
    assert api.post("/api/applications/1/ocr").status_code == 401


def test_ocr_404_for_someone_elses_application(api, student_auth, make_student, register, doc_type):
    _, headers = student_auth
    r = submit(api, headers, doc_type.id, [])
    application_id = r.json()["id"]

    other = make_student()
    other_headers = {"Authorization": "Bearer " + register(other.usn, "other@example.com").json()["access_token"]}
    r = api.post(f"/api/applications/{application_id}/ocr", headers=other_headers)
    assert r.status_code == 404
