from datetime import date, datetime, timezone
"""Phase 6.1 - admin dashboard endpoints (everything an administrator needs to see what needs attention).

Every route here is admin-only through ONE router-level dependency (the existing `require_admin` from Phase 5, which
checks users.role): a student gets 403, a missing/invalid token gets 401.

The GET dashboard endpoints (Phase 6) are read-only decision support. The POST action endpoints (Phase 7) are the only way an
application is reviewed: each one goes through services/review.py, which enforces the allowed transitions and records the
decision via set_status().
All model-backed numbers are computed per request from the real database rows (see services/admin_insights.py).
"""
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes.forecast import require_admin
from app.core.config import settings
from app.core.statuses import STATUS_LABELS
from app.db.session import get_db
from app.models import UploadedDocument, User, Application, Student
from app.services import admin_insights as insights
from app.services import acknowledgement as acknowledgement_service
from app.services import additional_documents, admin_filters, application_rows, audit, documents, refunds, review, uploads
from app.services import application_search as search
from app.services import reports as report_service
from app.services import tracking as tracking_service

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


def _model_guard(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except FileNotFoundError as e:  # a trained model artifact is missing
        raise HTTPException(status_code=503, detail=f"A required ML model is not trained yet: {e}")


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    """Aggregate analytics: counts by status/type, payments, 14-day submissions, headline counts of the lists below."""
    return _model_guard(insights.overview, db)


@router.get("/applications/pending")
def pending(sort: Literal["oldest", "risk"] = "oldest", db: Session = Depends(get_db)):
    """The admin's work queue (paid and waiting, or eligibility needs verification) with model risk and expected TAT."""
    return _model_guard(insights.pending_applications, db, sort)


@router.get("/applications/flagged")
def flagged(db: Session = Depends(get_db)):
    """Queued applications whose manual-review probability is at or above the model's flag threshold."""
    return _model_guard(insights.flagged_applications, db)


@router.get("/transactions/anomalies")
def anomalies(include_normal: bool = False, db: Session = Depends(get_db)):
    """Payment attempts the anomaly model (or the amount rule) flags. `include_normal=true` returns every scored attempt."""
    return _model_guard(insights.anomalous_transactions, db, include_normal)


@router.get("/forecast")
def forecast(db: Session = Depends(get_db)):
    """Day-ahead demand forecast (simulated history) and the expected-TAT summary of the live queue."""
    return _model_guard(insights.forecast_summary, db)


# ----------------------------------------------------------------------------- Phase 5: search, filters and Excel reports
# All of these are admin-only through the router-level dependency above (a student gets 403, no/invalid token 401).
def _filters(
    document_type: str | None = Query(None, alias="type", max_length=60, description="Application type code, e.g. TRANSCRIPT"),
    application_id: str | None = Query(None, max_length=20),
    usn: str | None = Query(None, max_length=200, description="Case-insensitive 'contains'"),
    student_name: str | None = Query(None, max_length=200, description="Case-insensitive 'contains'"),
    status: str | None = Query(None, max_length=40, description="Application status"),
    eligibility: str | None = Query(None, max_length=40),
    payment_status: str | None = Query(None, max_length=40),
    refund_status: str | None = Query(None, max_length=40),
    submitted_from: date | None = Query(None, description="First submission day, inclusive (IST)"),
    submitted_to: date | None = Query(None, description="Last submission day, inclusive (IST)"),
    delivery_destination: str | None = Query(None, max_length=20, description="India or Abroad"),
    postal_status: str | None = Query(None, max_length=40),
    sort: str | None = Query(None, max_length=30),
    direction: str | None = Query(None, max_length=10),
) -> admin_filters.AppFilters:
    """The filters shared by the list and the report (ONE parser, so both read every filter the same way)."""
    raw = dict(document_type=document_type, application_id=application_id, usn=usn, student_name=student_name, status=status,
               eligibility=eligibility, payment_status=payment_status, refund_status=refund_status,
               submitted_from=submitted_from, submitted_to=submitted_to, delivery_destination=delivery_destination,
               postal_status=postal_status, sort_by=sort, direction=direction)
    try:
        return admin_filters.parse_filters(raw, search.vocabulary())
    except admin_filters.FilterError as e:
        raise HTTPException(422, str(e))


def _report_scope(
    f: admin_filters.AppFilters = Depends(_filters),
    period: str | None = Query(None, max_length=20, description="daily | monthly | quarterly | annual | custom"),
    day: date | None = Query(None, description="For a daily report"),
    month: int | None = Query(None, description="1-12, for a monthly report"),
    quarter: int | None = Query(None, description="1-4 (calendar quarters), for a quarterly report"),
    year: int | None = Query(None, description="For monthly, quarterly and annual reports"),
) -> tuple[admin_filters.AppFilters, admin_filters.Period]:
    """The filters plus the report period turned into the submission-date range (custom = submitted_from / submitted_to)."""
    try:
        p = admin_filters.resolve_period(period, day=day, month=month, quarter=quarter, year=year, start=f.submitted_from, end=f.submitted_to)
    except admin_filters.FilterError as e:
        raise HTTPException(422, str(e))
    return admin_filters.with_period(f, p), p


@router.get("/applications/filter-options")
def application_filter_options(db: Session = Depends(get_db)):
    """The choices for every filter (application types, statuses, ...) and the sort fields that are allowed."""
    return search.filter_options(db)


@router.get("/applications")
def list_applications(
    f: admin_filters.AppFilters = Depends(_filters),
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(admin_filters.DEFAULT_PAGE_SIZE, ge=1, le=admin_filters.MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
):
    """Applications matching ALL the given filters, sorted and paged by the database, with the total number of matches."""
    return search.list_applications(db, f, page, page_size)


@router.get("/reports/applications/preview")
def report_preview(scope: tuple = Depends(_report_scope), db: Session = Depends(get_db)):
    """How many applications a report with these settings would contain (nothing is generated or logged)."""
    f, period = scope
    total = search.count_matching(db, f)
    return {"total": total, "limit": settings.report_max_rows, "over_limit": total > settings.report_max_rows,
            "period": period.label, "start": period.start, "end": period.end, "filters": admin_filters.active_filters(f),
            "timezone": admin_filters.TIMEZONE_NOTE}


@router.get("/reports/applications")
def download_applications_report(scope: tuple = Depends(_report_scope), admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """The Excel (.xlsx) report: a Summary sheet and a Detailed Applications sheet for EVERY application matching the filters
    and period (the same filters as the list). The download is recorded in the audit log."""
    f, period = scope
    generated_at = datetime.now(timezone.utc)
    try:
        rows = search.report_rows(db, f)
    except search.SearchError as e:
        raise HTTPException(e.status_code, e.message)
    summary = application_rows.compute_summary(rows)
    described = admin_filters.describe_filters(f, type_names=search.type_names(db), status_labels={k.value: v for k, v in STATUS_LABELS.items()})
    content = report_service.build_workbook(rows, summary, generated_at=generated_at, period_label=period.label, filters=described)
    audit.record(db, admin.id, audit.REPORT_DOWNLOADED, {"period": period.label, "filters": admin_filters.active_filters(f),
                                                          "row_count": len(rows), "format": "xlsx"})
    db.commit()  # the audit row is saved before the file is released
    return Response(content, media_type=report_service.XLSX_MEDIA_TYPE, headers={
        "Content-Disposition": f'attachment; filename="{report_service.report_filename(generated_at)}"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


# ----------------------------------------------------------------------------- Phase 7: review
class ActionIn(BaseModel):
    note: str | None = Field(default=None, max_length=review.MAX_NOTE + 200)


def _http(e: review.ReviewError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.message)


@router.get("/applications/{application_id}")
def application_detail(application_id: int, db: Session = Depends(get_db)):
    """Everything an admin needs to decide: student record, request details, files + OCR results, history, allowed actions."""
    try:
        return review.admin_detail(db, application_id)
    except review.ReviewError as e:
        raise _http(e)


def _act(db: Session, application_id: int, action: str, admin: User, note: str | None) -> dict:
    try:
        review.perform(db, application_id, action, admin, note)
        db.commit()
        return review.admin_detail(db, application_id)
    except review.ReviewError as e:
        # nothing was written; the request's session is closed by get_db, which also releases the row lock
        raise _http(e)


@router.post("/applications/{application_id}/start-review")
def start_review(application_id: int, body: ActionIn = Body(default_factory=ActionIn), admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """PAYMENT_COMPLETED -> UNDER_REVIEW: the admin takes the application."""
    return _act(db, application_id, "start_review", admin, body.note)


@router.post("/applications/{application_id}/approve")
def approve(application_id: int, body: ActionIn = Body(default_factory=ActionIn), admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """UNDER_REVIEW -> VERIFIED."""
    return _act(db, application_id, "approve", admin, body.note)


@router.post("/applications/{application_id}/reject")
def reject(application_id: int, body: ActionIn = Body(default_factory=ActionIn), admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """UNDER_REVIEW or MANUAL_REVIEW -> REJECTED. A reason is required and is shown to the student."""
    return _act(db, application_id, "reject", admin, body.note)


@router.post("/applications/{application_id}/confirm-eligibility")
def confirm_eligibility(application_id: int, body: ActionIn = Body(default_factory=ActionIn), admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """MANUAL_REVIEW -> ELIGIBLE: a person checked the documents the automatic rules could not settle; the student may now pay."""
    return _act(db, application_id, "confirm_eligibility", admin, body.note)


class RequestDocumentsIn(BaseModel):
    documents: list[str] = Field(min_length=1, max_length=additional_documents.MAX_ITEMS)
    reason: str = Field(max_length=additional_documents.MAX_REASON + 200)


class TrackingIn(BaseModel):
    status: str
    provider: str | None = Field(default=None, max_length=200)
    tracking_id: str | None = Field(default=None, max_length=200)
    dispatch_date: date | None = None
    remarks: str | None = Field(default=None, max_length=2000)
    tracking_url: str | None = Field(default=None, max_length=1000)


@router.put("/applications/{application_id}/tracking")
def record_tracking(application_id: int, body: TrackingIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Record or update postal tracking (admin-entered: there is no courier integration). Keeps a timestamped history."""
    try:
        tracking_service.update(db, application_id, admin.id, status=body.status, provider=body.provider, tracking_id=body.tracking_id,
                                dispatch_date=body.dispatch_date, remarks=body.remarks, tracking_url=body.tracking_url)
        return review.admin_detail(db, application_id)
    except tracking_service.TrackingError as e:
        db.rollback()
        raise HTTPException(e.status_code, e.message)


@router.get("/applications/{application_id}/payment-acknowledgement")
def admin_payment_acknowledgement(application_id: int, db: Session = Depends(get_db)):
    """The same acknowledgement the student can download (for the reviewing administrator)."""
    app = db.get(Application, application_id)
    if app is None:
        raise HTTPException(404, "Application not found.")
    try:
        content = acknowledgement_service.build_content(app, db.get(Student, app.student_id))
    except acknowledgement_service.AcknowledgementError as e:
        raise HTTPException(e.status_code, e.message)
    return Response(acknowledgement_service.render(content), media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{content["filename"]}"', "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/applications/{application_id}/request-documents")
def request_additional_documents(application_id: int, body: RequestDocumentsIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Ask the student for more documents (UNDER_REVIEW / MANUAL_REVIEW -> ADDITIONAL_DOCUMENTS_REQUIRED). Needs instructions; the student sees them."""
    try:
        additional_documents.request_documents(db, application_id, admin.id, body.documents, body.reason)
        return review.admin_detail(db, application_id)
    except additional_documents.AdditionalDocumentError as e:
        raise HTTPException(e.status_code, e.message)


class RefundActionIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


def _refund_action(fn, db, application_id, *args):
    try:
        fn(db, application_id, *args)
        return review.admin_detail(db, application_id)
    except refunds.RefundError as e:
        db.rollback()
        raise HTTPException(e.status_code, e.message)


@router.post("/applications/{application_id}/refund/initiate")
def refund_initiate(application_id: int, body: RefundActionIn = Body(default_factory=RefundActionIn), admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """REFUND_PENDING / REFUND_FAILED -> REFUND_INITIATED. Sandbox only: no money moves (see services/refunds.py)."""
    return _refund_action(refunds.initiate, db, application_id, admin.id, body.note)


@router.post("/applications/{application_id}/refund/confirm")
def refund_confirm(application_id: int, outcome: Literal["success", "failure"], body: RefundActionIn = Body(default_factory=RefundActionIn), admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """REFUND_INITIATED -> REFUNDED (success) or REFUND_FAILED. Stands in for the provider's confirmation; only here can REFUNDED be set."""
    return _refund_action(refunds.confirm, db, application_id, admin.id, outcome, body.note)


@router.get("/applications/{application_id}/documents/{document_id}/file")
def view_uploaded_file(application_id: int, document_id: int, db: Session = Depends(get_db)):
    """Stream one of the student's uploaded files so the admin can verify it (admin-only; students use their own routes)."""
    doc = db.scalar(select(UploadedDocument).where(UploadedDocument.id == document_id, UploadedDocument.application_id == application_id))
    if doc is None:
        raise HTTPException(404, "Document not found.")
    root = settings.upload_path.resolve()
    path = (root / doc.stored_path).resolve()
    if root not in path.parents or not path.is_file():  # never serve anything outside the upload folder
        raise HTTPException(404, "The stored file is missing.")
    return FileResponse(path, media_type=doc.content_type, filename=doc.original_filename, content_disposition_type="inline",
                        headers={"X-Content-Type-Options": "nosniff"})


def _stored_zip(db: Session, application_id: int, document_id: int) -> tuple[UploadedDocument, "Path"]:
    doc = db.scalar(select(UploadedDocument).where(UploadedDocument.id == document_id, UploadedDocument.application_id == application_id))
    if doc is None or doc.content_type != "application/zip":
        raise HTTPException(404, "ZIP document not found.")
    root = settings.upload_path.resolve()
    path = (root / doc.stored_path).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(404, "The stored file is missing.")
    return doc, path


@router.get("/applications/{application_id}/documents/{document_id}/entries")
def zip_entries(application_id: int, document_id: int, db: Session = Depends(get_db)):
    """The PDFs inside an uploaded ZIP (a browser cannot preview a ZIP): position, display name and size of each."""
    doc, path = _stored_zip(db, application_id, document_id)
    try:
        entries = uploads.inspect_zip(path.read_bytes(), doc.original_filename)
    except HTTPException:
        raise HTTPException(422, "The stored ZIP could not be read.")
    return {"document_id": doc.id, "filename": doc.original_filename,
            "entries": [{"n": e.index, "name": e.name, "size_bytes": e.size} for e in entries]}


@router.get("/applications/{application_id}/documents/{document_id}/entries/{n}")
def zip_entry(application_id: int, document_id: int, n: int, db: Session = Depends(get_db)):
    """Stream ONE inner PDF of an uploaded ZIP. The entry is chosen by position, never by name, and only PDFs are served."""
    doc, path = _stored_zip(db, application_id, document_id)
    try:
        name, content = uploads.read_zip_entry(path.read_bytes(), n)
    except (IndexError, ValueError, Exception):
        raise HTTPException(404, "No such file in the ZIP.")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(404, "No such file in the ZIP.")
    return Response(content, media_type="application/pdf", headers={
        "X-Content-Type-Options": "nosniff", "Content-Disposition": 'inline; filename="entry.pdf"'})


@router.post("/applications/{application_id}/generate-document")
def generate_document(application_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """VERIFIED -> DOCUMENT_GENERATED: render the PDF, store it and record it. The student can then download it."""
    path = None
    try:
        _, path = documents.generate_for_application(db, application_id, admin)
        db.commit()
        return review.admin_detail(db, application_id)
    except review.ReviewError as e:
        raise _http(e)
    except Exception:
        if path:
            documents.discard_file(path)  # the commit failed: do not leave a file for a record that does not exist
        raise


@router.get("/applications/{application_id}/document")
def view_issued_document(application_id: int, db: Session = Depends(get_db)):
    """The issued PDF, for the admin to check what the student will receive."""
    app = review.load_for_admin(db, application_id)
    gd = app.generated_document if app else None
    path = documents.stored_pdf(gd) if gd else None
    if path is None:
        raise HTTPException(404, "No document is available for this application.")
    return FileResponse(path, media_type="application/pdf", filename=gd.filename, content_disposition_type="inline",
                        headers={"X-Content-Type-Options": "nosniff"})


@router.post("/applications/{application_id}/upload-document")
def upload_issued_document(
    application_id: int,
    file: UploadFile = File(...),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Upload the PDF to issue for a verified application; the student can then download it."""
    item = uploads.validate_upload(file)
    if item.extension != "pdf":
        raise HTTPException(400, "Only PDF documents can be uploaded here.")

    relative_path = None
    try:
        _, relative_path = documents.store_uploaded_for_application(db, application_id, admin, item)
        db.commit()
    except review.ReviewError as e:
        raise _http(e)
    except Exception:
        db.rollback()
        if relative_path:
            uploads.remove_stored_files([relative_path])
        raise
    return review.admin_detail(db, application_id)
