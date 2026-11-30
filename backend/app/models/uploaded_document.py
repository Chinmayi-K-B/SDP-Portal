from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.ocr_result import OcrResult  # noqa: F401  (relationship target)


class UploadedDocument(Base):
    """A supporting file a student uploaded with an application (PDF, JPG or PNG).

    The file itself lives on disk under UPLOAD_DIR; stored_path is relative to that folder.
    """

    __tablename__ = "uploaded_documents"
    __table_args__ = (CheckConstraint("size_bytes > 0", name="size_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    # Which required-document slot this file fills (code from app/core/request_types.py); NULL on older rows.
    document_category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Set for files uploaded in answer to an administrator's request for additional documents (which request / which item).
    additional_request_id: Mapped[int | None] = mapped_column(ForeignKey("additional_document_requests.id", ondelete="SET NULL"), nullable=True, index=True)
    additional_item_index: Mapped[int | None] = mapped_column(nullable=True)
    # Phase 3 (ZIP bundles): a file extracted from an uploaded ZIP points at that ZIP row (its "container"); the member path inside
    # the archive is kept for display only (never used to build a file-system path).
    parent_document_id: Mapped[int | None] = mapped_column(ForeignKey("uploaded_documents.id", ondelete="CASCADE"), nullable=True, index=True)
    archive_member_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # CLEAN only when a configured malware scanner checked the file; NOT_SCANNED when no scanner is configured (never claimed otherwise).
    malware_scan: Mapped[str] = mapped_column(String(20), default="NOT_SCANNED", server_default="NOT_SCANNED")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def is_container(self) -> bool:
        return self.content_type == "application/zip"

    # Phase 3: OCR output for this file, if OCR has been run.
    ocr_result: Mapped["OcrResult | None"] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, uselist=False
    )
