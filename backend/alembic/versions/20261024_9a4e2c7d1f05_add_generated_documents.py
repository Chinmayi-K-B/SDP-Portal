"""add generated_documents (the PDF produced for a verified application)

Additive only: one new table, no existing table or row is touched.

Revision ID: 9a4e2c7d1f05
Revises: 7b3c1a9e5d42
Create Date: 2026-10-24 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '9a4e2c7d1f05'
down_revision: Union[str, Sequence[str], None] = '7b3c1a9e5d42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'generated_documents',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('application_id', sa.Integer(), nullable=False),
        sa.Column('stored_path', sa.String(length=255), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('content_type', sa.String(length=100), server_default='application/pdf', nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('reference_number', sa.String(length=60), nullable=False),
        sa.Column('generated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('generated_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['application_id'], ['applications.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['generated_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_generated_documents_application_id'), 'generated_documents', ['application_id'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_generated_documents_application_id'), table_name='generated_documents')
    op.drop_table('generated_documents')
