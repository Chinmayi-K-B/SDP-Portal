"""Phase 1 D: rejection of a PAID application makes it refund-eligible; the refund workflow is truthful about being sandbox."""
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models import Refund, Transaction
from app.services import refunds
from tests.helpers_phase1 import eligible_app, get, paid_app, under_review_app
from tests.test_admin import admin_h  # noqa: F401  (fixture)


def reject(api, admin_h, app_id, note="Documents do not match."):
    return api.post(f"/api/admin/applications/{app_id}/reject", headers=admin_h, json={"note": note})


def refund_rows(db_session, app_id):
    db_session.expire_all()
    return list(db_session.scalars(select(Refund).where(Refund.application_id == app_id)))


def rejected_paid(api, db_session, admin_h, **kw):
    app_id, headers = under_review_app(api, db_session, admin_h, **kw)
    assert reject(api, admin_h, app_id).status_code == 200
    return app_id, headers


def test_rejecting_a_paid_application_makes_it_refund_eligible(api, db_session, admin_h):
    app_id, headers = rejected_paid(api, db_session, admin_h)
    d = get(api, headers, app_id)
    assert d["status"] == "REJECTED" and d["refund_status"] == "REFUND_PENDING"  # separate from the application status
    r = d["refunds"][0]
    assert r["amount"] == "2000.00" and r["is_sandbox"] is True and r["reason"] == "Documents do not match."
    assert r["gateway_reference"] is None and r["completed_at"] is None and r["events"][0]["status"] == "REFUND_PENDING"
    rows = refund_rows(db_session, app_id)
    assert len(rows) == 1 and rows[0].transaction_id == d["transactions"][0]["id"]


def test_refund_amount_is_what_was_paid_including_postal(api, db_session, admin_h):
    app_id, headers = rejected_paid(api, db_session, admin_h, code="TRANSCRIPT", number_of_copies=3, collection_mode="By post", delivery_destination="India")
    assert get(api, headers, app_id)["refunds"][0]["amount"] == "1900.00"


def test_an_unpaid_or_unrejected_application_has_no_refund(api, db_session, admin_h):
    unpaid, headers = eligible_app(api, db_session, "01FE23BCS001")
    assert get(api, headers, unpaid)["refund_status"] == "NOT_APPLICABLE"
    paid, h2 = under_review_app(api, db_session, admin_h, "01FE23BCS003")
    d = get(api, h2, paid)
    assert d["refund_status"] == "NOT_APPLICABLE" and d["refunds"] == []
    # rejected from MANUAL_REVIEW (never paid)
    from app.models import Application
    app_id, h3 = eligible_app(api, db_session, "01FE23BCS003")
    db_session.expire_all()
    db_session.get(Application, app_id).status = "MANUAL_REVIEW"
    db_session.flush()
    assert reject(api, admin_h, app_id).status_code == 200
    assert get(api, h3, app_id)["refund_status"] == "NOT_APPLICABLE" and refund_rows(db_session, app_id) == []


def test_rejection_never_marks_the_refund_complete_or_calls_out(api, db_session, admin_h):
    app_id, _ = rejected_paid(api, db_session, admin_h)
    r = refund_rows(db_session, app_id)[0]
    assert r.status == "REFUND_PENDING" and r.completed_at is None and r.initiated_at is None and r.gateway_reference is None


def test_the_refund_workflow_and_that_refunded_needs_the_confirmation(api, db_session, admin_h):
    app_id, headers = rejected_paid(api, db_session, admin_h)
    base = f"/api/admin/applications/{app_id}/refund"
    d = api.get(f"/api/admin/applications/{app_id}", headers=admin_h).json()
    assert d["refund_actions"] == ["initiate"]
    d = api.post(f"{base}/initiate", headers=admin_h, json={}).json()
    assert d["refunds"][0]["status"] == "REFUND_INITIATED" and d["refunds"][0]["gateway_reference"].startswith("SBX-RFD-")
    assert d["refunds"][0]["completed_at"] is None and d["refund_actions"] == ["confirm_success", "confirm_failure"]
    assert get(api, headers, app_id)["refund_status"] == "REFUND_INITIATED"  # initiated is NOT refunded
    d = api.post(f"{base}/confirm?outcome=success", headers=admin_h, json={}).json()
    assert d["refunds"][0]["status"] == "REFUNDED" and d["refunds"][0]["completed_at"] and d["refund_actions"] == []
    mine = get(api, headers, app_id)
    assert mine["refund_status"] == "REFUNDED" and mine["refunds"][0]["is_sandbox"] is True
    assert [e["status"] for e in mine["refunds"][0]["events"]] == ["REFUND_PENDING", "REFUND_INITIATED", "REFUNDED"]
    assert all("actor" not in e for e in mine["refunds"][0]["events"])  # students do not see admin identities
    assert [e["actor"] for e in d["refunds"][0]["events"]] == ["boss@example.com"] * 3  # incl. the rejecting admin


def test_refund_cannot_be_confirmed_before_it_is_initiated(api, db_session, admin_h):
    app_id, _ = rejected_paid(api, db_session, admin_h)
    r = api.post(f"/api/admin/applications/{app_id}/refund/confirm?outcome=success", headers=admin_h, json={})
    assert r.status_code == 409 and refund_rows(db_session, app_id)[0].status == "REFUND_PENDING"


def test_duplicate_refund_initiation_is_prevented(api, db_session, admin_h):
    app_id, _ = rejected_paid(api, db_session, admin_h)
    base = f"/api/admin/applications/{app_id}/refund"
    assert api.post(f"{base}/initiate", headers=admin_h, json={}).status_code == 200
    ref = refund_rows(db_session, app_id)[0].gateway_reference
    assert api.post(f"{base}/initiate", headers=admin_h, json={}).status_code == 409
    assert refund_rows(db_session, app_id)[0].gateway_reference == ref
    api.post(f"{base}/confirm?outcome=success", headers=admin_h, json={})
    assert api.post(f"{base}/initiate", headers=admin_h, json={}).status_code == 409  # nor after it completed
    assert api.post(f"{base}/confirm?outcome=success", headers=admin_h, json={}).status_code == 409
    assert len(refund_rows(db_session, app_id)) == 1


def test_one_refund_per_payment_at_every_level(api, db_session, admin_h):
    app_id, _ = rejected_paid(api, db_session, admin_h)
    assert reject(api, admin_h, app_id).status_code == 409  # cannot be rejected twice
    db_session.expire_all()
    from app.models import Application
    app = db_session.get(Application, app_id)
    assert refunds.open_for_rejection(db_session, app, None, "again").id == refund_rows(db_session, app_id)[0].id  # idempotent
    txn = db_session.scalar(select(Transaction).where(Transaction.application_id == app_id))
    db_session.add(Refund(application_id=app_id, transaction_id=txn.id, amount=1))
    with pytest.raises(IntegrityError):  # the database refuses a second refund for the same payment
        db_session.flush()
    db_session.rollback()


def test_a_failed_refund_can_be_retried_on_the_same_record(api, db_session, admin_h):
    app_id, headers = rejected_paid(api, db_session, admin_h)
    base = f"/api/admin/applications/{app_id}/refund"
    api.post(f"{base}/initiate", headers=admin_h, json={})
    d = api.post(f"{base}/confirm?outcome=failure", headers=admin_h, json={"note": "Provider declined"}).json()
    assert d["refunds"][0]["status"] == "REFUND_FAILED" and d["refunds"][0]["failure_reason"] == "Provider declined" and d["refunds"][0]["completed_at"] is None
    assert get(api, headers, app_id)["refund_status"] == "REFUND_FAILED"
    assert api.post(f"{base}/initiate", headers=admin_h, json={}).json()["refunds"][0]["status"] == "REFUND_INITIATED"
    assert api.post(f"{base}/confirm?outcome=success", headers=admin_h, json={}).json()["refunds"][0]["status"] == "REFUNDED"
    assert len(refund_rows(db_session, app_id)) == 1


def test_without_a_configured_gateway_no_refund_step_pretends_to_work(api, db_session, admin_h, monkeypatch):
    app_id, _ = rejected_paid(api, db_session, admin_h)
    monkeypatch.setattr(settings, "payment_mode", "live")
    for path in ("initiate", "confirm?outcome=success"):
        r = api.post(f"/api/admin/applications/{app_id}/refund/{path}", headers=admin_h, json={})
        assert r.status_code == 501 and "refund API" in r.json()["detail"]
    assert refund_rows(db_session, app_id)[0].status == "REFUND_PENDING"


def test_refund_endpoints_are_admin_only(api, db_session, admin_h):
    app_id, headers = rejected_paid(api, db_session, admin_h)
    for path in ("initiate", "confirm?outcome=success"):
        assert api.post(f"/api/admin/applications/{app_id}/refund/{path}", headers=headers, json={}).status_code == 403
        assert api.post(f"/api/admin/applications/{app_id}/refund/{path}", json={}).status_code == 401
    assert refund_rows(db_session, app_id)[0].status == "REFUND_PENDING"


def test_invalid_outcome_and_unknown_application(api, db_session, admin_h):
    app_id, _ = rejected_paid(api, db_session, admin_h)
    api.post(f"/api/admin/applications/{app_id}/refund/initiate", headers=admin_h, json={})
    assert api.post(f"/api/admin/applications/{app_id}/refund/confirm?outcome=maybe", headers=admin_h, json={}).status_code == 422
    assert api.post("/api/admin/applications/999999/refund/initiate", headers=admin_h, json={}).status_code == 404


def test_the_original_payment_record_is_untouched_by_the_refund(api, db_session, admin_h):
    app_id, headers = rejected_paid(api, db_session, admin_h)
    before = get(api, headers, app_id)["transactions"]
    api.post(f"/api/admin/applications/{app_id}/refund/initiate", headers=admin_h, json={})
    api.post(f"/api/admin/applications/{app_id}/refund/confirm?outcome=success", headers=admin_h, json={})
    assert get(api, headers, app_id)["transactions"] == before and before[0]["payment_status"] == "SUCCESS"
