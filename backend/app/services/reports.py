"""Phase 5 - the admin Excel report (.xlsx), built with openpyxl.

Two worksheets:
  Summary               when/what was reported (generation time, period, the filters applied) and the figures computed from the
                        SAME rows as the second sheet (services/application_rows.compute_summary).
  Detailed Applications one row per matching application (all of them, not a page), formatted headers, dates and currency.

SAFETY
  * Formula injection: every text that did not come from this code (names, USN, e-mail, tracking ids, even the filter text an
    administrator typed) goes through safe_text(): a text that a spreadsheet could read as a formula (it starts with = + - @ or
    a tab / line break) is prefixed with an apostrophe and stored as a string cell, and characters XML cannot hold are removed.
  * Privacy: the workbook contains personal data (name, USN, e-mail). It is produced only for authorised administrators
    (the route), and it never includes the delivery address, internal tracking remarks or document text.
  * Amounts of sandbox payments / refunds are labelled as test records: no real money moved.
"""
from __future__ import annotations

import io
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.services.admin_filters import ELIGIBILITY_LABELS, IST, PAYMENT_LABELS, REFUND_LABELS, TIMEZONE_NOTE

SUMMARY_SHEET = "Summary"
DETAIL_SHEET = "Detailed Applications"
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_CELL_CHARS = 32000  # Excel allows 32,767 characters in a cell
MONEY_FORMAT = '"₹"#,##0.00'
DATETIME_FORMAT = "dd-mmm-yyyy hh:mm"
DATE_FORMAT = "dd-mmm-yyyy"

HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
HEADER_FONT = Font(bold=True, color="FFFFFF")
TITLE_FONT = Font(bold=True, size=14)
SECTION_FONT = Font(bold=True, size=11, color="1F3A5F")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

_FORMULA_STARTS = ("=", "+", "-", "@")
_LEADING_BREAKS = ("\t", "\r", "\n")


def safe_text(value) -> str | None:
    """Text that is safe to put in a spreadsheet cell (see the module note). None stays None."""
    if value is None:
        return None
    s = ILLEGAL_CHARACTERS_RE.sub("", str(value))
    if len(s) > MAX_CELL_CHARS:
        s = s[: MAX_CELL_CHARS - 1] + "…"
    probe = s.lstrip(" ")
    if s[:1] in _LEADING_BREAKS or probe[:1] in _FORMULA_STARTS or probe[:1] in _LEADING_BREAKS:
        s = "'" + s
    return s


def _text(ws, row: int, col: int, value, *, font=None, fill=None, border=True, wrap=False):
    cell = ws.cell(row=row, column=col)
    text = safe_text(value)
    cell.value = text
    if text is not None:
        cell.data_type = "s"  # always a string cell: never evaluated as a formula, whatever the text
    if font:
        cell.font = font
    if fill:
        cell.fill = fill
    if border:
        cell.border = BORDER
    cell.alignment = Alignment(vertical="top", wrap_text=wrap)
    return cell


def _number(ws, row: int, col: int, value, fmt: str | None = None, *, bold=False):
    cell = ws.cell(row=row, column=col, value=value)
    if fmt:
        cell.number_format = fmt
    if bold:
        cell.font = Font(bold=True)
    cell.border = BORDER
    cell.alignment = Alignment(horizontal="right", vertical="top")
    return cell


def to_ist_naive(dt: datetime | None) -> datetime | None:
    """Excel cannot store a time zone: write the IST wall-clock time (stated on the Summary sheet) as a plain date-time."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(IST).replace(tzinfo=None, microsecond=0)


# (header, row key, kind, width). kinds: text | int | money | datetime | date
DETAIL_COLUMNS = [
    ("Application ID", "id", "int", 14),
    ("Student name", "student_name", "text", 26),
    ("USN", "usn", "text", 16),
    ("Email", "email", "text", 30),
    ("Application type", "type_name", "text", 30),
    ("Submission date (IST)", "submitted_at", "datetime", 20),
    ("Application status", "status_label", "text", 26),
    ("Eligibility status", "eligibility", "text", 20),
    ("Payment transaction ID", "transaction_ref", "text", 26),
    ("Payment status", "payment_status", "text", 14),
    ("Payment amount", "payment_amount", "money", 16),
    ("Payment mode", "payment_is_sandbox", "text", 16),
    ("Refund status", "refund_status", "text", 18),
    ("Refund amount", "refund_amount", "money", 16),
    ("Transcript copies", "copies", "int", 12),
    ("Document charge", "document_charge", "money", 16),
    ("Postal charge", "postal_charge", "money", 14),
    ("Total fee", "fee_total", "money", 14),
    ("Delivery destination", "delivery_destination", "text", 22),
    ("Courier / provider", "tracking_provider", "text", 20),
    ("Postal tracking ID", "tracking_id", "text", 24),
    ("Dispatch date", "dispatch_date", "date", 16),
    ("Delivery status", "postal_status_label", "text", 20),
]


def _display(row: dict, key: str):
    """The value shown in a detail cell (labels for coded values; plain values otherwise)."""
    v = row.get(key)
    if key == "eligibility":
        return ELIGIBILITY_LABELS.get(v, v)
    if key == "payment_status":
        return PAYMENT_LABELS.get(v, v)
    if key == "refund_status":
        return REFUND_LABELS.get(v, v)
    if key == "payment_is_sandbox":
        return None if v is None else ("Sandbox (test)" if v else "Live")
    if key == "delivery_destination":
        if row.get("collection_mode") == "By post":
            return v or "By post (destination not recorded)"
        return "Collected by hand" if row.get("collection_mode") else None
    return v


def _write_detail(wb: Workbook, rows: list[dict]) -> None:
    ws = wb.create_sheet(DETAIL_SHEET)
    for c, (header, _key, _kind, width) in enumerate(DETAIL_COLUMNS, start=1):
        cell = _text(ws, 1, c, header, font=HEADER_FONT, fill=HEADER_FILL, wrap=True)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "A2"
    for r, row in enumerate(rows, start=2):
        for c, (_h, key, kind, _w) in enumerate(DETAIL_COLUMNS, start=1):
            v = _display(row, key)
            if kind == "text":
                _text(ws, r, c, v)
            elif kind == "int":
                _number(ws, r, c, v, "0")
            elif kind == "money":
                _number(ws, r, c, v, MONEY_FORMAT)
            elif kind == "datetime":
                _number(ws, r, c, to_ist_naive(v), DATETIME_FORMAT)
            elif kind == "date":
                _number(ws, r, c, v if isinstance(v, date) else None, DATE_FORMAT)
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(DETAIL_COLUMNS))}{len(rows) + 1}"
    else:
        _text(ws, 2, 1, "No applications match the selected filters.", border=False)


def _write_summary(wb: Workbook, summary: dict, generated_at: datetime, period_label: str, filters: list[tuple[str, str]]) -> None:
    ws = wb.active
    ws.title = SUMMARY_SHEET
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 26
    ws.column_dimensions["C"].width = 22
    r = 1
    _text(ws, r, 1, "SDP Portal - Applications report", font=TITLE_FONT, border=False)
    r += 1
    meta = [("Report generated", to_ist_naive(generated_at).strftime("%d-%b-%Y %H:%M:%S") + " IST"),
            ("Time zone", TIMEZONE_NOTE), ("Report period", period_label)]
    for label, value in meta:
        _text(ws, r, 1, label, font=Font(bold=True), border=False)
        _text(ws, r, 2, value, border=False)
        r += 1
    r += 1
    _text(ws, r, 1, "Filters applied", font=SECTION_FONT, border=False)
    r += 1
    shown = [(k, v) for k, v in filters]
    if not shown:
        shown = [("Filters", "None - all applications in the period")]
    for label, value in shown:
        _text(ws, r, 1, label, border=False)
        _text(ws, r, 2, value, border=False)
        r += 1
    r += 1

    def table(title: str, lines: list[tuple]):
        nonlocal r
        _text(ws, r, 1, title, font=SECTION_FONT, border=False)
        r += 1
        for line in lines:
            _text(ws, r, 1, line[0])
            for i, v in enumerate(line[1:], start=2):
                if isinstance(v, (int,)) and not isinstance(v, bool):
                    _number(ws, r, i, v, "0")
                elif v is not None and not isinstance(v, str):
                    _number(ws, r, i, v, MONEY_FORMAT)
                else:
                    _text(ws, r, i, v)
            r += 1
        r += 1

    if summary["total"] == 0:
        _text(ws, r, 1, "No applications match the selected filters. The Detailed Applications sheet is empty.", font=Font(bold=True, color="9C0006"), border=False)
        r += 2

    pay, ref, dl = summary["payments"], summary["refunds"], summary["delivery"]
    table("Applications", [
        ("Total matching applications", summary["total"]),
        ("Approved (verified or document ready)", summary["approved"]),
        ("Rejected", summary["rejected"]),
        ("Pending (still in progress)", summary["pending"]),
        ("Requiring additional documents", summary["additional_documents"]),
        ("Not eligible (automatic rule check)", summary["not_eligible"]),
    ])
    table("Payments", [
        ("Total confirmed payments (count)", pay["confirmed_count"]),
        ("Total confirmed payments (amount)", pay["confirmed_amount"]),
    ])
    if pay["sandbox_count"]:
        _text(ws, r - 1, 1, f"{pay['sandbox_count']} of these are SANDBOX (test) payments: no real money was received.", font=Font(italic=True), border=False)
        r += 1
    refund_lines = [("Refund status", "Count", "Amount")]
    for status, v in ref["by_status"].items():
        refund_lines.append((REFUND_LABELS.get(status, status), v["count"], v["amount"]))
    refund_lines.append(("All refunds", ref["total_count"], ref["total_amount"]))
    table("Refunds (amount and status)", refund_lines)
    if ref["sandbox_count"]:
        _text(ws, r - 1, 1, f"{ref['sandbox_count']} of these are SANDBOX (test) refunds: no real money was returned.", font=Font(italic=True), border=False)
        r += 1
    table("Delivery", [
        ("Domestic delivery - India (by post)", dl["domestic"]),
        ("International delivery - Abroad (by post)", dl["international"]),
        ("By post, destination not recorded", dl["postal_destination_not_recorded"]),
        ("Not by post (collected by hand)", dl["not_by_post"]),
    ])
    status_lines = [("Status", "Count")] + [(k, v) for k, v in summary["by_status"].items()]
    table("Applications by status (stored status value)", status_lines)


def build_workbook(rows: list[dict], summary: dict, *, generated_at: datetime, period_label: str,
                   filters: list[tuple[str, str]]) -> bytes:
    """The .xlsx file as bytes. `summary` must have been computed from `rows` (compute_summary)."""
    wb = Workbook()
    _write_summary(wb, summary, generated_at, period_label, filters)
    _write_detail(wb, rows)
    wb.properties.creator = "SDP Portal"
    wb.properties.title = "SDP Portal applications report"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def report_filename(generated_at: datetime) -> str:
    """A name with no personal data: sdp-applications-report-20261113-153045.xlsx (IST time of generation)."""
    return f"sdp-applications-report-{to_ist_naive(generated_at).strftime('%Y%m%d-%H%M%S')}.xlsx"
