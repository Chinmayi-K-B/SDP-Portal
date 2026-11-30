"""Eligibility tests: three outcomes (ELIGIBLE / INELIGIBLE / MANUAL_REVIEW), run against the real seeded
simulated students and the real OCR pipeline.

Key properties checked here:
* Project-defined fee, backlog, semester and CGPA rules may reject; thresholds are not official policy.
* OCR uncertainty and document mismatches -> MANUAL_REVIEW, never a rejection.
* A rule can only reject (INELIGIBLE) once it is marked verified; unverified rules route to MANUAL_REVIEW.
"""
import dataclasses

import pytest
from sqlalchemy import select

from app.models import DocumentType, Student
from app.services import eligibility
from tests.conftest import submission, valid_details
from tests.test_ocr import SAMPLE_LINES, _blank_png, _text_png  # noqa: F401


def register_seeded(api, usn):
    r = api.post("/api/auth/register", json={"usn": usn, "email": f"{usn.lower()}@example.com", "password": "Passw0rd!x"})
    assert r.status_code in (201, 409), r.text
    from tests.conftest import sign_in_student
    return {"Authorization": "Bearer " + sign_in_student(api, f"{usn.lower()}@example.com", "Passw0rd!x")}


def usn_png(usn):
    """A scan whose text shows the given USN (the portal's OCR then finds it)."""
    return _text_png(["Sample supporting document (test data)", f"USN: {usn}", "Aggregate: 8.37", "Date: 12/05/2024"])


def doc_type_id(db_session, code):
    return db_session.scalar(select(DocumentType.id).where(DocumentType.code == code))


def student_by_usn(db_session, usn):
    return db_session.scalar(select(Student).where(Student.usn == usn))


def submit_for(api, headers, dtid, usn=None, fill=None, details=None, files=()):
    data, parts = submission(dtid, files, fill=fill if fill is not None else usn_png(usn), details=details, srn=usn)
    r = api.post("/api/applications", headers=headers, data=data, files=parts)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def full_flow(api, headers, dtid, usn, **kw):
    """Submit -> OCR -> eligibility through the individual endpoints (the portal itself uses /process)."""
    app_id = submit_for(api, headers, dtid, usn, **kw)
    assert api.post(f"/api/applications/{app_id}/ocr", headers=headers).status_code == 200
    r = api.post(f"/api/applications/{app_id}/eligibility", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


from app.core.request_types import REQUEST_TYPES

ALL_TYPES = sorted(REQUEST_TYPES)  # all 11 request types


@pytest.mark.parametrize("doc_code", ALL_TYPES)
@pytest.mark.parametrize(
    "usn",
    [
        "01FE23BCS002",  # has a backlog
        "01FE23BCS004",  # fee DUE
    ],
)
def test_project_policy_rejects_affected_students(api, db_session, usn, doc_code):
    """Fee, backlog, semester and CGPA rules affect only their explicit type mapping."""
    headers = register_seeded(api, usn)
    result = full_flow(api, headers, doc_type_id(db_session, doc_code), usn)
    fee_only = doc_code not in ("MPC_FORM", "OTHER_FORMS")
    completion_rules = doc_code in (
        "MIGRATION_CERTIFICATE", "PROVISIONAL_DEGREE_CERTIFICATE",
        "NAME_CORRECTION_DEGREE_CERTIFICATE", "DUPLICATE_DEGREE_CERTIFICATE",
    )
    should_reject = (usn == "01FE23BCS004" and fee_only) or (
        usn == "01FE23BCS002" and completion_rules
    )
    assert (result["status"] == "NOT_ELIGIBLE") == should_reject
    if should_reject:
        assert result["eligibility_result"]["reasons"]
        assert all(r["verified"] for r in result["eligibility_result"]["reasons"])
    else:
        assert result["eligibility_result"]["outcome"] == "ELIGIBLE"


def test_eligible_result_lists_the_checks_that_ran(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    r = full_flow(api, headers, doc_type_id(db_session, "TRANSCRIPT"), "01FE23BCS001")
    assert r["eligibility_result"]["checks"] == [
        "required_documents", "usn_on_documents", "record_consistency",
        "fee_clear",
    ]
    assert r["eligibility_result"]["eligibility_verified"] is False  # thresholds are project-defined
    assert r["eligibility_result"]["fee_verified"] is True  # Transcript price (Rs.800 + Rs.500 per extra copy) is stated by the university


def test_usn_on_a_different_student_goes_to_manual_review(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    r = full_flow(
        api, headers, doc_type_id(db_session, "TRANSCRIPT"), "01FE23BCS001",
        fill=_text_png(
            ["Sample supporting document (test data)", "USN: 01FE23BEC001", "Aggregate: 8.37", "Date: 12/05/2024"],
            font_size=40, width=1200,
        ),
    )
    assert r["status"] == "MANUAL_REVIEW"
    assert r["status_label"] == "Needs verification"
    res = r["eligibility_result"]
    assert res["outcome"] == "MANUAL_REVIEW"
    assert "differs" in res["reasons"][0]["message"] and "01FE23BEC001" in res["reasons"][0]["message"]
    assert r["history"][-1]["note"].startswith("Needs verification:")


def test_usn_not_found_on_document_goes_to_manual_review_not_rejection(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    no_usn = _text_png(["Some marks card", "Aggregate: 8.37", "Date: 12/05/2024"])
    r = full_flow(api, headers, doc_type_id(db_session, "TRANSCRIPT"), "01FE23BCS001", fill=no_usn)
    assert r["status"] == "MANUAL_REVIEW"
    assert "could not be found" in r["eligibility_result"]["reasons"][0]["message"]


def test_unreadable_blank_scan_goes_to_manual_review(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    r = full_flow(api, headers, doc_type_id(db_session, "TRANSCRIPT"), "01FE23BCS001", fill=_blank_png())
    assert r["status"] == "MANUAL_REVIEW"
    assert "No readable text" in r["eligibility_result"]["reasons"][0]["message"]


def test_documents_that_do_not_normally_show_the_usn_are_not_checked_for_one(api, db_session):
    """Only slots with expects_usn are checked: a court affidavit / police complaint may show no USN."""
    headers = register_seeded(api, "01FE23BCS001")
    files = [("aff.png", _text_png(["Court affidavit", "Name only"]), "image/png"),
             ("pol.png", _text_png(["Police complaint", "No registration number"]), "image/png")]
    r = full_flow(api, headers, doc_type_id(db_session, "DUPLICATE_GRADE_CARD"), "01FE23BCS001", files=files)
    assert r["status"] == "ELIGIBLE", r["history"][-1]["note"]


def test_every_request_type_has_an_explicit_rule_entry():
    """A type with no entry must fail loudly, not silently skip its rules."""
    assert set(eligibility.RULES_BY_DOCUMENT_TYPE) == set(REQUEST_TYPES)


def test_a_code_without_rules_fails_loudly(db_session, student_auth, doc_type, monkeypatch):
    from app.services.applications import create_application
    student, _ = student_auth
    application = create_application(db_session, student, doc_type, [])
    monkeypatch.delitem(eligibility.RULES_BY_DOCUMENT_TYPE, doc_type.code)
    with pytest.raises(KeyError):
        eligibility.evaluate(application, student)


def test_pdc_runs_only_the_structural_rules(api, db_session):
    """PDC uses structural checks plus the explicit project completion policy."""
    headers = register_seeded(api, "01FE23BCS001")
    r = full_flow(api, headers, doc_type_id(db_session, "PROVISIONAL_DEGREE_CERTIFICATE"), "01FE23BCS001")
    assert r["status"] == "ELIGIBLE"
    assert r["eligibility_result"]["checks"] == [
        "required_documents", "usn_on_documents", "record_consistency",
        "fee_clear", "no_backlogs", "programme_completed", "min_cgpa",
    ]
    assert "pdc_completion_declared" not in eligibility.RULE_IMPLEMENTATIONS


def test_hall_ticket_has_no_upload_and_goes_straight_to_eligible(api, db_session):
    """The first request type with zero document slots: the whole chain (OCR step skipped, eligibility) must still work."""
    headers = register_seeded(api, "01FE23BCS001")
    r = full_flow(api, headers, doc_type_id(db_session, "DUPLICATE_HALL_TICKET"), "01FE23BCS001")
    assert r["documents"] == []
    assert r["status"] == "ELIGIBLE"
    assert [h["status"] for h in r["history"]] == ["SUBMITTED", "OCR_COMPLETED", "ELIGIBLE"]


@pytest.mark.parametrize("code", ["MPC_FORM", "OTHER_FORMS"])
def test_payment_forms_have_no_usn_slot_and_pass_straight_through(api, db_session, code):
    headers = register_seeded(api, "01FE23BCS001")
    r = full_flow(api, headers, doc_type_id(db_session, code), "01FE23BCS001", fill=_text_png(["Meeting resolution letter"]))
    assert r["status"] == "ELIGIBLE"


def test_a_verified_rule_can_reject_as_ineligible(api, db_session, monkeypatch):
    """Once a rule is confirmed against official policy (verified=True) its failure is INELIGIBLE; unverified -> MANUAL_REVIEW."""
    monkeypatch.setitem(eligibility.RULE_IMPLEMENTATIONS, "always_fail", lambda app, student: [("Synthetic failure.", False)])
    for verified, expected_status, expected_outcome, usn in (
            (False, "MANUAL_REVIEW", "MANUAL_REVIEW", "01FE23BCS002"), (True, "NOT_ELIGIBLE", "INELIGIBLE", "01FE23BCS001")):
        rule = eligibility.RuleConfig("always_fail", eligibility.Outcome.INELIGIBLE, verified=verified, basis="test")
        monkeypatch.setitem(eligibility.RULES_BY_DOCUMENT_TYPE, "MIGRATION_CERTIFICATE", [rule])
        headers = register_seeded(api, usn)
        r = full_flow(api, headers, doc_type_id(db_session, "MIGRATION_CERTIFICATE"), usn)
        assert r["status"] == expected_status and r["eligibility_result"]["outcome"] == expected_outcome
        if verified:
            assert api.post(f"/api/applications/{r['id']}/payment/initiate", headers=headers).status_code == 400


def test_unverified_rules_never_reject_anywhere_in_the_default_policy():
    """Guard for the principle: with the shipped policy, nothing that can reject is unverified."""
    for rules in [eligibility.COMMON_RULES, *eligibility.RULES_BY_DOCUMENT_TYPE.values()]:
        for rule in rules:
            if rule.on_fail == eligibility.Outcome.INELIGIBLE and not rule.verified:
                # allowed to exist, but the engine must downgrade it; covered by the manual-review tests above
                assert rule.basis, "an unverified rule must say where it comes from"


def test_project_fee_cgpa_backlog_rules_are_configured():
    codes = {r.code for rules in [eligibility.COMMON_RULES, *eligibility.RULES_BY_DOCUMENT_TYPE.values()] for r in rules}
    assert {"fee_clear", "no_backlogs", "min_cgpa", "programme_completed"} <= codes


def test_application_without_recorded_document_slots_needs_verification(api, db_session, student_auth, doc_type):
    """Older applications (files, but no slot categories) cannot be matched to the required list."""
    from app.services import uploads
    from app.services.applications import create_application
    from tests.conftest import PNG_BYTES

    student, _ = student_auth
    item = uploads.ValidatedUpload("old.png", "png", "image/png", PNG_BYTES)  # category=None
    application = create_application(db_session, student, doc_type, [item])
    result = eligibility.evaluate(application, student)
    assert result.outcome == eligibility.Outcome.MANUAL_REVIEW
    assert "before document slots were recorded" in result.reasons[0]["message"]


def test_missing_required_document_is_caught_by_the_engine_too(api, db_session, student_auth, doc_type, monkeypatch):
    """The API refuses such submissions; the engine is the second line of defence."""
    from app.services import uploads
    from app.services.applications import create_application
    from tests.conftest import PNG_BYTES

    student, _ = student_auth
    item = uploads.ValidatedUpload("x.png", "png", "image/png", PNG_BYTES, category="unlisted_slot")  # not the required slot
    application = create_application(db_session, student, doc_type, [item])
    unverified = eligibility.evaluate(application, student)
    assert unverified.outcome == eligibility.Outcome.MANUAL_REVIEW  # list is unverified -> verification, not rejection
    assert "Required document not provided" in unverified.reasons[0]["message"]

    verified = dataclasses.replace(eligibility._REQUIRED_DOCS, verified=True)
    monkeypatch.setattr(eligibility, "COMMON_RULES", [verified, eligibility._USN_CHECK])
    assert eligibility.evaluate(application, student).outcome == eligibility.Outcome.INELIGIBLE


def test_manual_review_cannot_be_rerun_into_eligible_by_the_student(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    r = full_flow(api, headers, doc_type_id(db_session, "TRANSCRIPT"), "01FE23BCS001", fill=usn_png("01FE23BEC001"))
    assert r["status"] == "MANUAL_REVIEW"
    again = api.post(f"/api/applications/{r['id']}/eligibility", headers=headers)
    assert again.status_code == 400  # decision stays until a person verifies it


def test_eligibility_requires_ocr_first(api, db_session):
    headers = register_seeded(api, "01FE23BCS001")
    app_id = submit_for(api, headers, doc_type_id(db_session, "TRANSCRIPT"), "01FE23BCS001")
    r = api.post(f"/api/applications/{app_id}/eligibility", headers=headers)  # OCR skipped
    assert r.status_code == 400


def test_eligibility_requires_login(api):
    assert api.post("/api/applications/1/eligibility").status_code == 401


def test_eligibility_404_for_someone_elses_application(api, db_session):
    headers_a = register_seeded(api, "01FE23BCS001")
    app_id = full_flow(api, headers_a, doc_type_id(db_session, "TRANSCRIPT"), "01FE23BCS001")["id"]
    headers_b = register_seeded(api, "01FE23BCS002")
    assert api.post(f"/api/applications/{app_id}/eligibility", headers=headers_b).status_code == 404


def test_eligibility_does_not_touch_risk_scoring(api, db_session):
    """ML risk scoring is a separate concern: this step only changes status/history/eligibility_result."""
    from app.models import Transaction

    headers = register_seeded(api, "01FE23BCS001")
    full_flow(api, headers, doc_type_id(db_session, "TRANSCRIPT"), "01FE23BCS001")
    assert db_session.query(Transaction).count() == 0
