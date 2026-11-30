"""Document generation (Phase 7.2): turn a VERIFIED application into a real PDF.

This is a PROJECT DELIVERABLE, not an official university document, and every page says so (header strip, diagonal
watermark and footer notice). The layout imitates a university certificate (header band, title, reference and issue date,
student details, request details, signature block) but the signature block is a clearly-labelled placeholder: nothing is
signed or certified, and per the project scope (guide section 1.3) there is no QR code, hashing or digital signature.

The data on the page comes only from the stored records: the student record (name, USN, department, semester, CGPA) and the
request details the student entered. Nothing is invented; where this prototype has no data (e.g. course-wise grades) the
document says so instead of making numbers up.
"""
from __future__ import annotations

import calendar
import re
import uuid
from decimal import Decimal
from pathlib import Path
from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.request_types import REQUEST_TYPES
from app.core.statuses import ApplicationStatus as S
from app.models import Application, GeneratedDocument, Student, User
from app.services import applications as service
from app.services import uploads
from app.services import review

RED = colors.HexColor("#b5121b")
INK = colors.HexColor("#1b1b1d")
MUTED = colors.HexColor("#62626a")
LINE = colors.HexColor("#c2c2c9")

# One template per request type. `rows` = which student-record rows are printed; `kind` selects how the body is built.
# Content is ONLY what the records and the request contain (nothing is invented). `statement` may use {name} {usn} {dept}
# {program} and, where a type needs it, other request values (see build_content).
TEMPLATES: dict[str, dict] = {
    "MIGRATION_CERTIFICATE": {
        "title": "Migration Certificate", "abbr": "MIG",
        "statement": "This certificate records that {name} (USN {usn}), {program}, has requested migration to another institution. "
                     "The admission details and the institute named below are as entered in the request.",
        "rows": ["name", "gender", "usn", "program"],
    },
    "PROVISIONAL_DEGREE_CERTIFICATE": {
        "title": "Duplicate Provisional Degree Certificate", "abbr": "PDC", "tag": "DUPLICATE COPY",
        "statement": "This duplicate provisional degree certificate is requested for {name} (USN {usn}), {program}. "
                     "The grade-card particulars below are as entered in the request.",
        "rows": ["name", "usn", "program"],
    },
    "NAME_CORRECTION_GRADE_CARD": {
        "title": "Name Correction Request - Grade Cards", "abbr": "NCG", "kind": "name_correction",
        "statement": "This document RECORDS the name correction requested by {name} (USN {usn}) in the original grade cards. "
                     "It is a record of a request and is not a corrected grade card.",
        "rows": ["name", "usn"],
    },
    "NAME_CORRECTION_DEGREE_CERTIFICATE": {
        "title": "Name Correction Request - Degree Certificate", "abbr": "NCD", "kind": "name_correction",
        "statement": "This document RECORDS the name correction requested by {name} (USN {usn}) in the original degree certificate. "
                     "It is a record of a request and is not a corrected degree certificate.",
        "rows": ["name", "usn"],
    },
    "DUPLICATE_GRADE_CARD": {
        "title": "Duplicate Grade Cards", "abbr": "DGC", "tag": "DUPLICATE COPY",
        "statement": "These duplicate grade cards are requested in place of the originals for {name} (USN {usn}). "
                     "The semesters listed below are those selected in the request.",
        "rows": ["name", "usn"],
    },
    "DUPLICATE_DEGREE_CERTIFICATE": {
        "title": "Duplicate Degree Certificate", "abbr": "DDC", "tag": "DUPLICATE COPY",
        "statement": "This duplicate degree certificate is requested in place of the original for {name} (USN {usn}).",
        "rows": ["name", "usn"],
    },
    "PHD_COURSEWORK_COMPLETION": {
        "title": "Course Work Completion Certificate (PhD)", "abbr": "PCW",
        "statement": "This certificate records the course work declared by {name} (USN {usn}), {program}. "
                     "The courses below are those selected in the request.",
        "rows": ["name", "usn", "program"],
    },
    "DUPLICATE_HALL_TICKET": {
        "title": "Duplicate Hall Ticket", "abbr": "DHT", "tag": "DUPLICATE COPY",
        "statement": "This duplicate hall ticket is requested for {name} (USN {usn}), {program}, for the semester stated below.",
        "rows": ["name", "gender", "usn", "program"],
    },
    "TRANSCRIPT": {
        "title": "Transcript", "abbr": "TRN",
        "statement": "This transcript records the academic summary held for {name} (USN {usn}) of the Department of {dept}. "
                     "Course-wise grades are not part of this prototype; the figures below are taken from the student record.",
        "rows": ["name", "usn", "program", "dept", "semester", "cgpa", "backlogs"],
    },
    "MPC_FORM": {
        "title": "Payment Acknowledgement - MPC", "abbr": "MPC", "kind": "payment",
        "statement": "This acknowledges a sandbox payment recorded by {name} (USN {usn}) against an MPC meeting resolution. "
                     "It is a payment acknowledgement, not a certificate.",
        "rows": ["name", "usn", "program"], "purpose_label": "Remarks",
    },
    "OTHER_FORMS": {
        "title": "Payment Acknowledgement - Other", "abbr": "OTH", "kind": "payment",
        "statement": "This acknowledges a sandbox payment recorded by {name} (USN {usn}) against an OTHERs meeting resolution. "
                     "It is a payment acknowledgement, not a certificate.",
        "rows": ["name", "usn", "program"], "purpose_label": "Purpose of the payment",
    },
}
ROW_LABELS = {"name": "Name", "gender": "Gender", "usn": "USN", "program": "Program",
              "dept": "Department", "semester": "Current semester", "cgpa": "CGPA", "backlogs": "Pending backlogs"}
# Request fields that are not printed as rows: shown elsewhere (prefilled/tables/corrections/amount) or private (phone, e-mail).
_SKIP_TYPES = {"readonly", "amount", "info", "confirm", "table", "tel", "email", "amount_input"}
_SKIP_NAMES = {"corrected_name", "corrected_father_name", "corrected_mother_name"}


class DocumentError(Exception):
    pass


def _latin(text: object) -> str:
    """Built-in PDF fonts cover Latin-1/WinAnsi only; anything else would print as a box, so substitute '?' instead."""
    return str(text).encode("cp1252", "replace").decode("cp1252")


def _p(text: object) -> str:
    return escape(_latin(text))  # ReportLab paragraphs are XML-ish: never pass user text through unescaped


def reference_number(code: str, application_id: int, issued_at: datetime) -> str:
    abbr = TEMPLATES.get(code, {}).get("abbr", "DOC")
    return f"SDP/{abbr}/{issued_at.year}/{application_id:06d}"


def _fmt_date(iso) -> str:
    try:
        return datetime.strptime(str(iso), "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return str(iso)


def _fmt_value(field: dict, value) -> str:
    kind = field["type"]
    if kind == "date":
        return _fmt_date(value)
    if kind == "month_year" and isinstance(value, dict):
        return f"{calendar.month_name[int(value['month'])]} {value['year']}"
    return str(value)


def _money(x) -> str:
    return f"Rs. {Decimal(str(x)):,.2f}"


def _table_block(field: dict, rows: list[dict]) -> dict:
    cols = field["columns"]
    return {"heading": field["label"], "columns": ["No."] + [c["label"] for c in cols],
            "rows": [[str(i)] + [_fmt_value(c, r.get(c["name"], "")) for c in cols] for i, r in enumerate(rows, 1)]}


def build_content(app: Application, student: Student, issued_at: datetime, reference: str) -> dict:
    """Everything printed on the document, as plain data (so it can be tested without parsing a PDF)."""
    code = app.document_type.code
    tpl = TEMPLATES.get(code)
    if tpl is None:
        raise DocumentError(f"No document template exists for '{code}'.")
    form = app.form_data or {}
    spec = REQUEST_TYPES.get(code, {})
    # The printed identity is the SNAPSHOT stored at submission (what the student saw), falling back to the record.
    values = {"name": form.get("student_name") or student.full_name, "gender": form.get("gender") or student.gender or "-",
              "usn": form.get("srn") or student.usn, "program": form.get("program") or student.program or "-",
              "dept": student.department, "semester": str(student.semester), "cgpa": f"{float(student.cgpa):.2f}",
              "backlogs": str(student.backlog_count)}
    request_rows, tables, corrections = [], [], []
    for field in spec.get("fields", []):
        value = form.get(field["name"])
        if value in (None, "", []):
            continue
        if field["type"] == "table":
            tables.append(_table_block(field, value))
        elif field["type"] not in _SKIP_TYPES and field["name"] not in _SKIP_NAMES:
            request_rows.append((field["label"], _fmt_value(field, value)))
    if tpl.get("kind") == "name_correction":
        for what, new, cur in (("Student name", "corrected_name", "student_name"), ("Father name", "corrected_father_name", "father_name"),
                               ("Mother name", "corrected_mother_name", "mother_name")):
            if form.get(new):
                corrections.append([what, str(form.get(cur, "")), str(form[new])])
        if corrections:
            tables.insert(0, {"heading": "Requested correction", "columns": ["Item", "Name on record", "Requested name"], "rows": corrections})
    if tpl.get("kind") == "payment":
        amount = app.fee_amount if app.fee_amount is not None else form.get("total_amount")
        request_rows = [("Amount paid (sandbox)", _money(amount))] + [(tpl["purpose_label"], str(form.get("remarks", "")))]
    elif app.fee_amount is not None:
        request_rows.append(("Fee (sandbox)", _money(app.fee_amount)))
    return {
        "title": tpl["title"], "tag": tpl.get("tag"), "reference": reference, "issued": issued_at.strftime("%d %B %Y"),
        "statement": tpl["statement"].format(name=values["name"], usn=values["usn"], dept=values["dept"], program=values["program"]),
        "student_rows": [(ROW_LABELS[k], values[k]) for k in tpl["rows"]],
        "request_rows": request_rows, "tables": tables,
        "filename": re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{tpl['title'].replace(' ', '_')}_{student.usn}") + ".pdf",
    }


def _decorate(canvas, doc):
    """Header band, diagonal SAMPLE watermark and the footer notice, drawn on every page."""
    w, h = A4
    canvas.saveState()
    canvas.setFillColor(RED)
    canvas.rect(0, h - 32 * mm, w, 32 * mm, stroke=0, fill=1)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 20)
    canvas.drawString(20 * mm, h - 16 * mm, "KLE Technological University")
    canvas.setFont("Helvetica", 10)
    canvas.drawString(20 * mm, h - 23 * mm, "Hubballi, Karnataka  |  University Document Portal (project prototype)")
    canvas.translate(w / 2, h / 2 - 10 * mm)
    canvas.rotate(35)
    canvas.setFillColor(colors.HexColor("#1b1b1d"))
    canvas.setFillAlpha(0.06)
    canvas.setFont("Helvetica-Bold", 78)
    canvas.drawCentredString(0, 10 * mm, "SAMPLE")
    canvas.setFont("Helvetica-Bold", 26)
    canvas.drawCentredString(0, -8 * mm, "PROJECT PROTOTYPE - NOT OFFICIAL")
    canvas.restoreState()
    canvas.saveState()
    canvas.setStrokeColor(LINE)
    canvas.line(20 * mm, 24 * mm, w - 20 * mm, 24 * mm)
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(20 * mm, 19 * mm, "Generated by the University Document Portal prototype. This is a project deliverable, not an official document of")
    canvas.drawString(20 * mm, 15 * mm, "KLE Technological University. Student data is simulated. Not signed, sealed or certified.")
    canvas.drawRightString(w - 20 * mm, 15 * mm, f"Page {doc.page}")
    canvas.restoreState()


def render_pdf(content: dict) -> bytes:
    base = ParagraphStyle("base", fontName="Helvetica", fontSize=10.5, leading=15, textColor=INK)
    title = ParagraphStyle("title", parent=base, fontName="Helvetica-Bold", fontSize=22, leading=26, alignment=TA_CENTER)
    tag = ParagraphStyle("tag", parent=base, fontName="Helvetica-Bold", fontSize=10, alignment=TA_CENTER, textColor=RED)
    body = ParagraphStyle("body", parent=base, fontSize=11, leading=17, alignment=TA_JUSTIFY)
    head = ParagraphStyle("head", parent=base, fontName="Helvetica-Bold", fontSize=11, textColor=RED, spaceBefore=14, spaceAfter=4)
    cell = ParagraphStyle("cell", parent=base, fontSize=10.5, leading=13.5)
    cell_b = ParagraphStyle("cell_b", parent=cell, fontName="Helvetica-Bold")
    small = ParagraphStyle("small", parent=base, fontSize=8.5, leading=11, textColor=MUTED)

    def table(rows):
        t = Table([[Paragraph(_p(k), cell), Paragraph(_p(v), cell_b)] for k, v in rows], colWidths=[62 * mm, 108 * mm])
        t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LEFTPADDING", (0, 0), (-1, -1), 2)]))
        return t

    def grid(block):
        """A real table (header row repeats if it runs onto another page)."""
        n = len(block["columns"])
        first = 12 * mm if block["columns"][0] == "No." else None
        widths = [first] + [(170 * mm - first) / (n - 1)] * (n - 1) if first else [170 * mm / n] * n
        data = [[Paragraph(_p(c), cell_b) for c in block["columns"]]] + [[Paragraph(_p(v), cell) for v in r] for r in block["rows"]]
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, LINE), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f1f4")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                               ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
        return t

    meta = Table([[Paragraph(f"<font color='#62626a'>Reference</font><br/><b>{_p(content['reference'])}</b>", cell),
                   Paragraph(f"<font color='#62626a'>Date of issue</font><br/><b>{_p(content['issued'])}</b>", cell)]],
                 colWidths=[85 * mm, 85 * mm])
    meta.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (1, 0), (1, 0), 0), ("ALIGN", (1, 0), (1, 0), "RIGHT")]))

    sign = Table([[Paragraph("&nbsp;", cell), Paragraph("&nbsp;", cell)],
                  [Paragraph("Authorised signatory", cell_b), Paragraph("Date and seal", cell_b)],
                  [Paragraph("Placeholder: not signed", small), Paragraph("Placeholder: no seal applied", small)]],
                 colWidths=[85 * mm, 85 * mm], rowHeights=[16 * mm, None, None])
    sign.setStyle(TableStyle([("LINEBELOW", (0, 0), (0, 0), 0.8, INK), ("LINEBELOW", (1, 0), (1, 0), 0.8, INK),
                              ("ALIGN", (0, 1), (-1, -1), "CENTER"), ("LEFTPADDING", (0, 0), (0, -1), 0), ("RIGHTPADDING", (1, 0), (1, -1), 0)]))
    sign.hAlign = "LEFT"

    story = [Spacer(1, 4 * mm), Paragraph(_p(content["title"]).upper(), title)]
    if content.get("tag"):
        story.append(Paragraph(_p(content["tag"]), tag))
    story += [Spacer(1, 3 * mm), HRFlowable(width="100%", thickness=1.2, color=RED), Spacer(1, 4 * mm), meta, Spacer(1, 6 * mm),
              Paragraph(_p(content["statement"]), body), Paragraph("Student record", head), table(content["student_rows"])]
    for block in content.get("tables", []):
        story += [Paragraph(_p(block["heading"]), head), grid(block)]
    if content["request_rows"]:
        story += [Paragraph("Request details", head), table(content["request_rows"])]
    story += [Spacer(1, 14 * mm), KeepTogether([sign])]

    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=38 * mm, bottomMargin=30 * mm,
                      title=f"{content['title']} - {content['reference']}", author="University Document Portal (project prototype)",
                      subject="Sample document generated by a project prototype; not an official document").build(
        story, onFirstPage=_decorate, onLaterPages=_decorate)
    return buf.getvalue()


# ------------------------------------------------------------------ storage + status change
def generate_for_application(db: Session, application_id: int, admin: User) -> tuple[Application, str]:
    """VERIFIED -> DOCUMENT_GENERATED: render, store the file, record it, and change status via set_status().

    Returns (application, absolute file path). The caller commits; if the commit fails it must delete the file (see
    discard_file). The status is only changed after the PDF has been rendered successfully, so a rendering failure
    leaves the application VERIFIED and untouched.
    """
    app = review.lock_application(db, application_id)
    review.check_allowed(app, "generate_document")
    student = db.get(Student, app.student_id)
    issued_at = datetime.now(timezone.utc)
    reference = reference_number(app.document_type.code, app.id, issued_at)
    try:
        content = build_content(app, student, issued_at, reference)
        pdf = render_pdf(content)
    except DocumentError as e:
        raise review.ReviewError(422, str(e))
    except Exception as e:  # a rendering bug must not leave a half-issued application
        raise review.ReviewError(500, f"The document could not be generated ({type(e).__name__}). The application is unchanged.")
    rel = f"{app.id}/document-{uuid.uuid4().hex}.pdf"
    path = settings.upload_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pdf)
    try:
        db.add(GeneratedDocument(application_id=app.id, stored_path=rel, filename=content["filename"], size_bytes=len(pdf),
                                 reference_number=reference, generated_by=admin.id))
        service.set_status(db, app, S.DOCUMENT_GENERATED, changed_by=admin.id, note=f"Document generated. Reference {reference}.")
        db.flush()
    except Exception:
        discard_file(str(path))  # never leave a stray file behind for a record that was not saved
        raise
    return app, str(path)


def store_uploaded_for_application(db: Session, application_id: int, admin: User, item: uploads.ValidatedUpload) -> tuple[Application, str]:
    """Store an administrator-supplied PDF and mark the verified application as ready for the student."""
    if item.extension != "pdf" or not item.data.startswith(b"%PDF-"):
        raise review.ReviewError(400, "Only valid PDF documents can be uploaded here.")

    app = review.lock_application(db, application_id)
    review.check_allowed(app, "generate_document")
    relative_path = uploads.store_file(app.id, item)
    try:
        db.add(GeneratedDocument(
            application_id=app.id,
            stored_path=relative_path,
            filename=item.original_filename,
            size_bytes=len(item.data),
            reference_number="",
            generated_by=admin.id,
        ))
        service.set_status(db, app, S.DOCUMENT_GENERATED, changed_by=admin.id, note="Document uploaded by an administrator.")
        db.flush()
    except Exception:
        uploads.remove_stored_files([relative_path])
        raise
    return app, relative_path


def discard_file(path: str) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def stored_pdf(gd: GeneratedDocument) -> Path | None:
    """Absolute path of an issued PDF, only if it really is a file inside the upload folder."""
    root = settings.upload_path.resolve()
    path = (root / gd.stored_path).resolve()
    return path if root in path.parents and path.is_file() else None
