"""record API usage against the calling application

Revision ID: a1c2e3f4b5d6
Revises: f7c2e4a8b1d5
Create Date: 2026-10-23 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "a1c2e3f4b5d6"
down_revision = "f7c2e4a8b1d5"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "request_observations",
        sa.Column("application_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_request_observations_application_id_applications",
        "request_observations",
        "applications",
        ["application_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_request_observations_application_time",
        "request_observations",
        ["application_id", "occurred_at"],
    )


def downgrade():
    op.drop_index("ix_request_observations_application_time", table_name="request_observations")
    op.drop_constraint(
        "fk_request_observations_application_id_applications",
        "request_observations",
        type_="foreignkey",
    )
    op.drop_column("request_observations", "application_id")
