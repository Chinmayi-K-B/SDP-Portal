"""Seed reference data. Safe to run repeatedly (idempotent).

Usage (from the backend/ folder):  python -m app.db.seed
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models import DocumentType

# The 11 application types of the university's online form (Session 7.4); the display order is REQUEST_TYPES[..]['order']. Fees are intentionally NOT seeded here.
DOCUMENT_TYPES = [
    ("MIGRATION_CERTIFICATE", "Migration Certificate"),
    ("PROVISIONAL_DEGREE_CERTIFICATE", "Duplicate Provisional Degree Certificate (PDC)"),
    ("NAME_CORRECTION_GRADE_CARD", "Name Correction in Original Grade Cards"),
    ("NAME_CORRECTION_DEGREE_CERTIFICATE", "Name Correction in Original Degree Certificate"),
    ("DUPLICATE_GRADE_CARD", "Duplicate Grade Cards"),
    ("DUPLICATE_DEGREE_CERTIFICATE", "Duplicate Degree Certificate"),
    ("PHD_COURSEWORK_COMPLETION", "Course Work Completion Certificate (PhD)"),
    ("DUPLICATE_HALL_TICKET", "Duplicate Hall Ticket"),
    ("TRANSCRIPT", "Transcript"),
    ("MPC_FORM", "MPC Form"),
    ("OTHER_FORMS", "Other Forms"),
]


def seed_document_types(db: Session) -> int:
    """Insert any missing document types. Returns how many were added."""
    existing = set(db.scalars(select(DocumentType.code)).all())
    added = 0
    for code, name in DOCUMENT_TYPES:
        if code not in existing:
            db.add(DocumentType(code=code, name=name))
            added += 1
    db.commit()
    return added


if __name__ == "__main__":
    with SessionLocal() as session:
        added = seed_document_types(session)
    print(f"Seed complete: {added} document type(s) added.")
