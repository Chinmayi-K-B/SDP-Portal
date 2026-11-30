from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, computed_field, model_validator

from app.core.statuses import status_label
from app.core.request_types import get_request_type
from app.services.payments import LEGACY_FLAT_FEE
from app.services.tracking import STATUS_LABELS as TRACKING_LABELS, valid_tracking_url
from app.schemas.document_type import DocumentTypeOut


class _Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class OcrResultOut(_Orm):
    status: str
    raw_text: str | None = None
    extracted_fields: dict | None = None
    error_message: str | None = None
    processed_at: datetime
    confidence: float | None = None  # mean OCR word confidence 0-100 when available
    method: str | None = None  # ocr | embedded_text | mixed


class DocumentOut(_Orm):
    id: int
    parent_document_id: int | None = None  # set for a file taken out of an uploaded ZIP
    archive_member_name: str | None = None
    malware_scan: str = "NOT_SCANNED"  # CLEAN only if a configured scanner checked it
    additional_request_id: int | None = None
    additional_item_index: int | None = None
    original_filename: str
    content_type: str
    size_bytes: int
    document_category: str | None = None
    uploaded_at: datetime
    ocr_result: OcrResultOut | None = None

    @computed_field
    @property
    def processing_status(self) -> str:
        """A plain-language state of this file: a ZIP is EXTRACTED (its files are listed separately); a file is
        OCR_PENDING, OCR_COMPLETE or OCR_FAILED. (Extraction happens when the ZIP is uploaded, so there is no pending extraction.)"""
        if self.content_type == "application/zip" and self.ocr_result is None:
            return "EXTRACTED"
        if self.ocr_result is None:
            return "OCR_PENDING"
        return "OCR_COMPLETE" if self.ocr_result.status == "SUCCESS" else "OCR_FAILED"


class StatusHistoryOut(_Orm):
    status: str
    changed_at: datetime
    note: str | None = None

    @computed_field
    @property
    def status_label(self) -> str:
        return status_label(self.status)


class ApplicationSummary(_Orm):
    id: int
    document_type: DocumentTypeOut
    status: str
    submitted_at: datetime

    @computed_field
    @property
    def status_label(self) -> str:
        return status_label(self.status)


class TransactionOut(_Orm):
    id: int
    amount: Decimal
    payment_status: str
    transacted_at: datetime
    transaction_ref: str | None = None
    is_sandbox: bool = True
    pricing_snapshot: dict | None = None
    completed_at: datetime | None = None


class TrackingEventOut(_Orm):
    status: str
    at: datetime

    @computed_field
    @property
    def status_label(self) -> str:
        return TRACKING_LABELS.get(self.status, self.status)


class TrackingOut(_Orm):
    """What the STUDENT sees. Internal remarks and the administrator's identity are not part of it (admins get them added in
    services/review.admin_detail)."""
    status: str
    provider: str | None = None
    tracking_id: str | None = None
    dispatch_date: date | None = None
    tracking_url: str | None = None
    updated_at: datetime
    events: list[TrackingEventOut] = []

    @computed_field
    @property
    def status_label(self) -> str:
        return TRACKING_LABELS.get(self.status, self.status)

    @model_validator(mode="after")
    def _only_safe_links(self):
        self.tracking_url = valid_tracking_url(self.tracking_url)  # re-checked on the way out, not just when it was saved
        return self


class RefundEventOut(_Orm):
    status: str
    at: datetime
    note: str | None = None  # the acting administrator is shown to admins only (services/review.admin_detail)


class RefundOut(_Orm):
    status: str
    amount: Decimal
    reason: str | None = None
    gateway_reference: str | None = None
    is_sandbox: bool = True
    failure_reason: str | None = None
    created_at: datetime
    initiated_at: datetime | None = None
    completed_at: datetime | None = None
    events: list[RefundEventOut] = []


class AdditionalRequestOut(_Orm):
    id: int
    requested_at: datetime
    reason: str
    required_documents: list[dict]
    status: str
    fulfilled_at: datetime | None = None
    documents: list[DocumentOut] = []


class PaymentInitiateIn(BaseModel):
    # What the browser says it showed the student. Never used as the amount: only compared with the server's own figure.
    expected_amount: Decimal | None = None


class PaymentCompleteIn(BaseModel):
    # Mock gateway result (see app/services/payments.py) - a real integration would replace this
    # with a webhook payload instead of taking the outcome directly from the caller.
    outcome: str  # "success" or "failure" (sandbox only; see services/payments.py)
    amount: Decimal | None = None  # optional: if given it must equal the stored amount of the payment


class GeneratedDocumentOut(_Orm):
    """The issued PDF (no storage path: it is downloaded through an authenticated route)."""

    filename: str
    reference_number: str
    size_bytes: int
    generated_at: datetime


class ApplicationDetail(ApplicationSummary):
    form_data: dict | None = None
    # {outcome: ELIGIBLE | INELIGIBLE | MANUAL_REVIEW, reasons: [...], checks: [...], evaluated_at, ...}
    eligibility_result: dict | None = None
    documents: list[DocumentOut]
    history: list[StatusHistoryOut]
    transactions: list[TransactionOut]
    refunds: list[RefundOut] = []
    additional_requests: list[AdditionalRequestOut] = []
    pricing_snapshot: dict | None = None
    delivery_address: dict | None = None  # the owner's and administrators' detail views only (never a list)
    tracking: TrackingOut | None = None
    generated_document: GeneratedDocumentOut | None = None
    turnaround: dict | None = None

    # The fee stored at submission (services/payments.compute_fee). Applications submitted before Session 7.4 have no
    # snapshot; they show (and pay) the legacy flat fee they were shown at the time.
    fee_amount: Decimal | None = None

    @model_validator(mode="after")
    def _legacy_fee(self):
        if self.fee_amount is None:
            self.fee_amount = LEGACY_FLAT_FEE.get(self.document_type.code)
        return self

    @computed_field
    @property
    def fee_verified(self) -> bool:
        """False while the fee is provisional (sandbox); legacy applications are always provisional."""
        spec = get_request_type(self.document_type.code)
        return bool(spec and spec.get("fee_verified"))


    @computed_field
    @property
    def requires_postal(self) -> bool:
        return bool(self.delivery_address)

    @computed_field
    @property
    def payment_acknowledgement_available(self) -> bool:
        return any(t.payment_status == "SUCCESS" for t in self.transactions)

    @computed_field
    @property
    def refund_status(self) -> str:
        """NOT_APPLICABLE unless a refund record exists (stored apart from the application status)."""
        return self.refunds[0].status if self.refunds else "NOT_APPLICABLE"

    @computed_field
    @property
    def payment_mode(self) -> str:
        from app.core.config import settings
        return settings.payment_mode
