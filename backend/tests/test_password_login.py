"""Student password sign-in without email verification."""

from secrets import randbelow, token_hex

from tests.conftest import PASSWORD
from app.services.email import memory_messages


def test_student_login_returns_token_without_sending_email(api, make_student, register_raw):
    student = make_student(usn=f"01FE26BME{randbelow(900) + 100:03d}")
    email = f"password-login-{token_hex(8)}@example.com"
    assert register_raw(student.usn, email).status_code == 201
    memory_messages.clear()

    response = api.post(
        "/api/auth/login",
        json={"email": email, "password": PASSWORD},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["access_token"]
    assert body["token_type"] == "bearer"
    assert "otp_required" not in body
    assert memory_messages == []
    me = api.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["student"]["usn"] == student.usn


def test_otp_endpoints_are_removed(api):
    assert api.post(
        "/api/auth/otp/verify",
        json={"challenge_id": "unused-challenge", "code": "123456"},
    ).status_code == 404
    assert api.post(
        "/api/auth/otp/resend",
        json={"challenge_id": "unused-challenge"},
    ).status_code == 404
