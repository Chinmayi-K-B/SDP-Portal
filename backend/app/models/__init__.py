# Import every model so Base.metadata knows about all tables (needed by Alembic).
from app.models.additional_request import AdditionalDocumentRequest
from app.models.audit_log import AdminAuditLog
from app.models.application import Application, ApplicationStatusHistory
from app.models.document_type import DocumentType
from app.models.generated_document import GeneratedDocument
from app.models.ocr_result import OcrResult
from app.models.refund import Refund, RefundEvent
from app.models.student import Student
from app.models.tracking import PostalTracking, PostalTrackingEvent
from app.models.transaction import Transaction
from app.models.uploaded_document import UploadedDocument
from app.models.user import User
from app.models.login_otp import LoginOtp

__all__ = [
    "AdditionalDocumentRequest",
    "AdminAuditLog",
    "PostalTracking",
    "PostalTrackingEvent",
    "Refund",
    "RefundEvent",
    "Application",
    "ApplicationStatusHistory",
    "DocumentType",
    "GeneratedDocument",
    "OcrResult",
    "Student",
    "Transaction",
    "UploadedDocument",
    "User",
    "LoginOtp",
]
