"""persist retry-safe sandbox signup responses

Revision ID: d4e5f6a7b8c9
Revises: a1c2e3f4b5d6
Create Date: 2026-10-23 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = "d4e5f6a7b8c9"
down_revision = "a1c2e3f4b5d6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "developer_signup_idempotency",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_digest", sa.String(length=64), nullable=False),
        sa.Column("key_digest", sa.String(length=64), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("response_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_digest", "key_digest", name="uq_developer_signup_source_key"
        ),
    )
    op.create_index(
        "ix_developer_signup_expiry",
        "developer_signup_idempotency",
        ["expires_at"],
    )


def downgrade():
    op.drop_index(
        "ix_developer_signup_expiry", table_name="developer_signup_idempotency"
    )
    op.drop_table("developer_signup_idempotency")
