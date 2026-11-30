"""Shared helpers for the Phase 1 tests: drive a real application through submit -> OCR -> eligibility -> payment -> review."""
from tests.conftest import valid_details
from tests.test_eligibility import doc_type_id, register_seeded, submit_for


def address(where="India", **patch):
    base = {"India": {"recipient_name": "Anita Rao", "line1": "12 MG Road", "line2": "Near the lake", "city": "Hubballi", "state": "Karnataka",
                      "postal_code": "580031", "country": "India", "contact_number": "9876543210"},
            "Abroad": {"recipient_name": "Anita Rao", "line1": "221B Baker Street", "city": "London", "state": "", "postal_code": "NW1 6XE",
                       "country": "United Kingdom", "contact_number": "+44 20 7946 0958"}}[where]
    return {**base, **patch}


def details_for(code, usn, **patch):
    d = valid_details(code, srn=usn)
    d.update(patch)
    if d.get("collection_mode") == "By post" and "postal_address" not in d:
        d["postal_address"] = address("Abroad" if d.get("delivery_destination") == "Abroad" else "India")
    return {k: v for k, v in d.items() if v is not None}


def eligible_app(api, db_session, usn="01FE23BCS001", code="MIGRATION_CERTIFICATE", **patch):
    headers = register_seeded(api, usn)
    app_id = submit_for(api, headers, doc_type_id(db_session, code), usn, details=details_for(code, usn, **patch))
    assert api.post(f"/api/applications/{app_id}/ocr", headers=headers).status_code == 200
    r = api.post(f"/api/applications/{app_id}/eligibility", headers=headers)
    assert r.json()["status"] == "ELIGIBLE", r.json()
    return app_id, headers


def paid_app(api, db_session, usn="01FE23BCS001", code="MIGRATION_CERTIFICATE", **patch):
    app_id, headers = eligible_app(api, db_session, usn, code, **patch)
    assert api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers).status_code == 200
    r = api.post(f"/api/applications/{app_id}/payment/complete", headers=headers, json={"outcome": "success"})
    assert r.status_code == 200 and r.json()["status"] == "PAYMENT_COMPLETED", r.text
    return app_id, headers


def under_review_app(api, db_session, admin_h, usn="01FE23BCS001", code="MIGRATION_CERTIFICATE", **patch):
    app_id, headers = paid_app(api, db_session, usn, code, **patch)
    r = api.post(f"/api/admin/applications/{app_id}/start-review", headers=admin_h)
    assert r.status_code == 200 and r.json()["status"] == "UNDER_REVIEW", r.text
    return app_id, headers


def get(api, headers, app_id):
    r = api.get(f"/api/applications/{app_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()
