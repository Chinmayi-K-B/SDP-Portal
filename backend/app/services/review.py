"""Admin review actions (Phase 7.1): the only place an administrator changes an application's status.

Rules, all enforced here (not in the UI):
  * Every change goes through services.applications.set_status(), so application_status_history stays the single,
    append-only record (guide section 1.8). Nothing here writes Application.status directly.
  * An action is only allowed from the statuses listed in ACTIONS; anything else is a 409 and writes nothing, so a
    double click or a second admin cannot create a duplicate or contradictory history row.
  * The application row is locked (SELECT ... FOR UPDATE) while the status is checked and changed.
  * A rejection must carry a reason; the note is stored on the history row and the student sees it on their timeline.
  * The acting admin is recorded in application_status_history.changed_by.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.statuses import ApplicationStatus as S
from app.models import AdditionalDocumentRequest, PostalTracking, Application, Refund, Student, UploadedDocument, User
from app.schemas.application import ApplicationDetail
from app.services import additional_documents, refunds
from app.services import tracking as tracking_service
from app.services import applications as service

MIN_REJECTION_NOTE = 5
MAX_NOTE = 1000


class ReviewError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code, self.message = status_code, message


@dataclass(frozen=True)
class Action:
    label: str
    allowed_from: frozenset[str]
    to: S
    note_required: bool = False


ACTIONS: dict[str, Action] = {
    "start_review": Action("Start review", frozenset({S.PAYMENT_COMPLETED.value}), S.UNDER_REVIEW),
    "approve": Action("Approve", frozenset({S.UNDER_REVIEW.value}), S.VERIFIED),
    "reject": Action("Reject", frozenset({S.UNDER_REVIEW.value, S.MANUAL_REVIEW.value, S.ADDITIONAL_DOCUMENTS_REQUIRED.value}), S.REJECTED, note_required=True),
    # A person has checked the documents of an application the automatic rules could not settle: it may now be paid for.
    "confirm_eligibility": Action("Confirm eligibility", frozenset({S.MANUAL_REVIEW.value}), S.ELIGIBLE),
    "generate_document": Action("Generate document", frozenset({S.VERIFIED.value}), S.DOCUMENT_GENERATED),
}


def available_actions(status: str) -> list[dict]:
    return [{"code": code, "label": a.label, "note_required": a.note_required}
            for code, a in ACTIONS.items() if status in a.allowed_from]


def clean_note(note: str | None, required: bool) -> str | None:
    note = (note or "").strip() or None
    if required and (note is None or len(note) < MIN_REJECTION_NOTE):
        raise ReviewError(422, f"A reason of at least {MIN_REJECTION_NOTE} characters is required; the student will see it.")
    if note and len(note) > MAX_NOTE:
        raise ReviewError(422, f"The note can be at most {MAX_NOTE} characters.")
    return note


def lock_application(db: Session, application_id: int) -> Application:
    app = db.scalar(select(Application).where(Application.id == application_id).with_for_update().execution_options(populate_existing=True))
    if app is None:
        raise ReviewError(404, "Application not found.")
    return app


def check_allowed(app: Application, action_code: str) -> Action:
    action = ACTIONS[action_code]
    if app.status not in action.allowed_from:
        raise ReviewError(409, f"“{action.label}” is not possible for an application that is “{service_label(app.status)}”.")
    return action


def service_label(status: str) -> str:
    from app.core.statuses import status_label
    return status_label(status)


def perform(db: Session, application_id: int, action_code: str, admin: User, note: str | None = None) -> Application:
    """Run one review action (not generate_document: that one also writes a file, see services/documents.py)."""
    app = lock_application(db, application_id)
    action = check_allowed(app, action_code)
    note = clean_note(note, action.note_required)

    if action_code == "start_review":
        text = "Admin review started."
    elif action_code == "approve":
        app.approved_at = datetime.now(timezone.utc)
        text = "Verified by an administrator."
    elif action_code == "reject":
        text = f"Rejected: {note}"
        # An open request for more documents is closed with the application.
        for r in db.scalars(select(AdditionalDocumentRequest).where(AdditionalDocumentRequest.application_id == app.id, AdditionalDocumentRequest.status == "OPEN")):
            r.status = "CANCELLED"
        # A rejected application that was PAID is owed a refund: record it (REFUND_PENDING) in the same transaction. Nothing
        # external happens here and nothing is marked REFUNDED (see services/refunds.py).
        refunds.open_for_rejection(db, app, admin.id, note)
        note = None
    else:  # confirm_eligibility
        # The stored result becomes ELIGIBLE (payment requires it, see eligibility.payment_block_reason), but nothing is lost:
        # the automatic verdict and its reasons stay in the record and the human decision is stored beside them.
        prior = app.eligibility_result or {}
        app.eligibility_result = {**prior, "automatic_outcome": prior.get("outcome"), "outcome": "ELIGIBLE",
                                  "admin_confirmation": {"confirmed_at": datetime.now(timezone.utc).isoformat(),
                                                         "confirmed_by": admin.id, "note": note}}
        text = "Eligibility confirmed by an administrator after checking the documents."
    service.set_status(db, app, action.to, changed_by=admin.id, note=f"{text} {note}" if note else text)
    return app


# ---------------------------------------------------------------- admin detail view
def load_for_admin(db: Session, application_id: int) -> Application | None:
    return db.scalar(
        select(Application).where(Application.id == application_id).options(
            selectinload(Application.document_type),
            selectinload(Application.documents).selectinload(UploadedDocument.ocr_result),
            selectinload(Application.history),
            selectinload(Application.transactions),
            selectinload(Application.generated_document),
            selectinload(Application.refunds).selectinload(Refund.events),
            selectinload(Application.tracking).selectinload(PostalTracking.events),
            selectinload(Application.additional_requests).selectinload(AdditionalDocumentRequest.documents),
        ).execution_options(populate_existing=True)
    )


def admin_detail(db: Session, application_id: int) -> dict:
    app = load_for_admin(db, application_id)
    if app is None:
        raise ReviewError(404, "Application not found.")
    detail = ApplicationDetail.model_validate(app).model_dump(mode="json")
    student = db.get(Student, app.student_id)
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_({h.changed_by for h in app.history if h.changed_by})))}
    for out, h in zip(detail["history"], app.history):
        u = users.get(h.changed_by)
        out["actor"] = "System" if u is None else ("Administrator" if u.role == "admin" else "Student")
    detail["student"] = {"name": student.full_name, "usn": student.usn, "department": student.department,
                         "semester": student.semester, "cgpa": float(student.cgpa), "backlog_count": student.backlog_count,
                         "fee_status": student.fee_status}
    detail["actions"] = available_actions(app.status)
    detail["can_request_documents"] = app.status in additional_documents.REQUESTABLE_FROM
    # Admin-only extras: who asked for what, and who acted on the refund.
    admins = {u.id: u.email for u in db.scalars(select(User).where(User.id.in_(
        {r.requested_by for r in app.additional_requests if r.requested_by} |
        {e.actor_user_id for rf in app.refunds for e in rf.events if e.actor_user_id})))}
    for out, r in zip(detail["additional_requests"], app.additional_requests):
        out["requested_by"] = admins.get(r.requested_by)
    for out, rf in zip(detail["refunds"], app.refunds):
        for eo, e in zip(out["events"], rf.events):
            eo["actor"] = admins.get(e.actor_user_id, "System")
    detail["refund_actions"] = refunds_actions(app)
    # Admin-only tracking fields: the internal remarks, who recorded each change, and whether tracking can be recorded now.
    detail["can_track"] = bool(app.delivery_address) and app.status in tracking_service.TRACKABLE_STATUSES
    if app.tracking is not None and detail.get("tracking"):
        detail["tracking"]["remarks"] = app.tracking.remarks
        a2 = {u.id: u.email for u in db.scalars(select(User).where(User.id.in_({e.actor_user_id for e in app.tracking.events if e.actor_user_id})))}
        for eo, e in zip(detail["tracking"]["events"], app.tracking.events):
            eo["actor"], eo["note"] = a2.get(e.actor_user_id, "System"), e.note
    return detail


def refunds_actions(app: Application) -> list[str]:
    """Which refund buttons make sense now (the service re-checks every one of them)."""
    status = app.refunds[0].status if app.refunds else None
    return {"REFUND_PENDING": ["initiate"], "REFUND_FAILED": ["initiate"], "REFUND_INITIATED": ["confirm_success", "confirm_failure"]}.get(status, [])
