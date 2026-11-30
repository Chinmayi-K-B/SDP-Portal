import jwt
import pytest
from sqlalchemy import select

import app.db.seed_students as student_seeder
from app.core.config import settings
from app.core.security import create_access_token
from app.models import Student, User
from tests.conftest import PASSWORD, sign_in_student


def test_register_links_login_to_student_and_returns_token(api, make_student, register, db_session):
    student = make_student()
    r = register(student.usn, "Ana@Example.com")
    assert r.status_code == 201
    body = r.json()
    assert body["token_type"] == "bearer" and body["access_token"]

    db_session.refresh(student)
    assert student.user_id is not None
    user = db_session.get(User, student.user_id)
    assert user.email == "ana@example.com"  # stored lower-case
    assert user.role == "student"

    me = api.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["student"]["usn"] == student.usn
    assert me.json()["student"]["cgpa"] == 8.5


def test_password_is_stored_hashed(make_student, register, db_session):
    student = make_student()
    register(student.usn)
    db_session.refresh(student)
    user = db_session.get(User, student.user_id)
    assert PASSWORD not in user.password_hash
    assert user.password_hash.startswith("$argon2")


def test_usn_is_normalised(make_student, register):
    student = make_student(usn="01FE23BCS123")
    assert register("  01fe23bcs123 ").status_code == 201


@pytest.mark.parametrize("branch", ["BCS", "BEE", "BEC", "BEV", "BCI", "BME"])
def test_register_accepts_supported_branches(make_student, register, branch):
    student = make_student(usn=f"01FE23{branch}123")
    assert register(student.usn).status_code == 201


def test_register_unknown_usn(register, monkeypatch):
    monkeypatch.setattr(settings, "auto_create_demo_students", False)
    r = register("01FE23BCS054")
    assert r.status_code == 404


@pytest.mark.parametrize(
    ("branch", "department", "program"),
    [
        ("BCS", "Computer Science and Engineering", "B.E Computer Science"),
        ("BEE", "Electrical and Electronics Engineering", "B.E Electrical and Electronics"),
        ("BEC", "Electronics and Communication Engineering", "B.E Electronics and Communication"),
        ("BEV", "Electronics and VLSI Engineering", "B.E Electronics (VLSI)"),
        ("BCI", "Civil Engineering", "B.E Civil"),
        ("BME", "Mechanical Engineering", "B.E Mechanical"),
    ],
)
def test_local_demo_registration_creates_a_marked_placeholder(
    api, db_session, monkeypatch, branch, department, program
):
    monkeypatch.setattr(settings, "auto_create_demo_students", True)
    usn = f"01FE27{branch}987"
    response = api.post(
        "/api/auth/register",
        json={"usn": usn, "email": f"demo-{branch.lower()}@example.com", "password": PASSWORD},
    )

    assert response.status_code == 201
    student = db_session.scalar(select(Student).where(Student.usn == usn))
    assert student is not None
    assert student.full_name == f"Demo Student ({usn})"
    assert student.department == department
    assert student.program == program
    assert (student.semester, student.cgpa, student.backlog_count, student.fee_status) == (1, 0, 0, "DUE")
    assert (student.gender, student.father_name, student.mother_name) == (
        "Not specified (demo)", "Demo placeholder", "Demo placeholder"
    )


def test_student_seed_backfills_prefills_for_older_demo_profiles(db_session, make_student):
    usn = "01FE27BCS986"
    student = make_student(usn=usn, full_name=f"Demo Student ({usn})")
    student.gender = student.father_name = student.mother_name = None
    db_session.flush()

    student_seeder._backfill_demo_prefills(db_session)

    assert (student.gender, student.father_name, student.mother_name) == (
        "Not specified (demo)", "Demo placeholder", "Demo placeholder"
    )


def test_student_seed_populates_prefills_for_new_records(db_session, monkeypatch):
    usn = "01FE27BCS985"
    monkeypatch.setattr(
        student_seeder,
        "SIMULATED_STUDENTS",
        [(usn, "Aarav Patil", "Computer Science and Engineering", 7, "8.50", 0, "CLEAR")],
    )

    assert student_seeder.seed_students(db_session) == 1
    student = db_session.scalar(select(Student).where(Student.usn == usn))
    assert (student.gender, student.program, student.father_name, student.mother_name) == (
        "Male", "B.E Computer Science", "Ramesh Patil", "Lalitha Patil"
    )


def test_register_rejects_legacy_usn_format(register):
    assert register("SIM23CSE001").status_code == 422


@pytest.mark.parametrize("usn", ["01FE23CSE001", "01FE23TST001", "01FE2BCS001", "01FE23BCS01", "01FE23BCS0001"])
def test_register_rejects_unsupported_or_malformed_usn(register, usn):
    assert register(usn).status_code == 422


def test_student_seed_migrates_legacy_usn_without_unlinking_account(db_session, make_student, monkeypatch):
    legacy_usn = "SIM23TST987"
    canonical_usn = "01FE23BCS987"
    student = make_student(usn=legacy_usn)
    user = User(email="seed-migration@example.com", password_hash="not-a-real-hash")
    db_session.add(user)
    db_session.flush()
    student.user_id = user.id
    db_session.flush()
    monkeypatch.setattr(
        student_seeder,
        "SIMULATED_STUDENTS",
        [(canonical_usn, "Test Student", "Computer Science and Engineering", 7, "8.50", 0, "CLEAR")],
    )
    monkeypatch.setattr(student_seeder, "LEGACY_USNS", {legacy_usn: canonical_usn})

    assert student_seeder.seed_students(db_session) == 0
    db_session.refresh(student)
    assert student.usn == canonical_usn
    assert student.user_id == user.id


def test_simulated_student_seed_stays_within_requested_size_and_has_unique_usns():
    usns = [row[0] for row in student_seeder.SIMULATED_STUDENTS]
    assert 50 <= len(usns) <= 80
    assert len(usns) == len(set(usns))


def test_register_usn_already_registered(make_student, register):
    student = make_student()
    assert register(student.usn, "one@example.com").status_code == 201
    assert register(student.usn, "two@example.com").status_code == 409


def test_register_email_already_used(make_student, register):
    a, b = make_student(), make_student()
    assert register(a.usn, "same@example.com").status_code == 201
    assert register(b.usn, "same@example.com").status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"usn": "01FE23CSE001", "email": "not-an-email", "password": PASSWORD},
        {"usn": "01FE23CSE001", "email": "a@example.com", "password": "short"},
        {"usn": "01FE23CSE001", "email": "a@example.com"},
        {"usn": "SIM23CSE001", "email": "a@example.com", "password": PASSWORD},
    ],
)
def test_register_validation(api, payload):
    assert api.post("/api/auth/register", json=payload).status_code == 422


def test_login_success_and_token_works(api, make_student, register):
    student = make_student()
    register(student.usn, "login@example.com")
    token = sign_in_student(api, "login@example.com")
    assert api.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_login_failures_give_same_message(api, make_student, register):
    student = make_student()
    register(student.usn, "login@example.com")
    wrong_pw = api.post("/api/auth/login", json={"email": "login@example.com", "password": "wrong-password"})
    no_user = api.post("/api/auth/login", json={"email": "ghost@example.com", "password": PASSWORD})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


def test_me_requires_valid_token(api):
    assert api.get("/api/auth/me").status_code == 401
    assert api.get("/api/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_expired_token_rejected(api, make_student, register, db_session, monkeypatch):
    student = make_student()
    register(student.usn)
    db_session.refresh(student)
    monkeypatch.setattr(settings, "access_token_expire_minutes", -1)
    token = create_access_token(student.user_id, "student")
    assert api.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_token_signed_with_other_key_rejected(api, make_student, register, db_session):
    student = make_student()
    register(student.usn)
    db_session.refresh(student)
    forged = jwt.encode({"sub": str(student.user_id), "role": "student", "amr": ["pwd"]}, "x" * 40, algorithm="HS256")
    assert api.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_deactivated_user_rejected(api, make_student, register, db_session):
    student = make_student()
    token = register(student.usn).json()["access_token"]
    db_session.refresh(student)
    db_session.get(User, student.user_id).is_active = False
    db_session.flush()
    assert api.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    r = api.post("/api/auth/login", json={"email": "student@example.com", "password": PASSWORD})
    assert r.status_code == 401
