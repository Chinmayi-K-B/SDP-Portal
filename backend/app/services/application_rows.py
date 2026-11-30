"""Phase 5 - one application as one flat row, and the report summary computed from a list of such rows.

The admin list and the Excel report BOTH show rows built by build_row(), and the report's Summary sheet is computed from exactly
the rows its Detailed Applications sheet lists (compute_summary). The numbers on the two sheets therefore cannot disagree.

This module has no database or web dependency: build_row() only reads attributes of the objects it is given (the Application with
its transactions, refunds, tracking and document type loaded, and the Student), so it can be tested without a database.

PRIVACY. A row never carries the delivery address, the internal tracking remarks or any OCR text. The student's e-mail is added
only when asked for (the Excel report); the admin list leaves it out.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core.statuses import status_label
from app.services.admin_filters import (
    ADDITIONAL_DOCUMENT_STATUSES, APPROVED_STATUSES, NOT_ELIGIBLE_STATUSES, REJECTED_STATUSES,
    derive_payment_status, derive_postal_status,
)

CENT = Decimal("0.01")
REFUND_ORDER = ("REFUND_PENDING", "REFUND_INITIATED", "REFUNDED", "REFUND_FAILED")
BY_POST = "By post"


@dataclass(frozen=True)
class RowContext:
    """Project facts the rows need but this module does not import: which statuses can have postal tracking, and its labels."""

    trackable: frozenset[str]
    postal_labels: dict[str, str]


def money(x: Any) -> Decimal | None:
    """A Decimal with two places, or None when there is no amount."""
    if x is None or x == "":
        return None
    return Decimal(str(x)).quantize(CENT, rounding=ROUND_HALF_UP)


def _int_or_none(x: Any) -> int | None:
    try:
        return int(str(x).strip())
    except (TypeError, ValueError):
        return None


def build_row(app, student, ctx: RowContext, email: str | None = None) -> dict:
    """Everything the admin list and the report show for one application (see the module note for what is left out)."""
    txns = sorted(app.transactions, key=lambda t: t.id)
    payment_status = derive_payment_status([t.payment_status for t in txns])
    paid = next((t for t in txns if t.payment_status == "SUCCESS"), None)
    shown = paid or (txns[-1] if txns else None)  # the confirmed payment, else the latest attempt
    refund = max(app.refunds, key=lambda r: r.id) if app.refunds else None

    form = app.form_data or {}
    snapshot = app.pricing_snapshot or {}
    code = app.document_type.code
    by_post = form.get("collection_mode") == BY_POST
    destination = form.get("delivery_destination") if by_post else None
    tracking = app.tracking
    postal_status = derive_postal_status(by_post, tracking.status if tracking else None, app.status, ctx.trackable)
    outcome = (app.eligibility_result or {}).get("outcome")

    return {
        "id": app.id,
        "type_code": code,
        "type_name": app.document_type.name,
        "student_name": student.full_name,
        "usn": student.usn,
        "email": email,
        "submitted_at": app.submitted_at,
        "updated_at": app.updated_at,
        "status": app.status,
        "status_label": status_label(app.status),
        "eligibility": outcome if outcome else "NOT_CHECKED",
        "payment_status": payment_status,
        "payment_amount": money(shown.amount) if shown else None,
        "transaction_ref": shown.transaction_ref if shown else None,
        "payment_is_sandbox": bool(shown.is_sandbox) if shown else None,
        "refund_status": refund.status if refund else "NOT_APPLICABLE",
        "refund_amount": money(refund.amount) if refund else None,
        "refund_is_sandbox": bool(refund.is_sandbox) if refund else None,
        "fee_total": money(app.fee_amount if app.fee_amount is not None else snapshot.get("total")),
        "document_charge": money(snapshot.get("document_charge")),
        "postal_charge": money(snapshot.get("postal_charge")),
        "copies": _int_or_none(form.get("number_of_copies")) if code == "TRANSCRIPT" else None,
        "collection_mode": form.get("collection_mode"),
        "delivery_destination": destination,
        "postal_status": postal_status,
        "postal_status_label": ctx.postal_labels.get(postal_status, postal_status) if postal_status else None,
        "tracking_provider": tracking.provider if tracking else None,
        "tracking_id": tracking.tracking_id if tracking else None,
        "dispatch_date": tracking.dispatch_date if tracking else None,
    }


def compute_summary(rows: list[dict]) -> dict:
    """The report's Summary figures, from the same rows as the Detailed sheet.

    Status groups never overlap and cover every status, so approved + rejected + not_eligible + additional_documents + pending == total.
      approved = VERIFIED or DOCUMENT_GENERATED   rejected = REJECTED   not_eligible = NOT_ELIGIBLE (the automatic rule check)
      additional_documents = ADDITIONAL_DOCUMENTS_REQUIRED   pending = every other status (still in progress)
    """
    by_status = Counter(r["status"] for r in rows)

    def count(group) -> int:
        return sum(n for s, n in by_status.items() if s in group)

    approved, rejected = count(APPROVED_STATUSES), count(REJECTED_STATUSES)
    not_eligible, additional = count(NOT_ELIGIBLE_STATUSES), count(ADDITIONAL_DOCUMENT_STATUSES)
    total = len(rows)

    paid = [r for r in rows if r["payment_status"] == "SUCCESS"]
    refund_rows = [r for r in rows if r["refund_status"] != "NOT_APPLICABLE"]
    refund_by_status = {s: {"count": 0, "amount": Decimal("0.00")} for s in REFUND_ORDER}
    for r in refund_rows:
        bucket = refund_by_status.setdefault(r["refund_status"], {"count": 0, "amount": Decimal("0.00")})
        bucket["count"] += 1
        bucket["amount"] += r["refund_amount"] or Decimal("0.00")

    by_post = [r for r in rows if r["collection_mode"] == "By post"]
    return {
        "total": total,
        "approved": approved,
        "rejected": rejected,
        "not_eligible": not_eligible,
        "additional_documents": additional,
        "pending": total - approved - rejected - not_eligible - additional,
        "by_status": dict(sorted(by_status.items())),
        "payments": {
            "confirmed_count": len(paid),
            "confirmed_amount": sum((r["payment_amount"] or Decimal("0.00") for r in paid), Decimal("0.00")),
            "sandbox_count": sum(1 for r in paid if r["payment_is_sandbox"]),
        },
        "refunds": {
            "by_status": refund_by_status,
            "total_count": len(refund_rows),
            "total_amount": sum((v["amount"] for v in refund_by_status.values()), Decimal("0.00")),
            "sandbox_count": sum(1 for r in refund_rows if r["refund_is_sandbox"]),
        },
        "delivery": {
            "domestic": sum(1 for r in by_post if r["delivery_destination"] == "India"),
            "international": sum(1 for r in by_post if r["delivery_destination"] == "Abroad"),
            "postal_destination_not_recorded": sum(1 for r in by_post if r["delivery_destination"] not in ("India", "Abroad")),
            "not_by_post": total - len(by_post),
        },
    }


def summary_to_jsonable(summary: dict) -> dict:
    """The summary with money as exact two-decimal text (JSON has no decimal type)."""
    def conv(v):
        if isinstance(v, Decimal):
            return f"{v:.2f}"
        if isinstance(v, dict):
            return {k: conv(x) for k, x in v.items()}
        return v

    return conv(summary)
