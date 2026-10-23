"""add the simulation settings

Revision ID: e6b3d5f7a9c1
Revises: d5a8c1e3f7b9
Create Date: 2026-10-20 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "e6b3d5f7a9c1"
down_revision = "d5a8c1e3f7b9"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "simulation_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dispatch_delay_seconds", sa.Integer(), nullable=False, server_default=sa.text("6")),
        sa.Column("offer_window_seconds", sa.Integer(), nullable=False, server_default=sa.text("120")),
        sa.Column("progress_delay_seconds", sa.Integer(), nullable=False, server_default=sa.text("8")),
        sa.Column("driver_response_count", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("dispatch_delay_seconds >= 0", name="ck_simulation_dispatch_delay"),
        sa.CheckConstraint("offer_window_seconds >= 0", name="ck_simulation_offer_window"),
        sa.CheckConstraint("progress_delay_seconds >= 0", name="ck_simulation_progress_delay"),
        sa.CheckConstraint("driver_response_count > 0", name="ck_simulation_driver_count"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        "INSERT INTO simulation_settings "
        "(id, dispatch_delay_seconds, offer_window_seconds, progress_delay_seconds, "
        "driver_response_count, updated_at) VALUES (1, 6, 120, 8, 3, CURRENT_TIMESTAMP)"
    )


def downgrade():
    op.drop_table("simulation_settings")
