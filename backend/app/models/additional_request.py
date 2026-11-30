from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class AdditionalDocumentRequest(Base):
    """One administrator request for more documents on an application (an application can have several, one after another).

    The application keeps its id and its original payment: answering a request never creates a payment. At most one request
    per application is OPEN at a time (partial unique index).
    """

    __tablename__ = "additional_document_requests"
    __table_args__ = (
        Index("uq_one_open_additional_request", "application_id", unique=True, postgresql_where=text("status = 'OPEN'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reason: Mapped[str] = mapped_column(Text)
    # [{"index": 0, "label": "Latest semester grade card"}, ...] - every item must be answered with at least one file.
    required_documents: Mapped[list] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(12), default="OPEN", server_default="OPEN")  # OPEN | FULFILLED
    # The status the application returns to when the student has answered (what it was when the request was made).
    resume_status: Mapped[str] = mapped_column(String(30))
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    documents: Mapped[list["UploadedDocument"]] = relationship(
        "UploadedDocument", primaryjoin="UploadedDocument.additional_request_id == AdditionalDocumentRequest.id",
        order_by="UploadedDocument.id", viewonly=True)
