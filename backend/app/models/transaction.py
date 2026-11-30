from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Transaction(Base):
    """Payment attempt for an application (sandbox/mock payments from Phase 3).

    An application may have several rows (e.g. a failed attempt followed by a retry);
    that history is what the anomaly detection component analyses later.
    """

    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount_non_negative"),
        # An application can be paid for exactly once: the database refuses a second SUCCESS row even under a race.
        Index("uq_transactions_one_success_per_application", "application_id", unique=True,
              postgresql_where=text("payment_status = 'SUCCESS'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="RESTRICT"), index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    payment_status: Mapped[str] = mapped_column(String(20), default="PENDING", server_default="PENDING")
    transacted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Stable, unique payment reference shown to the student and kept for the life of the application (never replaced).
    transaction_ref: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    # The itemised price this attempt was created for (copied from the application's snapshot): later price changes never alter it.
    pricing_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # True while payments are the sandbox simulation (no gateway, no real money).
    is_sandbox: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
