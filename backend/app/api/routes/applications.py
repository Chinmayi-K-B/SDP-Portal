import logging
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_student
from app.core.request_types import get_request_type
from app.core.statuses import ApplicationStatus
from app.db.session import get_db
from app.models import DocumentType, Student
from app.schemas.application import ApplicationDetail, ApplicationSummary, PaymentCompleteIn, PaymentInitiateIn
from app.services import acknowledgement as acknowledgement_service
from app.services import additional_documents as additional_service
from app.services import applications as service
from app.services import documents as documents_service
from app.services import eligibility as eligibility_service
from app.services import admin_insights as admin_insights_service
from app.services import ocr as ocr_service
from app.services import payments as payment_service
from app.services import processing as processing_service
from app.services import request_forms
from app.services import uploads

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/applications", tags=["applications"])


@router.post("", response_model=ApplicationDetail, status_code=201)
def submit_application(
    document_type_id: int = Form(...),
    form_data: str | None = Form(default=None),  # JSON object: the request-specific details
    file_categories: list[str] = Form(default=[]),  # one document-slot code per file, in the same order
    files: list[UploadFile] = File(default=[]),
    displayed_total: str | None = Form(default=None),  # the total the browser showed; compared, never trusted
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Submit an application (multipart form): request details + one file per required document slot.

    Everything is validated before anything is saved: file type/content/size/count, the request's
    details, and that each required document slot is filled (rules: app/core/request_types.py).
    """
    document_type = db.get(DocumentType, document_type_id)
    if document_type is None or not document_type.is_active:
        raise HTTPException(400, "Unknown document type.")

    items = uploads.validate_uploads(files)  # raises 400/413 before anything is saved
    # Prefilled values come from the student record and the fee from the fee engine, never from the client.
    details = request_forms.validate_form_data(
        document_type.code, request_forms.parse_form_data(form_data), student=student)
    categories = request_forms.validate_document_slots(document_type.code, file_categories, len(items))
    for item, category in zip(items, categories):
        item.category = category
    request_forms.check_slot_accept(document_type.code, items)
    pricing = payment_service.compute_pricing(document_type.code, details)
    if pricing is None:
        raise HTTPException(400, "The fee for this request could not be worked out from the details entered.")
    if displayed_total is not None and displayed_total.strip():
        try:
            shown = Decimal(displayed_total.strip())
        except InvalidOperation:
            raise HTTPException(400, "The total shown with the form is not a valid amount.")
        if shown != Decimal(pricing["total"]):
            raise HTTPException(409, f"The total shown ({shown}) does not match the total calculated by the server "
                                     f"({pricing['total']}). Please review the fee and submit again.")
    # The address is personal data: it goes to its own column, never into form_data (which feeds documents and listings).
    address = details.pop("postal_address", None)
    application = service.create_application(db, student, document_type, items, form_data=details,
                                             fee_amount=Decimal(pricing["total"]), pricing_snapshot=pricing,
                                             delivery_address=address)
    return service.load_application(db, application.id, student.id)


class FeePreviewIn(BaseModel):
    code: str
    form_data: dict = {}


fee_router = APIRouter(tags=["applications"])


@fee_router.post("/fee-preview")
def fee_preview(body: FeePreviewIn, student: Student = Depends(get_current_student)):
    """The live "Total Amount to Pay" of the form: the SAME function the server uses at submission, with no side effects.

    `amount` is null while the details the fee depends on are not filled in yet.
    """
    spec = get_request_type(body.code)
    if spec is None:
        raise HTTPException(404, "Unknown request type.")
    pricing = payment_service.compute_pricing(body.code, body.form_data)
    # `amount` is null while the price is incomplete (e.g. postal delivery chosen but no destination yet); `pricing` is the itemised breakdown.
    return {"code": body.code, "amount": None if pricing is None else pricing["total"], "pricing": pricing,
            "fee_verified": spec["fee_verified"], "currency": "INR"}


@router.get("", response_model=list[ApplicationSummary])
def my_applications(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    """The signed-in student's applications, newest first."""
    return service.list_applications(db, student.id)


@router.get("/{application_id}", response_model=ApplicationDetail)
def my_application(
    application_id: int,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """One of the signed-in student's applications, with files and status history."""
    application = service.load_application(db, application_id, student.id)
    if application is None:  # not found, or belongs to someone else: same answer on purpose
        raise HTTPException(404, "Application not found.")
    application.turnaround = admin_insights_service.turnaround_for_application(db, application)
    return application


@router.post("/{application_id}/ocr", response_model=ApplicationDetail)
def run_ocr(
    application_id: int,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Run OCR on this application's supporting documents and advance it to OCR_COMPLETED.

    Safe to call again (e.g. after fixing an upload): each file's OCR result is replaced, not
    duplicated, and a new OCR_COMPLETED history entry is appended either way.
    """
    application = service.load_application(db, application_id, student.id)
    if application is None:
        raise HTTPException(404, "Application not found.")
    if application.status == ApplicationStatus.SUBMITTED.value or application.status == ApplicationStatus.OCR_COMPLETED.value:
        ocr_service.run_ocr_for_application(db, application, changed_by=student.user_id)
        return service.load_application(db, application_id, student.id)
    raise HTTPException(400, f"Cannot run OCR on an application with status '{application.status}'.")


@router.post("/{application_id}/process", response_model=ApplicationDetail)
def process_application(
    application_id: int,
    retry_ocr: bool = False,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Run the automatic post-submission steps: OCR, then (only if OCR succeeded) eligibility.

    Used by the student portal right after submission. Idempotent and safe to call repeatedly or
    concurrently - see app/services/processing.py. `retry_ocr=true` re-runs OCR when a file failed.
    Never starts a payment.
    """
    try:
        application = processing_service.process_application(
            db, application_id, student, retry_failed_ocr=retry_ocr
        )
    except Exception:
        db.rollback()
        logger.exception("Automatic processing failed for application %s", application_id)
        raise HTTPException(
            500,
            "Processing could not be completed. Your application and documents were saved; "
            "please try again.",
        )
    if application is None:
        raise HTTPException(404, "Application not found.")
    return application


_ELIGIBILITY_ALLOWED_FROM = {
    ApplicationStatus.OCR_COMPLETED.value,
    ApplicationStatus.ELIGIBLE.value,
    ApplicationStatus.NOT_ELIGIBLE.value,
}


@router.post("/{application_id}/eligibility", response_model=ApplicationDetail)
def run_eligibility(
    application_id: int,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Evaluate rule-based eligibility (deterministic - see SDP_BUILD_GUIDE.md section 1.4).

    Requires OCR to have run first (OCR_COMPLETED), matching the workflow order in section 1.2.
    Re-running is allowed (e.g. after the student adds a missing document and resubmits OCR).
    """
    application = service.load_application(db, application_id, student.id)
    if application is None:
        raise HTTPException(404, "Application not found.")
    if application.status not in _ELIGIBILITY_ALLOWED_FROM:
        raise HTTPException(
            400,
            f"Cannot evaluate eligibility on an application with status '{application.status}'. "
            "Run OCR first.",
        )
    if (application.eligibility_result or {}).get("admin_confirmation"):
        raise HTTPException(409, "An administrator has already confirmed the eligibility of this application.")
    eligibility_service.run_eligibility_for_application(db, application, student, changed_by=student.user_id)
    return service.load_application(db, application_id, student.id)


@router.post("/{application_id}/payment/initiate", response_model=ApplicationDetail)
def initiate_payment(
    application_id: int,
    body: PaymentInitiateIn | None = Body(default=None),
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Start a mock/sandbox payment - see app/services/payments.py. Only an ELIGIBLE application can start paying; a
    PAYMENT_PENDING application can call this again (it returns the pending attempt, or starts a retry after a failure).
    An application that is already paid is refused with 409. The amount is always the server's stored fee."""
    application = service.load_application(db, application_id, student.id)
    if application is None:
        raise HTTPException(404, "Application not found.")
    if payment_service.paid_transaction(application) is not None:
        raise HTTPException(409, "This application has already been paid for.")
    reason = eligibility_service.payment_block_reason(application)
    if reason:
        raise HTTPException(400, reason)
    try:
        payment_service.initiate_payment(db, application, changed_by=student.user_id,
                                         expected_amount=body.expected_amount if body else None)
    except payment_service.PaymentError as e:
        db.rollback()
        raise HTTPException(e.status_code, e.message)
    return service.load_application(db, application_id, student.id)


@router.post("/{application_id}/payment/complete", response_model=ApplicationDetail)
def complete_payment(
    application_id: int,
    body: PaymentCompleteIn,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Record the SANDBOX result for the pending attempt (see app/services/payments.py: sandbox only, never a real payment).

    A 'failure' outcome leaves the application at PAYMENT_PENDING for a retry; only 'success' advances it to
    PAYMENT_COMPLETED. Paying twice is refused (409) and the database allows only one SUCCESS per application.
    """
    if body.outcome not in ("success", "failure"):
        raise HTTPException(400, "outcome must be 'success' or 'failure'.")
    application = service.load_application(db, application_id, student.id)
    if application is None:
        raise HTTPException(404, "Application not found.")
    if payment_service.paid_transaction(application) is not None:
        raise HTTPException(409, "This application has already been paid for.")
    if application.status != ApplicationStatus.PAYMENT_PENDING.value:
        raise HTTPException(400, f"No payment is pending on this application (status '{application.status}').")
    pending = [t for t in application.transactions if t.payment_status == "PENDING"]
    if not pending:
        raise HTTPException(400, "No pending transaction to complete.")
    try:
        payment_service.complete_payment(db, application, pending[-1], body.outcome, changed_by=student.user_id,
                                         reported_amount=body.amount)
    except payment_service.PaymentError as e:
        db.rollback()
        raise HTTPException(e.status_code, e.message)
    return service.load_application(db, application_id, student.id)


@router.post("/{application_id}/additional-documents", response_model=ApplicationDetail)
def submit_additional_documents(
    application_id: int,
    item_indexes: list[int] = Form(default=[]),  # one per file, in the same order: which requested document it answers
    files: list[UploadFile] = File(default=[]),
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Answer an administrator's request for additional documents. Same application, same payment: no new payment is created."""
    items = uploads.validate_uploads(files)  # same file rules as the first submission
    try:
        additional_service.submit(db, student, application_id, items, item_indexes)
    except additional_service.AdditionalDocumentError as e:
        raise HTTPException(e.status_code, e.message)
    return service.load_application(db, application_id, student.id)


@router.get("/{application_id}/payment-acknowledgement")
def download_payment_acknowledgement(
    application_id: int,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Download the payment acknowledgement PDF (only the owner, only for a CONFIRMED payment). Generated from the stored payment
    record each time; it creates no payment and changes nothing, so it can be downloaded repeatedly."""
    application = service.load_application(db, application_id, student.id)
    if application is None:
        raise HTTPException(404, "Application not found.")
    try:
        content = acknowledgement_service.build_content(application, student)
    except acknowledgement_service.AcknowledgementError as e:
        raise HTTPException(e.status_code, e.message)
    return Response(acknowledgement_service.render(content), media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{content["filename"]}"', "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/{application_id}/document")
def download_document(
    application_id: int,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Download the PDF issued for this application (only the owner, and only after an administrator makes it ready)."""
    application = service.load_application(db, application_id, student.id)
    if application is None:
        raise HTTPException(404, "Application not found.")
    gd = application.generated_document
    path = documents_service.stored_pdf(gd) if gd and application.status == ApplicationStatus.DOCUMENT_GENERATED.value else None
    if path is None:
        raise HTTPException(404, "No document is available for this application yet.")
    return FileResponse(path, media_type="application/pdf", filename=gd.filename, content_disposition_type="attachment",
                        headers={"X-Content-Type-Options": "nosniff"})
