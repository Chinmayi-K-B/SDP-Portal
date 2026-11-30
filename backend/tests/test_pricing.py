"""Phase 1 B: transcript copy pricing, postal charges, itemised breakdown, server-authoritative totals, frozen snapshots."""
import json
from decimal import Decimal

import pytest

from app.core.config import settings
from app.core.request_types import REQUEST_TYPES
from app.models import Application
from app.services.payments import compute_fee, compute_pricing
from app.services.request_forms import campus_today
from tests.conftest import PNG_BYTES, submission
from tests.helpers_phase1 import details_for, eligible_app, get
from tests.test_eligibility import doc_type_id, register_seeded, usn_png


def tx(copies, mode="By hand", dest=None):
    d = {"number_of_copies": copies, "collection_mode": mode}
    if dest:
        d["delivery_destination"] = dest
    return d


# ------------------------------------------------------------------ transcript copies: 800 + (n - 1) x 500
@pytest.mark.parametrize("copies,total", [(1, "800.00"), (2, "1300.00"), (3, "1800.00"), (4, "2300.00")])
def test_transcript_document_cost(copies, total):
    assert compute_pricing("TRANSCRIPT", tx(copies))["total"] == total
    assert compute_fee("TRANSCRIPT", tx(copies)) == Decimal(total)


@pytest.mark.parametrize("copies,dest,total", [
    (1, "India", "900.00"), (2, "India", "1400.00"), (3, "India", "1900.00"),
    (1, "Abroad", "5300.00"), (2, "Abroad", "5800.00"), (3, "Abroad", "6300.00")])
def test_transcript_with_postal_charge_added_once(copies, dest, total):
    p = compute_pricing("TRANSCRIPT", tx(copies, "By post", dest))
    assert p["total"] == total
    assert [i["code"] for i in p["items"]].count("postal") == 1  # once per application, not per copy
    assert p["postal_destination"] == dest


def test_breakdown_is_itemised_for_the_student():
    p = compute_pricing("TRANSCRIPT", tx(3, "By post", "India"))
    assert [(i["code"], i["quantity"], i["unit_amount"], i["amount"]) for i in p["items"]] == [
        ("first_copy", 1, "800.00", "800.00"), ("additional_copies", 2, "500.00", "1000.00"), ("postal", 1, "100.00", "100.00")]
    assert (p["document_charge"], p["postal_charge"], p["total"]) == ("1800.00", "100.00", "1900.00")
    assert [i["code"] for i in compute_pricing("TRANSCRIPT", tx(1))["items"]] == ["first_copy"]  # no empty "additional" line


def test_postal_charge_needs_a_destination_and_only_applies_to_post():
    assert compute_pricing("TRANSCRIPT", tx(1, "By post")) is None  # incomplete: destination missing
    assert compute_pricing("TRANSCRIPT", tx(1, "By post", "Mars")) is None
    p = compute_pricing("TRANSCRIPT", tx(1, "By hand", "Abroad"))  # a destination without postal delivery costs nothing
    assert p["postal_charge"] == "0.00" and p["total"] == "800.00"


@pytest.mark.parametrize("copies", [0, -1, 2.5, "x", None, True, 11])
def test_invalid_copy_counts_have_no_price(copies):
    assert compute_pricing("TRANSCRIPT", tx(copies)) is None


def test_max_copies_is_configurable(monkeypatch):
    monkeypatch.setattr(settings, "max_transcript_copies", 3)
    assert compute_pricing("TRANSCRIPT", tx(3))["total"] == "1800.00"
    assert compute_pricing("TRANSCRIPT", tx(4)) is None


# ------------------------------------------------------------------ other types
def test_additional_copy_formula_is_transcript_only():
    kinds = {c: t["fee"]["kind"] for c, t in REQUEST_TYPES.items()}
    assert [c for c, k in kinds.items() if k == "first_plus_additional"] == ["TRANSCRIPT"]
    # a stray copy count on another type changes nothing
    base = compute_pricing("MIGRATION_CERTIFICATE", {"collection_mode": "By hand"})["total"]
    assert compute_pricing("MIGRATION_CERTIFICATE", {"collection_mode": "By hand", "number_of_copies": 4})["total"] == base == "2000.00"


@pytest.mark.parametrize("code", [c for c, t in REQUEST_TYPES.items() if "postal" in t])
def test_postal_charge_applies_to_every_postal_capable_type_once(code):
    by_hand = compute_pricing(code, {"collection_mode": "By hand", "year_of_completion": 2026, "grade_cards": [], "number_of_copies": 1})
    post = {"collection_mode": "By post", "delivery_destination": "India", "year_of_completion": 2026, "grade_cards": [], "number_of_copies": 1}
    india = compute_pricing(code, post)
    abroad = compute_pricing(code, {**post, "delivery_destination": "Abroad"})
    base = Decimal(by_hand["total"])
    assert Decimal(india["total"]) == base + 100 and Decimal(abroad["total"]) == base + 4500
    assert [i["code"] for i in india["items"]].count("postal") == 1


def test_non_transcript_document_charges_are_unchanged():
    assert compute_pricing("MIGRATION_CERTIFICATE", {"collection_mode": "By hand"})["total"] == "2000.00"
    assert compute_pricing("MIGRATION_CERTIFICATE", {"collection_mode": "By post", "delivery_destination": "India"})["total"] == "2100.00"
    assert compute_pricing("DUPLICATE_HALL_TICKET", {"collection_mode": "By hand"})["total"] == "500.00"
    expected = 2000 + 200 * (campus_today().year - 2020)  # 2000 + 200 x years since 2020
    assert compute_pricing("DUPLICATE_DEGREE_CERTIFICATE", {"collection_mode": "By hand", "year_of_completion": 2020})["total"] == f"{expected}.00"


def test_entered_amount_forms_have_no_postal_charge():
    for code in ("MPC_FORM", "OTHER_FORMS"):
        assert "postal" not in REQUEST_TYPES[code]
        assert compute_pricing(code, {"total_amount": "1234.50"})["total"] == "1234.50"


# ------------------------------------------------------------------ the server is authoritative (over HTTP)
def post_app(api, headers, db_session, code, usn, details=None, displayed_total=None):
    data, parts = submission(doc_type_id(db_session, code), (), fill=usn_png(usn), details=details or details_for(code, usn), srn=usn)
    if displayed_total is not None:
        data["displayed_total"] = displayed_total
    return api.post("/api/applications", headers=headers, data=data, files=parts)


def test_submission_stores_server_total_and_snapshot(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    d = details_for("TRANSCRIPT", "01FE23BCS001", number_of_copies=3, collection_mode="By post", delivery_destination="India")
    r = post_app(api, headers, db_session, "TRANSCRIPT", "01FE23BCS001", d, displayed_total="1900.00")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["fee_amount"] == "1900.00" and body["pricing_snapshot"]["total"] == "1900.00"
    assert [i["code"] for i in body["pricing_snapshot"]["items"]] == ["first_copy", "additional_copies", "postal"]


@pytest.mark.parametrize("shown", ["1.00", "0", "1800.00", "99999"])
def test_a_tampered_total_is_rejected_and_nothing_is_saved(api, db_session, shown):
    headers = register_seeded(api, "01FE23BCS001")
    d = details_for("TRANSCRIPT", "01FE23BCS001", number_of_copies=3, collection_mode="By post", delivery_destination="India")
    r = post_app(api, headers, db_session, "TRANSCRIPT", "01FE23BCS001", d, displayed_total=shown)
    assert r.status_code == 409 and "does not match" in r.json()["detail"]
    assert api.get("/api/applications", headers=headers).json() == []


def test_a_garbage_total_is_a_400(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    assert post_app(api, headers, db_session, "MIGRATION_CERTIFICATE", "01FE23BCS001", displayed_total="abc").status_code == 400


@pytest.mark.parametrize("field", ["fee_amount", "total", "pricing_snapshot", "postal_charge"])
def test_pricing_fields_in_the_details_are_rejected(api, db_session, field):
    headers = register_seeded(api, "01FE23BCS001")
    d = details_for("MIGRATION_CERTIFICATE", "01FE23BCS001", **{field: "1"})
    r = post_app(api, headers, db_session, "MIGRATION_CERTIFICATE", "01FE23BCS001", d)
    assert r.status_code == 400 and "Unexpected field" in r.json()["detail"]


def test_a_posted_total_amount_is_ignored_on_computed_forms(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    d = details_for("MIGRATION_CERTIFICATE", "01FE23BCS001", total_amount="1")
    r = post_app(api, headers, db_session, "MIGRATION_CERTIFICATE", "01FE23BCS001", d)
    assert r.status_code == 201 and r.json()["fee_amount"] == "2000.00" and "total_amount" not in r.json()["form_data"]


def test_by_post_without_a_destination_is_refused(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    d = details_for("TRANSCRIPT", "01FE23BCS001", collection_mode="By post", delivery_destination=None)
    r = post_app(api, headers, db_session, "TRANSCRIPT", "01FE23BCS001", d)
    assert r.status_code == 400 and "Delivery Destination is required" in r.json()["detail"]


@pytest.mark.parametrize("copies", [0, -2, 11, "two"])
def test_invalid_copy_counts_are_refused_on_submission(api, db_session, copies):
    headers = register_seeded(api, "01FE23BCS001")
    d = details_for("TRANSCRIPT", "01FE23BCS001", number_of_copies=copies)
    assert post_app(api, headers, db_session, "TRANSCRIPT", "01FE23BCS001", d).status_code == 400


def test_fee_preview_returns_the_same_breakdown_the_server_stores(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    d = details_for("TRANSCRIPT", "01FE23BCS001", number_of_copies=2, collection_mode="By post", delivery_destination="Abroad")
    prev = api.post("/api/fee-preview", headers=headers, json={"code": "TRANSCRIPT", "form_data": d}).json()
    assert prev["amount"] == "5800.00" and prev["pricing"]["items"][-1]["code"] == "postal" and prev["fee_verified"] is True
    stored = post_app(api, headers, db_session, "TRANSCRIPT", "01FE23BCS001", d, displayed_total=prev["amount"]).json()
    assert stored["pricing_snapshot"]["items"] == prev["pricing"]["items"]
    incomplete = api.post("/api/fee-preview", headers=headers, json={"code": "TRANSCRIPT", "form_data": {**d, "delivery_destination": None}}).json()
    assert incomplete["amount"] is None


def test_the_snapshot_is_frozen_when_prices_change_later(api, db_session, monkeypatch):
    app_id, headers = eligible_app(api, db_session, code="TRANSCRIPT", number_of_copies=2, collection_mode="By post", delivery_destination="India")
    assert get(api, headers, app_id)["fee_amount"] == "1400.00"
    monkeypatch.setitem(REQUEST_TYPES["TRANSCRIPT"], "fee", {"kind": "first_plus_additional", "first": 1, "additional": 1, "field": "number_of_copies"})
    monkeypatch.setitem(REQUEST_TYPES["MIGRATION_CERTIFICATE"], "fee", {"kind": "flat", "amount": 1})
    r = api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers).json()
    assert r["transactions"][0]["amount"] == "1400.00"
    assert r["transactions"][0]["pricing_snapshot"]["total"] == "1400.00" and r["pricing_snapshot"]["items"][0]["amount"] == "800.00"
    db_session.expire_all()
    assert db_session.get(Application, app_id).pricing_snapshot["total"] == "1400.00"
