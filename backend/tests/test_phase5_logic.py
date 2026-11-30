"""Phase 5 - the rules that need no database: filter parsing, IST date boundaries, report periods, derived statuses, the summary and
the Excel workbook (including formula-injection protection).

Written with plain asserts and no fixtures on purpose, so it runs anywhere the project's Python packages are installed
(and, for the pure modules, even without PostgreSQL)."""
import io
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace as NS

from openpyxl import load_workbook

from app.services import admin_filters as F
from app.services import application_rows as R
from app.services import reports as X

VOCAB = F.Vocabulary(
    document_types=frozenset({"TRANSCRIPT", "MIGRATION_CERTIFICATE", "DUPLICATE_GRADE_CARD", "PROVISIONAL_DEGREE_CERTIFICATE"}),
    statuses=frozenset({"SUBMITTED", "VERIFIED", "REJECTED", "UNDER_REVIEW", "NOT_ELIGIBLE", "ADDITIONAL_DOCUMENTS_REQUIRED", "DOCUMENT_GENERATED"}),
    refund_statuses=frozenset({"NOT_APPLICABLE", "REFUND_PENDING", "REFUND_INITIATED", "REFUNDED", "REFUND_FAILED"}),
    postal_statuses=frozenset({"NOT_DISPATCHED", "READY_FOR_DISPATCH", "DISPATCHED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED", "DELIVERY_FAILED", "RETURNED"}),
)
CTX = R.RowContext(frozenset({"VERIFIED", "DOCUMENT_GENERATED"}), {"NOT_DISPATCHED": "Not dispatched yet", "DISPATCHED": "Dispatched", "DELIVERED": "Delivered"})


def raises(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except F.FilterError as e:
        return str(e)
    raise AssertionError("expected a FilterError")


def parse(**raw):
    return F.parse_filters(raw, VOCAB)


# ------------------------------------------------------------------------------------------------ filter parsing
def test_no_filters_means_the_defaults():
    f = parse()
    assert f == F.AppFilters() and f.sort_by == "submitted_at" and f.direction == "desc"
    assert F.active_filters(f) == {}


def test_every_filter_can_be_combined():
    f = parse(document_type="transcript", application_id="#42", usn=" 01fe23 ", student_name="Anita   Rao", status="under_review",
              eligibility="manual review", payment_status="success", refund_status="refund_pending", submitted_from="2026-11-01",
              submitted_to=date(2026, 11, 30), delivery_destination="india", postal_status="dispatched", sort_by="usn", direction="ASC")
    assert (f.document_type, f.application_id, f.usn, f.student_name) == ("TRANSCRIPT", 42, "01fe23", "Anita Rao")
    assert (f.status, f.eligibility, f.payment_status, f.refund_status) == ("UNDER_REVIEW", "MANUAL_REVIEW", "SUCCESS", "REFUND_PENDING")
    assert (f.submitted_from, f.submitted_to) == (date(2026, 11, 1), date(2026, 11, 30))
    assert (f.delivery_destination, f.postal_status, f.sort_by, f.direction) == ("India", "DISPATCHED", "usn", "asc")
    assert len(F.active_filters(f)) == 12  # ten values and the two dates


def test_blank_values_are_no_filter():
    f = parse(document_type="", usn="   ", status=None, application_id=" ", payment_status="")
    assert F.active_filters(f) == {}


def test_unknown_values_are_refused_not_ignored():
    for key, bad in [("document_type", "PASSPORT"), ("status", "DONE"), ("eligibility", "MAYBE"), ("payment_status", "PAID"),
                     ("refund_status", "GONE"), ("delivery_destination", "Mars"), ("postal_status", "LOST"), ("sort_by", "password"),
                     ("direction", "sideways")]:
        assert "must be one of" in raises(parse, **{key: bad}), key


def test_application_id_must_be_a_positive_32_bit_whole_number():
    for bad in ["0", "-3", "abc", "1.5", "99999999999999999999", "٣", "2147483648", "1 2"]:
        assert "Application ID" in raises(parse, application_id=bad), bad
    assert parse(application_id="2147483647").application_id == 2147483647


def test_text_filters_reject_control_characters_and_long_text():
    assert "not allowed" in raises(parse, usn="01FE\x00")
    assert "not allowed" in raises(parse, student_name="a\x07b")
    assert "at most" in raises(parse, student_name="x" * 101)
    assert parse(student_name="x" * 100).student_name == "x" * 100


def test_dates_are_checked():
    assert "before the start" in raises(parse, submitted_from="2026-11-10", submitted_to="2026-11-09")
    assert "YYYY-MM-DD" in raises(parse, submitted_from="10/11/2026")
    assert "between 2000 and 2100" in raises(parse, submitted_from="1999-12-31")
    assert "between 2000 and 2100" in raises(parse, submitted_to="2101-01-01")
    assert parse(submitted_from="2026-11-10", submitted_to="2026-11-10").submitted_to == date(2026, 11, 10)  # one-day range is fine


def test_sort_fields_are_an_explicit_allow_list():
    assert set(F.SORT_FIELDS) == {"submitted_at", "id", "status", "type", "student_name", "usn", "amount", "updated_at"}
    for name in F.SORT_FIELDS:
        assert parse(sort_by=name).sort_by == name


def test_wildcards_and_sql_are_just_text_to_the_parser():
    # the parser keeps them as text; the query builder escapes LIKE wildcards and binds every value as a parameter
    assert parse(usn="%_\\' OR 1=1 --").usn == "%_\\' OR 1=1 --"


# ------------------------------------------------------------------------------------------------ IST date boundaries
IST = F.IST


def test_a_day_runs_from_midnight_ist_to_the_next_midnight_ist():
    lo, hi = F.date_bounds(date(2026, 11, 12), date(2026, 11, 12))
    assert lo == datetime(2026, 11, 11, 18, 30, tzinfo=timezone.utc) and hi == datetime(2026, 11, 12, 18, 30, tzinfo=timezone.utc)

    def inside(dt):
        return lo <= dt < hi

    assert inside(datetime(2026, 11, 12, 0, 0, 0, tzinfo=IST))
    assert inside(datetime(2026, 11, 12, 23, 59, 59, 999999, tzinfo=IST))
    assert not inside(datetime(2026, 11, 13, 0, 0, 0, tzinfo=IST))
    assert not inside(datetime(2026, 11, 11, 23, 59, 59, tzinfo=IST))
    # 18:30 UTC on the 12th is already the 13th in India
    assert not inside(datetime(2026, 11, 12, 18, 30, tzinfo=timezone.utc))
    assert inside(datetime(2026, 11, 12, 18, 29, 59, tzinfo=timezone.utc))


def test_open_ended_ranges():
    assert F.date_bounds(None, None) == (None, None)
    lo, hi = F.date_bounds(date(2026, 1, 1), None)
    assert lo is not None and hi is None


# ------------------------------------------------------------------------------------------------ report periods
def test_daily_period():
    p = F.resolve_period("daily", day=date(2026, 11, 13))
    assert (p.start, p.end) == (date(2026, 11, 13), date(2026, 11, 13)) and "13 Nov 2026" in p.label
    assert "needs a day" in raises(F.resolve_period, "daily")


def test_monthly_period_including_leap_february():
    assert (F.resolve_period("monthly", year=2026, month=11).start, F.resolve_period("monthly", year=2026, month=11).end) == (date(2026, 11, 1), date(2026, 11, 30))
    assert F.resolve_period("monthly", year=2028, month=2).end == date(2028, 2, 29)
    assert F.resolve_period("monthly", year=2027, month=2).end == date(2027, 2, 28)
    assert F.resolve_period("monthly", year=2026, month=12).end == date(2026, 12, 31)
    assert "Month must be" in raises(F.resolve_period, "monthly", year=2026, month=13)
    assert "Month must be" in raises(F.resolve_period, "monthly", year=2026, month=0)
    assert "needs a month" in raises(F.resolve_period, "monthly", year=2026)
    assert "needs a year" in raises(F.resolve_period, "monthly", month=3)


def test_quarterly_period_uses_calendar_quarters():
    expected = {1: (date(2026, 1, 1), date(2026, 3, 31)), 2: (date(2026, 4, 1), date(2026, 6, 30)),
                3: (date(2026, 7, 1), date(2026, 9, 30)), 4: (date(2026, 10, 1), date(2026, 12, 31))}
    for q, (a, b) in expected.items():
        p = F.resolve_period("quarterly", year=2026, quarter=q)
        assert (p.start, p.end) == (a, b), q
        assert f"Q{q} 2026" in p.label
    assert "Quarter must be" in raises(F.resolve_period, "quarterly", year=2026, quarter=5)
    assert "Quarter must be" in raises(F.resolve_period, "quarterly", year=2026, quarter=0)
    assert "needs a quarter" in raises(F.resolve_period, "quarterly", year=2026)


def test_annual_period_is_the_calendar_year():
    p = F.resolve_period("annual", year=2026)
    assert (p.start, p.end) == (date(2026, 1, 1), date(2026, 12, 31)) and "1 Jan - 31 Dec" in p.label
    assert "Year must be" in raises(F.resolve_period, "annual", year=1999)
    assert "Year must be" in raises(F.resolve_period, "annual", year=2101)


def test_custom_period_and_open_ends():
    p = F.resolve_period("custom", start=date(2026, 11, 1), end=date(2026, 11, 12))
    assert (p.start, p.end) == (date(2026, 11, 1), date(2026, 11, 12))
    assert F.resolve_period(None).label == "All dates" and F.resolve_period(None).start is None
    assert F.resolve_period("custom", start=date(2026, 11, 1)).end is None
    assert "before the start" in raises(F.resolve_period, "custom", start=date(2026, 11, 2), end=date(2026, 11, 1))


def test_a_period_and_a_custom_range_cannot_be_mixed():
    assert "not both" in raises(F.resolve_period, "monthly", year=2026, month=11, start=date(2026, 11, 1))
    assert "not both" in raises(F.resolve_period, "annual", year=2026, end=date(2026, 11, 1))


def test_month_year_quarter_without_a_period_is_refused_and_unknown_periods_too():
    assert "Choose a report period" in raises(F.resolve_period, None, month=3, year=2026)
    assert "Report period must be" in raises(F.resolve_period, "weekly")


def test_with_period_replaces_the_date_range():
    f = parse(status="VERIFIED", submitted_from="2020-01-01")
    g = F.with_period(f, F.resolve_period("monthly", year=2026, month=11))
    assert (g.submitted_from, g.submitted_to, g.status) == (date(2026, 11, 1), date(2026, 11, 30), "VERIFIED")


# ------------------------------------------------------------------------------------------------ derived statuses
def test_payment_status_rules():
    d = F.derive_payment_status
    assert d([]) == "NOT_STARTED"
    assert d(["PENDING"]) == "PENDING"
    assert d(["FAILED"]) == "FAILED"
    assert d(["FAILED", "PENDING"]) == "PENDING"  # the latest attempt decides until a payment succeeds
    assert d(["PENDING", "FAILED"]) == "FAILED"
    assert d(["FAILED", "SUCCESS"]) == "SUCCESS"
    assert d(["SUCCESS", "FAILED"]) == "SUCCESS"  # a success is never undone by a later attempt


def test_postal_status_rules():
    trackable = {"VERIFIED", "DOCUMENT_GENERATED"}
    d = F.derive_postal_status
    assert d(True, "IN_TRANSIT", "DOCUMENT_GENERATED", trackable) == "IN_TRANSIT"
    assert d(True, None, "VERIFIED", trackable) == "NOT_DISPATCHED"
    assert d(True, None, "DOCUMENT_GENERATED", trackable) == "NOT_DISPATCHED"
    assert d(True, None, "UNDER_REVIEW", trackable) is None  # document not ready: nothing to dispatch yet
    assert d(False, None, "VERIFIED", trackable) is None  # collected by hand
    assert d(True, "NOT_DISPATCHED", "VERIFIED", trackable) == "NOT_DISPATCHED"


def test_describe_filters_lists_only_what_is_set():
    assert F.describe_filters(parse()) == [("Sorted by", "submitted_at (descending)")]
    out = dict(F.describe_filters(parse(document_type="TRANSCRIPT", status="REJECTED", submitted_from="2026-11-01", submitted_to="2026-11-30"),
                                  type_names={"TRANSCRIPT": "Transcript"}, status_labels={"REJECTED": "Rejected"}))
    assert out["Application type"] == "Transcript (TRANSCRIPT)" and out["Application status"] == "Rejected (REJECTED)"
    assert out["Submitted between"] == "01 Nov 2026 and 30 Nov 2026 (IST, inclusive)"


# ------------------------------------------------------------------------------------------------ rows and summary
def fake_app(i, status, code="TRANSCRIPT", form=None, txns=(), refunds=(), tracking=None, snap=None, fee="1300.00", outcome="ELIGIBLE",
             when=datetime(2026, 11, 12, 3, 0, tzinfo=timezone.utc)):
    return NS(id=i, status=status, document_type=NS(code=code, name=code.replace("_", " ").title()), form_data=form,
              eligibility_result={"outcome": outcome} if outcome else None,
              transactions=[NS(id=k + 1, payment_status=s, amount=Decimal(a), transaction_ref=f"SBX-{i}-{k}", is_sandbox=True) for k, (s, a) in enumerate(txns)],
              refunds=[NS(id=k + 1, status=s, amount=Decimal(a), is_sandbox=True) for k, (s, a) in enumerate(refunds)],
              tracking=tracking, pricing_snapshot=snap, fee_amount=Decimal(fee) if fee else None, submitted_at=when, updated_at=when)


def student(name, usn):
    return NS(full_name=name, usn=usn)


def sample_rows():
    track = NS(status="DELIVERED", provider="India Post", tracking_id="EE123456789IN", dispatch_date=date(2026, 11, 14), remarks="internal note")
    apps = [
        (fake_app(1, "DOCUMENT_GENERATED", form={"collection_mode": "By post", "delivery_destination": "India", "number_of_copies": 2},
                  txns=[("FAILED", "1400"), ("SUCCESS", "1400")], tracking=track,
                  snap={"document_charge": "1300.00", "postal_charge": "100.00", "total": "1400.00"}, fee="1400.00"), student("Anita Rao", "01FE23BCS001")),
        (fake_app(2, "REJECTED", form={"collection_mode": "By post", "delivery_destination": "Abroad", "number_of_copies": 1},
                  txns=[("SUCCESS", "5300")], refunds=[("REFUND_PENDING", "5300")], fee="5300.00"), student("Bala K", "01FE23BCS002")),
        (fake_app(3, "ADDITIONAL_DOCUMENTS_REQUIRED", code="MIGRATION_CERTIFICATE", form={"collection_mode": "By hand"}, txns=[("SUCCESS", "500")], fee="500.00"),
         student("Chitra", "01FE23BCS003")),
        (fake_app(4, "UNDER_REVIEW", code="DUPLICATE_GRADE_CARD", txns=[("SUCCESS", "150")], refunds=[], fee="150.00"), student("Dev", "01FE23BCS004")),
        (fake_app(5, "NOT_ELIGIBLE", outcome="INELIGIBLE", txns=[("PENDING", "800")], fee="800.00"), student("Esha", "01FE23BCS005")),
        (fake_app(6, "SUBMITTED", outcome=None, fee=None), student("Farid", "01FE23BCS006")),
        (fake_app(7, "VERIFIED", form={"collection_mode": "By post"}, txns=[("SUCCESS", "900")], refunds=[("REFUNDED", "900")], fee="900.00"), student("Gita", "01FE23BCS007")),
        (fake_app(8, "REJECTED", form={"collection_mode": "By post", "delivery_destination": "India"}, txns=[("SUCCESS", "900")],
                  refunds=[("REFUND_FAILED", "900")], fee="900.00"), student("Hari", "01FE23BCS008")),
    ]
    return [R.build_row(a, s, CTX, email=f"s{a.id}@example.com") for a, s in apps]


def test_a_row_carries_the_derived_values():
    r = {row["id"]: row for row in sample_rows()}
    one = r[1]
    assert one["payment_status"] == "SUCCESS" and one["transaction_ref"] == "SBX-1-1" and one["payment_amount"] == Decimal("1400.00")
    assert one["copies"] == 2 and one["document_charge"] == Decimal("1300.00") and one["postal_charge"] == Decimal("100.00") and one["fee_total"] == Decimal("1400.00")
    assert one["delivery_destination"] == "India" and one["tracking_id"] == "EE123456789IN" and one["postal_status"] == "DELIVERED"
    assert one["postal_status_label"] == "Delivered" and one["dispatch_date"] == date(2026, 11, 14) and one["tracking_provider"] == "India Post"
    assert r[2]["refund_status"] == "REFUND_PENDING" and r[2]["refund_amount"] == Decimal("5300.00")
    assert r[3]["delivery_destination"] is None and r[3]["collection_mode"] == "By hand" and r[3]["copies"] is None  # copies only for transcripts
    assert r[5]["payment_status"] == "PENDING" and r[5]["eligibility"] == "INELIGIBLE" and r[5]["transaction_ref"] == "SBX-5-0"
    assert r[6]["payment_status"] == "NOT_STARTED" and r[6]["eligibility"] == "NOT_CHECKED" and r[6]["payment_amount"] is None and r[6]["fee_total"] is None
    assert r[7]["postal_status"] == "NOT_DISPATCHED"  # by post, verified, nothing entered yet
    assert r[4]["postal_status"] is None
    assert r[7]["delivery_destination"] is None  # by post but no destination recorded


def test_the_copy_count_is_shown_for_transcripts_only():
    other = R.build_row(fake_app(9, "SUBMITTED", code="DUPLICATE_GRADE_CARD", form={"number_of_copies": 3}), student("X", "U1"), CTX)
    transcript = R.build_row(fake_app(10, "SUBMITTED", code="TRANSCRIPT", form={"number_of_copies": "3"}), student("X", "U1"), CTX)
    junk = R.build_row(fake_app(11, "SUBMITTED", code="TRANSCRIPT", form={"number_of_copies": "three"}), student("X", "U1"), CTX)
    assert other["copies"] is None and transcript["copies"] == 3 and junk["copies"] is None


def test_a_row_never_carries_address_remarks_or_document_text():
    for row in sample_rows():
        for key in row:
            assert "address" not in key and "remark" not in key and "ocr" not in key, key
        assert "internal note" not in repr(row)


def test_summary_figures():
    rows = sample_rows()
    s = R.compute_summary(rows)
    assert s["total"] == 8
    assert (s["approved"], s["rejected"], s["additional_documents"], s["not_eligible"], s["pending"]) == (2, 2, 1, 1, 2)
    assert s["approved"] + s["rejected"] + s["additional_documents"] + s["not_eligible"] + s["pending"] == s["total"]
    assert s["payments"] == {"confirmed_count": 6, "confirmed_amount": Decimal("9150.00"), "sandbox_count": 6}  # 1400+5300+500+150+900+900
    assert s["refunds"]["by_status"]["REFUND_PENDING"] == {"count": 1, "amount": Decimal("5300.00")}
    assert s["refunds"]["by_status"]["REFUNDED"] == {"count": 1, "amount": Decimal("900.00")}
    assert s["refunds"]["by_status"]["REFUND_FAILED"] == {"count": 1, "amount": Decimal("900.00")}
    assert s["refunds"]["by_status"]["REFUND_INITIATED"] == {"count": 0, "amount": Decimal("0.00")}
    assert s["refunds"]["total_count"] == 3 and s["refunds"]["total_amount"] == Decimal("7100.00")
    assert s["delivery"] == {"domestic": 2, "international": 1, "postal_destination_not_recorded": 1, "not_by_post": 4}
    assert sum(s["by_status"].values()) == 8


def test_summary_is_computed_from_exactly_the_rows_given():
    rows = sample_rows()
    only_rejected = [r for r in rows if r["status"] == "REJECTED"]
    s = R.compute_summary(only_rejected)
    assert s["total"] == 2 and s["rejected"] == 2 and s["approved"] == 0 and s["pending"] == 0
    assert s["payments"]["confirmed_amount"] == Decimal("6200.00")


def test_summary_of_nothing_is_all_zeros():
    s = R.compute_summary([])
    assert s["total"] == s["approved"] == s["rejected"] == s["pending"] == s["additional_documents"] == 0
    assert s["payments"]["confirmed_amount"] == Decimal("0.00") and s["refunds"]["total_amount"] == Decimal("0.00")
    assert s["delivery"] == {"domestic": 0, "international": 0, "postal_destination_not_recorded": 0, "not_by_post": 0}


def test_summary_to_jsonable_uses_exact_money_text():
    j = R.summary_to_jsonable(R.compute_summary(sample_rows()))
    assert j["payments"]["confirmed_amount"] == "9150.00" and j["refunds"]["by_status"]["REFUNDED"]["amount"] == "900.00"


# ------------------------------------------------------------------------------------------------ Excel workbook
GEN = datetime(2026, 11, 13, 10, 0, 5, tzinfo=timezone.utc)


def build(rows, filters=()):
    return X.build_workbook(rows, R.compute_summary(rows), generated_at=GEN, period_label="Monthly: November 2026", filters=list(filters))


def sheet_values(ws):
    return [[c.value for c in row] for row in ws.iter_rows()]


def test_workbook_has_the_two_sheets_in_order():
    wb = load_workbook(io.BytesIO(build(sample_rows())))
    assert wb.sheetnames == ["Summary", "Detailed Applications"]


def test_detail_sheet_lists_every_row_with_the_required_columns():
    rows = sample_rows()
    ws = load_workbook(io.BytesIO(build(rows)))["Detailed Applications"]
    header = [c.value for c in ws[1]]
    for needed in ["Application ID", "Student name", "USN", "Email", "Application type", "Submission date (IST)", "Application status",
                   "Eligibility status", "Payment transaction ID", "Payment status", "Payment amount", "Refund status", "Refund amount",
                   "Transcript copies", "Postal charge", "Delivery destination", "Postal tracking ID", "Dispatch date", "Delivery status"]:
        assert needed in header, needed
    assert ws.max_row == len(rows) + 1
    col = {h: i + 1 for i, h in enumerate(header)}
    assert [ws.cell(r, col["Application ID"]).value for r in range(2, ws.max_row + 1)] == [r["id"] for r in rows]
    first = {h: ws.cell(2, i).value for h, i in col.items()}
    assert first["Student name"] == "Anita Rao" and first["USN"] == "01FE23BCS001" and first["Email"] == "s1@example.com"
    assert first["Payment transaction ID"] == "SBX-1-1" and first["Payment status"] == "Paid" and first["Payment amount"] == 1400
    assert first["Transcript copies"] == 2 and first["Postal charge"] == 100 and first["Delivery destination"] == "India"
    assert first["Postal tracking ID"] == "EE123456789IN" and first["Delivery status"] == "Delivered" and first["Payment mode"] == "Sandbox (test)"
    assert first["Dispatch date"] == datetime(2026, 11, 14)
    assert first["Submission date (IST)"] == datetime(2026, 11, 12, 8, 30)  # 03:00 UTC is 08:30 IST


def test_headers_dates_and_currency_are_formatted():
    ws = load_workbook(io.BytesIO(build(sample_rows())))["Detailed Applications"]
    header = {c.value: c for c in ws[1]}
    assert header["Student name"].font.bold and ws.freeze_panes == "A2" and ws.auto_filter.ref is not None
    col = {h: c.column for h, c in header.items()}
    assert "₹" in ws.cell(2, col["Payment amount"]).number_format and "0.00" in ws.cell(2, col["Payment amount"]).number_format
    assert ws.cell(2, col["Submission date (IST)"]).number_format == "dd-mmm-yyyy hh:mm"
    assert ws.cell(2, col["Dispatch date"]).number_format == "dd-mmm-yyyy"


def test_summary_sheet_states_time_period_filters_and_figures():
    rows = sample_rows()
    ws = load_workbook(io.BytesIO(build(rows, filters=[("Application status", "Rejected (REJECTED)")])))["Summary"]
    text = {r[0]: r[1:] for r in sheet_values(ws) if r and r[0] is not None}
    assert text["Report generated"][0] == "13-Nov-2026 15:30:05 IST"  # 10:00:05 UTC
    assert "Indian Standard Time" in text["Time zone"][0]
    assert text["Report period"][0] == "Monthly: November 2026"
    assert text["Application status"][0] == "Rejected (REJECTED)"
    assert text["Total matching applications"][0] == 8
    assert text["Approved (verified or document ready)"][0] == 2
    assert text["Rejected"][0] == 2 and text["Pending (still in progress)"][0] == 2 and text["Requiring additional documents"][0] == 1
    assert text["Total confirmed payments (count)"][0] == 6 and text["Total confirmed payments (amount)"][0] == 9150
    assert text["Domestic delivery - India (by post)"][0] == 2 and text["International delivery - Abroad (by post)"][0] == 1
    assert text["Refunded"][:2] == [1, 900] and text["Refund pending"][:2] == [1, 5300] and text["All refunds"][:2] == [3, 7100]
    assert any("SANDBOX" in str(r[0]) for r in sheet_values(ws) if r and r[0])


def test_summary_and_detail_sheets_agree_with_each_other():
    rows = sample_rows()
    wb = load_workbook(io.BytesIO(build(rows)))
    detail = wb["Detailed Applications"]
    header = [c.value for c in detail[1]]
    statuses = [detail.cell(r, header.index("Application status") + 1).value for r in range(2, detail.max_row + 1)]
    summary = {r[0]: r[1] for r in sheet_values(wb["Summary"]) if r and r[0] is not None and len(r) > 1}
    assert summary["Total matching applications"] == len(statuses)
    assert summary["Rejected"] == statuses.count("Rejected")
    paid = sum(detail.cell(r, header.index("Payment amount") + 1).value or 0 for r in range(2, detail.max_row + 1)
               if detail.cell(r, header.index("Payment status") + 1).value == "Paid")
    assert summary["Total confirmed payments (amount)"] == paid


def test_an_empty_report_is_clean():
    wb = load_workbook(io.BytesIO(build([])))
    assert wb.sheetnames == ["Summary", "Detailed Applications"]
    assert wb["Detailed Applications"].max_row == 2 and wb["Detailed Applications"]["A2"].value == "No applications match the selected filters."
    values = [c for r in sheet_values(wb["Summary"]) for c in r if c is not None]
    assert any("No applications match" in str(v) for v in values)
    assert 0 in values


def test_formula_injection_is_neutralised_everywhere():
    evil = ["=1+1", "+SUM(A1)", "-2+3", "@SUM(A1)", "=cmd|' /C calc'!A0", "\t=1+1", "\r=1+1", "\n=1+1", "  =1+1", "=HYPERLINK(\"http://x\",\"y\")"]
    rows = []
    for i, text in enumerate(evil, start=1):
        a = fake_app(i, "SUBMITTED", form={"collection_mode": "By post", "delivery_destination": "India"}, txns=[("SUCCESS", "100")], fee="100.00",
                     tracking=NS(status="DISPATCHED", provider=text, tracking_id=text, dispatch_date=None, remarks=text))
        rows.append(R.build_row(a, student(text, text), CTX, email=text))
    data = build(rows, filters=[("USN contains", "=1+1"), ("Student name contains", "@evil")])
    wb = load_workbook(io.BytesIO(data))
    for ws in wb:
        for row in ws.iter_rows():
            for c in row:
                assert c.data_type != "f", (ws.title, c.coordinate, c.value)
                if isinstance(c.value, str):
                    assert not c.value.startswith(("=", "+", "-", "@", "\t", "\r", "\n")), (ws.title, c.coordinate, repr(c.value))
    detail = wb["Detailed Applications"]
    header = [c.value for c in detail[1]]
    for i, text in enumerate(evil, start=2):
        for h in ("Student name", "USN", "Email", "Courier / provider", "Postal tracking ID"):
            v = detail.cell(i, header.index(h) + 1).value
            expected_text = text.replace("\r", "\n")
            assert v.startswith("'") and expected_text.strip(" ") in v or v == "'" + expected_text, (h, v)
    with zipfile.ZipFile(io.BytesIO(data)) as z:  # and no formula element exists anywhere in the file
        for name in z.namelist():
            if name.endswith(".xml"):
                assert b"<f>" not in z.read(name) and b"<f " not in z.read(name), name


def test_safe_text_leaves_ordinary_text_alone_and_cleans_the_rest():
    assert X.safe_text("Anita Rao") == "Anita Rao"
    assert X.safe_text("O'Brien - Sr.") == "O'Brien - Sr."  # a dash inside the text is fine
    assert X.safe_text("01FE23BCS001") == "01FE23BCS001"
    assert X.safe_text(None) is None
    assert X.safe_text("a\x00b\x07c") == "abc"  # characters XML cannot hold are dropped (they would crash the writer)
    assert X.safe_text("x" * 40000).endswith("…") and len(X.safe_text("x" * 40000)) == X.MAX_CELL_CHARS
    assert X.safe_text("-") == "'-" and X.safe_text("=A1") == "'=A1" and X.safe_text("  @x") == "'  @x"


def test_control_characters_in_student_data_do_not_break_the_export():
    a = fake_app(1, "SUBMITTED", fee="100.00")
    rows = [R.build_row(a, student("Ana\x00 \x1fRao", "01FE\x0b23"), CTX, email="a@b.c")]
    ws = load_workbook(io.BytesIO(build(rows)))["Detailed Applications"]
    assert ws["B2"].value == "Ana Rao"


def test_the_file_name_has_no_personal_data():
    name = X.report_filename(GEN)
    assert name == "sdp-applications-report-20261113-153005.xlsx"


def test_a_large_report_is_written_completely():
    rows = []
    for i in range(1, 3001):
        rows.append(R.build_row(fake_app(i, "VERIFIED" if i % 2 else "REJECTED", txns=[("SUCCESS", "800")], fee="800.00"), student(f"S{i}", f"U{i:05d}"), CTX, email=f"{i}@x.y"))
    wb = load_workbook(io.BytesIO(build(rows)))
    assert wb["Detailed Applications"].max_row == 3001
    s = {r[0]: r[1] for r in sheet_values(wb["Summary"]) if r and r[0] is not None and len(r) > 1}
    assert s["Total matching applications"] == 3000 and s["Total confirmed payments (amount)"] == 2_400_000
