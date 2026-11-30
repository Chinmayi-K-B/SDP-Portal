"""Phase 6.1 admin backend. Rows are built directly with hand-chosen timestamps so every model input can be checked
against a value calculated by hand; model outputs are compared with direct calls to the ml/ functions.
Assertions are by id or by delta, so other rows already in the database do not matter."""
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.statuses import ApplicationStatus as S
from app.db.create_admin import create_admin
from app.models import Application, ApplicationStatusHistory, DocumentType, OcrResult, Transaction, UploadedDocument
from app.services import admin_insights as insights
from app.services import ml_services
from tests.conftest import PASSWORD

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # project root, for `ml`

NOW = datetime.now(timezone.utc).replace(microsecond=0)
ENDPOINTS = ["/api/admin/overview", "/api/admin/applications/pending", "/api/admin/applications/flagged",
             "/api/admin/transactions/anomalies", "/api/admin/forecast"]
CSE = "Computer Science and Engineering"


def make_app(db, student, status=S.PAYMENT_COMPLETED.value, code="TRANSCRIPT", submitted_at=None, txns=(), history=(),
             n_docs=1, ocr_cgpas=None, ocr_failed=False):
    """txns = (payment_status, amount, time); history = (status, time)."""
    dt = db.scalar(select(DocumentType).where(DocumentType.code == code))
    app = Application(student_id=student.id, document_type_id=dt.id, status=status, submitted_at=submitted_at or NOW - timedelta(hours=2))
    db.add(app)
    db.flush()
    for i in range(n_docs):
        doc = UploadedDocument(application_id=app.id, original_filename=f"f{i}.png", stored_path=f"t/{app.id}/{i}.png",
                               content_type="image/png", size_bytes=10)
        db.add(doc)
        db.flush()
        if ocr_failed:
            db.add(OcrResult(uploaded_document_id=doc.id, status="FAILED", error_message="test"))
        elif ocr_cgpas is not None and i == 0:
            db.add(OcrResult(uploaded_document_id=doc.id, status="SUCCESS", extracted_fields={"detected_cgpa_like_numbers": ocr_cgpas}))
    for ps, amount, ts in txns:
        db.add(Transaction(application_id=app.id, amount=Decimal(amount), payment_status=ps, transacted_at=ts))
    for st, ts in history:
        db.add(ApplicationStatusHistory(application_id=app.id, status=st, changed_at=ts))
    db.flush()
    db.expire_all()
    return app


@pytest.fixture
def admin_h(api, db_session):
    create_admin("boss@example.com", PASSWORD, db=db_session)
    token = api.post("/api/auth/login", json={"email": "boss@example.com", "password": PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def student(make_student, db_session):
    s = make_student()
    s.cgpa, s.backlog_count = Decimal("7.45"), 1
    db_session.flush()
    return s


def items(api, admin_h, path, key="items"):
    r = api.get(path, headers=admin_h)
    assert r.status_code == 200, r.text
    return {i.get("id", i.get("transaction_id")): i for i in r.json()[key]}


# ------------------------------------------------------------------ access control
@pytest.mark.parametrize("path", ENDPOINTS)
def test_student_is_refused_on_every_admin_endpoint(api, student_auth, path):
    _, headers = student_auth
    assert api.get(path, headers=headers).status_code == 403


@pytest.mark.parametrize("path", ENDPOINTS)
def test_anonymous_and_bad_tokens_are_401(api, path):
    assert api.get(path).status_code == 401
    assert api.get(path, headers={"Authorization": "Bearer not-a-real-token"}).status_code == 401


@pytest.mark.parametrize("path", ENDPOINTS)
def test_admin_can_reach_every_endpoint(api, admin_h, path):
    assert api.get(path, headers=admin_h).status_code == 200


def test_create_admin_rules(db_session, api):
    assert create_admin("A@Example.com", PASSWORD, db=db_session) == "created"
    assert create_admin("a@example.com", "another-pass-1", db=db_session).startswith("updated")
    assert api.post("/api/auth/login", json={"email": "a@example.com", "password": PASSWORD}).status_code == 401
    assert api.post("/api/auth/login", json={"email": "a@example.com", "password": "another-pass-1"}).status_code == 200
    with pytest.raises(ValueError, match="at least 8"):
        create_admin("b@example.com", "short", db=db_session)
    with pytest.raises(ValueError, match="valid email"):
        create_admin("not-an-email", PASSWORD, db=db_session)


def test_create_admin_never_converts_a_student(student_auth, db_session):
    email = "student@example.com"  # the address student_auth registered
    with pytest.raises(ValueError, match="student account"):
        create_admin(email, PASSWORD, db=db_session)


# ------------------------------------------------------------------ the work queue
def test_eligibility_reasons_keep_their_object_shape_for_the_frontend(api, admin_h, db_session, student):
    """The dashboard renders reason.message, so each reason must stay an object with a message (a string would crash nothing, an
    unexpected shape would). Pinned here because the frontend once assumed plain strings."""
    app = make_app(db_session, student, status=S.MANUAL_REVIEW.value)
    app.eligibility_result = {"outcome": "MANUAL_REVIEW", "reasons": [{"code": "USN_MISMATCH", "message": "USN differs", "outcome": "MANUAL_REVIEW", "verified": True}]}
    db_session.flush()
    reasons = items(api, admin_h, "/api/admin/applications/pending")[app.id]["eligibility"]["reasons"]
    assert reasons == [{"code": "USN_MISMATCH", "message": "USN differs", "outcome": "MANUAL_REVIEW", "verified": True}]
    assert items(api, admin_h, "/api/admin/applications/pending")[app.id]["eligibility"]["outcome"] == "MANUAL_REVIEW"


def test_queue_contains_only_applications_still_needing_the_admin(api, admin_h, db_session, student):
    made = {s: make_app(db_session, student, status=s.value).id for s in S}
    queued = items(api, admin_h, "/api/admin/applications/pending")
    expected = {made[S.PAYMENT_COMPLETED], made[S.UNDER_REVIEW], made[S.MANUAL_REVIEW], made[S.VERIFIED]}
    assert expected <= set(queued)
    assert not (set(made.values()) - expected) & set(queued)  # nothing else I created appears


def test_risk_is_not_scored_outside_the_models_population(api, admin_h, db_session, student):
    mr = make_app(db_session, student, status=S.MANUAL_REVIEW.value)
    item = items(api, admin_h, "/api/admin/applications/pending")[mr.id]
    assert item["risk"] is None and "Not scored" in item["risk_note"]
    assert item["queue_reason"] == "Eligibility needs verification"


def test_risk_score_equals_a_direct_model_call_and_mismatch_is_flagged(api, admin_h, db_session, student):
    bad = make_app(db_session, student, n_docs=2, ocr_cgpas=["9.20"])  # card says 9.20, record says 7.45
    good = make_app(db_session, student, n_docs=2, ocr_cgpas=["7.45"])
    q = items(api, admin_h, "/api/admin/applications/pending")
    assert q[bad.id]["risk"]["manual_review_probability"] == pytest.approx(
        ml_services.score_manual_review_risk(**direct_inputs(7.45, 1, 0, 2, 9.20, student.semester))["manual_review_probability"], abs=1e-4)
    assert q[bad.id]["risk"]["flagged_for_review"] is True
    assert q[good.id]["risk"]["flagged_for_review"] is False
    assert q[bad.id]["risk"]["manual_review_probability"] > q[good.id]["risk"]["manual_review_probability"]
    assert set(q[bad.id]["inputs_defaulted"]) >= {"is_alumni", "past_fee_delays_12m"}  # honest about schema gaps


def direct_inputs(cgpa, backlogs, prior_apps, docs, ocr, semester):
    return dict(document_type="TRANSCRIPT", department=CSE, semester=semester, cgpa=cgpa, backlog_count=backlogs, is_alumni=False,
                past_fee_delays_12m=0, prior_apps_count=prior_apps, prior_review_count_lagged=0, num_documents=docs,
                ocr_failed=False, ocr_detected_cgpa=ocr)


def test_history_features_follow_the_training_definitions(db_session, student):
    """prior_apps = earlier applications; prior_reviews_lagged = those flagged for review AND >= 14 days old."""
    old_reviewed = make_app(db_session, student, status=S.VERIFIED.value, submitted_at=NOW - timedelta(days=30), history=[(S.MANUAL_REVIEW.value, NOW - timedelta(days=29))])
    recent_reviewed = make_app(db_session, student, status=S.REJECTED.value, submitted_at=NOW - timedelta(days=5), history=[(S.REJECTED.value, NOW - timedelta(days=4))])
    old_plain = make_app(db_session, student, status=S.VERIFIED.value, submitted_at=NOW - timedelta(days=20))
    # routine admin review (UNDER_REVIEW -> VERIFIED) is what EVERY approved application goes through: it must not count
    routine = make_app(db_session, student, status=S.DOCUMENT_GENERATED.value, submitted_at=NOW - timedelta(days=25),
                       history=[(S.UNDER_REVIEW.value, NOW - timedelta(days=24)), (S.VERIFIED.value, NOW - timedelta(days=24))])
    later = make_app(db_session, student, submitted_at=NOW - timedelta(hours=1))
    current = make_app(db_session, student, submitted_at=NOW - timedelta(days=1))  # 'later' is AFTER current: must not count
    inputs, _ = insights.risk_inputs(current, insights.load_snapshot(db_session))
    assert inputs["prior_apps_count"] == 4  # old_reviewed, recent_reviewed, old_plain, routine
    assert inputs["prior_review_count_lagged"] == 1  # only old_reviewed: recent_reviewed is inside the 14-day lag, routine review is not a problem


def test_ambiguous_or_failed_ocr_is_not_used_as_a_cgpa(db_session, student):
    snap = lambda: insights.load_snapshot(db_session)
    two = make_app(db_session, student, n_docs=1, ocr_cgpas=["7.45", "9.20"])
    one = make_app(db_session, student, n_docs=1, ocr_cgpas=["8.00"])
    failed = make_app(db_session, student, n_docs=1, ocr_failed=True)
    s = snap()
    i2, d2 = insights.risk_inputs(two, s)
    assert i2["ocr_detected_cgpa"] is None and any("ocr_detected_cgpa" in d for d in d2)
    assert insights.risk_inputs(one, s)[0]["ocr_detected_cgpa"] == 8.0
    i3, d3 = insights.risk_inputs(failed, s)
    assert i3["ocr_failed"] is True and not any("ocr_detected_cgpa" in d for d in d3)


def test_sort_by_risk_puts_the_riskiest_first_and_unscored_last(api, admin_h, db_session, student):
    low = make_app(db_session, student, ocr_cgpas=["7.45"])
    high = make_app(db_session, student, ocr_cgpas=["9.20"])
    unscored = make_app(db_session, student, status=S.MANUAL_REVIEW.value)
    order = [i["id"] for i in api.get("/api/admin/applications/pending?sort=risk", headers=admin_h).json()["items"]]
    mine = [i for i in order if i in {low.id, high.id, unscored.id}]
    assert mine.index(high.id) < mine.index(low.id) < mine.index(unscored.id)
    assert api.get("/api/admin/applications/pending?sort=bogus", headers=admin_h).status_code == 422


def test_flagged_list_is_exactly_the_pending_items_above_the_threshold(api, admin_h, db_session, student):
    hi = make_app(db_session, student, ocr_cgpas=["9.20"])
    lo = make_app(db_session, student, ocr_cgpas=["7.45"])
    flagged = api.get("/api/admin/applications/flagged", headers=admin_h).json()
    pending = api.get("/api/admin/applications/pending", headers=admin_h).json()["items"]
    expect = {i["id"] for i in pending if i["risk"] and i["risk"]["manual_review_probability"] >= flagged["flag_threshold"]}
    assert {i["id"] for i in flagged["items"]} == expect
    assert hi.id in expect and lo.id not in expect and flagged["count"] == len(expect)


def test_expected_tat_comes_from_the_model_for_each_queued_application(api, admin_h, db_session, student):
    a = make_app(db_session, student)
    item = items(api, admin_h, "/api/admin/applications/pending")[a.id]
    assert item["expected_tat_hours"] is not None


# ------------------------------------------------------------------ anomalies
def test_anomaly_inputs_are_hand_calculated_from_the_rows(db_session, student):
    t0 = NOW - timedelta(hours=3)
    other = make_app(db_session, student, submitted_at=t0 - timedelta(hours=1), txns=[("SUCCESS", "200.00", t0 - timedelta(minutes=30))])
    app = make_app(db_session, student, submitted_at=t0, txns=[
        ("FAILED", "200.00", t0), ("FAILED", "200.00", t0 + timedelta(seconds=10)), ("SUCCESS", "200.00", t0 + timedelta(seconds=25))])
    snap = insights.load_snapshot(db_session)
    first, second, third = sorted(app.transactions, key=lambda t: t.transacted_at)
    f = insights.anomaly_inputs(first, app, snap)
    assert (f["attempt_index"], f["failed_attempts_before"], f["seconds_since_prev_attempt"]) == (1, 0, 86400.0)
    a = insights.anomaly_inputs(third, app, snap)
    assert a["attempt_index"] == 3 and a["failed_attempts_before"] == 2
    assert a["seconds_since_prev_attempt"] == pytest.approx(15.0)
    assert a["student_txns_prior_24h"] == 3  # the other app's payment + this app's two earlier attempts
    assert a["student_other_apps_24h"] == 1 and a["student_other_apps_7d"] == 1
    assert a["same_doc_other_apps_7d"] == 1 and a["same_doc_other_paid_apps_7d"] == 1


def test_anomaly_endpoint_equals_a_direct_model_call(api, admin_h, db_session, student):
    t0 = NOW - timedelta(hours=3)
    app = make_app(db_session, student, submitted_at=t0, txns=[("FAILED", "200.00", t0 + timedelta(seconds=i * 5)) for i in range(6)])
    last = max(app.transactions, key=lambda t: t.transacted_at)
    row = items(api, admin_h, "/api/admin/transactions/anomalies?include_normal=true", key="items")[last.id]
    direct = ml_services.score_payment_anomaly(
        document_type="TRANSCRIPT", amount=200.0, payment_status="FAILED", attempt_index=6, failed_attempts_before=5,
        seconds_since_prev_attempt=5.0, student_txns_prior_24h=5)
    assert row["anomaly_score"] == pytest.approx(direct["anomaly_score"], abs=1e-5)
    assert row["label"] == direct["label"] == "ANOMALOUS"  # five rapid failures before it


def test_amount_mismatch_is_flagged_by_the_rule_layer(api, admin_h, db_session, student):
    app = make_app(db_session, student, txns=[("SUCCESS", "20.00", NOW - timedelta(hours=1))])  # fee schedule says 200.00
    row = items(api, admin_h, "/api/admin/transactions/anomalies", key="items")[app.transactions[0].id]
    assert row["rule_flags"] == ["AMOUNT_MISMATCH"] and row["is_anomaly"] is True


def test_a_normal_payment_is_not_flagged_and_include_normal_widens_the_list(api, admin_h, db_session, student):
    app = make_app(db_session, student, txns=[("SUCCESS", "200.00", NOW - timedelta(hours=1))])
    tid = app.transactions[0].id
    flagged = api.get("/api/admin/transactions/anomalies", headers=admin_h).json()
    everything = api.get("/api/admin/transactions/anomalies?include_normal=true", headers=admin_h).json()
    assert tid not in {i["transaction_id"] for i in flagged["items"]}
    assert tid in {i["transaction_id"] for i in everything["items"]}
    assert all(i["is_anomaly"] for i in flagged["items"])
    assert everything["total_scored"] == len(everything["items"]) >= flagged["anomalous_count"] == len(flagged["items"])


def test_pending_item_carries_the_payment_anomaly_flag(api, admin_h, db_session, student):
    t0 = NOW - timedelta(hours=3)
    app = make_app(db_session, student, submitted_at=t0, txns=[("SUCCESS", "20.00", t0 + timedelta(minutes=5))])
    assert items(api, admin_h, "/api/admin/applications/pending")[app.id]["payment_anomaly"] is True


# ------------------------------------------------------------------ forecast + overview
def test_forecast_is_the_models_day_ahead_value_and_says_its_basis(api, admin_h):
    import pandas as pd
    from ml import forecasting
    body = api.get("/api/admin/forecast", headers=admin_h).json()
    last = pd.read_csv(forecasting.DATA / "forecast_daily.csv", parse_dates=["date"])["date"].max()
    d = body["demand"]
    assert d["history_ends"] == str(last.date()) and d["forecast_for"] == str((last + pd.Timedelta(days=1)).date())
    assert "simulated" in d["data_basis"].lower()
    assert len(d["per_document_type"]) == 4
    for row in d["per_document_type"]:
        direct = ml_services.forecast_demand(document_type=row["document_type"], date=(last + pd.Timedelta(days=1)).date())
        assert row["expected_applications"] == round(direct, 2)
    assert d["total_expected"] == pytest.approx(sum(r["expected_applications"] for r in d["per_document_type"]), abs=0.02)
    assert d["model_test_mae"] < d["baseline_test_mae"]  # the model beats the naive baseline it was judged against


def test_overview_counts_move_by_exactly_what_was_added(api, admin_h, db_session, student):
    before = api.get("/api/admin/overview", headers=admin_h).json()
    t = NOW - timedelta(hours=1)
    make_app(db_session, student, txns=[("SUCCESS", "200.00", t)])
    make_app(db_session, student, code="MIGRATION_CERTIFICATE", status=S.ELIGIBLE.value,
             txns=[("FAILED", "500.00", t), ("PENDING", "500.00", t + timedelta(minutes=1))])
    after = api.get("/api/admin/overview", headers=admin_h).json()
    assert after["totals"]["applications"] - before["totals"]["applications"] == 2
    assert after["totals"]["pending"] - before["totals"]["pending"] == 1
    p0, p1 = before["payments"], after["payments"]
    assert (p1["attempts"] - p0["attempts"], p1["successful"] - p0["successful"], p1["failed"] - p0["failed"], p1["pending"] - p0["pending"]) == (3, 1, 1, 1)
    assert p1["sandbox_amount_collected"] - p0["sandbox_amount_collected"] == pytest.approx(200.0)
    assert len(after["submissions_last_14_days"]) == 14
