from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class GeneratedDocument(Base):
    """The PDF issued for a verified application, whether generated or administrator-uploaded. At most one per application.

    The file lives under UPLOAD_DIR/<application_id>/ (outside any served path) and is only reachable through
    authenticated routes: the owning student, or an administrator.

    An uploaded document has no generated reference number, stored as an empty string.
    """

    __tablename__ = "generated_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), unique=True, index=True
    )
    stored_path: Mapped[str] = mapped_column(String(255))  # relative to UPLOAD_DIR
    filename: Mapped[str] = mapped_column(String(255))  # the name the user downloads
    content_type: Mapped[str] = mapped_column(String(100), default="application/pdf", server_default="application/pdf")
    size_bytes: Mapped[int] = mapped_column(Integer)
    reference_number: Mapped[str] = mapped_column(String(60))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    generated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
