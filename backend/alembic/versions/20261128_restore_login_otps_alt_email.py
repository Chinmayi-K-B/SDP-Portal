"""restore login OTP and add alternate email

Revision ID: c3d9e7a1f4b5
Revises: c2e7a91f4b60
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3d9e7a1f4b5"
down_revision: Union[str, Sequence[str], None] = "c2e7a91f4b60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "login_otps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("challenge_id", sa.String(length=64), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=20), nullable=False),
        sa.Column("target_address", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("challenge_id", name="uq_login_otps_challenge_id"),
    )
    op.create_index("ix_login_otps_user_id", "login_otps", ["user_id"])
    op.add_column("users", sa.Column("alternate_email", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("alternate_email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_users_alternate_email_ci", "users", [sa.text("lower(alternate_email)")],
                    unique=True, postgresql_where=sa.text("alternate_email IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("ix_users_alternate_email_ci", table_name="users")
    op.drop_column("users", "alternate_email_verified_at")
    op.drop_column("users", "alternate_email")
    op.drop_index("ix_login_otps_user_id", table_name="login_otps")
    op.drop_table("login_otps")
