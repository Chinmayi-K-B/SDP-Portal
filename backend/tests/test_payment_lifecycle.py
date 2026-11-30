"""Phase 1 A: payment status is decided on the server; no duplicate payments; transaction ids are preserved."""
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models import Transaction
from tests.conftest import PNG_BYTES  # noqa: F401
from tests.helpers_phase1 import eligible_app, get, paid_app
from tests.test_eligibility import register_seeded


def txns(db_session, app_id):
    db_session.expire_all()
    return list(db_session.scalars(select(Transaction).where(Transaction.application_id == app_id).order_by(Transaction.id)))


def test_a_transaction_has_a_unique_sandbox_reference_and_a_pricing_snapshot(api, db_session):
    app_id, headers = eligible_app(api, db_session)
    body = api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers).json()
    t = body["transactions"][0]
    assert t["transaction_ref"].startswith("SBX-") and t["is_sandbox"] is True and body["payment_mode"] == "sandbox"
    assert t["pricing_snapshot"]["total"] == "2000.00" and t["amount"] == "2000.00"


def test_initiating_twice_while_pending_does_not_create_a_second_attempt(api, db_session):
    app_id, headers = eligible_app(api, db_session)
    first = api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers).json()["transactions"]
    second = api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers).json()["transactions"]
    assert len(first) == len(second) == 1 and first[0]["id"] == second[0]["id"] and first[0]["transaction_ref"] == second[0]["transaction_ref"]
    assert len(txns(db_session, app_id)) == 1


def test_a_paid_application_cannot_be_paid_again(api, db_session):
    app_id, headers = paid_app(api, db_session)
    ref = get(api, headers, app_id)["transactions"][0]["transaction_ref"]
    r = api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers)
    assert r.status_code == 409 and "already been paid" in r.json()["detail"]
    r = api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "success"})
    assert r.status_code == 409
    ts = txns(db_session, app_id)
    assert len(ts) == 1 and ts[0].transaction_ref == ref and ts[0].payment_status == "SUCCESS"


def test_failed_then_successful_attempt_keeps_the_history(api, db_session):
    app_id, headers = eligible_app(api, db_session)
    api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers)
    failed = api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "failure"}).json()
    assert failed["status"] == "PAYMENT_PENDING" and failed["transactions"][0]["payment_status"] == "FAILED"
    api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers)
    ok = api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "success"}).json()
    ts = ok["transactions"]
    assert [t["payment_status"] for t in ts] == ["FAILED", "SUCCESS"] and ts[0]["transaction_ref"] != ts[1]["transaction_ref"]
    assert ok["status"] == "PAYMENT_COMPLETED"


def test_the_database_itself_refuses_a_second_successful_payment(api, db_session):
    app_id, headers = paid_app(api, db_session)
    db_session.add(Transaction(application_id=app_id, amount=1, payment_status="SUCCESS", transaction_ref="SBX-DUPLICATE"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_a_wrong_amount_from_the_browser_is_refused_never_used(api, db_session):
    app_id, headers = eligible_app(api, db_session)
    r = api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers, json={"expected_amount": "1.00"})
    assert r.status_code == 409 and "does not match" in r.json()["detail"] and txns(db_session, app_id) == []
    r = api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers, json={"expected_amount": "2000.00"})
    assert r.status_code == 200 and r.json()["transactions"][0]["amount"] == "2000.00"
    r = api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "success", "amount": "1.00"})
    assert r.status_code == 409 and get(api, headers, app_id)["status"] == "PAYMENT_PENDING"
    r = api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "success", "amount": "2000.00"})
    assert r.status_code == 200 and r.json()["transactions"][0]["amount"] == "2000.00"


def test_the_browser_cannot_choose_the_amount_through_unknown_fields(api, db_session):
    app_id, headers = eligible_app(api, db_session)
    r = api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers, json={"amount": "1.00", "fee_amount": "1.00"})
    assert r.status_code == 200 and r.json()["transactions"][0]["amount"] == "2000.00"


def test_outside_sandbox_mode_a_browser_cannot_confirm_payment(api, db_session, monkeypatch):
    app_id, headers = eligible_app(api, db_session)
    api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers)
    monkeypatch.setattr(settings, "payment_mode", "live")
    r = api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "success"})
    assert r.status_code == 501 and "No payment gateway is configured" in r.json()["detail"]
    assert get(api, headers, app_id)["status"] == "PAYMENT_PENDING" and txns(db_session, app_id)[0].payment_status == "PENDING"


def test_invalid_outcome_and_wrong_state(api, db_session):
    app_id, headers = eligible_app(api, db_session)
    assert api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "maybe"}).status_code == 400
    assert api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "success"}).status_code == 400  # nothing pending


def test_only_the_owner_can_pay(api, db_session):
    app_id, _ = eligible_app(api, db_session)
    other = register_seeded(api, "01FE23BCS002")
    assert api.post(f"/api/applications/{app_id}/payment/initiate", headers=other).status_code == 404
    assert api.post(f"/api/applications/{app_id}/payment/complete", headers=other, json={"outcome": "success"}).status_code == 404
    assert api.post(f"/api/applications/{app_id}/payment/initiate").status_code == 401
    assert txns(db_session, app_id) == []


def test_payment_uses_the_postal_inclusive_total(api, db_session):
    app_id, headers = paid_app(api, db_session, code="TRANSCRIPT", number_of_copies=2, collection_mode="By post", delivery_destination="Abroad")
    t = get(api, headers, app_id)["transactions"][0]
    assert t["amount"] == "5800.00" and [i["code"] for i in t["pricing_snapshot"]["items"]] == ["first_copy", "additional_copies", "postal"]
