from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

REFUND_STATUSES = ("REFUND_PENDING", "REFUND_INITIATED", "REFUNDED", "REFUND_FAILED")  # NOT_APPLICABLE = no row exists


class Refund(Base):
    """The refund of ONE successful payment, kept apart from the application's status.

    unique(transaction_id) is the idempotency guarantee: a payment can have at most one refund record however many times
    rejection or "initiate" is repeated. REFUNDED is only ever written by services/refunds.confirm(), i.e. on the provider's
    (in sandbox: the simulated provider's) confirmation - never by rejection or initiation.
    """

    __tablename__ = "refunds"
    __table_args__ = (CheckConstraint("amount >= 0", name="refund_amount_non_negative"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="RESTRICT"), index=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="RESTRICT"), unique=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    status: Mapped[str] = mapped_column(String(20), default="REFUND_PENDING", server_default="REFUND_PENDING")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The payment provider's refund id when one exists. In sandbox this is a clearly marked simulation reference.
    gateway_reference: Mapped[str | None] = mapped_column(String(60), nullable=True)
    is_sandbox: Mapped[bool] = mapped_column(default=True, server_default="true")
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    initiated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    events: Mapped[list["RefundEvent"]] = relationship(order_by="RefundEvent.id", cascade="all, delete-orphan", passive_deletes=True)


class RefundEvent(Base):
    """Append-only action history of a refund (who did what, when)."""

    __tablename__ = "refund_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    refund_id: Mapped[int] = mapped_column(ForeignKey("refunds.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
