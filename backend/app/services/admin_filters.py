"""Phase 5 - the admin application filters: vocabulary, validation, date boundaries and the derived statuses.

NOTHING in this module touches the database, so every rule that decides *what a filter means* can be tested on its own. The
database query (services/application_search.py) and the Excel report (services/reports.py) both build on it, which is how the
admin list and the exported workbook are guaranteed to use the same filter semantics.

TIME ZONE. Every date a filter or a report period names is a calendar day in Indian Standard Time (IST, UTC+05:30, no daylight
saving). A day runs from 00:00:00 IST up to, but not including, 00:00:00 IST of the next day; "to" dates are inclusive. This is
the same campus time services/admin_insights.py already uses.

DERIVED STATUSES (the portal stores these as separate rows, so each filter value is derived the same way in SQL and in Python):
  payment   SUCCESS if the application has a successful payment; otherwise the status of its latest attempt (PENDING / FAILED);
            NOT_STARTED when no payment attempt exists.
  refund    the status of the application's refund record, or NOT_APPLICABLE when none exists.
  eligibility  the stored eligibility outcome (ELIGIBLE / INELIGIBLE / MANUAL_REVIEW), or NOT_CHECKED before the check has run.
  delivery  "India" / "Abroad" for applications whose collection mode is "By post"; other applications have no destination.
  postal    the recorded tracking status; otherwise NOT_DISPATCHED for a by-post application whose document is ready
            (VERIFIED / DOCUMENT_GENERATED); otherwise none.
"""
from __future__ import annotations

import calendar
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone

from app.core.statuses import ApplicationStatus as S

IST = timezone(timedelta(hours=5, minutes=30))
TIMEZONE_NOTE = "All dates and times are Indian Standard Time (IST, UTC+05:30). A day runs from 00:00 IST to 00:00 IST the next day; end dates are inclusive."

PAYMENT_STATUSES = ("NOT_STARTED", "PENDING", "SUCCESS", "FAILED")
ELIGIBILITY_VALUES = ("ELIGIBLE", "INELIGIBLE", "MANUAL_REVIEW", "NOT_CHECKED")
DESTINATIONS = ("India", "Abroad")
# Plain-language labels for the coded values (used by the filter form's choices and by the Excel report).
ELIGIBILITY_LABELS = {"ELIGIBLE": "Eligible", "INELIGIBLE": "Ineligible", "MANUAL_REVIEW": "Needs manual review", "NOT_CHECKED": "Not checked yet"}
PAYMENT_LABELS = {"SUCCESS": "Paid", "PENDING": "Pending", "FAILED": "Failed", "NOT_STARTED": "Not started"}
REFUND_LABELS = {"NOT_APPLICABLE": "No refund due", "REFUND_PENDING": "Refund pending", "REFUND_INITIATED": "Refund initiated",
                 "REFUNDED": "Refunded", "REFUND_FAILED": "Refund failed"}
PERIODS = ("daily", "monthly", "quarterly", "annual", "custom")

# The ONLY fields a list may be sorted by (the key is the public name; services/application_search.py maps it to a column).
SORT_FIELDS = ("submitted_at", "id", "status", "type", "student_name", "usn", "amount", "updated_at")
DIRECTIONS = ("asc", "desc")
DEFAULT_SORT, DEFAULT_DIRECTION = "submitted_at", "desc"
MAX_PAGE_SIZE, DEFAULT_PAGE_SIZE = 100, 25

MAX_TEXT = 100
MAX_APPLICATION_ID = 2_147_483_647  # the database column is a 32-bit integer
MIN_YEAR, MAX_YEAR = 2000, 2100  # keeps every boundary inside the range PostgreSQL and Excel handle

# How the summary groups application statuses. The groups do not overlap and together cover every status, so
# approved + rejected + not eligible + additional documents + pending always equals the total.
APPROVED_STATUSES = frozenset({S.VERIFIED.value, S.DOCUMENT_GENERATED.value})
REJECTED_STATUSES = frozenset({S.REJECTED.value})
NOT_ELIGIBLE_STATUSES = frozenset({S.NOT_ELIGIBLE.value})
ADDITIONAL_DOCUMENT_STATUSES = frozenset({S.ADDITIONAL_DOCUMENTS_REQUIRED.value})

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class FilterError(ValueError):
    """A filter or report parameter is not acceptable (the API answers 422 with this message)."""


@dataclass(frozen=True)
class Vocabulary:
    """The allowed values that depend on the rest of the project (so this module imports none of it)."""

    document_types: frozenset[str]
    statuses: frozenset[str]
    refund_statuses: frozenset[str]
    postal_statuses: frozenset[str]


@dataclass(frozen=True)
class AppFilters:
    """A validated set of admin filters plus the sort order. Every field is optional; all given fields apply together (AND)."""

    document_type: str | None = None
    application_id: int | None = None
    usn: str | None = None
    student_name: str | None = None
    status: str | None = None
    eligibility: str | None = None
    payment_status: str | None = None
    refund_status: str | None = None
    submitted_from: date | None = None
    submitted_to: date | None = None
    delivery_destination: str | None = None
    postal_status: str | None = None
    sort_by: str = DEFAULT_SORT
    direction: str = DEFAULT_DIRECTION


# ------------------------------------------------------------------------------------------------ parsing
def _text(raw, label: str) -> str | None:
    if raw is None:
        return None
    s = " ".join(str(raw).split())  # trims and collapses runs of whitespace
    if not s:
        return None
    if _CONTROL.search(str(raw).replace("\t", " ").replace("\n", " ").replace("\r", " ")):
        raise FilterError(f"{label} contains characters that are not allowed.")
    if len(s) > MAX_TEXT:
        raise FilterError(f"{label} can be at most {MAX_TEXT} characters.")
    return s


def _choice(raw, label: str, allowed: Collection[str], *, upper: bool = True) -> str | None:
    s = _text(raw, label)
    if s is None:
        return None
    by_key = {a.upper(): a for a in allowed}  # case-insensitive match to the canonical spelling
    key = s.upper().replace(" ", "_") if upper else s.upper()
    if key not in by_key:
        shown = s if len(s) <= 40 else s[:40] + "..."
        raise FilterError(f"{label} must be one of: {', '.join(sorted(allowed))} (got '{shown}').")
    return by_key[key]


def check_date(d: date | str | None, label: str) -> date | None:
    """A date within the supported years. An ISO text (YYYY-MM-DD) is accepted too; anything else is refused."""
    if d is None or d == "":
        return None
    if isinstance(d, str):
        try:
            d = date.fromisoformat(d.strip())
        except ValueError:
            raise FilterError(f"{label} must be a date in the form YYYY-MM-DD.")
    if isinstance(d, datetime) or not isinstance(d, date):
        raise FilterError(f"{label} must be a date in the form YYYY-MM-DD.")
    if not (MIN_YEAR <= d.year <= MAX_YEAR):
        raise FilterError(f"{label} must be a date between {MIN_YEAR} and {MAX_YEAR}.")
    return d


def parse_filters(raw: Mapping[str, object], vocab: Vocabulary) -> AppFilters:
    """Validate raw query values (strings or None) into an AppFilters; raise FilterError for anything unacceptable.
    Blank values mean "no filter". Unknown values are refused rather than ignored, so a typo never silently widens a report."""
    app_id = None
    raw_id = _text(raw.get("application_id"), "Application ID")
    if raw_id is not None:
        digits = raw_id[1:] if raw_id.startswith("#") else raw_id
        if not digits.isascii() or not digits.isdigit() or not (1 <= int(digits) <= MAX_APPLICATION_ID):
            raise FilterError("Application ID must be a positive whole number.")
        app_id = int(digits)

    submitted_from = check_date(raw.get("submitted_from"), "Start date")
    submitted_to = check_date(raw.get("submitted_to"), "End date")
    if submitted_from and submitted_to and submitted_to < submitted_from:
        raise FilterError("The end date cannot be before the start date.")

    raw_sort = raw.get("sort_by")
    if raw_sort not in (None, "") and (not isinstance(raw_sort, str) or raw_sort != raw_sort.strip()):
        raise FilterError("Sort field cannot include surrounding whitespace.")
    sort_by = _choice(raw_sort, "Sort field", SORT_FIELDS, upper=False) or DEFAULT_SORT
    direction = _choice(raw.get("direction"), "Sort direction", DIRECTIONS, upper=False) or DEFAULT_DIRECTION
    return AppFilters(
        document_type=_choice(raw.get("document_type"), "Application type", vocab.document_types),
        application_id=app_id,
        usn=_text(raw.get("usn"), "USN"),
        student_name=_text(raw.get("student_name"), "Student name"),
        status=_choice(raw.get("status"), "Application status", vocab.statuses),
        eligibility=_choice(raw.get("eligibility"), "Eligibility status", ELIGIBILITY_VALUES),
        payment_status=_choice(raw.get("payment_status"), "Payment status", PAYMENT_STATUSES),
        refund_status=_choice(raw.get("refund_status"), "Refund status", vocab.refund_statuses),
        submitted_from=submitted_from, submitted_to=submitted_to,
        delivery_destination=_choice(raw.get("delivery_destination"), "Delivery destination", DESTINATIONS, upper=False),
        postal_status=_choice(raw.get("postal_status"), "Postal status", vocab.postal_statuses),
        sort_by=sort_by, direction=direction,
    )


def date_bounds(start: date | None, end: date | None) -> tuple[datetime | None, datetime | None]:
    """(first instant, first instant AFTER the range) for inclusive IST calendar days; None for an open end."""
    lo = datetime.combine(start, time.min, tzinfo=IST) if start else None
    hi = datetime.combine(end + timedelta(days=1), time.min, tzinfo=IST) if end else None
    return lo, hi


# ------------------------------------------------------------------------------------------------ report periods
@dataclass(frozen=True)
class Period:
    kind: str  # one of PERIODS
    start: date | None
    end: date | None
    label: str


def _d(d: date) -> str:
    return f"{d.day:02d} {d.strftime('%b %Y')}"


def resolve_period(period: str | None, *, day: date | None = None, month: int | None = None, quarter: int | None = None,
                   year: int | None = None, start: date | None = None, end: date | None = None) -> Period:
    """Turn a report period into inclusive IST start/end dates.

    daily     `day`                         that one day
    monthly   `year` + `month` (1-12)       the calendar month
    quarterly `year` + `quarter` (1-4)      calendar quarters: Q1 Jan-Mar, Q2 Apr-Jun, Q3 Jul-Sep, Q4 Oct-Dec
    annual    `year`                        the calendar year 1 Jan - 31 Dec (not an academic or financial year)
    custom    `start` and/or `end`          an inclusive range; either end may be left open (no period = all dates)
    """
    kind = (period or "").strip().lower() or None
    given = {"day": day, "month": month, "quarter": quarter, "year": year}
    if kind is None:
        if any(v is not None for v in given.values()):
            raise FilterError("Choose a report period (daily, monthly, quarterly, annual or custom) to use a day, month, quarter or year.")
        kind = "custom"
    if kind not in PERIODS:
        raise FilterError(f"Report period must be one of: {', '.join(PERIODS)}.")
    if kind != "custom" and (start or end):
        raise FilterError("Use either a period (daily, monthly, quarterly, annual) or a custom start/end date, not both.")

    def need(name: str, value, low: int, high: int) -> int:
        if value is None:
            raise FilterError(f"A {kind} report needs a {name}.")
        if not isinstance(value, int) or isinstance(value, bool) or not (low <= value <= high):
            raise FilterError(f"{name.capitalize()} must be a whole number from {low} to {high}.")
        return value

    if kind == "daily":
        if day is None:
            raise FilterError("A daily report needs a day.")
        day = check_date(day, "Day")
        return Period(kind, day, day, f"Daily: {_d(day)}")
    if kind == "monthly":
        y, m = need("year", year, MIN_YEAR, MAX_YEAR), need("month", month, 1, 12)
        first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
        return Period(kind, first, last, f"Monthly: {first.strftime('%B %Y')}")
    if kind == "quarterly":
        y, q = need("year", year, MIN_YEAR, MAX_YEAR), need("quarter", quarter, 1, 4)
        m1 = 3 * (q - 1) + 1
        first, last = date(y, m1, 1), date(y, m1 + 2, calendar.monthrange(y, m1 + 2)[1])
        return Period(kind, first, last, f"Quarterly: Q{q} {y} ({first.strftime('%b')}-{last.strftime('%b')})")
    if kind == "annual":
        y = need("year", year, MIN_YEAR, MAX_YEAR)
        return Period(kind, date(y, 1, 1), date(y, 12, 31), f"Annual: {y} (1 Jan - 31 Dec)")
    start, end = check_date(start, "Start date"), check_date(end, "End date")
    if start and end and end < start:
        raise FilterError("The end date cannot be before the start date.")
    if start and end:
        label = f"Custom: {_d(start)} to {_d(end)}"
    elif start:
        label = f"Custom: from {_d(start)}"
    elif end:
        label = f"Custom: up to {_d(end)}"
    else:
        label = "All dates"
    return Period(kind, start, end, label)


def with_period(filters: AppFilters, period: Period) -> AppFilters:
    """The filters with the period's dates as the submission-date range."""
    return replace(filters, submitted_from=period.start, submitted_to=period.end)


# ------------------------------------------------------------------------------------------------ derived statuses
def derive_payment_status(attempt_statuses: Sequence[str]) -> str:
    """`attempt_statuses` = the application's payment attempts, oldest first (by id)."""
    if "SUCCESS" in attempt_statuses:
        return "SUCCESS"
    return attempt_statuses[-1] if attempt_statuses else "NOT_STARTED"


def derive_postal_status(by_post: bool, tracking_status: str | None, app_status: str, trackable: Collection[str]) -> str | None:
    if tracking_status:
        return tracking_status
    if by_post and app_status in trackable:
        return "NOT_DISPATCHED"
    return None


# ------------------------------------------------------------------------------------------------ describing the filters
_LABELS = (
    ("document_type", "Application type"), ("application_id", "Application ID"), ("usn", "USN contains"),
    ("student_name", "Student name contains"), ("status", "Application status"), ("eligibility", "Eligibility"),
    ("payment_status", "Payment status"), ("refund_status", "Refund status"), ("delivery_destination", "Delivery destination"),
    ("postal_status", "Postal status"),
)


def active_filters(f: AppFilters) -> dict[str, str | int]:
    """Only the filters that are set, JSON-safe (dates as ISO text). Used for the API response and the audit log."""
    out: dict[str, str | int] = {}
    for key, _ in _LABELS:
        v = getattr(f, key)
        if v is not None:
            out[key] = v
    if f.submitted_from:
        out["submitted_from"] = f.submitted_from.isoformat()
    if f.submitted_to:
        out["submitted_to"] = f.submitted_to.isoformat()
    return out


def describe_filters(f: AppFilters, *, type_names: Mapping[str, str] | None = None, status_labels: Mapping[str, str] | None = None) -> list[tuple[str, str]]:
    """(label, value) pairs for the 'filters applied' block of a report; empty when nothing is filtered."""
    out: list[tuple[str, str]] = []
    for key, label in _LABELS:
        v = getattr(f, key)
        if v is None:
            continue
        if key == "document_type" and type_names and v in type_names:
            v = f"{type_names[v]} ({v})"
        elif key == "status" and status_labels and v in status_labels:
            v = f"{status_labels[v]} ({v})"
        out.append((label, str(v)))
    if f.submitted_from or f.submitted_to:
        lo = _d(f.submitted_from) if f.submitted_from else "the beginning"
        hi = _d(f.submitted_to) if f.submitted_to else "today"
        out.append(("Submitted between", f"{lo} and {hi} (IST, inclusive)"))
    out.append(("Sorted by", f"{f.sort_by} ({'ascending' if f.direction == 'asc' else 'descending'})"))
    return out
