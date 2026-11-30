"""phase 4: delivery address and postal tracking

Additive only.

Revision ID: a8c3e6f1b5d7
Revises: f7b2d5c8a914
Create Date: 2026-12-05 09:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'a8c3e6f1b5d7'
down_revision: Union[str, Sequence[str], None] = 'f7b2d5c8a914'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('applications', sa.Column('delivery_address', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_table(
        'postal_tracking',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('application_id', sa.Integer(), sa.ForeignKey('applications.id', ondelete='CASCADE'), nullable=False),
        sa.Column('provider', sa.String(length=80), nullable=True),
        sa.Column('tracking_id', sa.String(length=80), nullable=True),
        sa.Column('dispatch_date', sa.Date(), nullable=True),
        sa.Column('status', sa.String(length=20), server_default='NOT_DISPATCHED', nullable=False),
        sa.Column('remarks', sa.Text(), nullable=True),
        sa.Column('tracking_url', sa.String(length=500), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.UniqueConstraint('application_id', name='uq_postal_tracking_application_id'),
    )
    op.create_table(
        'postal_tracking_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('tracking_id', sa.Integer(), sa.ForeignKey('postal_tracking.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('actor_user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
    )
    op.create_index('ix_postal_tracking_events_tracking_id', 'postal_tracking_events', ['tracking_id'])


def downgrade() -> None:
    op.drop_table('postal_tracking_events')
    op.drop_table('postal_tracking')
    op.drop_column('applications', 'delivery_address')
