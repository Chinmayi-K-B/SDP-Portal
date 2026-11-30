"""student email OTP sign-in: login_otps table

Additive only.

Revision ID: e3a9c1d4f6b2
Revises: d1f4a7b92c30
Create Date: 2026-11-25 09:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'e3a9c1d4f6b2'
down_revision: Union[str, Sequence[str], None] = 'd1f4a7b92c30'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'login_otps',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('challenge_id', sa.String(length=64), nullable=False),
        sa.Column('code_hash', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('invalidated_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('challenge_id', name='uq_login_otps_challenge_id'),
    )
    op.create_index('ix_login_otps_user_id', 'login_otps', ['user_id'])


def downgrade() -> None:
    op.drop_table('login_otps')
