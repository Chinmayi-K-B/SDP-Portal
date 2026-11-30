"""Fee engine and sandbox/mock payment for an eligible application.

FEES. The university's fees are formulas, not a flat table (Session 7.4). Each request type in app/core/request_types.py has a
`fee` rule and `compute_fee()` evaluates it. The fee is computed ONCE, at submission, and stored on the application
(`applications.fee_amount`); the student sees that number and `initiate_payment` charges exactly that number, so a later
change to the schedule can never make the charged fee differ from the displayed one.

Which fees are confirmed: only the Migration Certificate flat fee. Every other number is PROVISIONAL (`fee_verified: False`),
either because it was low-resolution in the screenshots or because no rule was visible at all (the three placeholders:
Transcript 200 x copies, Name Correction in grade cards 300, PhD course work 500). They are round, clearly fake numbers and
the UI labels them "Provisional fee (sandbox)".

PHASE 1 (what is and is not real)
  * PAYMENT_MODE is "sandbox": there is NO payment gateway integration. A "payment" is a database record created by the
    portal; no money moves. Every Transaction carries a unique reference (SBX-...) and `is_sandbox=True`.
  * The sandbox has no provider to call back, so the student's "pay" button reports the simulated outcome ("success" /
    "failure"). That input is accepted ONLY in sandbox mode; in any other mode the endpoint refuses, because a real outcome
    must come from a verified provider callback, which does not exist yet. The AMOUNT is never taken from the browser: it
    is the server-computed, stored pricing snapshot.
  * The itemised price (document charge, postal charge, total) is computed by compute_pricing() and frozen on the
    application AND copied onto each transaction.
"""
import secrets
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.request_types import get_request_type
from app.core.statuses import ApplicationStatus
from app.models import Application, Transaction

FEE_KINDS = {"flat", "base_plus_years", "per_selected_row", "per_copy", "entered", "first_plus_additional"}

# The flat fees applications were charged before Session 7.4 (placeholder schedule). Used ONLY for applications that have
# no stored fee snapshot (submitted before fee_amount existed), so they still display and pay what they were shown.
LEGACY_FLAT_FEE: dict[str, Decimal] = {
    "TRANSCRIPT": Decimal("200.00"),
    "MIGRATION_CERTIFICATE": Decimal("500.00"),
    "DUPLICATE_GRADE_CARD": Decimal("150.00"),
    "PROVISIONAL_DEGREE_CERTIFICATE": Decimal("300.00"),
}
CENT = Decimal("0.01")


def _money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def _years_since(year: int, today: date) -> int:
    return max(0, today.year - year)


def _line(code: str, label: str, quantity: int, unit: Decimal) -> dict:
    return {"code": code, "label": label, "quantity": quantity, "unit_amount": f"{_money(unit)}", "amount": f"{_money(unit * quantity)}"}


def _document_items(code: str, fee: dict, data: dict, today: date) -> list[dict] | None:
    """The document-charge lines of one request (None when the inputs the rule needs are missing/invalid)."""
    from app.services.request_forms import parse_date, parse_decimal  # local import: avoids a cycle

    kind = fee["kind"]
    if kind == "flat":
        return [_line("document", "Document fee", 1, Decimal(str(fee["amount"])))]
    if kind == "base_plus_years":
        try:
            year = int(data.get(fee["year_field"]))
        except (TypeError, ValueError):
            return None
        years = _years_since(year, today)
        items = [_line("document", "Document fee", 1, Decimal(fee["base"]))]
        if years:
            items.append(_line("years", f"Per year since {year}", years, Decimal(fee["per_year"])))
        return items
    if kind == "per_selected_row":
        rows = data.get(fee["table"])
        items = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or row.get("selected") is not True:
                continue
            d = parse_date(row.get(fee["date_column"]))
            if d is None:
                continue  # an unfinished row contributes nothing to the preview (validation rejects it at submission)
            amount = Decimal(fee["base"]) + Decimal(fee["per_year"]) * _years_since(d.year, today)
            items.append(_line("row", f"Grade card, exam {d.month:02d}/{d.year}", 1, amount))
        return items
    if kind == "per_copy":
        try:
            copies = int(data.get(fee["field"]))
        except (TypeError, ValueError):
            return None
        return [_line("copies", "Copies", copies, Decimal(str(fee["amount"])))] if copies > 0 else None
    if kind == "first_plus_additional":
        # Transcripts only (the only type configured with this kind): first copy + (copies - 1) additional copies.
        try:
            copies = data.get(fee["field"])
            if isinstance(copies, bool) or (isinstance(copies, float) and copies != int(copies)):
                return None
            copies = int(copies)
        except (TypeError, ValueError):
            return None
        from app.core.config import settings
        if not (1 <= copies <= settings.max_transcript_copies):
            return None
        items = [_line("first_copy", "First copy", 1, Decimal(str(fee["first"])))]
        if copies > 1:
            items.append(_line("additional_copies", "Additional copies", copies - 1, Decimal(str(fee["additional"]))))
        return items
    if kind == "entered":
        d = parse_decimal(data.get(fee["field"]))
        if d is None or not (Decimal(0) < d <= Decimal(str(fee["max"]))):
            return None
        return [_line("entered", "Amount entered", 1, d)]
    return None


def compute_pricing(code: str, form_data: dict | None, today: date | None = None) -> dict | None:
    """The itemised, authoritative price of a request, or None while the details it depends on are missing/invalid.

    {"currency", "items": [{code, label, quantity, unit_amount, amount}], "document_charge", "postal_charge",
     "postal_destination", "total", "rules": {...}}. Amounts are strings with two decimals (exact; JSON-safe).
    The POSTAL charge is added ONCE, only when the request's type has a postal rule and the student chose delivery by post
    (a missing/invalid destination makes the price incomplete -> None). Decimal arithmetic, rounded half-up.
    """
    from app.services.request_forms import campus_today  # local import: avoids a cycle

    spec = get_request_type(code)
    if spec is None:
        return None
    data = form_data or {}
    today = today or campus_today()
    items = _document_items(code, spec["fee"], data, today)
    if items is None:
        return None
    document_charge = sum((Decimal(i["amount"]) for i in items), Decimal(0))
    postal_charge, destination = Decimal(0), None
    postal = spec.get("postal")
    if postal and data.get(postal["mode_field"]) == postal["when"]:
        destination = data.get(postal["destination_field"])
        if destination not in postal["charges"]:
            return None
        postal_charge = Decimal(str(postal["charges"][destination]))
        items = items + [_line("postal", f"Postal charge ({destination})", 1, postal_charge)]
    total = document_charge + postal_charge
    return {
        "currency": "INR", "items": items, "document_charge": f"{_money(document_charge)}",
        "postal_charge": f"{_money(postal_charge)}", "postal_destination": destination, "total": f"{_money(total)}",
        "fee_verified": bool(spec.get("fee_verified")),
    }


def compute_fee(code: str, form_data: dict | None, today: date | None = None) -> Decimal | None:
    """The total to pay for a request (see compute_pricing for the breakdown); None while it cannot be worked out."""
    pricing = compute_pricing(code, form_data, today)
    return None if pricing is None else Decimal(pricing["total"])


def fee_for_application(application: Application) -> Decimal | None:
    """The fee of an application: the stored snapshot, or - for one submitted before snapshots existed - the legacy flat fee."""
    if application.fee_amount is not None:
        return application.fee_amount
    return LEGACY_FLAT_FEE.get(application.document_type.code)


class PaymentError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code, self.message = status_code, message


def new_transaction_ref() -> str:
    return "SBX-" + secrets.token_hex(8).upper()  # sandbox reference; unique (also enforced by the database)


def _lock(db: Session, application: Application) -> Application:
    """Serialise payment actions on one application (two clicks / two tabs cannot both pass the checks below)."""
    return db.scalar(select(Application).where(Application.id == application.id).with_for_update()
                     .execution_options(populate_existing=True))


def paid_transaction(application: Application) -> Transaction | None:
    return next((t for t in application.transactions if t.payment_status == "SUCCESS"), None)


def initiate_payment(db: Session, application: Application, changed_by: int | None = None,
                     expected_amount: Decimal | None = None) -> Transaction:
    """Start a payment attempt for the STORED fee.

    * An already-paid application is refused (409): no duplicate payment, no second transaction.
    * If an attempt is already PENDING it is returned as it is (idempotent: a double click or a second tab creates no second row).
    * After a FAILED attempt a fresh transaction (new reference) is created and the old FAILED row is kept (history; also the
      anomaly model's "rapid retries" signal).
    * `expected_amount` is what the browser says it showed; if it differs from the server's amount the request is refused.
    """
    _lock(db, application)
    db.refresh(application, attribute_names=["transactions"])
    if paid_transaction(application) is not None:
        raise PaymentError(409, "This application has already been paid for.")
    amount = fee_for_application(application)
    if amount is None:
        raise PaymentError(400, "No fee is defined for this application.")
    if expected_amount is not None and expected_amount != amount:
        raise PaymentError(409, f"The amount shown ({expected_amount}) does not match the amount calculated by the server "
                                f"({amount}). Please reload the page and review the fee.")
    pending = next((t for t in application.transactions if t.payment_status == "PENDING"), None)
    if pending is not None:
        return pending
    transaction = Transaction(
        application_id=application.id, amount=amount, payment_status="PENDING", transaction_ref=new_transaction_ref(),
        pricing_snapshot=application.pricing_snapshot, is_sandbox=True,
    )
    db.add(transaction)

    from app.services.applications import set_status  # local import: avoids a circular import

    set_status(
        db, application, ApplicationStatus.PAYMENT_PENDING, changed_by=changed_by,
        note=f"Payment initiated: {amount} (sandbox, ref {transaction.transaction_ref})",
    )
    db.commit()
    db.refresh(transaction)
    return transaction


def complete_payment(
    db: Session, application: Application, transaction: Transaction, outcome: str, changed_by: int | None = None,
    reported_amount: Decimal | None = None,
) -> Transaction:
    """Record the (sandbox) result of the pending attempt. Only a 'success' advances the application; a 'failure' updates
    the transaction row and leaves the application at PAYMENT_PENDING so the student can retry.

    Server-side checks: sandbox mode only (no gateway exists to confirm anything else); the application must not already
    be paid; the transaction must still be PENDING; an amount reported by the browser must equal the stored amount. The amount
    recorded is always the one stored on the transaction, never one supplied here.
    """
    from app.core.config import settings

    if settings.payment_mode != "sandbox":
        raise PaymentError(501, "No payment gateway is configured. A real payment can only be confirmed by the provider; "
                                "this portal cannot accept a payment result from the browser.")
    _lock(db, application)
    db.refresh(application, attribute_names=["transactions"])
    if paid_transaction(application) is not None:
        raise PaymentError(409, "This application has already been paid for.")
    db.refresh(transaction)
    if transaction.payment_status != "PENDING":
        raise PaymentError(409, "This payment attempt has already been completed.")
    if reported_amount is not None and reported_amount != transaction.amount:
        raise PaymentError(409, "The amount reported does not match the amount of this payment.")
    if outcome == "success":
        transaction.payment_status = "SUCCESS"
        transaction.completed_at = datetime.now(timezone.utc)

        from app.services.applications import set_status  # local import: avoids a circular import

        set_status(
            db, application, ApplicationStatus.PAYMENT_COMPLETED, changed_by=changed_by,
            note=f"Payment completed: {transaction.amount} (sandbox, ref {transaction.transaction_ref})",
        )
    else:
        transaction.payment_status = "FAILED"
        transaction.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(transaction)
    return transaction
