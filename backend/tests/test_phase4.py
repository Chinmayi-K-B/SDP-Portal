"""Phase 4: postal address (domestic and international), admin-recorded postal tracking, the student's tracking view, and the
downloadable payment acknowledgement."""
import json
import subprocess
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.models import Application, Transaction
from app.services import request_forms, tracking as tracking_service
from tests.conftest import valid_details
from tests.helpers_phase1 import address, details_for, get, paid_app, under_review_app
from tests.test_admin import admin_h  # noqa: F401  (fixture)
from tests.test_eligibility import register_seeded
from tests.test_pricing import post_app

USN = "01FE23BCS001"
PIN = dict(collection_mode="By post", delivery_destination="India")


# ------------------------------------------------------------------ validation of the address itself
def check(addr, destination="India", code="MIGRATION_CERTIFICATE"):
    d = {**valid_details(code), "collection_mode": "By post", "delivery_destination": destination, "postal_address": addr}
    student = type("S", (), dict(full_name="Test", gender="F", usn=USN, program="BE", father_name="a", mother_name="b"))()
    return request_forms.validate_form_data(code, d, student=student, today=date(2026, 11, 9))


def problem(addr, destination="India"):
    with pytest.raises(HTTPException) as e:
        check(addr, destination)
    return e.value.detail


def test_a_valid_indian_address_is_normalised():
    a = check(address("India", contact_number="098765 43210", postal_code="580 031", country="india"))["postal_address"]
    assert a["country"] == "India" and a["postal_code"] == "580031" and a["contact_number"] == "+919876543210"
    assert a["line2"] == "Near the lake" and a["state"] == "Karnataka"


@pytest.mark.parametrize("pin", ["58003", "5800311", "080031", "abcdef", "58 0 03"])
def test_indian_pin_codes_are_strict(pin):
    assert "PIN code must be 6 digits" in problem(address("India", postal_code=pin))


@pytest.mark.parametrize("phone", ["12345", "5876543210", "98765", "+44 20 7946 0958x"])
def test_indian_mobile_numbers_are_strict(phone):
    assert "10-digit Indian mobile number" in problem(address("India", contact_number=phone))


@pytest.mark.parametrize("phone", ["+91 98765 43210", "9876543210", "+919876543210", "0 98765-43210"])
def test_indian_mobile_formats_people_actually_type(phone):
    assert check(address("India", contact_number=phone))["postal_address"]["contact_number"] == "+919876543210"


def test_an_international_address_with_a_uk_postcode_and_phone_is_accepted():
    a = check(address("Abroad"), destination="Abroad")["postal_address"]
    assert a["postal_code"] == "NW1 6XE" and a["country"] == "United Kingdom" and a["contact_number"] == "+44 20 7946 0958"
    assert "state" not in a or a["state"] == ""  # a state is not required outside India


@pytest.mark.parametrize("country,code,phone", [("Japan", "100-0001", "+81 3-1234-5678"), ("United States", "94105", "+1 (415) 555-0132"),
                                                 ("Germany", "10115", "+49 30 901820"), ("Ireland", "", "+353 1 234 5678"),
                                                 ("United Arab Emirates", "", "+971 4 123 4567")])
def test_other_countries_are_not_forced_into_indian_formats(country, code, phone):
    a = address("Abroad", country=country, postal_code=code, contact_number=phone)
    assert check(a, destination="Abroad")["postal_address"]["country"] == country  # incl. countries with no postal code


@pytest.mark.parametrize("patch,needle", [
    (dict(recipient_name=""), "Recipient name is required"), (dict(line1="ab"), "Address line 1"), (dict(line1="x" * 151), "Address line 1"),
    (dict(line2="x" * 151), "Address line 2"), (dict(city=""), "City is required"), (dict(country="1234"), "Country must be a country name"),
    (dict(contact_number=""), "Contact number is required"), (dict(contact_number="abc"), "valid phone number"),
    (dict(postal_code="!!!"), "Postal code may contain")])
def test_other_address_fields_are_validated(patch, needle):
    assert needle in problem(address("Abroad", **patch), "Abroad")


def test_indian_addresses_require_a_state_and_control_characters_are_refused():
    assert "State is required" in problem(address("India", state=""))
    assert "invalid characters" in problem(address("India", line1="12 MG\x00Road"))
    assert check(address("India", line1="12\n  MG   Road"))["postal_address"]["line1"] == "12 MG Road"  # whitespace is tidied


def test_unknown_address_keys_and_non_text_values_are_rejected():
    assert "unexpected field 'admin'" in problem({**address("India"), "admin": "yes"})
    assert "must be text" in problem({**address("India"), "city": 5})
    assert "enter the address" in problem("12 MG Road")


def test_the_address_country_must_agree_with_the_chosen_destination():
    assert "must be India" in problem(address("Abroad"), "India")
    assert "address is in India" in problem(address("India"), "Abroad")


def test_the_address_is_required_for_post_and_dropped_for_hand_collection():
    d = {**valid_details("MIGRATION_CERTIFICATE"), "collection_mode": "By post", "delivery_destination": "India"}
    student = type("S", (), dict(full_name="Test", gender="F", usn=USN, program="BE", father_name="a", mother_name="b"))()
    with pytest.raises(HTTPException) as e:
        request_forms.validate_form_data("MIGRATION_CERTIFICATE", d, student=student, today=date(2026, 11, 9))
    assert "Postal address is required" in e.value.detail
    by_hand = {**valid_details("MIGRATION_CERTIFICATE"), "collection_mode": "By hand", "postal_address": address("India")}
    assert "postal_address" not in request_forms.validate_form_data("MIGRATION_CERTIFICATE", by_hand, student=student, today=date(2026, 11, 9))


# ------------------------------------------------------------------ privacy: where the address is (and is not) visible
def post_app_with(api, db_session, headers, **patch):
    d = details_for("MIGRATION_CERTIFICATE", USN, **patch)
    r = post_app(api, headers, db_session, "MIGRATION_CERTIFICATE", USN, d)
    assert r.status_code == 201, r.text
    return r.json()


def test_the_address_is_stored_apart_from_form_data_and_priced_by_destination(api, db_session):
    headers = register_seeded(api, USN)
    body = post_app_with(api, db_session, headers, **PIN)
    assert body["delivery_address"]["city"] == "Hubballi" and body["requires_postal"] is True
    assert "postal_address" not in body["form_data"] and "580031" not in json.dumps(body["form_data"])
    assert body["fee_amount"] == "2100.00"  # 2000 + India postal 100
    intl = post_app_with(api, db_session, headers, collection_mode="By post", delivery_destination="Abroad")
    assert intl["delivery_address"]["country"] == "United Kingdom" and intl["fee_amount"] == "6500.00"


def test_collected_by_hand_stores_no_address(api, db_session):
    headers = register_seeded(api, USN)
    body = post_app_with(api, db_session, headers, collection_mode="By hand", postal_address=address("India"))
    assert body["delivery_address"] is None and body["requires_postal"] is False


def test_a_post_application_without_an_address_or_with_a_mismatch_is_refused(api, db_session):
    headers = register_seeded(api, USN)
    d = details_for("MIGRATION_CERTIFICATE", USN, collection_mode="By post", delivery_destination="India")
    d.pop("postal_address")
    assert post_app(api, headers, db_session, "MIGRATION_CERTIFICATE", USN, d).status_code == 400
    d["postal_address"] = address("Abroad")
    r = post_app(api, headers, db_session, "MIGRATION_CERTIFICATE", USN, d)
    assert r.status_code == 400 and "must be India" in r.json()["detail"]
    assert api.get("/api/applications", headers=headers).json() == []


def test_the_address_is_only_in_the_owners_and_admins_detail_views(api, db_session, admin_h):
    headers = register_seeded(api, USN)
    app_id = post_app_with(api, db_session, headers, **PIN)["id"]
    assert "Hubballi" not in json.dumps(api.get("/api/applications", headers=headers).json())  # the list is address-free
    assert get(api, headers, app_id)["delivery_address"]["postal_code"] == "580031"
    assert api.get(f"/api/admin/applications/{app_id}", headers=admin_h).json()["delivery_address"]["recipient_name"] == "Anita Rao"
    other = register_seeded(api, "01FE23BCS002")
    assert api.get(f"/api/applications/{app_id}", headers=other).status_code == 404
    for path in ("/api/admin/applications/pending", "/api/admin/applications"):
        r = api.get(path, headers=admin_h)
        assert "Hubballi" not in r.text and "580031" not in r.text and "9876543210" not in r.text


def test_the_address_never_appears_on_generated_documents(api, db_session, admin_h, upload_dir):
    app_id, headers = under_review_app(api, db_session, admin_h, collection_mode="By post", delivery_destination="India",
                                       postal_address=address("India", city="Quillmoor", postal_code="560099"))
    api.post(f"/api/admin/applications/{app_id}/approve", headers=admin_h)
    assert api.post(f"/api/admin/applications/{app_id}/generate-document", headers=admin_h).status_code == 200
    pdf = api.get(f"/api/applications/{app_id}/document", headers=headers)
    assert pdf.status_code == 200
    text = subprocess.run(["pdftotext", "-", "-"], input=pdf.content, capture_output=True).stdout.decode()
    assert "Quillmoor" not in text and "560099" not in text and "9876543210" not in text and "MG Road" not in text


# ------------------------------------------------------------------ tracking: admin records, student sees
def verified(api, db_session, admin_h, **patch):
    app_id, headers = under_review_app(api, db_session, admin_h, **{**PIN, **patch})
    assert api.post(f"/api/admin/applications/{app_id}/approve", headers=admin_h).json()["status"] == "VERIFIED"
    return app_id, headers


def track(api, admin_h, app_id, **body):
    payload = {"status": "DISPATCHED", "provider": "India Post", "tracking_id": "EE123456789IN", "dispatch_date": "2026-11-10",
               "remarks": "Handed over at the counter", "tracking_url": "https://www.indiapost.gov.in/track?id=EE123456789IN", **body}
    return api.put(f"/api/admin/applications/{app_id}/tracking", headers=admin_h, json=payload)


def test_before_anything_is_recorded_the_student_sees_not_dispatched(api, db_session, admin_h):
    app_id, headers = verified(api, db_session, admin_h)
    d = get(api, headers, app_id)
    assert d["requires_postal"] is True and d["tracking"] is None
    assert api.get(f"/api/admin/applications/{app_id}", headers=admin_h).json()["can_track"] is True


def test_admin_records_dispatch_and_the_student_sees_the_details_but_not_the_remarks(api, db_session, admin_h):
    app_id, headers = verified(api, db_session, admin_h)
    r = track(api, admin_h, app_id)
    assert r.status_code == 200, r.text
    mine = get(api, headers, app_id)["tracking"]
    assert (mine["status"], mine["status_label"], mine["provider"], mine["tracking_id"], mine["dispatch_date"]) == \
           ("DISPATCHED", "Dispatched", "India Post", "EE123456789IN", "2026-11-10")
    assert mine["tracking_url"].startswith("https://www.indiapost.gov.in/") and "remarks" not in mine
    assert [e["status"] for e in mine["events"]] == ["DISPATCHED"] and all({"note", "actor"}.isdisjoint(e) for e in mine["events"])
    admin = r.json()["tracking"]
    assert admin["remarks"] == "Handed over at the counter" and admin["events"][0]["actor"] == "boss@example.com" and admin["events"][0]["note"]


def test_updates_build_a_timestamped_history(api, db_session, admin_h):
    app_id, headers = verified(api, db_session, admin_h)
    track(api, admin_h, app_id, status="READY_FOR_DISPATCH", provider=None, tracking_id=None, dispatch_date=None, tracking_url=None)
    for s in ("DISPATCHED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED"):
        assert track(api, admin_h, app_id, status=s).status_code == 200, s
    t = get(api, headers, app_id)["tracking"]
    assert [e["status"] for e in t["events"]] == ["READY_FOR_DISPATCH", "DISPATCHED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert all(e["at"] for e in t["events"]) and t["status_label"] == "Delivered"


def test_editing_details_without_changing_status_adds_a_history_row_and_an_identical_save_does_not(api, db_session, admin_h):
    app_id, headers = verified(api, db_session, admin_h)
    track(api, admin_h, app_id)
    track(api, admin_h, app_id)  # identical: nothing changed
    assert len(get(api, headers, app_id)["tracking"]["events"]) == 1
    track(api, admin_h, app_id, tracking_id="EE999999999IN")
    t = get(api, headers, app_id)["tracking"]
    assert len(t["events"]) == 2 and t["tracking_id"] == "EE999999999IN"


@pytest.mark.parametrize("frm,to,ok", [
    ("DELIVERED", "IN_TRANSIT", False), ("RETURNED", "DISPATCHED", False), ("DISPATCHED", "READY_FOR_DISPATCH", False),
    ("DELIVERY_FAILED", "OUT_FOR_DELIVERY", True), ("DELIVERY_FAILED", "RETURNED", True), ("OUT_FOR_DELIVERY", "DELIVERY_FAILED", True)])
def test_status_transitions_are_guarded(api, db_session, admin_h, frm, to, ok):
    app_id, _ = verified(api, db_session, admin_h)
    order = {"DELIVERED": ["DISPATCHED", "DELIVERED"], "RETURNED": ["DISPATCHED", "RETURNED"], "DISPATCHED": ["DISPATCHED"],
             "DELIVERY_FAILED": ["DISPATCHED", "DELIVERY_FAILED"], "OUT_FOR_DELIVERY": ["DISPATCHED", "OUT_FOR_DELIVERY"]}[frm]
    for s in order:
        assert track(api, admin_h, app_id, status=s).status_code == 200
    r = track(api, admin_h, app_id, status=to)
    assert (r.status_code == 200) is ok and (ok or r.status_code == 409)


def test_dispatch_needs_provider_tracking_id_and_date(api, db_session, admin_h):
    app_id, _ = verified(api, db_session, admin_h)
    r = track(api, admin_h, app_id, provider=None, tracking_id="", dispatch_date=None)
    assert r.status_code == 422 and "provider" in r.json()["detail"] and "tracking ID" in r.json()["detail"] and "dispatch date" in r.json()["detail"]
    assert track(api, admin_h, app_id, status="NOT_DISPATCHED", provider=None, tracking_id=None, dispatch_date=None, tracking_url=None).status_code == 200
    assert track(api, admin_h, app_id, status="LOST").status_code == 422


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,hi", "http://courier.example/t", "https://user:pw@courier.example/t",
                                  "https://localhost/t", "https://127.0.0.1/t", "https://10.0.0.5/t", "https://courier/t", "ftp://courier.example/t",
                                  "https://courier.example/t u", "https://courier.example/<x>", "//courier.example/t", "https://[::1]/t",
                                  "https://courier.example:abc/t", "https://x.internal/t"])
def test_unsafe_tracking_links_are_refused(api, db_session, admin_h, url):
    app_id, _ = verified(api, db_session, admin_h)
    r = track(api, admin_h, app_id, tracking_url=url)
    assert r.status_code == 422 and "https://" in r.json()["detail"]


@pytest.mark.parametrize("url", ["https://www.indiapost.gov.in/track", "https://www.dtdc.in/tracking.asp?id=1", "https://track.aftership.com/x/y?z=1#f"])
def test_normal_courier_links_are_accepted(api, db_session, admin_h, url):
    app_id, headers = verified(api, db_session, admin_h)
    assert track(api, admin_h, app_id, tracking_url=url).status_code == 200
    assert get(api, headers, app_id)["tracking"]["tracking_url"] == url


def test_a_bad_link_already_in_the_database_is_never_shown_to_the_student(api, db_session, admin_h):
    app_id, headers = verified(api, db_session, admin_h)
    track(api, admin_h, app_id)
    db_session.expire_all()
    db_session.get(Application, app_id).tracking.tracking_url = "javascript:alert(1)"
    db_session.flush()
    assert get(api, headers, app_id)["tracking"]["tracking_url"] is None


def test_the_link_helper_directly():
    assert tracking_service.valid_tracking_url("https://a.example/x") and not tracking_service.valid_tracking_url(None)
    assert not tracking_service.valid_tracking_url("https://" + "a" * 600 + ".com")


def test_tracking_only_for_postal_applications_in_a_ready_state(api, db_session, admin_h):
    by_hand, _ = under_review_app(api, db_session, admin_h, usn="01FE23BCS001", collection_mode="By hand")
    api.post(f"/api/admin/applications/{by_hand}/approve", headers=admin_h)
    r = track(api, admin_h, by_hand)
    assert r.status_code == 409 and "not being delivered by post" in r.json()["detail"]
    early, _ = under_review_app(api, db_session, admin_h, usn="01FE23BCS003", **PIN)
    r = track(api, admin_h, early)
    assert r.status_code == 409 and "document is ready" in r.json()["detail"]
    assert track(api, admin_h, 999999).status_code == 404


def test_tracking_is_admin_only_and_students_only_see_their_own(api, db_session, admin_h):
    app_id, headers = verified(api, db_session, admin_h)
    payload = {"status": "DISPATCHED", "provider": "P", "tracking_id": "T", "dispatch_date": "2026-11-10"}
    assert api.put(f"/api/admin/applications/{app_id}/tracking", headers=headers, json=payload).status_code == 403
    assert api.put(f"/api/admin/applications/{app_id}/tracking", json=payload).status_code == 401
    track(api, admin_h, app_id)
    other = register_seeded(api, "01FE23BCS002")
    assert api.get(f"/api/applications/{app_id}", headers=other).status_code == 404


def test_there_is_no_automatic_courier_update(api, db_session, admin_h):
    """Nothing changes the delivery status except an administrator's saved entry."""
    app_id, headers = verified(api, db_session, admin_h)
    track(api, admin_h, app_id)
    for _ in range(3):
        get(api, headers, app_id)
    assert [e["status"] for e in get(api, headers, app_id)["tracking"]["events"]] == ["DISPATCHED"]


# ------------------------------------------------------------------ payment acknowledgement
def pdf_text(content: bytes) -> str:
    return subprocess.run(["pdftotext", "-layout", "-", "-"], input=content, capture_output=True, check=True).stdout.decode()


def ack(api, headers, app_id, admin=False):
    return api.get(f"/api/{'admin/' if admin else ''}applications/{app_id}/payment-acknowledgement", headers=headers)


def test_there_is_no_acknowledgement_before_a_confirmed_payment(api, db_session):
    from tests.helpers_phase1 import eligible_app
    app_id, headers = eligible_app(api, db_session)
    assert ack(api, headers, app_id).status_code == 409
    assert get(api, headers, app_id)["payment_acknowledgement_available"] is False
    api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers)  # pending is not paid
    assert ack(api, headers, app_id).status_code == 409
    api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "failure"})
    assert ack(api, headers, app_id).status_code == 409


def test_acknowledgement_contains_the_stored_payment_facts(api, db_session):
    app_id, headers = paid_app(api, db_session, code="TRANSCRIPT", number_of_copies=3, collection_mode="By post", delivery_destination="India")
    d = get(api, headers, app_id)
    t = d["transactions"][0]
    r = ack(api, headers, app_id)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF-")
    assert "attachment" in r.headers["content-disposition"] and r.headers["cache-control"] == "private, no-store"
    text = pdf_text(r.content)
    for needle in ("KLE Technological University", "PAYMENT ACKNOWLEDGEMENT", d["form_data"]["student_name"], USN, f"#{app_id}", "Transcript",
                   t["transaction_ref"], "Paid (confirmed)", "India", "Transcript copies", "3", "Document charge", "Rs. 1,800.00",
                   "Postal charge", "Rs. 100.00", "Total paid", "Rs. 1,900.00", "SANDBOX / TEST PAYMENT", "ACK-"):
        assert needle in text, needle
    assert "not a tax invoice" in text and "not an official university receipt" in text
    assert d["payment_acknowledgement_available"] is True
    from app.services.acknowledgement import IST
    assert t["completed_at"] and d["submitted_at"]


def test_the_acknowledgement_uses_the_recorded_amount_not_a_recalculation(api, db_session, monkeypatch):
    from app.core.request_types import REQUEST_TYPES
    app_id, headers = paid_app(api, db_session)
    monkeypatch.setitem(REQUEST_TYPES["MIGRATION_CERTIFICATE"], "fee", {"kind": "flat", "amount": 1})
    assert "Rs. 2,000.00" in pdf_text(ack(api, headers, app_id).content)


def test_a_snapshot_that_disagrees_with_the_recorded_amount_is_not_used(api, db_session):
    app_id, headers = paid_app(api, db_session)
    db_session.expire_all()
    txn = db_session.scalar(select(Transaction).where(Transaction.application_id == app_id))
    txn.pricing_snapshot = {**txn.pricing_snapshot, "total": "1.00", "document_charge": "1.00"}
    db_session.flush()
    text = pdf_text(ack(api, headers, app_id).content)
    assert "Total paid" in text and "Rs. 2,000.00" in text and "Document charge" not in text and "Rs. 1.00" not in text


def test_a_legacy_payment_without_a_snapshot_still_gets_an_honest_total_only_acknowledgement(api, db_session):
    app_id, headers = paid_app(api, db_session)
    db_session.expire_all()
    txn = db_session.scalar(select(Transaction).where(Transaction.application_id == app_id))
    txn.pricing_snapshot, txn.transaction_ref = None, None
    db_session.flush()
    text = pdf_text(ack(api, headers, app_id).content)
    assert f"TXN-{txn.id}" in text and "Total paid" in text and "Document charge" not in text


def test_repeated_downloads_are_identical_and_create_no_payment(api, db_session):
    app_id, headers = paid_app(api, db_session)
    before = db_session.scalar(select(func.count()).select_from(Transaction))
    texts = []
    for _ in range(3):
        r = ack(api, headers, app_id)
        assert r.status_code == 200
        texts.append("\n".join(l for l in pdf_text(r.content).splitlines() if "Date" not in l))
    assert texts[0] == texts[1] == texts[2]
    db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(Transaction)) == before
    assert [t["payment_status"] for t in get(api, headers, app_id)["transactions"]] == ["SUCCESS"]
    assert api.get(f"/api/applications/{app_id}", headers=headers).json()["status"] == "PAYMENT_COMPLETED"


def test_only_the_owner_or_an_admin_can_download_it(api, db_session, admin_h):
    app_id, headers = paid_app(api, db_session)
    other = register_seeded(api, "01FE23BCS002")
    assert ack(api, other, app_id).status_code == 404
    assert api.get(f"/api/applications/{app_id}/payment-acknowledgement").status_code == 401
    assert ack(api, headers, app_id, admin=True).status_code == 403
    assert ack(api, admin_h, app_id, admin=True).status_code == 200
    assert api.get("/api/admin/applications/999999/payment-acknowledgement", headers=admin_h).status_code == 404


def test_hand_collected_applications_say_so_and_carry_no_postal_line(api, db_session):
    app_id, headers = paid_app(api, db_session, collection_mode="By hand")
    text = pdf_text(ack(api, headers, app_id).content)
    assert "Collected by hand" in text and "Postal charge" not in text and "Rs. 2,000.00" in text


def test_a_real_payment_is_not_labelled_sandbox(api, db_session):
    app_id, headers = paid_app(api, db_session)
    db_session.expire_all()
    db_session.scalar(select(Transaction).where(Transaction.application_id == app_id)).is_sandbox = False
    db_session.flush()
    assert "SANDBOX" not in pdf_text(ack(api, headers, app_id).content)


def test_the_acknowledgement_never_contains_the_postal_address(api, db_session):
    app_id, headers = paid_app(api, db_session, **PIN)
    text = pdf_text(ack(api, headers, app_id).content)
    assert "Hubballi" not in text and "580031" not in text and "9876543210" not in text and "India" in text
