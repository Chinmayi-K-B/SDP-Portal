from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

TRACKING_STATUSES = ("NOT_DISPATCHED", "READY_FOR_DISPATCH", "DISPATCHED", "IN_TRANSIT", "OUT_FOR_DELIVERY",
                     "DELIVERED", "DELIVERY_FAILED", "RETURNED")


class PostalTracking(Base):
    """Admin-entered postal tracking of one application. No courier integration exists, so what an administrator records here is
    the only source of truth: nothing is fetched or updated automatically. At most one row per application."""

    __tablename__ = "postal_tracking"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), unique=True)
    provider: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tracking_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    dispatch_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="NOT_DISPATCHED", server_default="NOT_DISPATCHED")
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)  # internal: shown to administrators only
    tracking_url: Mapped[str | None] = mapped_column(String(500), nullable=True)  # validated https link, or NULL
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    events: Mapped[list["PostalTrackingEvent"]] = relationship(order_by="PostalTrackingEvent.id", cascade="all, delete-orphan", passive_deletes=True)


class PostalTrackingEvent(Base):
    """Append-only history: one row per saved change (status and/or details), with who made it and when."""

    __tablename__ = "postal_tracking_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    tracking_id: Mapped[int] = mapped_column(ForeignKey("postal_tracking.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)  # internal remarks at that moment: administrators only
