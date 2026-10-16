"""rename GPS location provenance to device-reported

Revision ID: c6e81a7b4d20
Revises: b4f20d6a9c11
"""
from alembic import op
import sqlalchemy as sa


revision = "c6e81a7b4d20"
down_revision = "b4f20d6a9c11"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.drop_constraint("ck_ride_location_update_source", type_="check")
    op.execute(
        "UPDATE ride_location_updates "
        "SET source = 'driver_device_reported' "
        "WHERE source = 'driver_device_gps'"
    )
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.alter_column(
            "source",
            existing_type=sa.String(24),
            type_=sa.String(32),
            existing_nullable=False,
            existing_server_default=sa.text("'driver_device_gps'"),
            server_default="driver_device_reported",
        )
        batch.create_check_constraint(
            "ck_ride_location_update_source",
            "source = 'driver_device_reported'",
        )


def downgrade():
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.drop_constraint("ck_ride_location_update_source", type_="check")
    op.execute(
        "UPDATE ride_location_updates "
        "SET source = 'driver_device_gps' "
        "WHERE source = 'driver_device_reported'"
    )
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.alter_column(
            "source",
            existing_type=sa.String(32),
            type_=sa.String(24),
            existing_nullable=False,
            existing_server_default=sa.text("'driver_device_reported'"),
            server_default="driver_device_gps",
        )
        batch.create_check_constraint(
            "ck_ride_location_update_source",
            "source = 'driver_device_gps'",
        )
