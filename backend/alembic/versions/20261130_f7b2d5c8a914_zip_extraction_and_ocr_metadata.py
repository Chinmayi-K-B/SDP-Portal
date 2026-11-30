"""phase 3: extracted ZIP members as documents, malware-scan marker, OCR confidence/method

Additive only.

Revision ID: f7b2d5c8a914
Revises: e3a9c1d4f6b2
Create Date: 2026-11-30 09:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'f7b2d5c8a914'
down_revision: Union[str, Sequence[str], None] = 'e3a9c1d4f6b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('uploaded_documents', sa.Column('parent_document_id', sa.Integer(), nullable=True))
    op.add_column('uploaded_documents', sa.Column('archive_member_name', sa.String(length=300), nullable=True))
    op.add_column('uploaded_documents', sa.Column('malware_scan', sa.String(length=20), server_default='NOT_SCANNED', nullable=False))
    op.create_foreign_key('fk_uploaded_documents_parent', 'uploaded_documents', 'uploaded_documents',
                          ['parent_document_id'], ['id'], ondelete='CASCADE')
    op.create_index('ix_uploaded_documents_parent_document_id', 'uploaded_documents', ['parent_document_id'])
    op.add_column('ocr_results', sa.Column('confidence', sa.Float(), nullable=True))
    op.add_column('ocr_results', sa.Column('method', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('ocr_results', 'method')
    op.drop_column('ocr_results', 'confidence')
    op.drop_index('ix_uploaded_documents_parent_document_id', table_name='uploaded_documents')
    op.drop_constraint('fk_uploaded_documents_parent', 'uploaded_documents', type_='foreignkey')
    op.drop_column('uploaded_documents', 'malware_scan')
    op.drop_column('uploaded_documents', 'archive_member_name')
    op.drop_column('uploaded_documents', 'parent_document_id')
