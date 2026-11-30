"""Data behind the admin dashboard (Phase 6).

Everything here is DECISION SUPPORT for the administrator: nothing in this module changes an application's status,
blocks a payment or decides eligibility. Numbers come from two places only:

  * plain aggregates over the real database rows (counts, sums), and
  * the three Phase 5 models (services/ml_services.py), fed with features computed from the real rows using the
    SAME definitions as ml/prepare.py (the training-time feature code), so a live row is described the way the model
    was trained to see it.

Known gaps between the live database and the simulated training data are never papered over: a feature the live
schema cannot supply (alumni flag, past fee delays) is passed as the model's documented default and reported in
`inputs_defaulted` on the item, so the dashboard can show it.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.statuses import ApplicationStatus as S, status_label
from app.models import Application, ApplicationStatusHistory, Student, Transaction
from app.services import ml_services, review

DAY = 86400.0
REVIEW_LAG = 14 * DAY  # ml.features.HistoryTracker default: an earlier application's outcome counts once it is 14 days old
IST = timezone(timedelta(hours=5, minutes=30))  # campus time (India has no DST); the simulation's calendar features are campus-local

# The admin's work queue: paid and waiting for a person, being reviewed, verified but its document not uploaded yet,
# or eligibility could not be confirmed automatically and a person has to verify the documents.
PENDING_STATUSES = (S.PAYMENT_COMPLETED.value, S.UNDER_REVIEW.value, S.MANUAL_REVIEW.value, S.VERIFIED.value)
# The risk model was trained on applications that PASSED the rule check and were PAID (ml/prepare.py build_risk_scoring).
# Anything else is outside its population and is not scored.
RISK_SCORED_STATUSES = (S.PAYMENT_COMPLETED.value, S.UNDER_REVIEW.value)
QUEUE_REASON = {
    S.PAYMENT_COMPLETED.value: "Paid, waiting for review",
    S.UNDER_REVIEW.value: "Under review",
    S.MANUAL_REVIEW.value: "Eligibility needs verification",
    S.VERIFIED.value: "Verified, document not uploaded yet",
}
SIMULATION_NOTE = "Models were trained on SIMULATED data; no real KLE Tech records were used."

# The three Phase 5 models were trained on the four ORIGINAL document types only (ml.risk_scoring.DOC_TYPES) and raise ValueError for
# any other. The portal now has 11 types, so every call site below checks this set first (the ml/ package is not edited).
def _ml_doc_types() -> frozenset[str]:
    from ml import risk_scoring
    return frozenset(risk_scoring.DOC_TYPES)


def ml_supported(code: str) -> bool:
    return code in _ml_doc_types()


ML_COVERAGE_NOTE = "The models cover 4 of the 11 application types; the other types are not scored."
NOT_TRAINED_NOTE = "Not scored: the risk model was not trained on this document type."
AMOUNT_RULE_TOL = 0.005  # the same tolerance as ml.anomaly.AMOUNT_RULE_TOL (deterministic rule, not ML)
ML_ROOT = Path(ml_services.__file__).resolve().parents[3] / "ml"


# --------------------------------------------------------------------------- loading
def _ts(dt: datetime | None) -> float | None:
    return dt.timestamp() if dt is not None else None


def load_snapshot(db: Session) -> dict:
    """All applications (with documents, OCR, history, transactions) plus students, loaded once per request."""
    apps = list(db.scalars(
        select(Application).options(
            selectinload(Application.document_type),
            selectinload(Application.documents),
            selectinload(Application.history),
            selectinload(Application.transactions),
        ).order_by(Application.submitted_at, Application.id)
    ))
    students = {s.id: s for s in db.scalars(select(Student))}
    # OCR results hang off the uploaded documents; load them in one extra query rather than one per document
    from app.models import OcrResult
    doc_ids = [d.id for a in apps for d in a.documents]
    ocr_by_doc = {}
    if doc_ids:
        ocr_by_doc = {r.uploaded_document_id: r for r in db.scalars(select(OcrResult).where(OcrResult.uploaded_document_id.in_(doc_ids)))}
    return {"apps": apps, "students": students, "ocr_by_doc": ocr_by_doc}


def paid_at(app: Application) -> float | None:
    """Time of the application's first SUCCESS payment (the moment it entered the admin queue)."""
    ok = [_ts(t.transacted_at) for t in app.transactions if t.payment_status == "SUCCESS"]
    return min(ok) if ok else None


def decided_at(app: Application) -> float | None:
    times = [_ts(h.changed_at) for h in app.history if h.status in (S.VERIFIED.value, S.REJECTED.value)]
    return min(times) if times else None


def _ordered_txns(app: Application) -> list[Transaction]:
    return sorted(app.transactions, key=lambda t: (_ts(t.transacted_at), t.id))


# --------------------------------------------------------------------------- risk scoring (5.2)
def _needed_review(app: Application) -> bool:
    """Live stand-in for the simulation's 'needed manual review' label: a person had to resolve a problem with it, i.e. the
    automatic rules could not settle eligibility (MANUAL_REVIEW) or the reviewer rejected it. UNDER_REVIEW is deliberately NOT
    counted: since Phase 7 it is the routine step every paid application goes through, so counting it would mark everything."""
    return any(h.status in (S.MANUAL_REVIEW.value, S.REJECTED.value) for h in app.history)


def risk_inputs(app: Application, snap: dict) -> tuple[dict, list[str]]:
    """(model inputs, names of inputs the live schema cannot supply and that were therefore defaulted)."""
    student = snap["students"][app.student_id]
    sub = _ts(app.submitted_at)
    mine = [a for a in snap["apps"] if a.student_id == app.student_id and a.id != app.id]
    prior = [a for a in mine if _ts(a.submitted_at) < sub]
    lagged = [a for a in prior if _ts(a.submitted_at) <= sub - REVIEW_LAG and _needed_review(a)]

    ocr = [snap["ocr_by_doc"].get(d.id) for d in app.documents]
    ocr = [r for r in ocr if r is not None]
    ocr_failed = any(r.status == "FAILED" for r in ocr)
    candidates = {x for r in ocr if r.status == "SUCCESS" for x in ((r.extracted_fields or {}).get("detected_cgpa_like_numbers") or [])}
    # Exactly one distinct CGPA-like figure across the documents is usable; none or several is ambiguous, and picking the
    # one closest to the record would quietly hide a mismatch - so those cases are treated as 'no CGPA detected'.
    detected = float(next(iter(candidates))) if len(candidates) == 1 else None

    inputs = dict(
        document_type=app.document_type.code, department=student.department, semester=student.semester,
        cgpa=float(student.cgpa), backlog_count=student.backlog_count,
        is_alumni=False, past_fee_delays_12m=0,
        prior_apps_count=len(prior), prior_review_count_lagged=len(lagged),
        num_documents=max(1, len(app.documents)), ocr_failed=ocr_failed, ocr_detected_cgpa=detected,
    )
    defaulted = ["is_alumni", "past_fee_delays_12m"]  # not stored in the live schema (simulation-only columns)
    if detected is None and not ocr_failed:
        defaulted.append("ocr_detected_cgpa (none or ambiguous)")
    return inputs, defaulted


def score_risk(app: Application, snap: dict) -> dict:
    """Risk block for one application. Not scored (None + reason) when it is outside the model's training population."""
    if not ml_supported(app.document_type.code):
        return {"risk": None, "risk_note": NOT_TRAINED_NOTE, "inputs_defaulted": []}
    if app.status == S.VERIFIED.value:
        return {"risk": None, "risk_note": "Not scored: a decision has already been made.", "inputs_defaulted": []}
    if app.status not in RISK_SCORED_STATUSES:
        return {"risk": None, "risk_note": "Not scored: the risk model covers only applications that passed the rule check and were paid.",
                "inputs_defaulted": []}
    inputs, defaulted = risk_inputs(app, snap)
    out = ml_services.score_manual_review_risk(**inputs)
    return {"risk": out, "risk_note": None, "inputs_defaulted": defaulted}


# --------------------------------------------------------------------------- TAT (5.1)
def queue_open_at(apps: list[Application], t: float) -> int:
    """Applications paid but not yet decided, strictly before t (ml.prepare.open_queue_size)."""
    paid = sum(1 for a in apps if (p := paid_at(a)) is not None and p < t)
    done = sum(1 for a in apps if (d := decided_at(a)) is not None and d < t)
    return paid - done


def expected_tat_hours(app: Application, snap: dict) -> float | None:
    apps = snap["apps"]
    if not ml_supported(app.document_type.code):  # the forecasting model knows only the 4 original types
        return None
    s = _ts(app.submitted_at)
    sub_before = lambda a, lo: lo <= _ts(a.submitted_at) < s
    same_doc = [a for a in apps if a.document_type_id == app.document_type_id]
    try:
        hours = ml_services.forecast_tat_hours(
            document_type=app.document_type.code, num_documents=len(app.documents), is_alumni=0,
            submitted_at=app.submitted_at.astimezone(IST).replace(tzinfo=None),  # model calendar features are campus-local
            queue_open_at_submission=max(0, queue_open_at(apps, s)),
            apps_prev_24h=sum(sub_before(a, s - DAY) for a in apps),
            apps_prev_7d=sum(sub_before(a, s - 7 * DAY) for a in apps),
            doc_apps_prev_7d=sum(sub_before(a, s - 7 * DAY) for a in same_doc),
        )
    except ValueError:
        return None
    return round(hours, 1)


def turnaround_for_application(db: Session, app: Application) -> dict:
    """Student-only TAT: no queue snapshot or cross-student response data is loaded."""
    if not ml_supported(app.document_type.code):
        return {"available": False, "expected_hours": None, "actual_hours": None,
                "note": "An estimate is not available for this request type."}

    if app.status in (S.VERIFIED.value, S.DOCUMENT_GENERATED.value, S.REJECTED.value):
        decisions = db.scalars(
            select(ApplicationStatusHistory.changed_at).where(
                ApplicationStatusHistory.application_id == app.id,
                ApplicationStatusHistory.status.in_((
                    S.VERIFIED.value, S.DOCUMENT_GENERATED.value, S.REJECTED.value,
                )),
            ).order_by(ApplicationStatusHistory.changed_at)
        ).all()
        decision = decisions[0] if decisions else None
        if decision is not None:
            actual = max(0.0, (decision - app.submitted_at).total_seconds() / 3600.0)
            return {"available": True, "expected_hours": None, "actual_hours": round(actual, 1),
                    "note": "Calendar hours from submission to decision."}

    sub = app.submitted_at
    paid_before = db.scalar(
        select(func.count(Transaction.id)).where(
            Transaction.payment_status == "SUCCESS",
            Transaction.transacted_at < sub,
        )
    ) or 0
    decided_before = db.scalar(
        select(func.count(ApplicationStatusHistory.id)).where(
            ApplicationStatusHistory.status.in_((
                S.VERIFIED.value, S.DOCUMENT_GENERATED.value, S.REJECTED.value,
            )),
            ApplicationStatusHistory.changed_at < sub,
        )
    ) or 0
    queue_open = max(0, paid_before - decided_before)

    apps_prev_24h = db.scalar(
        select(func.count(Application.id)).where(
            Application.submitted_at >= sub - timedelta(hours=24),
            Application.submitted_at < sub,
        )
    ) or 0
    apps_prev_7d = db.scalar(
        select(func.count(Application.id)).where(
            Application.submitted_at >= sub - timedelta(days=7),
            Application.submitted_at < sub,
        )
    ) or 0
    doc_apps_prev_7d = db.scalar(
        select(func.count(Application.id)).where(
            Application.document_type_id == app.document_type_id,
            Application.submitted_at >= sub - timedelta(days=7),
            Application.submitted_at < sub,
        )
    ) or 0

    try:
        hours = ml_services.forecast_tat_hours(
            document_type=app.document_type.code,
            num_documents=len(app.documents),
            is_alumni=0,
            submitted_at=sub.astimezone(IST).replace(tzinfo=None),
            queue_open_at_submission=queue_open,
            apps_prev_24h=apps_prev_24h,
            apps_prev_7d=apps_prev_7d,
            doc_apps_prev_7d=doc_apps_prev_7d,
        )
    except ValueError:
        return {"available": False, "expected_hours": None, "actual_hours": None,
                "note": "An estimate is not available for this request type."}
    return {"available": True, "expected_hours": round(hours, 1), "actual_hours": None,
            "note": "Estimate, not a guarantee."}


# --------------------------------------------------------------------------- anomaly detection (5.3)
def anomaly_inputs(txn: Transaction, app: Application, snap: dict) -> dict:
    """Features of one payment attempt, exactly as ml.prepare.build_anomaly_transactions defines them."""
    now = _ts(txn.transacted_at)
    seq = _ordered_txns(app)
    idx = next(i for i, t in enumerate(seq) if t.id == txn.id)
    prev = seq[idx - 1] if idx else None
    student_apps = [a for a in snap["apps"] if a.student_id == app.student_id]
    student_txns = [_ts(t.transacted_at) for a in student_apps for t in a.transactions]
    others = [a for a in student_apps if a.id != app.id]
    in24 = [a for a in others if now - DAY <= _ts(a.submitted_at) <= now]
    in7 = [a for a in others if now - 7 * DAY <= _ts(a.submitted_at) <= now]
    same = [a for a in in7 if a.document_type_id == app.document_type_id]
    return dict(
        document_type=app.document_type.code, amount=float(txn.amount), payment_status=txn.payment_status,
        attempt_index=idx + 1, failed_attempts_before=sum(t.payment_status == "FAILED" for t in seq[:idx]),
        seconds_since_prev_attempt=(now - _ts(prev.transacted_at)) if prev else DAY,  # first attempt => one-day sentinel
        student_txns_prior_24h=sum(now - DAY <= x < now for x in student_txns),
        student_other_apps_24h=len(in24), student_other_apps_7d=len(in7), same_doc_other_apps_7d=len(same),
        same_doc_other_paid_apps_7d=sum((p := paid_at(a)) is not None and p < now for a in same),
    )


def expected_fee(app: Application) -> Decimal | None:
    """What this application should have paid: the fee stored at submission (None for MPC/Other-style fees that have no fixed expectation)."""
    from app.services.payments import fee_for_application
    return fee_for_application(app)


def score_transaction(txn: Transaction, app: Application, snap: dict) -> tuple[dict, dict]:
    """(model input features, anomaly result) of one payment attempt.

    The Isolation Forest computes amount_ratio = amount / ITS OWN fee table (200/500/150/300). The real fees differ, so feeding the real
    amount would make every legitimate payment look anomalous. For the 4 supported types the amount is therefore NORMALISED: the model sees
    model_fee x (actual amount / expected fee of THIS application), i.e. ratio 1.0 for "paid exactly what was expected" and a genuine
    mismatch still gives a ratio different from 1. Other types skip the model and keep a deterministic rule-only amount check.
    """
    inputs = anomaly_inputs(txn, app, snap)
    code = app.document_type.code
    expected = expected_fee(app)
    if ml_supported(code):
        from ml import config as ml_config
        features = dict(inputs)
        if expected and expected > 0:
            features["amount"] = float(ml_config.FEE_BY_DOCUMENT_TYPE[code]) * float(txn.amount) / float(expected)
        return inputs, ml_services.score_payment_anomaly(**features)
    # Rule-only: no model for this type. No expected amount (an amount the student entered) -> no amount rule at all.
    mismatch = bool(expected and expected > 0 and abs(float(txn.amount) / float(expected) - 1.0) > AMOUNT_RULE_TOL)
    return inputs, {"anomaly_score": None, "threshold": None, "model_flagged": None,
                    "rule_flags": ["AMOUNT_MISMATCH"] if mismatch else [], "is_anomaly": mismatch,
                    "label": "ANOMALOUS" if mismatch else "NORMAL"}


def score_all_transactions(snap: dict) -> list[dict]:
    """Every payment attempt, scored by the Isolation Forest + amount rule (newest first)."""
    rows = []
    for app in snap["apps"]:
        student = snap["students"][app.student_id]
        for txn in app.transactions:
            inputs, result = score_transaction(txn, app, snap)
            rows.append({
                "transaction_id": txn.id, "application_id": app.id, "transacted_at": txn.transacted_at,
                "student": {"name": student.full_name, "usn": student.usn},
                "document_type": {"code": app.document_type.code, "name": app.document_type.name},
                "amount": txn.amount, "payment_status": txn.payment_status,
                "attempt_index": inputs["attempt_index"], "failed_attempts_before": inputs["failed_attempts_before"],
                "seconds_since_prev_attempt": round(inputs["seconds_since_prev_attempt"], 1),
                **result,
            })
    rows.sort(key=lambda r: (r["transacted_at"], r["transaction_id"]), reverse=True)
    return rows


# --------------------------------------------------------------------------- dashboard views
def pending_applications(db: Session, sort: str = "oldest") -> dict:
    snap = load_snapshot(db)
    now = datetime.now(timezone.utc)
    anomalous_apps = Counter(r["application_id"] for r in score_all_transactions(snap) if r["is_anomaly"])
    items = []
    for app in snap["apps"]:
        if app.status not in PENDING_STATUSES:
            continue
        student = snap["students"][app.student_id]
        el = app.eligibility_result or {}
        items.append({
            "id": app.id, "status": app.status, "status_label": status_label(app.status),
            "queue_reason": QUEUE_REASON[app.status], "submitted_at": app.submitted_at,
            "waiting_hours": round((now - app.submitted_at).total_seconds() / 3600, 1),
            "student": {"name": student.full_name, "usn": student.usn, "department": student.department,
                        "cgpa": student.cgpa, "backlog_count": student.backlog_count},
            "document_type": {"code": app.document_type.code, "name": app.document_type.name},
            "eligibility": {"outcome": el.get("outcome"), "reasons": el.get("reasons") or []},
            "actions": review.available_actions(app.status),
            "payment_anomaly": anomalous_apps.get(app.id, 0) > 0,
            "expected_tat_hours": expected_tat_hours(app, snap),
            **score_risk(app, snap),
        })
    if sort == "risk":  # highest review probability first; unscored items last
        items.sort(key=lambda i: (i["risk"] is None, -(i["risk"]["manual_review_probability"] if i["risk"] else 0), i["id"]))
    else:  # oldest first (the order a first-come-first-served queue would be worked)
        items.sort(key=lambda i: (i["submitted_at"], i["id"]))
    return {"count": len(items), "items": items, "note": SIMULATION_NOTE}


def flagged_applications(db: Session) -> dict:
    data = pending_applications(db, sort="risk")
    flagged = [i for i in data["items"] if i["risk"] and i["risk"]["flagged_for_review"]]
    thr = flagged[0]["risk"]["flag_threshold"] if flagged else _risk_threshold()
    return {"count": len(flagged), "flag_threshold": thr, "items": flagged, "scored_count": sum(1 for i in data["items"] if i["risk"]),
            "note": "Review probability is decision support, not an eligibility decision. " + ML_COVERAGE_NOTE + " " + SIMULATION_NOTE}


def _risk_threshold() -> float:
    from ml import risk_scoring
    return risk_scoring.review_flag_threshold()


def anomalous_transactions(db: Session, include_normal: bool = False) -> dict:
    rows = score_all_transactions(load_snapshot(db))
    flagged = [r for r in rows if r["is_anomaly"]]
    return {"total_scored": len(rows), "anomalous_count": len(flagged),
            "items": rows if include_normal else flagged,
            "note": "Flags are for review only; nothing is blocked or rejected automatically. " + ML_COVERAGE_NOTE + " " + SIMULATION_NOTE}


def forecast_summary(db: Session) -> dict:
    """Day-ahead demand per document type, plus an expected-TAT summary of the live pending queue.

    `ml.forecasting.predict_demand` can only forecast the day right after the end of its SIMULATED history
    (forecast_daily.csv) - it does not read the live database - so that is what is returned, labelled as such.
    """
    import pandas as pd
    from ml import forecasting
    hist = pd.read_csv(forecasting.DATA / "forecast_daily.csv", parse_dates=["date"])
    last = hist["date"].max()
    target = (last + pd.Timedelta(days=1)).date()
    per_type = []
    for code in sorted(hist["document_type"].unique()):
        recent = hist[(hist.document_type == code) & (hist.date > last - pd.Timedelta(days=7))]["applications_submitted"]
        per_type.append({"document_type": code, "expected_applications": round(ml_services.forecast_demand(document_type=code, date=target), 2),
                         "recent_daily_mean_7d": round(float(recent.mean()), 2)})
    metrics = json.loads((ML_ROOT / "models" / "forecasting_metrics.json").read_text())
    return {
        "demand": {"forecast_for": target, "history_ends": last.date(), "data_basis": "simulated history (ml/data/processed/forecast_daily.csv), not the live database",
                   "per_document_type": per_type, "total_expected": round(sum(p["expected_applications"] for p in per_type), 2),
                   "model_test_mae": metrics["demand"]["test"]["mae"], "baseline_test_mae": metrics["demand"]["test_baselines_mae"]["seasonal_naive_lag7"]},
        "note": "The forecast covers the 4 original document types only (the models were not trained on the other 7). " + SIMULATION_NOTE,
    }


def overview(db: Session) -> dict:
    """Plain aggregates over the real rows (no ML), plus the headline counts of the three model-backed lists."""
    snap = load_snapshot(db)
    apps = snap["apps"]
    by_status = Counter(a.status for a in apps)
    by_doc = Counter(a.document_type.code for a in apps)
    names = {a.document_type.code: a.document_type.name for a in apps}
    today = datetime.now(IST).date()
    per_day = Counter(a.submitted_at.astimezone(IST).date() for a in apps)
    txns = [t for a in apps for t in a.transactions]
    paid = [t for t in txns if t.payment_status == "SUCCESS"]
    scored = score_all_transactions(snap)
    pending = [a for a in apps if a.status in PENDING_STATUSES]
    risk = [score_risk(a, snap)["risk"] for a in pending]
    return {
        "totals": {"applications": len(apps), "students_with_applications": len({a.student_id for a in apps}),
                   "pending": len(pending), "flagged_by_risk": sum(1 for r in risk if r and r["flagged_for_review"]),
                   "anomalous_transactions": sum(r["is_anomaly"] for r in scored)},
        "by_status": [{"status": k, "label": status_label(k), "count": v} for k, v in sorted(by_status.items(), key=lambda kv: -kv[1])],
        "by_document_type": [{"code": k, "name": names[k], "count": v} for k, v in sorted(by_doc.items())],
        "payments": {"attempts": len(txns), "successful": len(paid), "failed": sum(t.payment_status == "FAILED" for t in txns),
                     "pending": sum(t.payment_status == "PENDING" for t in txns),
                     "sandbox_amount_collected": sum((t.amount for t in paid), Decimal("0.00"))},
        "submissions_last_14_days": [{"date": d, "count": per_day.get(d, 0)} for d in (today - timedelta(days=i) for i in range(13, -1, -1))],
        "data_basis": "live counts of the rows currently in the database (simulated/sandbox data in this prototype)",
        "ml_coverage": ML_COVERAGE_NOTE,
    }
