from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.statuses import ApplicationStatus
from app.models import (
    AdditionalDocumentRequest,
    PostalTracking,
    Application,
    Refund,
    ApplicationStatusHistory,
    DocumentType,
    Student,
    UploadedDocument,
)
from app.services import uploads


def set_status(
    db: Session,
    application: Application,
    status: ApplicationStatus,
    changed_by: int | None = None,
    note: str | None = None,
) -> None:
    """Change an application's status AND record it in the history (used by every phase)."""
    application.status = status.value
    db.add(
        ApplicationStatusHistory(
            application_id=application.id, status=status.value, changed_by=changed_by, note=note
        )
    )


def load_application(db: Session, application_id: int, student_id: int) -> Application | None:
    """One application with its relations, only if it belongs to the given student.

    populate_existing=True forces the relations to be re-read from the database even when the
    session already holds this Application. Routes call this twice (load -> change -> reload
    for the response); the session uses expire_on_commit=False, so without it the reload can
    return the stale, pre-change collections (e.g. payment/initiate answering with an empty
    `transactions` list although a PENDING row had just been committed).
    """
    stmt = (
        select(Application)
        .where(Application.id == application_id, Application.student_id == student_id)
        .options(
            selectinload(Application.generated_document),
            selectinload(Application.document_type),
            selectinload(Application.documents).selectinload(UploadedDocument.ocr_result),
            selectinload(Application.history),
            selectinload(Application.transactions),
            selectinload(Application.refunds).selectinload(Refund.events),
            selectinload(Application.tracking).selectinload(PostalTracking.events),
            selectinload(Application.additional_requests).selectinload(AdditionalDocumentRequest.documents),
        )
        .execution_options(populate_existing=True)
    )
    return db.scalars(stmt).one_or_none()


def list_applications(db: Session, student_id: int) -> list[Application]:
    stmt = (
        select(Application)
        .where(Application.student_id == student_id)
        .options(selectinload(Application.document_type))
        .order_by(Application.submitted_at.desc(), Application.id.desc())
    )
    return list(db.scalars(stmt).all())


def add_document_with_members(db: Session, application_id: int, item: uploads.ValidatedUpload, written: list[str], **extra) -> UploadedDocument:
    """Store one uploaded file as a document row. For a ZIP the archive is stored as a "container" row and every file inside it
    becomes its own row (parent_document_id -> the ZIP, same slot category), stored under a random name like any other upload, so
    each extracted file has its own OCR result, status and viewable file. `written` collects the paths for cleanup on failure."""
    relative = uploads.store_file(application_id, item)
    written.append(relative)
    doc = UploadedDocument(
        application_id=application_id, original_filename=item.original_filename, stored_path=relative,
        content_type=item.content_type, size_bytes=len(item.data), document_category=item.category,
        malware_scan=item.malware_scan, **extra,
    )
    db.add(doc)
    if item.extension == "zip":
        db.flush()  # the container needs its id before its members can point at it
        for member in uploads.extract_zip(item.data, item.original_filename):
            member_path = uploads.store_file(application_id, member)
            written.append(member_path)
            db.add(UploadedDocument(
                application_id=application_id, original_filename=member.original_filename, stored_path=member_path,
                content_type=member.content_type, size_bytes=len(member.data), document_category=item.category,
                parent_document_id=doc.id, archive_member_name=member.archive_member_name,
                malware_scan=member.malware_scan, **extra,
            ))
    return doc


def create_application(
    db: Session,
    student: Student,
    document_type: DocumentType,
    items: list[uploads.ValidatedUpload],
    form_data: dict | None = None,
    fee_amount=None,
    pricing_snapshot: dict | None = None,
    delivery_address: dict | None = None,
) -> Application:
    """Create the application, its first history row and its files in one unit.

    If anything fails, the database work is rolled back and any files already written are removed.
    """
    application = Application(student_id=student.id, document_type_id=document_type.id, form_data=form_data,
                          fee_amount=fee_amount, pricing_snapshot=pricing_snapshot,
                          delivery_address=delivery_address)
    db.add(application)
    db.flush()  # assigns application.id
    set_status(
        db, application, ApplicationStatus.SUBMITTED, changed_by=student.user_id,
        note="Application submitted",
    )

    written: list[str] = []
    try:
        for item in items:
            add_document_with_members(db, application.id, item, written)
        db.commit()
    except Exception:
        db.rollback()
        uploads.remove_stored_files(written)
        raise
    return application
