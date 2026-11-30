"""Additional-document requests and the student's answer (Phase 1).

An administrator asks for specific extra documents; the application moves to ADDITIONAL_DOCUMENTS_REQUIRED; the student
uploads them; the application returns to the status it had before. Throughout, the application keeps its id and its original
payment: nothing in this module touches the transactions table, creates a payment or asks for one. There can be many
request/answer cycles on one application, one open at a time; every cycle stays in additional_document_requests, the files are
tagged with the request they answer, and the status history records each step.
"""
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.statuses import ApplicationStatus as S
from app.models import AdditionalDocumentRequest, Application, UploadedDocument
from app.services import applications as service
from app.services import uploads

REQUESTABLE_FROM = frozenset({S.UNDER_REVIEW.value, S.MANUAL_REVIEW.value})
MAX_ITEMS, MAX_ITEM_LEN, MIN_REASON, MAX_REASON = 10, 200, 5, 1000


class AdditionalDocumentError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code, self.message = status_code, message


def _locked(db: Session, application_id: int, student_id: int | None = None) -> Application:
    stmt = select(Application).where(Application.id == application_id).with_for_update().execution_options(populate_existing=True)
    if student_id is not None:
        stmt = stmt.where(Application.student_id == student_id)
    app = db.scalar(stmt)
    if app is None:  # not found, or somebody else's: the same answer on purpose
        raise AdditionalDocumentError(404, "Application not found.")
    return app


def clean_items(documents: list[str]) -> list[dict]:
    items = [d.strip() for d in documents if isinstance(d, str) and d.strip()]
    if not items:
        raise AdditionalDocumentError(422, "List at least one document the student must provide.")
    if len(items) > MAX_ITEMS:
        raise AdditionalDocumentError(422, f"At most {MAX_ITEMS} documents can be requested at once.")
    if any(len(i) > MAX_ITEM_LEN for i in items):
        raise AdditionalDocumentError(422, f"Each document description can be at most {MAX_ITEM_LEN} characters.")
    return [{"index": n, "label": label} for n, label in enumerate(items)]


def request_documents(db: Session, application_id: int, admin_user_id: int, documents: list[str], reason: str | None) -> AdditionalDocumentRequest:
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise AdditionalDocumentError(422, f"Instructions of at least {MIN_REASON} characters are required; the student will see them.")
    if len(reason) > MAX_REASON:
        raise AdditionalDocumentError(422, f"The instructions can be at most {MAX_REASON} characters.")
    items = clean_items(documents)
    app = _locked(db, application_id)
    if app.status not in REQUESTABLE_FROM:
        from app.core.statuses import status_label
        raise AdditionalDocumentError(409, f"Additional documents cannot be requested for an application that is “{status_label(app.status)}”.")
    request = AdditionalDocumentRequest(application_id=app.id, requested_by=admin_user_id, reason=reason,
                                        required_documents=items, resume_status=app.status)
    db.add(request)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AdditionalDocumentError(409, "A request for additional documents is already open on this application.")
    service.set_status(db, app, S.ADDITIONAL_DOCUMENTS_REQUIRED, changed_by=admin_user_id,
                       note=f"Additional documents requested: {'; '.join(i['label'] for i in items)}. {reason}")
    db.commit()
    return request


def open_request(app: Application) -> AdditionalDocumentRequest | None:
    return next((r for r in app.additional_requests if r.status == "OPEN"), None)


def submit(db: Session, student, application_id: int, items: list[uploads.ValidatedUpload], item_indexes: list[int]) -> Application:
    """The student answers the open request. All-or-nothing: every requested item needs at least one file."""
    if len(item_indexes) != len(items):
        raise AdditionalDocumentError(400, "Each uploaded file must say which requested document it answers.")
    app = _locked(db, application_id, student.id)  # only the owner can reach it
    db.refresh(app, attribute_names=["additional_requests"])
    request = open_request(app)
    if app.status != S.ADDITIONAL_DOCUMENTS_REQUIRED.value or request is None:
        raise AdditionalDocumentError(409, "No additional documents are being requested for this application.")
    valid = {i["index"] for i in request.required_documents}
    if any(ix not in valid for ix in item_indexes):
        raise AdditionalDocumentError(400, "A file was assigned to a document that was not requested.")
    missing = [i["label"] for i in request.required_documents if i["index"] not in set(item_indexes)]
    if missing:
        raise AdditionalDocumentError(400, "Please provide every requested document. Missing: " + "; ".join(missing) + ".")
    written: list[str] = []
    try:
        for item, ix in zip(items, item_indexes):
            item.category = "additional"
            service.add_document_with_members(db, app.id, item, written,
                                              additional_request_id=request.id, additional_item_index=ix)
        request.status = "FULFILLED"
        request.fulfilled_at = datetime.now(timezone.utc)
        service.set_status(db, app, S(request.resume_status), changed_by=student.user_id,
                           note=f"Additional documents received ({len(items)} file{'s' if len(items) != 1 else ''}); no new payment is needed.")
        db.commit()
    except Exception:
        db.rollback()
        uploads.remove_stored_files(written)
        raise
    # Read the new files so the reviewing administrator sees their OCR text/fields. This never changes the application's status
    # or eligibility, and a failure here never undoes the student's upload.
    try:
        from app.services import ocr as ocr_service
        fresh = [d for d in ocr_service.processable_documents(db.get(Application, app.id)) if d.additional_request_id == request.id]
        ocr_service.run_ocr_for_documents(db, fresh)
        db.commit()
    except Exception:  # noqa: BLE001 - best effort by design
        db.rollback()
        logging.getLogger(__name__).warning("OCR of additional documents failed for application %s", app.id)
    return app
