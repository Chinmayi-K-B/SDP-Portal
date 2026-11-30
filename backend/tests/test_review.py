"""Phase 7.1 admin review. Every decision must leave the real trail in application_status_history, only legal transitions
may happen, and the student's own API view must show the outcome."""
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.statuses import ApplicationStatus as S
from app.models import Application, ApplicationStatusHistory, UploadedDocument
from app.services import review
from app.services import applications as applications_service
from tests.test_admin import NOW, admin_h, make_app, student  # noqa: F401  (fixtures reused)

POST_ACTIONS = ["start-review", "approve", "reject", "confirm-eligibility"]
CODE = {"start-review": "start_review", "approve": "approve", "reject": "reject", "confirm-eligibility": "confirm_eligibility"}
LONG_NOTE = "Marks card is not legible; please resubmit."


def trail(db, app_id):
    db.expire_all()
    return [(h.status, h.changed_by, h.note) for h in db.scalars(select(ApplicationStatusHistory).where(ApplicationStatusHistory.application_id == app_id).order_by(ApplicationStatusHistory.id))]


def act(api, headers, app_id, action, note=None):
    return api.post(f"/api/admin/applications/{app_id}/{action}", headers=headers, json={"note": note} if note is not None else {})


# ------------------------------------------------------------------ access control
@pytest.mark.parametrize("action", POST_ACTIONS)
def test_students_and_anonymous_cannot_review(api, student_auth, db_session, action):
    owner, headers = student_auth
    app = make_app(db_session, owner, status=S.UNDER_REVIEW.value)
    assert api.post(f"/api/admin/applications/{app.id}/{action}", headers=headers, json={"note": LONG_NOTE}).status_code == 403
    assert api.post(f"/api/admin/applications/{app.id}/{action}", json={"note": LONG_NOTE}).status_code == 401
    db_session.expire_all()
    assert db_session.get(Application, app.id).status == S.UNDER_REVIEW.value  # nothing happened


def test_students_cannot_read_admin_detail_or_files(api, student_auth, db_session):
    owner, headers = student_auth
    app = make_app(db_session, owner)
    doc = app.documents[0]
    assert api.get(f"/api/admin/applications/{app.id}", headers=headers).status_code == 403
    assert api.get(f"/api/admin/applications/{app.id}/documents/{doc.id}/file", headers=headers).status_code == 403
    assert api.get(f"/api/admin/applications/{app.id}").status_code == 401


# ------------------------------------------------------------------ the legal-transition matrix
@pytest.mark.parametrize("status", [s.value for s in S])
@pytest.mark.parametrize("action", POST_ACTIONS)
def test_every_status_action_pair_is_allowed_only_per_the_table(api, admin_h, db_session, student, status, action):
    app = make_app(db_session, student, status=status)
    before = trail(db_session, app.id)
    r = act(api, admin_h, app.id, action, LONG_NOTE)
    legal = status in review.ACTIONS[CODE[action]].allowed_from
    assert r.status_code == (200 if legal else 409), r.text
    after = trail(db_session, app.id)
    if legal:
        assert len(after) == len(before) + 1 and after[-1][0] == review.ACTIONS[CODE[action]].to.value
        assert r.json()["status"] == review.ACTIONS[CODE[action]].to.value
    else:
        assert after == before  # an illegal request writes nothing
        db_session.expire_all()
        assert db_session.get(Application, app.id).status == status


def test_unknown_application_is_404(api, admin_h):
    assert act(api, admin_h, 99999999, "approve").status_code == 404
    assert api.get("/api/admin/applications/99999999", headers=admin_h).status_code == 404


# ------------------------------------------------------------------ approve one, reject another: the real trail
def test_approve_and_reject_leave_the_full_real_trail(api, admin_h, db_session, student_auth):
    owner, student_h = student_auth
    t = NOW - timedelta(hours=5)
    base = [(S.SUBMITTED.value, t), (S.OCR_COMPLETED.value, t), (S.ELIGIBLE.value, t), (S.PAYMENT_PENDING.value, t), (S.PAYMENT_COMPLETED.value, t)]
    approved = make_app(db_session, owner, history=base)
    rejected = make_app(db_session, owner, history=base)
    admin_id = api.get("/api/auth/me", headers=admin_h).json()["id"]

    assert act(api, admin_h, approved.id, "start-review").status_code == 200
    assert act(api, admin_h, approved.id, "approve", "All documents match the record.").status_code == 200
    assert act(api, admin_h, rejected.id, "start-review").status_code == 200
    assert act(api, admin_h, rejected.id, "reject", LONG_NOTE).status_code == 200

    ta, tr = trail(db_session, approved.id), trail(db_session, rejected.id)
    assert [x[0] for x in ta] == [s for s, _ in base] + ["UNDER_REVIEW", "VERIFIED"]
    assert [x[0] for x in tr] == [s for s, _ in base] + ["UNDER_REVIEW", "REJECTED"]
    assert ta[-2][1] == ta[-1][1] == tr[-2][1] == tr[-1][1] == admin_id  # who acted is recorded
    assert ta[-2][2] == "Admin review started." and ta[-1][2] == "Verified by an administrator. All documents match the record."
    assert tr[-1][2] == f"Rejected: {LONG_NOTE}"
    db_session.expire_all()
    assert db_session.get(Application, approved.id).approved_at is not None
    assert db_session.get(Application, rejected.id).approved_at is None

    # the student's OWN API (what their status page renders) shows the same outcome, with the reason, and no admin ids
    mine = {a["id"]: a for a in api.get("/api/applications", headers=student_h).json()}
    assert mine[approved.id]["status"] == "VERIFIED" and mine[rejected.id]["status"] == "REJECTED"
    detail = api.get(f"/api/applications/{rejected.id}", headers=student_h).json()
    assert detail["status"] == "REJECTED" and detail["status_label"] == "Rejected"
    assert detail["history"][-1]["note"] == f"Rejected: {LONG_NOTE}"
    assert [h["status"] for h in detail["history"]][-2:] == ["UNDER_REVIEW", "REJECTED"]
    assert all("changed_by" not in h for h in detail["history"])
    # and the admin can no longer act on either
    assert act(api, admin_h, approved.id, "reject", LONG_NOTE).status_code == 409
    assert act(api, admin_h, rejected.id, "approve").status_code == 409


# ------------------------------------------------------------------ rejection needs a real reason
@pytest.mark.parametrize("note", [None, "", "   ", "no", "abcd", " ab \n"])
def test_rejection_requires_a_reason(api, admin_h, db_session, student, note):
    for status in (S.UNDER_REVIEW.value, S.MANUAL_REVIEW.value):
        app = make_app(db_session, student, status=status)
        before = trail(db_session, app.id)
        r = act(api, admin_h, app.id, "reject", note)
        assert r.status_code == 422 and "reason" in r.json()["detail"].lower()
        assert trail(db_session, app.id) == before
        db_session.expire_all()
        assert db_session.get(Application, app.id).status == status


def test_overlong_note_is_refused_and_reason_is_trimmed(api, admin_h, db_session, student):
    app = make_app(db_session, student, status=S.UNDER_REVIEW.value)
    assert act(api, admin_h, app.id, "reject", "x" * 1001).status_code == 422
    assert act(api, admin_h, app.id, "reject", "   Scan is unreadable.   ").status_code == 200
    assert trail(db_session, app.id)[-1][2] == "Rejected: Scan is unreadable."


def test_approve_note_is_optional(api, admin_h, db_session, student):
    app = make_app(db_session, student, status=S.UNDER_REVIEW.value)
    assert act(api, admin_h, app.id, "approve").status_code == 200
    assert trail(db_session, app.id)[-1][2] == "Verified by an administrator."


# ------------------------------------------------------------------ needs-verification applications are not dead ends
def test_manual_review_can_be_confirmed_then_paid_and_cannot_be_re_evaluated(api, admin_h, db_session, student_auth):
    owner, student_h = student_auth
    original = {"outcome": "MANUAL_REVIEW", "reasons": [{"code": "USN_MISMATCH", "message": "USN differs", "outcome": "MANUAL_REVIEW", "verified": True}]}
    app = make_app(db_session, owner, status=S.MANUAL_REVIEW.value)
    app.eligibility_result = original
    db_session.flush()
    r = act(api, admin_h, app.id, "confirm-eligibility", "Checked the original marks card.")
    assert r.status_code == 200 and r.json()["status"] == "ELIGIBLE"
    result = r.json()["eligibility_result"]
    assert result["outcome"] == "ELIGIBLE" and result["automatic_outcome"] == "MANUAL_REVIEW"  # what payment needs, and what the rules said
    assert result["reasons"] == original["reasons"]  # the automatic reasons are kept
    assert result["admin_confirmation"]["note"] == "Checked the original marks card."
    assert "Eligibility confirmed by an administrator" in trail(db_session, app.id)[-1][2]
    # the student can now start the normal payment flow, and cannot undo the confirmation by re-running the rules
    assert api.post(f"/api/applications/{app.id}/eligibility", headers=student_h).status_code == 409
    paid = api.post(f"/api/applications/{app.id}/payment/initiate", headers=student_h)
    assert paid.status_code == 200 and paid.json()["status"] == "PAYMENT_PENDING"


def test_manual_review_can_be_rejected_with_a_reason(api, admin_h, db_session, student):
    app = make_app(db_session, student, status=S.MANUAL_REVIEW.value)
    assert act(api, admin_h, app.id, "reject", LONG_NOTE).status_code == 200
    assert trail(db_session, app.id)[-1][0] == "REJECTED"


# ------------------------------------------------------------------ admin detail view
def test_admin_detail_has_what_a_reviewer_needs(api, admin_h, db_session, student):
    app = make_app(db_session, student, status=S.UNDER_REVIEW.value, n_docs=2, ocr_cgpas=["8.50"],
                   history=[(S.UNDER_REVIEW.value, NOW)], txns=[("SUCCESS", "200.00", NOW - timedelta(hours=1))])
    app.form_data = {"purpose": "Higher studies"}
    db_session.flush()
    d = api.get(f"/api/admin/applications/{app.id}", headers=admin_h).json()
    assert d["student"]["usn"] == student.usn and d["student"]["cgpa"] == 7.45 and d["student"]["fee_status"] == student.fee_status
    assert d["form_data"] == {"purpose": "Higher studies"} and len(d["documents"]) == 2 and d["transactions"][0]["payment_status"] == "SUCCESS"
    assert d["documents"][0]["ocr_result"]["status"] == "SUCCESS"
    assert [a["code"] for a in d["actions"]] == ["approve", "reject"]
    assert next(a for a in d["actions"] if a["code"] == "reject")["note_required"] is True
    assert d["history"][-1]["actor"] == "System"


@pytest.mark.parametrize("status", [s.value for s in S])
def test_actions_listed_in_detail_and_queue_match_the_rules(api, admin_h, db_session, student, status):
    app = make_app(db_session, student, status=status)
    expected = [c for c, a in review.ACTIONS.items() if status in a.allowed_from]
    assert [a["code"] for a in api.get(f"/api/admin/applications/{app.id}", headers=admin_h).json()["actions"]] == expected


# ------------------------------------------------------------------ viewing an uploaded file
def test_admin_can_view_an_uploaded_file_and_nothing_outside_the_upload_folder(api, admin_h, db_session, student, upload_dir):
    from app.core.config import settings
    app = make_app(db_session, student)
    doc = app.documents[0]
    target = settings.upload_path / "review_test" / "scan.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\x89PNG\r\n\x1a\nfake-image-bytes")
    doc.stored_path, doc.original_filename = "review_test/scan.png", "marks.png"
    db_session.flush()
    r = api.get(f"/api/admin/applications/{app.id}/documents/{doc.id}/file", headers=admin_h)
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG") and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff" and "inline" in r.headers["content-disposition"]
    doc.stored_path = "../../../../etc/passwd"
    db_session.flush()
    assert api.get(f"/api/admin/applications/{app.id}/documents/{doc.id}/file", headers=admin_h).status_code == 404
    doc.stored_path = "review_test/missing.png"
    db_session.flush()
    assert api.get(f"/api/admin/applications/{app.id}/documents/{doc.id}/file", headers=admin_h).status_code == 404
    other = make_app(db_session, student)  # a document id from a different application is not reachable through this one
    assert api.get(f"/api/admin/applications/{other.id}/documents/{doc.id}/file", headers=admin_h).status_code == 404


# ------------------------------------------------------------------ queue integration
def test_verified_applications_stay_in_the_queue_until_their_document_exists(api, admin_h, db_session, student):
    v = make_app(db_session, student, status=S.VERIFIED.value)
    item = {i["id"]: i for i in api.get("/api/admin/applications/pending", headers=admin_h).json()["items"]}[v.id]
    assert item["queue_reason"] == "Verified, document not uploaded yet" and item["risk"] is None and "decision" in item["risk_note"]
    assert [a["code"] for a in item["actions"]] == ["generate_document"]


# ------------------------------------------------------------------ two admins at once (real sessions, committed rows)
def test_concurrent_decisions_cannot_both_win(monkeypatch):
    """Two admins approve and reject the same application at the same instant: exactly one decision may be recorded.
    Uses two real database sessions and committed rows (cleaned up afterwards); set_status is slowed so both requests overlap."""
    from app.db.session import SessionLocal
    from app.models import DocumentType, Student, User
    real = applications_service.set_status

    def slow(*a, **k):
        time.sleep(0.4)
        return real(*a, **k)

    monkeypatch.setattr(applications_service, "set_status", slow)
    with SessionLocal() as s:
        dt = s.scalar(select(DocumentType).order_by(DocumentType.id))
        stu = Student(usn="01FE23BCS998", full_name="Race Student", department="Computer Science and Engineering", semester=7, cgpa=8.5)
        admin = User(email="race-admin@example.com", password_hash="x", role="admin")
        s.add_all([stu, admin])
        s.flush()
        app = Application(student_id=stu.id, document_type_id=dt.id, status=S.UNDER_REVIEW.value)
        s.add(app)
        s.commit()
        ids = (app.id, admin.id, stu.id)
    outcomes, barrier = [], threading.Barrier(2)

    def worker(action):
        with SessionLocal() as s:
            admin = s.get(User, ids[1])
            barrier.wait()
            try:
                review.perform(s, ids[0], action, admin, LONG_NOTE)
                s.commit()
                outcomes.append((action, 200))
            except review.ReviewError as e:
                s.rollback()
                outcomes.append((action, e.status_code))

    try:
        threads = [threading.Thread(target=worker, args=(a,)) for a in ("approve", "reject")]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        with SessionLocal() as s:
            decided = [h.status for h in s.scalars(select(ApplicationStatusHistory).where(ApplicationStatusHistory.application_id == ids[0]))]
        assert sorted(code for _, code in outcomes) == [200, 409], outcomes
        assert len(decided) == 1 and decided[0] in ("VERIFIED", "REJECTED"), decided
    finally:
        with SessionLocal() as s:
            s.query(ApplicationStatusHistory).filter_by(application_id=ids[0]).delete()
            s.query(Application).filter_by(id=ids[0]).delete()
            s.query(Student).filter_by(id=ids[2]).delete()
            s.query(User).filter_by(id=ids[1]).delete()
            s.commit()
