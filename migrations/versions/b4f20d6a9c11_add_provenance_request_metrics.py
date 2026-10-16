"""add quote provenance and observed request metrics

Revision ID: b4f20d6a9c11
Revises: 8bc14ef06a22
"""
from alembic import op
import sqlalchemy as sa


revision = "b4f20d6a9c11"
down_revision = "8bc14ef06a22"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.drop_constraint("ck_ride_location_update_test_only", type_="check")
    with op.batch_alter_table("driver_device_credentials") as batch:
        batch.drop_constraint("ck_driver_device_credential_test_only", type_="check")
    op.drop_column("guest_actions", "notification_simulated_at")
    op.add_column("drivers", sa.Column("source", sa.String(24), nullable=False, server_default="operator_provided"))
    op.execute("UPDATE drivers SET source = 'test_fixture' WHERE is_test_fixture")
    op.add_column("ride_location_updates", sa.Column("source", sa.String(24), nullable=False, server_default="driver_device_gps"))
    with op.batch_alter_table("drivers") as batch:
        batch.create_check_constraint("ck_driver_source", "source IN ('operator_provided', 'test_fixture')")
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.create_check_constraint("ck_ride_location_update_source", "source = 'driver_device_gps'")
    for table in ("ride_estimates", "delivery_quotes"):
        op.alter_column(table, "distance_meters", existing_type=sa.Integer(), nullable=True)
        op.alter_column(table, "duration_seconds", existing_type=sa.Integer(), nullable=True)
        op.add_column(table, sa.Column("pricing_source", sa.String(32), nullable=False, server_default="legacy_unverified"))
        op.add_column(table, sa.Column("routing_source", sa.String(32), nullable=False, server_default="unconfigured"))
    for table in ("rides", "deliveries"):
        op.add_column(table, sa.Column("pricing_source", sa.String(32), nullable=False, server_default="legacy_unverified"))
        op.add_column(table, sa.Column("routing_source", sa.String(32), nullable=False, server_default="unconfigured"))
    op.drop_column("delivery_quotes", "scenario")
    op.create_table(
        "request_observations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(8), nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("route", sa.String(120), nullable=False),
        sa.Column("method", sa.String(8), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Numeric(12, 3), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("environment IN ('test', 'live')", name="ck_request_observation_environment"),
        sa.CheckConstraint("source IN ('application', 'driver_device', 'public', 'unknown')", name="ck_request_observation_source"),
        sa.CheckConstraint("status_code BETWEEN 100 AND 599", name="ck_request_observation_status"),
        sa.CheckConstraint("latency_ms >= 0", name="ck_request_observation_latency"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_request_observations_time", "request_observations", ["occurred_at"])
    op.create_index("ix_request_observations_dimensions", "request_observations", ["environment", "source", "occurred_at"])
    op.create_table(
        "ride_driver_status_updates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("update_id", sa.Uuid(), nullable=False),
        sa.Column("ride_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("device_credential_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(8), nullable=False),
        sa.Column("target_status", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["device_credential_id", "assignment_id", "application_id", "environment"],
            ["driver_device_credentials.id", "driver_device_credentials.assignment_id", "driver_device_credentials.application_id", "driver_device_credentials.environment"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("device_credential_id", "update_id", name="uq_driver_status_update_retry"),
    )


def downgrade():
    op.drop_table("ride_driver_status_updates")
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.drop_constraint("ck_ride_location_update_source", type_="check")
    with op.batch_alter_table("drivers") as batch:
        batch.drop_constraint("ck_driver_source", type_="check")
    op.drop_column("ride_location_updates", "source")
    op.drop_column("drivers", "source")
    op.drop_index("ix_request_observations_dimensions", table_name="request_observations")
    op.drop_index("ix_request_observations_time", table_name="request_observations")
    op.drop_table("request_observations")
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.create_check_constraint("ck_ride_location_update_test_only", "environment = 'test'")
    with op.batch_alter_table("driver_device_credentials") as batch:
        batch.create_check_constraint("ck_driver_device_credential_test_only", "environment = 'test'")
    op.add_column("guest_actions", sa.Column("notification_simulated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("delivery_quotes", sa.Column("scenario", sa.String(24), nullable=False, server_default="normal"))
    for table in ("rides", "deliveries"):
        op.drop_column(table, "routing_source")
        op.drop_column(table, "pricing_source")
    for table in ("ride_estimates", "delivery_quotes"):
        op.drop_column(table, "routing_source")
        op.drop_column(table, "pricing_source")
        op.alter_column(table, "duration_seconds", existing_type=sa.Integer(), nullable=False)
        op.alter_column(table, "distance_meters", existing_type=sa.Integer(), nullable=False)
