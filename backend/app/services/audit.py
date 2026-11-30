"""Phase 5 - the administrator audit log (see models/audit_log.py)."""
from sqlalchemy.orm import Session

from app.models import AdminAuditLog

REPORT_DOWNLOADED = "APPLICATIONS_REPORT_DOWNLOADED"


def record(db: Session, admin_user_id: int | None, action: str, details: dict | None = None) -> AdminAuditLog:
    """Add one audit row to the caller's transaction (the caller commits, so the row and the action succeed or fail together)."""
    entry = AdminAuditLog(admin_user_id=admin_user_id, action=action, details=details)
    db.add(entry)
    db.flush()
    return entry
