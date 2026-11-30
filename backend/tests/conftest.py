"""Backend tests run against the real PostgreSQL database configured in backend/.env.

Prerequisites: `alembic upgrade head` and `python -m app.db.seed` have been run.
Every test that writes data uses a transaction that is rolled back, so tests leave no rows behind;
uploaded files go to a temporary folder.
"""
import json
import struct
import zlib
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import engine, get_db
from app.main import app
from app.core.request_types import REQUEST_TYPES
from app.models import DocumentType, Student

settings.otp_email_backend = "memory"

PASSWORD = "Passw0rd!x"


def make_png() -> bytes:
    """A tiny valid 1x1 PNG."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixel = zlib.compress(b"\x00\xff\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixel) + chunk(b"IEND", b"")


PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
PNG_BYTES = make_png()


def _valid_value(f: dict):
    kind = f["type"]
    return {
        "number": lambda: f["min"], "select": lambda: f["options"][0], "tel": lambda: "9876543210",
        "email": lambda: "student@example.com", "decimal": lambda: "8.50", "date": lambda: "2024-05-30",
        "year": lambda: 2022, "month_year": lambda: {"month": 5, "year": 2024}, "amount_input": lambda: "1500.00",
    }.get(kind, lambda: "Test")()


def valid_details(code: str, srn: str | None = None) -> dict:
    """Valid values for every student-entered field of a request type (see app/core/request_types.py).

    Prefilled fields are NOT posted (the server fills them). Tables get two selected rows; the name-correction forms get one
    changed name; the Transcript's Confirm USN needs the student's USN (`srn`; the internal key is kept for compatibility).
    """
    values = {}
    for f in REQUEST_TYPES[code]["fields"]:
        kind = f["type"]
        if kind in ("readonly", "amount", "info", "address"):  # an address is only needed for delivery by post (tests add it)
            continue
        if kind == "confirm":
            values[f["name"]] = srn or "01FE23BEV001"
        elif kind == "table":
            sem = ["1", "2"]
            rows = []
            for i in range(2):
                row = {c["name"]: ({"semester": sem[i]}.get(c["name"]) or _valid_value(c)) for c in f["columns"]}
                if f.get("row_select"):
                    row["selected"] = True
                rows.append(row)
            values[f["name"]] = rows
        elif f["name"].startswith("corrected_") and f["name"] != "corrected_name":
            continue
        elif f["name"] == "corrected_name":
            values[f["name"]] = "Corrected Test Name"
        else:
            values[f["name"]] = _valid_value(f)
    return values


def code_for_id(doc_type_id: int) -> str | None:
    with engine.connect() as conn:
        return conn.execute(
            select(DocumentType.code).where(DocumentType.id == doc_type_id)
        ).scalar()


def submission(doc_type_id, files=(), fill=None, details=None, categories=None, srn=None):
    """Build (data, parts) for POST /api/applications.

    `files` = (name, bytes, content_type) tuples, mapped onto the request type's document slots in order.
    Required slots left unfilled are topped up with `fill` bytes (default: a tiny PNG) so tests that
    care about something else still submit a complete, valid application. For a document type with no
    online configuration only the type id is sent (the API must reject it).
    """
    code = code_for_id(doc_type_id)
    data = {"document_type_id": str(doc_type_id)}
    if code not in REQUEST_TYPES:
        return data, None
    slots = [d["code"] for d in REQUEST_TYPES[code]["documents"]]
    if details is None:
        details = valid_details(code, srn=srn)
    required = [d["code"] for d in REQUEST_TYPES[code]["documents"] if d["required"]]
    items = [(slots[i] if i < len(slots) else f"extra{i}", f) for i, f in enumerate(files)]
    have = {c for c, _ in items}
    for c in required:
        if c not in have:
            items.append((c, (f"{c}.png", fill if fill is not None else PNG_BYTES, "image/png")))
    if categories is not None:
        items = [(c, f) for c, (_, f) in zip(categories, items)]
    data["form_data"] = json.dumps(details)
    data["file_categories"] = [c for c, _ in items]
    parts = [("files", f) for _, f in items]
    return data, parts or None


@pytest.fixture(scope="session")
def client() -> TestClient:
    """Plain client for endpoints that need no data isolation (health checks, CORS)."""
    return TestClient(app)


@pytest.fixture
def db_session():
    connection = engine.connect()
    outer = connection.begin()
    # expire_on_commit=False and autoflush=False mirror the production SessionLocal
    # (app/db/session.py). With SQLAlchemy's defaults, commits expire loaded objects, which hid a
    # real stale-collection bug in payment/initiate's response from the whole test suite.
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
        autoflush=False,
    )
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    return tmp_path


@pytest.fixture
def api(db_session, upload_dir):
    """Client whose requests use the rolled-back test session and a temporary upload folder."""
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def make_student(db_session):
    counter = {"n": 0}

    def _make(usn: str | None = None, **overrides) -> Student:
        counter["n"] += 1
        student = Student(
            usn=usn or f"01FE23BEV{counter['n']:03d}",
            full_name=overrides.pop("full_name", "Test Student"),
            department="Computer Science and Engineering",
            semester=8,
            cgpa=Decimal("8.50"),
            **{"gender": "Female", "program": "B.E Computer Science", "father_name": "Test Father",
               "mother_name": "Test Mother", **overrides},
        )
        db_session.add(student)
        db_session.flush()
        return student

    return _make


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    from app.services.rate_limit import limiter

    limiter.reset()
    yield
    limiter.reset()


def sign_in_student(api, email: str, password: str = PASSWORD) -> str:
    """Sign in with email and password; returns the access token."""
    r = api.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200 and r.json().get("access_token"), r.text
    return r.json()["access_token"]


class _SignedIn:
    """Stands in for the registration response in tests that only need the student's token."""
    status_code = 201

    def __init__(self, token):
        self._token = token

    def json(self):
        return {"access_token": self._token, "token_type": "bearer"}


@pytest.fixture
def register_raw(api):
    def _register(usn: str, email: str = "student@example.com", password: str = PASSWORD):
        return api.post("/api/auth/register", json={"usn": usn, "email": email, "password": password})

    return _register


@pytest.fixture
def register(api, register_raw):
    """Register and return a token for tests that need an authenticated student.

    On a registration failure the real error response is returned.
    """
    def _register(usn: str, email: str = "student@example.com", password: str = PASSWORD):
        r = register_raw(usn, email, password)
        if r.status_code != 201:
            return r
        return _SignedIn(sign_in_student(api, email.lower(), password))

    return _register


@pytest.fixture
def student_auth(make_student, register):
    """A registered student: returns (student, auth headers)."""
    student = make_student()
    token = register(student.usn).json()["access_token"]
    return student, {"Authorization": f"Bearer {token}"}


@pytest.fixture
def doc_type(db_session) -> DocumentType:
    """A simple, deterministic request type (one upload slot that expects the USN, no Confirm-USN field)."""
    return db_session.scalar(select(DocumentType).where(DocumentType.code == "MIGRATION_CERTIFICATE"))


@pytest.fixture
def two_slot_type(db_session) -> DocumentType:
    """A request type with two required upload slots (court affidavit + police complaint) and a table."""
    return db_session.scalar(select(DocumentType).where(DocumentType.code == "DUPLICATE_GRADE_CARD"))
