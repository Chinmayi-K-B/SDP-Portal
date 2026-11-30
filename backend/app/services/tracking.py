"""Postal tracking recorded by administrators (Phase 4).

There is NO courier integration: nothing here fetches or invents delivery updates. What an administrator enters is the source of
truth, kept with a timestamped history (who, when, what status). Only applications that are being delivered by post, and whose
document is ready (VERIFIED or DOCUMENT_GENERATED), can have tracking.
"""
import re
from datetime import date
from urllib.parse import urlsplit
import ipaddress

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.statuses import ApplicationStatus as S
from app.models import Application, PostalTracking, PostalTrackingEvent
from app.models.tracking import TRACKING_STATUSES

STATUS_LABELS = {
    "NOT_DISPATCHED": "Not dispatched yet", "READY_FOR_DISPATCH": "Ready for dispatch", "DISPATCHED": "Dispatched",
    "IN_TRANSIT": "In transit", "OUT_FOR_DELIVERY": "Out for delivery", "DELIVERED": "Delivered",
    "DELIVERY_FAILED": "Delivery failed", "RETURNED": "Returned to sender",
}
TRANSITIONS = {
    "NOT_DISPATCHED": {"READY_FOR_DISPATCH", "DISPATCHED"},
    "READY_FOR_DISPATCH": {"NOT_DISPATCHED", "DISPATCHED"},
    "DISPATCHED": {"IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED", "DELIVERY_FAILED", "RETURNED"},
    "IN_TRANSIT": {"OUT_FOR_DELIVERY", "DELIVERED", "DELIVERY_FAILED", "RETURNED"},
    "OUT_FOR_DELIVERY": {"IN_TRANSIT", "DELIVERED", "DELIVERY_FAILED"},
    "DELIVERY_FAILED": {"IN_TRANSIT", "OUT_FOR_DELIVERY", "DISPATCHED", "DELIVERED", "RETURNED"},
    "DELIVERED": set(), "RETURNED": set(),  # final: a finished delivery is not reopened by accident
}
NEEDS_CONSIGNMENT = {"DISPATCHED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED", "DELIVERY_FAILED", "RETURNED"}
TRACKABLE_STATUSES = frozenset({S.VERIFIED.value, S.DOCUMENT_GENERATED.value})


class TrackingError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code, self.message = status_code, message


def valid_tracking_url(url: str | None) -> str | None:
    """The URL if it is safe to show as a link, else None. Only https links to a named host: no javascript:/data: URLs, no embedded
    credentials, no spaces/control characters, no localhost or IP-address hosts (a courier tracking page is a public hostname)."""
    if not url or len(url) > 500 or re.search(r"[\s\x00-\x1f\x7f<>\"']", url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError:
        return None
    if parts.scheme != "https" or not host or parts.username or parts.password or "." not in host or host.endswith("."):
        return None
    try:
        ipaddress.ip_address(host)
        return None  # an IP literal is not a courier site
    except ValueError:
        pass
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")) or not re.fullmatch(r"[A-Za-z0-9.\-]+", host):
        return None
    return url


def requires_postal(application: Application) -> bool:
    return bool(application.delivery_address)


def _clean(value: str | None, limit: int, name: str) -> str | None:
    if value is None:
        return None
    text = " ".join(value.split())
    if len(text) > limit:
        raise TrackingError(422, f"{name} must be at most {limit} characters.")
    return text or None


def update(db: Session, application_id: int, admin_user_id: int, *, status: str, provider: str | None, tracking_id: str | None,
           dispatch_date: date | None, remarks: str | None, tracking_url: str | None) -> PostalTracking:
    if status not in TRACKING_STATUSES:
        raise TrackingError(422, "Unknown delivery status.")
    app = db.scalar(select(Application).where(Application.id == application_id).with_for_update().execution_options(populate_existing=True))
    if app is None:
        raise TrackingError(404, "Application not found.")
    if not requires_postal(app):
        raise TrackingError(409, "This application is not being delivered by post.")
    if app.status not in TRACKABLE_STATUSES:
        raise TrackingError(409, "Tracking can be recorded once the document is ready (verified or uploaded).")
    provider, tracking_id = _clean(provider, 80, "Courier / postal provider"), _clean(tracking_id, 80, "Tracking ID")
    remarks = (remarks or "").strip()[:1000] or None
    url = (tracking_url or "").strip() or None
    if url and valid_tracking_url(url) is None:
        raise TrackingError(422, "The tracking link must be a public https:// address of the courier's website.")
    if dispatch_date and dispatch_date > date.today().replace(year=date.today().year + 1):
        raise TrackingError(422, "The dispatch date is not valid.")
    if status in NEEDS_CONSIGNMENT:
        missing = [n for n, v in (("courier / postal provider", provider), ("tracking ID", tracking_id), ("dispatch date", dispatch_date)) if not v]
        if missing:
            raise TrackingError(422, "Once dispatched, the " + ", ".join(missing) + " must be recorded.")
    tr = app.tracking
    if tr is None:
        tr = PostalTracking(application_id=app.id, status="NOT_DISPATCHED")
        db.add(tr)
        db.flush()
    elif status != tr.status and status not in TRANSITIONS[tr.status]:
        raise TrackingError(409, f"The delivery status cannot change from “{STATUS_LABELS[tr.status]}” to “{STATUS_LABELS[status]}”.")
    changed = (status, provider, tracking_id, dispatch_date, remarks, url) != (tr.status, tr.provider, tr.tracking_id, tr.dispatch_date, tr.remarks, tr.tracking_url)
    new_event = status != tr.status or changed or not tr.events
    tr.status, tr.provider, tr.tracking_id, tr.dispatch_date, tr.remarks, tr.tracking_url = status, provider, tracking_id, dispatch_date, remarks, url
    if new_event:
        db.add(PostalTrackingEvent(tracking_id=tr.id, status=status, actor_user_id=admin_user_id, note=remarks))
    db.commit()
    return tr
