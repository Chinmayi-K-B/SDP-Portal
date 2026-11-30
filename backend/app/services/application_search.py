"""Phase 5 - admin application search: filtering, sorting and pagination done in the DATABASE, and the rows of an Excel report.

ONE set of filter conditions (`_conditions`) is used by the paged list, the match count, the report preview and the report
download, so they can never disagree about which applications a filter selects. A filter is never applied to a page of results
only: the database decides which rows match and how many there are; the page is cut afterwards.

Derived filters (payment, refund, eligibility, delivery, postal) are defined in services/admin_filters.py; the SQL below is the
same rule written for PostgreSQL, and application_rows.build_row() applies the same rule in Python to the rows that are shown.
"""
from __future__ import annotations

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.request_types import REQUEST_TYPES
from app.core.statuses import STATUS_LABELS, ApplicationStatus
from app.models import Application, DocumentType, PostalTracking, Refund, Student, Transaction, User
from app.models.refund import REFUND_STATUSES
from app.models.tracking import TRACKING_STATUSES
from app.services import admin_filters as F
from app.services import application_rows as rows_mod
from app.services.tracking import STATUS_LABELS as POSTAL_LABELS
from app.services.tracking import TRACKABLE_STATUSES


class SearchError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code, self.message = status_code, message


def vocabulary() -> F.Vocabulary:
    """The values the filters accept, taken from the project's own definitions (never retyped here)."""
    return F.Vocabulary(
        document_types=frozenset(REQUEST_TYPES),
        statuses=frozenset(s.value for s in ApplicationStatus),
        refund_statuses=frozenset(("NOT_APPLICABLE",) + tuple(REFUND_STATUSES)),
        postal_statuses=frozenset(TRACKING_STATUSES),
    )


ROW_CONTEXT = rows_mod.RowContext(trackable=frozenset(TRACKABLE_STATUSES), postal_labels=dict(POSTAL_LABELS))


# ------------------------------------------------------------------------------------------------ SQL building blocks
def _like(text: str) -> str:
    """A 'contains' pattern with the LIKE wildcards in the user's text made literal."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _payment_expr():
    paid = exists().where(Transaction.application_id == Application.id, Transaction.payment_status == "SUCCESS").correlate(Application)
    latest = (select(Transaction.payment_status).where(Transaction.application_id == Application.id)
              .order_by(Transaction.id.desc()).limit(1).correlate(Application).scalar_subquery())
    return case((paid, "SUCCESS"), else_=func.coalesce(latest, "NOT_STARTED"))


def _refund_expr():
    latest = (select(Refund.status).where(Refund.application_id == Application.id)
              .order_by(Refund.id.desc()).limit(1).correlate(Application).scalar_subquery())
    return func.coalesce(latest, "NOT_APPLICABLE")


def _tracking_status():
    return (select(PostalTracking.status).where(PostalTracking.application_id == Application.id)
            .correlate(Application).scalar_subquery())


def _conditions(f: F.AppFilters) -> list:
    """The WHERE conditions of a filter set; all of them must hold (AND)."""
    c: list = []
    if f.document_type:
        c.append(DocumentType.code == f.document_type)
    if f.application_id is not None:
        c.append(Application.id == f.application_id)
    if f.usn:
        c.append(Student.usn.ilike(_like(f.usn), escape="\\"))
    if f.student_name:
        c.append(Student.full_name.ilike(_like(f.student_name), escape="\\"))
    if f.status:
        c.append(Application.status == f.status)
    if f.eligibility:
        outcome = Application.eligibility_result["outcome"].astext
        c.append(outcome.is_(None) if f.eligibility == "NOT_CHECKED" else outcome == f.eligibility)
    if f.payment_status:
        c.append(_payment_expr() == f.payment_status)
    if f.refund_status:
        c.append(_refund_expr() == f.refund_status)
    lo, hi = F.date_bounds(f.submitted_from, f.submitted_to)
    if lo is not None:
        c.append(Application.submitted_at >= lo)
    if hi is not None:
        c.append(Application.submitted_at < hi)
    by_post = Application.form_data["collection_mode"].astext == rows_mod.BY_POST
    if f.delivery_destination:
        c.append(and_(by_post, Application.form_data["delivery_destination"].astext == f.delivery_destination))
    if f.postal_status:
        track = _tracking_status()
        if f.postal_status == "NOT_DISPATCHED":
            c.append(or_(track == "NOT_DISPATCHED",
                         and_(track.is_(None), by_post, Application.status.in_(sorted(TRACKABLE_STATUSES)))))
        else:
            c.append(track == f.postal_status)
    return c


def _sort_columns():
    return {"submitted_at": Application.submitted_at, "id": Application.id, "status": Application.status,
            "type": DocumentType.name, "student_name": Student.full_name, "usn": Student.usn,
            "amount": Application.fee_amount, "updated_at": Application.updated_at}


def _order_by(f: F.AppFilters) -> list:
    col = _sort_columns()[f.sort_by]  # sort_by was validated against F.SORT_FIELDS, so this is an allow-list lookup
    asc = f.direction == "asc"
    primary = col.asc() if asc else col.desc()
    if f.sort_by == "amount":
        primary = primary.nulls_last()
    tie = Application.id.asc() if asc else Application.id.desc()  # a stable order, so pages never repeat or skip a row
    return [primary] if f.sort_by == "id" else [primary, tie]


def _joined(stmt, *, with_email: bool = False):
    stmt = (stmt.select_from(Application)
            .join(Student, Student.id == Application.student_id)
            .join(DocumentType, DocumentType.id == Application.document_type_id))
    if with_email:
        stmt = stmt.outerjoin(User, User.id == Student.user_id)
    return stmt


def count_matching(db: Session, f: F.AppFilters) -> int:
    stmt = _joined(select(func.count(Application.id))).where(*_conditions(f))
    return int(db.scalar(stmt) or 0)


def _row_stmt(f: F.AppFilters, *, with_email: bool):
    cols = (Application, Student, User.email) if with_email else (Application, Student)
    return (_joined(select(*cols), with_email=with_email).where(*_conditions(f)).order_by(*_order_by(f))
            .options(selectinload(Application.transactions), selectinload(Application.refunds),
                     selectinload(Application.tracking), selectinload(Application.document_type)))


def _build(result, *, with_email: bool) -> list[dict]:
    out = []
    for r in result:
        app, student = r[0], r[1]
        out.append(rows_mod.build_row(app, student, ROW_CONTEXT, email=r[2] if with_email else None))
    return out


# ------------------------------------------------------------------------------------------------ public API
def list_applications(db: Session, f: F.AppFilters, page: int, page_size: int) -> dict:
    """One page of matching applications plus the total number of matches (counted by the database over ALL pages)."""
    page_size = max(1, min(int(page_size), F.MAX_PAGE_SIZE))
    total = count_matching(db, f)
    pages = max(1, -(-total // page_size))
    page = max(1, min(int(page), pages))  # a page beyond the end shows the last page instead of an empty one
    stmt = _row_stmt(f, with_email=False).offset((page - 1) * page_size).limit(page_size)
    items = _build(db.execute(stmt).all(), with_email=False)
    for item in items:
        item.pop("email", None)  # the list never carries the student's e-mail
    return {"items": items, "total": total, "page": page, "page_size": page_size, "pages": pages,
            "sort": f.sort_by, "direction": f.direction, "filters": F.active_filters(f), "timezone": F.TIMEZONE_NOTE}


def report_rows(db: Session, f: F.AppFilters) -> list[dict]:
    """EVERY application matching the filters (not a page), in the requested order, with the student's e-mail.
    Refused (never truncated) when more than REPORT_MAX_ROWS match."""
    total = count_matching(db, f)
    if total > settings.report_max_rows:
        raise SearchError(422, f"{total} applications match, which is more than the report limit of {settings.report_max_rows}. "
                               "Narrow the filters or the period and try again.")
    return _build(db.execute(_row_stmt(f, with_email=True)).all(), with_email=True)


def type_names(db: Session) -> dict[str, str]:
    return {code: name for code, name in db.execute(select(DocumentType.code, DocumentType.name))}


def filter_options(db: Session) -> dict:
    """Everything the filter form needs to show its choices."""
    names = type_names(db)
    codes = sorted((c for c in REQUEST_TYPES if c in names), key=lambda c: REQUEST_TYPES[c].get("order", 99))
    return {
        "document_types": [{"code": c, "name": names[c]} for c in codes],
        "statuses": [{"value": s.value, "label": STATUS_LABELS[s]} for s in ApplicationStatus],
        "eligibility": [{"value": v, "label": F.ELIGIBILITY_LABELS[v]} for v in F.ELIGIBILITY_VALUES],
        "payment_statuses": [{"value": v, "label": F.PAYMENT_LABELS[v]} for v in F.PAYMENT_STATUSES],
        "refund_statuses": [{"value": v, "label": F.REFUND_LABELS[v]} for v in ("NOT_APPLICABLE",) + tuple(REFUND_STATUSES)],
        "destinations": [{"value": v, "label": v} for v in F.DESTINATIONS],
        "postal_statuses": [{"value": v, "label": POSTAL_LABELS[v]} for v in TRACKING_STATUSES],
        "sort_fields": list(F.SORT_FIELDS),
        "periods": list(F.PERIODS),
        "max_page_size": F.MAX_PAGE_SIZE,
        "report_max_rows": settings.report_max_rows,
        "timezone": F.TIMEZONE_NOTE,
    }
