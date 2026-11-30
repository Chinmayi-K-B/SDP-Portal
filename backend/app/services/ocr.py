"""OCR extraction for uploaded supporting documents (Phase 3).

Library choice (checked against what's actually installable/available in this sandbox before
committing): `pytesseract` (a thin wrapper around the Tesseract OCR engine, which is already
present as a system binary here) for the actual character recognition, plus `pdf2image` (a
wrapper around the `pdftoppm` binary, also already present via poppler-utils) to turn each PDF
page into an image first, since Tesseract itself only reads images. Both were verified installable
with plain `pip install` and both underlying system binaries (`tesseract`, `pdftoppm`) were already
on PATH in this environment, so no extra system packages were needed beyond what's used already.

This is a supporting document-processing step, not one of the three core ML components
(SDP_BUILD_GUIDE.md section 1.5) - kept deliberately simple: extract raw text, then a handful of
regex-based fields that are genuinely findable in an arbitrary scanned academic document (a USN,
a CGPA-shaped number, and any dates) without inventing document-specific templates.
"""
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytesseract
from pdf2image import convert_from_path, pdfinfo_from_path
from pdf2image.exceptions import PDFPageCountError, PDFSyntaxError
from pytesseract import Output
from PIL import Image, UnidentifiedImageError
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.statuses import ApplicationStatus
from app.core.usn import USN_RE, normalize_usn
from app.models import Application, OcrResult

# A bare decimal in the 0.00-10.00 range, as a candidate CGPA-shaped figure.
_CGPA_RE = re.compile(r"\b(10\.00|10|[0-9]\.[0-9]{1,2})\b")
# Common date shapes: 12/05/2024, 12-05-2024, 2024-05-12.
_DATE_RE = re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b")


@dataclass
class OcrOutcome:
    status: str  # "SUCCESS" or "FAILED"
    raw_text: str | None = None
    extracted_fields: dict | None = None
    error_message: str | None = None
    confidence: float | None = None  # mean Tesseract word confidence (0-100); None when no OCR was needed/available
    method: str | None = None  # "ocr" | "embedded_text" | "mixed"


# Only fields that are LABELLED in the text are extracted; nothing is guessed. Each is optional and absent when not found.
_NAME_RE = re.compile(r"(?im)^\s*(?:student(?:'s)?\s+)?name\s*[:\-]\s*([A-Za-z][A-Za-z .'\-]{2,60}?)\s*$")
_SEM_RE = re.compile(r"(?i)\bsem(?:ester)?\s*[:\-]?\s*([1-8])\b")
_YEAR_RE = re.compile(r"\b(20\d{2})\s*[-/\u2013]\s*(20\d{2}|\d{2})\b")
_CGPA_LABEL_RE = re.compile(r"(?i)\bcgpa\s*[:\-]?\s*(10(?:\.0{1,2})?|\d\.\d{1,2})\b")
_BACKLOG_RE = re.compile(r"(?i)\b(?:backlogs?|arrears?)\s*[:\-]?\s*(\d{1,2})\b")
_DOC_KINDS = [("transcript", "transcript"), ("grade card", "grade card"), ("marks card", "marks card"), ("marksheet", "marks card"),
              ("provisional degree", "provisional degree certificate"), ("degree certificate", "degree certificate"),
              ("migration certificate", "migration certificate"), ("hall ticket", "hall ticket")]


def _extract_fields(raw_text: str) -> dict:
    fields = {
        "word_count": len(raw_text.split()),
        "detected_usns": sorted({normalize_usn(usn) for usn in USN_RE.findall(raw_text)})[:5],
        "detected_cgpa_like_numbers": sorted(set(_CGPA_RE.findall(raw_text)))[:5],
        "detected_dates": sorted(set(_DATE_RE.findall(raw_text)))[:5],
    }
    if m := _NAME_RE.search(raw_text):
        fields["student_name"] = " ".join(m.group(1).split())
    if m := _SEM_RE.search(raw_text):
        fields["semester"] = int(m.group(1))
    if m := _YEAR_RE.search(raw_text):
        fields["academic_year"] = f"{m.group(1)}-{m.group(2)[-2:]}"
    if m := _CGPA_LABEL_RE.search(raw_text):
        fields["cgpa"] = float(m.group(1))
    if m := _BACKLOG_RE.search(raw_text):
        fields["backlog_count"] = int(m.group(1))
    lowered = raw_text.lower()
    for needle, label in _DOC_KINDS:
        if needle in lowered:
            fields["document_type"] = label
            break
    return fields


def _ocr_image_obj(img) -> tuple[str, list[float]]:
    """Text and word confidences of one image (a single Tesseract pass). Text is rebuilt line by line."""
    data = pytesseract.image_to_data(img, output_type=Output.DICT)
    lines: dict[tuple, list[str]] = {}
    confidences: list[float] = []
    for i, word in enumerate(data["text"]):
        if not str(word).strip():
            continue
        lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(str(word))
        try:
            c = float(data["conf"][i])
        except (TypeError, ValueError):
            continue
        if c >= 0:
            confidences.append(c)
    return "\n".join(" ".join(ws) for ws in lines.values()), confidences


def _ocr_image(path: Path) -> tuple[str, list[float]]:
    with Image.open(path) as img:
        return _ocr_image_obj(img)


def _pdf_embedded_pages(path: Path) -> list[str]:
    """Text layer of each page via poppler's pdftotext (already required by pdf2image). [] if unavailable/failed."""
    try:
        out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, timeout=60, check=True)
    except (OSError, subprocess.SubprocessError):
        return []
    pages = out.stdout.decode("utf-8", "replace").split("\f")
    return pages[:-1] if pages and not pages[-1].strip() else pages


def _has_text(page: str) -> bool:
    return sum(ch.isalnum() for ch in page) >= 20  # a page with a real text layer, not stray characters


def _ocr_pdf(path: Path) -> tuple[str, list[float], str]:
    """Embedded text where a page has it, OCR for scanned pages (200 DPI keeps it fast). Capped at OCR_MAX_PAGES_PER_DOCUMENT."""
    cap = settings.ocr_max_pages_per_document
    embedded = _pdf_embedded_pages(path)
    total = len(embedded) or int(pdfinfo_from_path(str(path))["Pages"])  # raises for a corrupt PDF -> FAILED upstream
    texts: list[str] = []
    confidences: list[float] = []
    used_ocr = used_text = False
    for n in range(1, min(total, cap) + 1):
        if n <= len(embedded) and _has_text(embedded[n - 1]):
            texts.append(embedded[n - 1])
            used_text = True
            continue
        page_img = convert_from_path(str(path), dpi=200, first_page=n, last_page=n)[0]
        text, conf = _ocr_image_obj(page_img)
        texts.append(text)
        confidences += conf
        used_ocr = True
    return "\n".join(texts), confidences, ("mixed" if used_ocr and used_text else "embedded_text" if used_text else "ocr")


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


MAX_BUNDLE_PAGES = 30  # one ZIP upload cannot stall the worker: OCR stops after this many pages in total


def _merge_fields(parts: list[dict]) -> dict:
    """Union of what was found in each inner PDF (USNs, CGPA-like numbers, dates), with the total word count."""
    def union(key):
        return sorted({x for p in parts for x in (p.get(key) or [])})[:20]

    return {
        "word_count": sum(p.get("word_count", 0) for p in parts),
        "detected_usns": union("detected_usns"),
        "detected_cgpa_like_numbers": union("detected_cgpa_like_numbers"),
        "detected_dates": union("detected_dates"),
    }


def _run_ocr_on_zip(absolute_path: Path) -> OcrOutcome:
    """OCR every PDF inside a (previously validated) ZIP. Entries are written to a temporary folder under names WE choose
    (never the names inside the archive) and the folder is always removed."""
    from app.services import uploads  # local import: uploads has no OCR dependency

    try:
        data = absolute_path.read_bytes()
        entries = uploads.inspect_zip(data, absolute_path.name)  # re-checked: never trust stored bytes blindly
    except Exception as exc:  # HTTPException from a bad archive, or an unreadable file
        detail = getattr(exc, "detail", None) or str(exc)
        return OcrOutcome(status="FAILED", error_message=f"{type(exc).__name__}: {detail}")

    pages_left = MAX_BUNDLE_PAGES
    texts: list[str] = []
    parts: list[dict] = []
    report: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="sdp-ocr-") as tmp:
        for n, entry in enumerate(entries):
            if pages_left <= 0:
                report.append({"name": entry.name, "status": "SKIPPED", "note": f"page limit ({MAX_BUNDLE_PAGES}) reached"})
                continue
            _, content = uploads.read_zip_entry(data, entry.index)
            path = Path(tmp) / f"entry_{n}.pdf"
            path.write_bytes(content)
            try:
                pages = convert_from_path(str(path), dpi=200, first_page=1, last_page=pages_left)
                text = "\n".join(pytesseract.image_to_string(p) for p in pages).strip()
            except (PDFPageCountError, PDFSyntaxError, OSError, pytesseract.TesseractError, Image.DecompressionBombError) as exc:
                report.append({"name": entry.name, "status": "FAILED", "note": f"{type(exc).__name__}"})
                continue
            pages_left -= len(pages)
            texts.append(f"--- {entry.name} ---\n{text}")
            parts.append(_extract_fields(text))
            report.append({"name": entry.name, "status": "SUCCESS", "pages": len(pages)})
    if not parts:
        return OcrOutcome(status="FAILED", error_message="None of the PDFs in the ZIP could be read.",
                          extracted_fields={"entries": report})
    fields = _merge_fields(parts)
    fields["entries"] = report
    return OcrOutcome(status="SUCCESS", raw_text="\n\n".join(texts), extracted_fields=fields)


def _friendly_error(exc: Exception) -> str:
    """What is stored and shown: the kind of problem only. Exception text can contain server paths, so it is never kept."""
    return f"The file could not be read ({type(exc).__name__})."


def run_ocr_on_file(absolute_path: Path, content_type: str) -> OcrOutcome:
    """Run OCR (or embedded-text extraction) on one stored file. Never raises: unreadable/corrupt input becomes a FAILED outcome.
    A legacy ZIP row (stored before extracted files were tracked individually) is still handled as a bundle."""
    if content_type == "application/zip":
        return _run_ocr_on_zip(absolute_path)
    try:
        if content_type == "application/pdf":
            raw_text, confidences, method = _ocr_pdf(absolute_path)
        else:
            raw_text, confidences = _ocr_image(absolute_path)
            method = "ocr"
    except (
        PDFPageCountError, PDFSyntaxError, UnidentifiedImageError, OSError, KeyError, ValueError,
        pytesseract.TesseractError, Image.DecompressionBombError, IndexError,
    ) as exc:
        return OcrOutcome(status="FAILED", error_message=_friendly_error(exc))

    raw_text = raw_text.strip()
    return OcrOutcome(status="SUCCESS", raw_text=raw_text, extracted_fields=_extract_fields(raw_text),
                      confidence=_mean(confidences), method=method)


def processable_documents(application: Application) -> list:
    """The files that get OCR and are judged by eligibility: every plain upload and every file extracted from a ZIP. A ZIP row with
    extracted members is only their container; a legacy ZIP row without members is still processed as one bundle."""
    members = {d.parent_document_id for d in application.documents if d.parent_document_id}
    return [d for d in application.documents if not (d.is_container and d.id in members)]


def _store_outcome(db: Session, document, outcome: OcrOutcome) -> None:
    result = db.get(OcrResult, document.ocr_result.id) if document.ocr_result else None
    if result is None:
        result = OcrResult(uploaded_document_id=document.id)
        db.add(result)
    result.status = outcome.status
    result.raw_text = outcome.raw_text
    result.extracted_fields = outcome.extracted_fields
    result.error_message = outcome.error_message
    result.confidence = outcome.confidence
    result.method = outcome.method
    result.processed_at = datetime.now(timezone.utc)


def run_ocr_for_documents(db: Session, documents: list) -> int:
    """OCR the given documents, recording one result each; one failing file never stops the others. Returns the failure count."""
    failed = 0
    for document in documents:
        outcome = run_ocr_on_file(settings.upload_path / document.stored_path, document.content_type)
        failed += outcome.status == "FAILED"
        _store_outcome(db, document, outcome)
    return failed


def run_ocr_for_application(db: Session, application: Application, changed_by: int | None = None) -> Application:
    """Run OCR on every file of an application (files extracted from a ZIP are separate files) and move it to OCR_COMPLETED.

    A per-file OCR failure (corrupt/unreadable upload) is recorded on that file's OcrResult row
    rather than raised: one bad supporting document shouldn't block the whole application, and a
    failed result is still visible to the student/admin. Re-running is safe: an existing result for
    a file is replaced rather than duplicated (uploaded_document_id is unique).
    """
    documents = processable_documents(application)
    failed = run_ocr_for_documents(db, documents)

    from app.services.applications import set_status  # local import: avoids a circular import

    set_status(
        db, application, ApplicationStatus.OCR_COMPLETED, changed_by=changed_by,
        note=f"OCR run on {len(documents)} file(s)" + (f"; {failed} could not be read" if failed else ""),
    )
    db.commit()
    db.refresh(application)
    return application
