"""phase 1: pricing snapshots, transaction references, refunds, additional-document requests

Additive only (nothing is dropped or rewritten except back-filling the new transaction_ref column).

Revision ID: d1f4a7b92c30
Revises: c5d8e2a0b713
Create Date: 2026-11-20 09:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'd1f4a7b92c30'
down_revision: Union[str, Sequence[str], None] = 'c5d8e2a0b713'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    op.add_column('applications', sa.Column('pricing_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=True))

    op.add_column('transactions', sa.Column('transaction_ref', sa.String(length=40), nullable=True))
    op.add_column('transactions', sa.Column('pricing_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('transactions', sa.Column('is_sandbox', sa.Boolean(), server_default=sa.text('true'), nullable=False))
    op.add_column('transactions', sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True))
    # Existing payments are all sandbox payments; give each a stable reference without inventing anything else.
    conn.execute(sa.text("UPDATE transactions SET transaction_ref = 'SBX-LEGACY-' || id WHERE transaction_ref IS NULL"))
    op.create_unique_constraint('uq_transactions_transaction_ref', 'transactions', ['transaction_ref'])
    # One SUCCESS per application. Skipped (not failed) if old data already has two, so the migration never blocks on bad history.
    dupes = conn.execute(sa.text(
        "SELECT count(*) FROM (SELECT application_id FROM transactions WHERE payment_status = 'SUCCESS' "
        "GROUP BY application_id HAVING count(*) > 1) d")).scalar()
    if not dupes:
        op.create_index('uq_transactions_one_success_per_application', 'transactions', ['application_id'], unique=True,
                        postgresql_where=sa.text("payment_status = 'SUCCESS'"))

    op.create_table(
        'additional_document_requests',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('application_id', sa.Integer(), sa.ForeignKey('applications.id', ondelete='CASCADE'), nullable=False),
        sa.Column('requested_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('requested_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('required_documents', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('status', sa.String(length=12), server_default='OPEN', nullable=False),
        sa.Column('resume_status', sa.String(length=30), nullable=False),
        sa.Column('fulfilled_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_additional_document_requests_application_id', 'additional_document_requests', ['application_id'])
    op.create_index('uq_one_open_additional_request', 'additional_document_requests', ['application_id'], unique=True,
                    postgresql_where=sa.text("status = 'OPEN'"))

    op.add_column('uploaded_documents', sa.Column('additional_request_id', sa.Integer(), nullable=True))
    op.add_column('uploaded_documents', sa.Column('additional_item_index', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_uploaded_documents_additional_request', 'uploaded_documents', 'additional_document_requests',
                          ['additional_request_id'], ['id'], ondelete='SET NULL')
    op.create_index('ix_uploaded_documents_additional_request_id', 'uploaded_documents', ['additional_request_id'])

    op.create_table(
        'refunds',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('application_id', sa.Integer(), sa.ForeignKey('applications.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('transaction_id', sa.Integer(), sa.ForeignKey('transactions.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('amount', sa.Numeric(10, 2), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='REFUND_PENDING', nullable=False),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('gateway_reference', sa.String(length=60), nullable=True),
        sa.Column('is_sandbox', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('failure_reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('initiated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('amount >= 0', name='refund_amount_non_negative'),
        sa.UniqueConstraint('transaction_id', name='uq_refunds_transaction_id'),
    )
    op.create_index('ix_refunds_application_id', 'refunds', ['application_id'])
    op.create_table(
        'refund_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('refund_id', sa.Integer(), sa.ForeignKey('refunds.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('actor_user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
    )
    op.create_index('ix_refund_events_refund_id', 'refund_events', ['refund_id'])


def downgrade() -> None:
    op.drop_table('refund_events')
    op.drop_table('refunds')
    op.drop_index('ix_uploaded_documents_additional_request_id', table_name='uploaded_documents')
    op.drop_constraint('fk_uploaded_documents_additional_request', 'uploaded_documents', type_='foreignkey')
    op.drop_column('uploaded_documents', 'additional_item_index')
    op.drop_column('uploaded_documents', 'additional_request_id')
    op.drop_table('additional_document_requests')
    op.execute("DROP INDEX IF EXISTS uq_transactions_one_success_per_application")
    op.drop_constraint('uq_transactions_transaction_ref', 'transactions', type_='unique')
    for col in ('completed_at', 'is_sandbox', 'pricing_snapshot', 'transaction_ref'):
        op.drop_column('transactions', col)
    op.drop_column('applications', 'pricing_snapshot')
