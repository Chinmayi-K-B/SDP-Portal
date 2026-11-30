"""The three ML models know only 4 of the 11 request types; the admin dashboard must never 5xx because of the other 7."""
from datetime import timedelta
from decimal import Decimal

import pytest

from app.core.request_types import REQUEST_TYPES
from app.core.statuses import ApplicationStatus as S
from app.services import admin_insights as insights
from tests.test_admin import ENDPOINTS, NOW, admin_h, items, make_app, student  # noqa: F401

LEGACY = ["TRANSCRIPT", "MIGRATION_CERTIFICATE", "DUPLICATE_GRADE_CARD", "PROVISIONAL_DEGREE_CERTIFICATE"]
NEW = [c for c in REQUEST_TYPES if c not in LEGACY]
T = NOW - timedelta(hours=1)


def paid_app(db, student, code, amount, fee):
    app = make_app(db, student, code=code, txns=[("SUCCESS", amount, T)])
    app.fee_amount = Decimal(fee)
    db.flush()
    return app


def test_the_seven_new_types_are_not_ml_supported():
    assert {c for c in REQUEST_TYPES if insights.ml_supported(c)} == set(LEGACY) and len(NEW) == 7


def test_every_admin_endpoint_is_200_with_an_application_of_every_type(api, admin_h, db_session, student):
    for code in REQUEST_TYPES:
        paid_app(db_session, student, code, "100.00", "100.00")
    for path in ENDPOINTS:
        r = api.get(path, headers=admin_h)
        assert r.status_code == 200, (path, r.text[:300])
    assert api.get("/api/admin/transactions/anomalies?include_normal=true", headers=admin_h).status_code == 200
    assert api.get("/api/admin/applications/pending?sort=risk", headers=admin_h).status_code == 200


@pytest.mark.parametrize("code", NEW)
def test_new_types_are_unscored_with_the_documented_note_and_no_tat(api, admin_h, db_session, student, code):
    app = paid_app(db_session, student, code, "100.00", "100.00")
    item = items(api, admin_h, "/api/admin/applications/pending")[app.id]
    assert item["risk"] is None and item["risk_note"] == "Not scored: the risk model was not trained on this document type."
    assert item["expected_tat_hours"] is None


def test_legacy_types_are_still_scored(api, admin_h, db_session, student):
    app = paid_app(db_session, student, "TRANSCRIPT", "200.00", "200.00")
    item = items(api, admin_h, "/api/admin/applications/pending")[app.id]
    assert item["risk"] is not None and item["expected_tat_hours"] is not None


@pytest.mark.parametrize("code,fee", [("TRANSCRIPT", "200.00"), ("MIGRATION_CERTIFICATE", "2000.00"), ("DUPLICATE_GRADE_CARD", "700.00"),
                                      ("PROVISIONAL_DEGREE_CERTIFICATE", "600.00")])
def test_paying_exactly_the_expected_fee_on_a_legacy_type_is_not_flagged(api, admin_h, db_session, student, code, fee):
    """Mutation target (vi): without normalising the amount, every real fee (2000, 600, ...) would look anomalous to the model."""
    app = paid_app(db_session, student, code, fee, fee)
    rows = items(api, admin_h, "/api/admin/transactions/anomalies?include_normal=true")
    row = next(r for r in rows.values() if r["application_id"] == app.id)
    assert row["rule_flags"] == [] and row["is_anomaly"] is False


@pytest.mark.parametrize("code", LEGACY + NEW)
def test_paying_the_wrong_amount_is_flagged_by_the_rule(api, admin_h, db_session, student, code):
    if REQUEST_TYPES[code]["fee"]["kind"] == "entered":
        pytest.skip("no expected amount exists for an amount the student typed")
    app = paid_app(db_session, student, code, "123.00", "500.00")
    row = next(r for r in items(api, admin_h, "/api/admin/transactions/anomalies").values() if r["application_id"] == app.id)
    assert "AMOUNT_MISMATCH" in row["rule_flags"] and row["is_anomaly"] is True


@pytest.mark.parametrize("code", ["MPC_FORM", "OTHER_FORMS"])
def test_entered_amounts_have_no_amount_rule(api, admin_h, db_session, student, code):
    app = paid_app(db_session, student, code, "123.00", "123.00")
    row = next(r for r in items(api, admin_h, "/api/admin/transactions/anomalies?include_normal=true").values() if r["application_id"] == app.id)
    assert row["rule_flags"] == [] and row["model_flagged"] is None


def test_unsupported_types_skip_the_model_but_keep_the_rule(api, admin_h, db_session, student):
    app = paid_app(db_session, student, "DUPLICATE_DEGREE_CERTIFICATE", "2000.00", "2000.00")
    row = next(r for r in items(api, admin_h, "/api/admin/transactions/anomalies?include_normal=true").values() if r["application_id"] == app.id)
    assert row["model_flagged"] is None and row["anomaly_score"] is None and row["is_anomaly"] is False


def test_dashboard_states_the_four_of_eleven_coverage(api, admin_h):
    assert "4 of the 11" in api.get("/api/admin/overview", headers=admin_h).json()["ml_coverage"]
    assert "4 of the 11" in api.get("/api/admin/transactions/anomalies", headers=admin_h).json()["note"]


def test_overview_counts_all_eleven_types_with_names(api, admin_h, db_session, student):
    for code in NEW:
        paid_app(db_session, student, code, "1.00", "1.00")
    by = {d["code"]: d for d in api.get("/api/admin/overview", headers=admin_h).json()["by_document_type"]}
    assert all(c in by and by[c]["name"] for c in NEW)
