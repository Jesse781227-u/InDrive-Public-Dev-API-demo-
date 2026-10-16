"""add synthetic ride locations

Revision ID: 7d2caacb4b31
Revises: 96f2b5e7d99b
Create Date: 2026-10-16 00:52:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = "7d2caacb4b31"
down_revision = "96f2b5e7d99b"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ride_locations",
        sa.Column("ride_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("synthetic", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "latitude >= -90 AND latitude <= 90",
            name="ck_ride_location_latitude",
        ),
        sa.CheckConstraint(
            "longitude >= -180 AND longitude <= 180",
            name="ck_ride_location_longitude",
        ),
        sa.CheckConstraint("synthetic IS TRUE", name="ck_ride_location_synthetic"),
        sa.ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("ride_id"),
    )


def downgrade():
    op.drop_table("ride_locations")
