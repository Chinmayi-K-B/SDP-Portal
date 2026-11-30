"""university application forms: student prefill columns, applications.fee_amount, 11 document types

Additive. Data migration: renames the 4 existing document types (codes unchanged) and inserts the 7 new ones,
because app/db/seed.py only inserts missing codes and would never rename an existing row.

Revision ID: c5d8e2a0b713
Revises: 9a4e2c7d1f05
Create Date: 2026-11-10 09:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'c5d8e2a0b713'
down_revision: Union[str, Sequence[str], None] = '9a4e2c7d1f05'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# code -> name (university order). The first four exist already and are only renamed.
NAMES = {
    "MIGRATION_CERTIFICATE": "Migration Certificate",
    "PROVISIONAL_DEGREE_CERTIFICATE": "Duplicate Provisional Degree Certificate (PDC)",
    "NAME_CORRECTION_GRADE_CARD": "Name Correction in Original Grade Cards",
    "NAME_CORRECTION_DEGREE_CERTIFICATE": "Name Correction in Original Degree Certificate",
    "DUPLICATE_GRADE_CARD": "Duplicate Grade Cards",
    "DUPLICATE_DEGREE_CERTIFICATE": "Duplicate Degree Certificate",
    "PHD_COURSEWORK_COMPLETION": "Course Work Completion Certificate (PhD)",
    "DUPLICATE_HALL_TICKET": "Duplicate Hall Ticket",
    "TRANSCRIPT": "Transcript",
    "MPC_FORM": "MPC Form",
    "OTHER_FORMS": "Other Forms",
}
LEGACY_NAMES = {
    "TRANSCRIPT": "Transcript",
    "MIGRATION_CERTIFICATE": "Migration Certificate",
    "DUPLICATE_GRADE_CARD": "Duplicate Grade Card",
    "PROVISIONAL_DEGREE_CERTIFICATE": "Provisional Degree Certificate",
}


def upgrade() -> None:
    for col, size in (("gender", 20), ("program", 150), ("father_name", 150), ("mother_name", 150)):
        op.add_column('students', sa.Column(col, sa.String(length=size), nullable=True))
    op.add_column('applications', sa.Column('fee_amount', sa.Numeric(precision=10, scale=2), nullable=True))

    conn = op.get_bind()
    for code, name in NAMES.items():
        existing = conn.execute(sa.text("SELECT id FROM document_types WHERE code = :c"), {"c": code}).scalar()
        if existing is None:
            conn.execute(sa.text("INSERT INTO document_types (code, name, is_active) VALUES (:c, :n, true)"),
                         {"c": code, "n": name})
        else:
            conn.execute(sa.text("UPDATE document_types SET name = :n WHERE code = :c"), {"c": code, "n": name})


def downgrade() -> None:
    conn = op.get_bind()
    for code, name in LEGACY_NAMES.items():
        conn.execute(sa.text("UPDATE document_types SET name = :n WHERE code = :c"), {"c": code, "n": name})
    # Remove the new types only when nothing refers to them: a downgrade never deletes applications.
    conn.execute(sa.text(
        "DELETE FROM document_types WHERE code NOT IN :legacy AND id NOT IN (SELECT document_type_id FROM applications)"
    ).bindparams(sa.bindparam("legacy", expanding=True, value=list(LEGACY_NAMES))))
    op.drop_column('applications', 'fee_amount')
    for col in ("mother_name", "father_name", "program", "gender"):
        op.drop_column('students', col)
