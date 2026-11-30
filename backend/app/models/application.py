from datetime import datetime

from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.document_type import DocumentType  # noqa: F401  (relationship target)
from app.models.generated_document import GeneratedDocument  # noqa: F401  (relationship target)
from app.models.transaction import Transaction  # noqa: F401  (relationship target)
from app.models.refund import Refund  # noqa: F401  (relationship target)
from app.models.tracking import PostalTracking  # noqa: F401  (relationship target)
from app.models.additional_request import AdditionalDocumentRequest  # noqa: F401  (relationship target)


class Application(Base):
    """One request for one document by one student.

    Turnaround time (TAT) is NOT stored: it is derived later as (end timestamp - submitted_at),
    so it can never go out of sync. The exact end point is settled in Phase 4.
    """

    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    document_type_id: Mapped[int] = mapped_column(
        ForeignKey("document_types.id", ondelete="RESTRICT"), index=True
    )
    # Status vocabulary is finalised in Phase 2; the initial value is always 'SUBMITTED'.
    status: Mapped[str] = mapped_column(String(30), default="SUBMITTED", server_default="SUBMITTED", index=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Request-specific details the student entered (validated against app/core/request_types.py).
    form_data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Structured result of the last eligibility evaluation: outcome, reasons, rules version.
    eligibility_result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # The fee computed AT SUBMISSION (services/payments.compute_fee) and kept, so the fee a student sees is the fee
    # charged even if the fee schedule changes later. NULL for applications submitted before Session 7.4.
    fee_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    # The postal address for delivery by post (Phase 4). Personal data: shown only on the owner's and administrators' detail views,
    # never in lists, exports or generated documents. NULL when the student collects by hand.
    delivery_address: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # The itemised breakdown behind fee_amount (document charge, postal charge, total), frozen at submission.
    pricing_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    document_type: Mapped["DocumentType"] = relationship()
    documents: Mapped[list["UploadedDocument"]] = relationship(
        order_by="UploadedDocument.id", cascade="all, delete-orphan", passive_deletes=True
    )
    history: Mapped[list["ApplicationStatusHistory"]] = relationship(
        order_by="ApplicationStatusHistory.id", cascade="all, delete-orphan", passive_deletes=True
    )
    transactions: Mapped[list["Transaction"]] = relationship(order_by="Transaction.id")
    tracking: Mapped["PostalTracking | None"] = relationship(uselist=False)
    refunds: Mapped[list["Refund"]] = relationship(order_by="Refund.id")
    additional_requests: Mapped[list["AdditionalDocumentRequest"]] = relationship(order_by="AdditionalDocumentRequest.id")
    # The PDF issued once an administrator has verified the application; it may be generated or uploaded.
    generated_document: Mapped["GeneratedDocument | None"] = relationship(
        uselist=False, cascade="all, delete-orphan", passive_deletes=True
    )


class ApplicationStatusHistory(Base):
    """Append-only log of status changes: powers live tracking and the audit trail."""

    __tablename__ = "application_status_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(30))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    changed_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
