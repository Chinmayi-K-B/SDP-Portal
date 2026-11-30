import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.security import (
    DUMMY_HASH,
    create_access_token,
    hash_password,
    verify_password,
)
from app.db.session import get_db
from app.models import LoginOtp, Student, User
from app.core.config import settings
from app.schemas.auth import (
    LoginRequest, MeResponse, RegisterRequest, RegisterResponse, StudentOut, TokenResponse,
    AlternateEmailRequest, AlternateEmailVerifyRequest,
    PasswordOnlyRequest,
)
from app.services.rate_limit import limiter
from app.services.email import send_otp

router = APIRouter(prefix="/auth", tags=["auth"])

_DEMO_BRANCHES = {
    "BCS": ("Computer Science and Engineering", "B.E Computer Science"),
    "BEC": ("Electronics and Communication Engineering", "B.E Electronics and Communication"),
    "BEE": ("Electrical and Electronics Engineering", "B.E Electrical and Electronics"),
    "BEV": ("Electronics and VLSI Engineering", "B.E Electronics (VLSI)"),
    "BCI": ("Civil Engineering", "B.E Civil"),
    "BME": ("Mechanical Engineering", "B.E Mechanical"),
}


def _demo_student(usn: str) -> Student:
    department, program = _DEMO_BRANCHES[usn[6:9]]
    return Student(
        usn=usn,
        full_name=f"Demo Student ({usn})",
        department=department,
        semester=1,
        cgpa=Decimal("0.00"),
        backlog_count=0,
        fee_status="DUE",
        gender="Not specified (demo)",
        program=program,
        father_name="Demo placeholder",
        mother_name="Demo placeholder",
    )


@router.post("/register", response_model=RegisterResponse, status_code=201)
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    """Create a login for a student record, optionally creating a local demo record."""
    email = body.email.lower()

    student = db.scalar(select(Student).where(Student.usn == body.usn))
    create_demo_record = student is None and settings.auto_create_demo_students
    if student is None:
        if not create_demo_record:
            raise HTTPException(404, "No student record found for this USN.")
        student = _demo_student(body.usn)
    if student.user_id is not None:
        raise HTTPException(409, "This USN already has an account.")
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(409, "This email is already registered.")

    user = User(email=email, password_hash=hash_password(body.password), role="student")
    try:
        if create_demo_record:
            db.add(student)
        db.add(user)
        db.flush()
        student.user_id = user.id
        db.commit()
    except IntegrityError:  # two requests raced past the checks above
        db.rollback()
        raise HTTPException(409, "This USN or email is already registered.")

    return RegisterResponse()


def _throttle(request: Request, key: str, limit: int) -> None:
    wait = limiter.hit(key, limit)
    if wait:
        raise HTTPException(429, f"Too many attempts. Please wait {wait} seconds and try again.", headers={"Retry-After": str(wait)})


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _code_hash(code: str) -> str:
    secret = settings.otp_hmac_secret or settings.secret_key
    return hashlib.sha256(f"{secret}:{code}".encode()).hexdigest()


def _masked(address: str) -> str:
    local, domain = address.rsplit("@", 1)
    shown = (local[:1] + "***") if local else "***"
    return f"{shown}@{domain}"


def _issue_otp(db: Session, user: User, purpose: str, destination: str) -> LoginOtp:
    now = datetime.now(timezone.utc)
    recent = db.scalar(
        select(func.count(LoginOtp.id)).where(
            LoginOtp.user_id == user.id,
            LoginOtp.purpose == purpose,
            LoginOtp.created_at >= now - timedelta(hours=1),
        )
    ) or 0
    if recent >= settings.otp_codes_per_hour:
        raise HTTPException(429, "Too many verification codes requested. Please try again later.")

    db.query(LoginOtp).filter(
        LoginOtp.user_id == user.id,
        LoginOtp.purpose == purpose,
        LoginOtp.consumed_at.is_(None),
        LoginOtp.invalidated_at.is_(None),
    ).update({LoginOtp.invalidated_at: now})
    code = f"{secrets.randbelow(1000000):06d}"
    row = LoginOtp(
        user_id=user.id,
        challenge_id=secrets.token_urlsafe(32),
        code_hash=_code_hash(code),
        purpose=purpose,
        target_address=destination,
        expires_at=now + timedelta(minutes=settings.otp_valid_minutes),
    )
    db.add(row)
    db.flush()
    try:
        send_otp(destination, code, purpose)
    except Exception:
        db.rollback()
        raise HTTPException(503, "The verification email could not be sent. Please try again.")
    db.commit()
    return row


@router.post("/login")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)) -> TokenResponse:
    """Authenticate a student or administrator with an email and password."""
    ip = _client(request)
    _throttle(request, f"ip:{ip}", settings.ip_rate_limit_per_minute)
    _throttle(request, f"login:{ip}:{body.email.lower()}", settings.login_rate_limit_per_minute)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    password_ok = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    if user is None or not password_ok or not user.is_active:
        raise HTTPException(401, "Invalid email or password.")
    return TokenResponse(access_token=create_access_token(user.id, user.role))


@router.post("/alternate-email")
def add_alternate_email(
    body: AlternateEmailRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "student":
        raise HTTPException(403, "Student account required")
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(401, "Current password is incorrect.")
    email = str(body.email).lower()
    if email == user.email.lower():
        raise HTTPException(400, "This address cannot be used")
    primary_match = db.scalar(select(User.id).where(func.lower(User.email) == email))
    alternate_match = db.scalar(select(User.id).where(func.lower(User.alternate_email) == email))
    if primary_match is not None or alternate_match is not None:
        raise HTTPException(400, "This address cannot be used")
    row = _issue_otp(db, user, "alt_email", email)
    return {
        "otp_required": True,
        "challenge_id": row.challenge_id,
        "masked_destination": _masked(email),
        "expires_in": settings.otp_valid_minutes * 60,
        "resend_available_in": settings.otp_resend_cooldown_seconds,
    }


@router.post("/alternate-email/verify")
def verify_alternate_email(
    body: AlternateEmailVerifyRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = db.scalar(select(LoginOtp).where(
        LoginOtp.challenge_id == body.challenge_id,
        LoginOtp.user_id == user.id,
        LoginOtp.purpose == "alt_email",
    ))
    if row is None or row.consumed_at is not None or row.invalidated_at is not None:
        raise HTTPException(400, "This verification code is invalid or has expired.")
    now = datetime.now(timezone.utc)
    if row.expires_at <= now:
        raise HTTPException(400, "This verification code is invalid or has expired.")
    if row.attempts >= settings.otp_max_attempts:
        raise HTTPException(423, "This verification challenge is locked.")
    if row.code_hash != _code_hash(body.code):
        row.attempts += 1
        db.commit()
        raise HTTPException(400, "The verification code is incorrect.")
    email = row.target_address
    primary_match = db.scalar(select(User.id).where(func.lower(User.email) == email.lower()))
    alternate_match = db.scalar(select(User.id).where(
        User.id != user.id,
        func.lower(User.alternate_email) == email.lower(),
    ))
    if primary_match is not None or alternate_match is not None:
        raise HTTPException(400, "This address cannot be used")
    row.consumed_at = now
    user.alternate_email = email
    user.alternate_email_verified_at = now
    db.commit()
    return {"verified": True, "alternate_email": email}


@router.delete("/alternate-email")
def remove_alternate_email(
    body: PasswordOnlyRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "student":
        raise HTTPException(403, "Student account required")
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(401, "Current password is incorrect.")
    user.alternate_email = None
    user.alternate_email_verified_at = None
    db.commit()
    return {"removed": True}


@router.get("/me", response_model=MeResponse)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The signed-in user, with their student record when they have one."""
    student = db.scalar(select(Student).where(Student.user_id == user.id))
    return MeResponse(
        id=user.id,
        email=user.email,
        role=user.role,
        student=StudentOut.model_validate(student) if student else None,
        alternate_email=user.alternate_email,
        alternate_email_verified=bool(user.alternate_email_verified_at),
    )
