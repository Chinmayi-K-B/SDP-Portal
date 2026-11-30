"""Downloadable PAYMENT ACKNOWLEDGEMENT (Phase 4).

Generated on demand from the stored records (the application and its SUCCESS transaction); nothing is stored and no payment record is
created or changed, so downloading it any number of times gives the same content. It is available only for a confirmed payment, uses
the stored transaction id and amount, labels sandbox payments as such and says plainly that it is NOT a tax invoice or an official
university receipt.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO

from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import Application, Student
from app.services.documents import INK, LINE, MUTED, RED, _p
from app.services.payments import paid_transaction

IST = timezone(timedelta(hours=5, minutes=30))
UNIVERSITY = "KLE Technological University"
PORTAL = "University Document Portal (project prototype)"


class AcknowledgementError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code, self.message = status_code, message


def _rs(x) -> str:
    return f"Rs. {Decimal(str(x)):,.2f}"


def build_content(app: Application, student: Student) -> dict:
    """Every figure comes from the stored payment record; a pricing snapshot is used for the itemised lines only when it agrees with
    the amount that was actually recorded (otherwise just the recorded total is shown: nothing is reconstructed or guessed)."""
    txn = paid_transaction(app)
    if txn is None:
        raise AcknowledgementError(409, "There is no confirmed payment for this application yet, so no acknowledgement is available.")
    form = app.form_data or {}
    snap = txn.pricing_snapshot if txn.pricing_snapshot and Decimal(txn.pricing_snapshot.get("total", "-1")) == txn.amount else None
    when = (txn.completed_at or txn.transacted_at).astimezone(IST)
    postal = bool(app.delivery_address)
    destination = (form.get("delivery_destination") or "-") if postal else "Collected by hand (no postal delivery)"
    rows = [
        ("Student name", form.get("student_name") or student.full_name),
        ("USN", form.get("srn") or student.usn),
        ("Application ID", f"#{app.id}"),
        ("Application type", app.document_type.name),
        ("Application submitted", app.submitted_at.astimezone(IST).strftime("%d %B %Y, %H:%M IST")),
        ("Payment transaction ID", txn.transaction_ref or f"TXN-{txn.id}"),
        ("Payment date and time", when.strftime("%d %B %Y, %H:%M:%S IST")),
        ("Payment status", "Paid (confirmed)"),
        ("Delivery destination", destination),
    ]
    if app.document_type.code == "TRANSCRIPT" and form.get("number_of_copies"):
        rows.append(("Transcript copies", str(form["number_of_copies"])))
    amounts = []
    if snap:
        amounts += [("Document charge", _rs(snap["document_charge"]))]
        if postal:
            amounts += [("Postal charge", _rs(snap["postal_charge"]))]
    amounts += [("Total paid", _rs(txn.amount))]
    return {
        "reference": f"ACK-{app.id:06d}-{txn.id}", "issued": datetime.now(IST).strftime("%d %B %Y"),
        "sandbox": bool(txn.is_sandbox), "rows": rows, "amounts": amounts,
        "filename": f"Payment_Acknowledgement_{student.usn}_{app.id}.pdf",
    }


def render(content: dict) -> bytes:
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=10.5, leading=15, textColor=INK)
    title = ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", fontSize=20, leading=24, alignment=TA_CENTER)
    sandbox = ParagraphStyle("s", parent=base, fontName="Helvetica-Bold", fontSize=11, leading=15, alignment=TA_CENTER, textColor=RED)
    head = ParagraphStyle("h", parent=base, fontName="Helvetica-Bold", fontSize=11, textColor=RED, spaceBefore=12, spaceAfter=4)
    cell = ParagraphStyle("c", parent=base, fontSize=10.5, leading=13.5)
    cell_b = ParagraphStyle("cb", parent=cell, fontName="Helvetica-Bold")
    small = ParagraphStyle("sm", parent=base, fontSize=8.5, leading=11, textColor=MUTED)

    def table(rows, bold_last=False):
        t = Table([[Paragraph(_p(k), cell), Paragraph(_p(v), cell_b)] for k, v in rows], colWidths=[62 * mm, 108 * mm])
        style = [("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LEFTPADDING", (0, 0), (-1, -1), 2)]
        if bold_last:
            style.append(("LINEABOVE", (0, -1), (-1, -1), 1.2, INK))
        t.setStyle(TableStyle(style))
        return t

    story = [Paragraph(_p(UNIVERSITY), ParagraphStyle("u", parent=base, fontName="Helvetica-Bold", fontSize=13, alignment=TA_CENTER)),
             Paragraph(_p(PORTAL), ParagraphStyle("p", parent=small, alignment=TA_CENTER)), Spacer(1, 5 * mm),
             Paragraph("PAYMENT ACKNOWLEDGEMENT", title), Spacer(1, 2 * mm), HRFlowable(width="100%", thickness=1.2, color=RED), Spacer(1, 3 * mm),
             Paragraph(f"<font color='#62626a'>Acknowledgement no.</font> <b>{_p(content['reference'])}</b> &nbsp;&nbsp; "
                       f"<font color='#62626a'>Date</font> <b>{_p(content['issued'])}</b>", cell)]
    if content["sandbox"]:
        story += [Spacer(1, 4 * mm), Paragraph("SANDBOX / TEST PAYMENT - no real money was paid or received.", sandbox)]
    story += [Paragraph("Payment and application", head), table(content["rows"]), Paragraph("Amount", head), table(content["amounts"], bold_last=True),
              Spacer(1, 10 * mm),
              Paragraph("This is an acknowledgement that a payment was recorded in this portal for the application above. It is not a tax invoice "
                        "and not an official university receipt.", small)]
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=20 * mm, bottomMargin=20 * mm,
                      title=f"Payment acknowledgement - {content['reference']}", author=PORTAL,
                      subject="Payment acknowledgement (not a tax invoice or official receipt)").build(story)
    return buf.getvalue()
