"""Refund lifecycle (Phase 1).

THE BUSINESS RULE (an assumption, centralised in refund_eligible_amount): when an application that has been PAID is REJECTED,
the full amount of the successful payment becomes refundable. No deduction is applied because none has been specified.

WHAT IS REAL: only the bookkeeping. There is no payment-gateway refund API in this project, so no money is ever returned.
In sandbox mode (the only mode) the workflow is a truthful simulation, and every record says so (`is_sandbox`):

    REFUND_PENDING   created automatically when a paid application is rejected (a record only; no external call)
    REFUND_INITIATED an authorised admin started it (sandbox reference SBX-RFD-... - not a provider id)
    REFUNDED         ONLY after confirm(outcome="success"), i.e. the (simulated) provider's confirmation
    REFUND_FAILED    confirm(outcome="failure"); initiate() may be used again to retry the SAME refund record

NOT_APPLICABLE is not stored: it is what an application with no refund record reports (unpaid, or not rejected).
Duplicates are impossible: refunds.transaction_id is unique, and each step checks the current status under a row lock.
A real refund needs a configured gateway refund API (see IMPLEMENTATION_PROGRESS.md); outside sandbox mode every
step here refuses with 501 rather than pretend.
"""
import secrets
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Application, Refund, RefundEvent, Transaction
from app.services.payments import paid_transaction

NOT_APPLICABLE = "NOT_APPLICABLE"


class RefundError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code, self.message = status_code, message


def refund_eligible_amount(transaction: Transaction) -> Decimal:
    """The business rule: a rejected, paid application gets back the whole amount it paid."""
    return transaction.amount


def refund_status(application: Application) -> str:
    return application.refunds[0].status if application.refunds else NOT_APPLICABLE


def _event(db: Session, refund: Refund, actor_user_id: int | None, note: str | None) -> None:
    db.add(RefundEvent(refund_id=refund.id, status=refund.status, actor_user_id=actor_user_id, note=note))


def open_for_rejection(db: Session, application: Application, actor_user_id: int | None, reason: str | None) -> Refund | None:
    """Called inside the rejection transaction. Creates the REFUND_PENDING record for a paid application (once), else nothing."""
    transaction = paid_transaction(application)
    if transaction is None:
        return None  # nothing was paid: NOT_APPLICABLE
    existing = db.scalar(select(Refund).where(Refund.transaction_id == transaction.id))
    if existing is not None:
        return existing  # idempotent
    refund = Refund(
        application_id=application.id, transaction_id=transaction.id, amount=refund_eligible_amount(transaction),
        status="REFUND_PENDING", reason=reason, is_sandbox=transaction.is_sandbox,
    )
    db.add(refund)
    db.flush()
    _event(db, refund, actor_user_id, "Application rejected after payment: refund is due.")
    return refund


def _locked(db: Session, application_id: int) -> tuple[Application, Refund]:
    app = db.scalar(select(Application).where(Application.id == application_id).with_for_update().execution_options(populate_existing=True))
    if app is None:
        raise RefundError(404, "Application not found.")
    refund = db.scalar(select(Refund).where(Refund.application_id == application_id).with_for_update().execution_options(populate_existing=True))
    if refund is None:
        raise RefundError(409, "This application has no refund due.")
    return app, refund


def _sandbox_only() -> None:
    if settings.payment_mode != "sandbox":
        raise RefundError(501, "No payment gateway refund API is configured. A real refund can only be started and confirmed "
                               "through the payment provider; this portal does not move money.")


def initiate(db: Session, application_id: int, admin_user_id: int, note: str | None = None) -> Refund:
    _sandbox_only()
    _, refund = _locked(db, application_id)
    if refund.status not in ("REFUND_PENDING", "REFUND_FAILED"):
        raise RefundError(409, f"A refund that is {refund.status.replace('_', ' ').lower()} cannot be initiated again.")
    refund.status = "REFUND_INITIATED"
    refund.initiated_at = datetime.now(timezone.utc)
    refund.failure_reason = None
    refund.gateway_reference = "SBX-RFD-" + secrets.token_hex(6).upper()  # a sandbox marker, NOT a payment-provider id
    _event(db, refund, admin_user_id, note or "Sandbox refund initiated (no money moves).")
    db.commit()
    return refund


def confirm(db: Session, application_id: int, admin_user_id: int, outcome: str, note: str | None = None) -> Refund:
    """Record the provider's answer. In sandbox this stands in for the provider's confirmation callback."""
    _sandbox_only()
    if outcome not in ("success", "failure"):
        raise RefundError(400, "outcome must be 'success' or 'failure'.")
    _, refund = _locked(db, application_id)
    if refund.status != "REFUND_INITIATED":
        raise RefundError(409, "Only a refund that has been initiated can be confirmed.")
    if outcome == "success":
        refund.status = "REFUNDED"
        refund.completed_at = datetime.now(timezone.utc)
        _event(db, refund, admin_user_id, note or "Sandbox refund confirmed (simulated; no money moved).")
    else:
        refund.status = "REFUND_FAILED"
        refund.failure_reason = (note or "The refund failed.")[:500]
        _event(db, refund, admin_user_id, refund.failure_reason)
    db.commit()
    return refund
