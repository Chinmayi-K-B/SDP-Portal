"""Create (or promote) an administrator login.  Admins cannot self-register: registration only ever makes students.

    python -m app.db.create_admin --email admin@example.com              (prompts for the password)
    ADMIN_PASSWORD=... python -m app.db.create_admin --email admin@example.com   (non-interactive, e.g. docker compose exec)

Re-running for an existing admin email updates that account's password. An email that already belongs to a STUDENT is
refused (it is never silently converted).
"""
import argparse
import getpass
import os
import sys

from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import User

MIN_PASSWORD_LENGTH = 8  # same minimum the student registration enforces


def create_admin(email: str, password: str, db=None) -> str:
    email = email.strip().lower()
    if "@" not in email:
        raise ValueError("Enter a valid email address.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"The password must be at least {MIN_PASSWORD_LENGTH} characters.")
    own_session = db is None
    db = db or SessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == email))
        if user is not None and user.role != "admin":
            raise ValueError(f"{email} already belongs to a student account; use a different email for the admin.")
        if user is None:
            db.add(User(email=email, password_hash=hash_password(password), role="admin"))
            action = "created"
        else:
            user.password_hash = hash_password(password)
            user.is_active = True
            action = "updated (password reset)"
        db.commit() if own_session else db.flush()  # a caller-supplied session (tests) decides when to commit
    finally:
        if own_session:
            db.close()
    return action


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an administrator login.")
    parser.add_argument("--email", required=True)
    args = parser.parse_args()
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
    try:
        print(f"Admin {args.email.strip().lower()} {create_admin(args.email, password)}.")
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
