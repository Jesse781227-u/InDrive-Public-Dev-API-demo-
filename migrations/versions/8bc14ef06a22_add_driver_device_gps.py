"""replace synthetic ride locations with device-reported GPS updates

Revision ID: 8bc14ef06a22
Revises: 7d2caacb4b31
Create Date: 2026-10-16 01:30:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = "8bc14ef06a22"
down_revision = "7d2caacb4b31"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "drivers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("vehicle_summary", sa.JSON(), nullable=False),
        sa.Column("is_test_fixture", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("id", "application_id", "environment"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_drivers_tenant", "drivers", ["application_id", "environment"])
    op.execute(
        sa.text(
            "INSERT INTO drivers (id, application_id, environment, display_name, vehicle_summary, is_test_fixture) "
            "SELECT id, application_id, environment, display_name, vehicle_summary, synthetic "
            "FROM synthetic_drivers"
        )
    )

    with op.batch_alter_table(
        "ride_driver_assignments",
        naming_convention={
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        },
    ) as batch_op:
        foreign_keys = sa.inspect(op.get_bind()).get_foreign_keys("ride_driver_assignments")
        driver_fk = next(fk for fk in foreign_keys if fk["referred_table"] == "synthetic_drivers")
        batch_op.drop_constraint(
            driver_fk["name"] or "fk_ride_driver_assignments_driver_id_synthetic_drivers",
            type_="foreignkey",
        )
        batch_op.create_foreign_key(
            "fk_ride_driver_assignments_driver_id_drivers",
            "drivers",
            ["driver_id", "application_id", "environment"],
            ["id", "application_id", "environment"],
            ondelete="RESTRICT",
        )
        batch_op.drop_constraint("uq_driver_single_assignment", type_="unique")
        batch_op.create_unique_constraint(
            "uq_ride_driver_assignment_tenant",
            ["id", "application_id", "environment"],
        )
        batch_op.create_unique_constraint(
            "uq_ride_driver_assignment_ride_tenant",
            ["id", "ride_id", "application_id", "environment"],
        )

    op.drop_table("synthetic_drivers")
    op.drop_table("ride_locations")
    with op.batch_alter_table("ride_estimates") as batch_op:
        batch_op.drop_column("scenario")
    with op.batch_alter_table("rides") as batch_op:
        batch_op.drop_column("scenario")
    op.create_table(
        "driver_device_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("device_name", sa.String(length=80), nullable=False),
        sa.Column("secret_hash", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id", "application_id", "environment"],
            [
                "ride_driver_assignments.id",
                "ride_driver_assignments.application_id",
                "ride_driver_assignments.environment",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("environment = 'test'", name="ck_driver_device_credential_test_only"),
        sa.UniqueConstraint("assignment_id", name="uq_driver_device_credential_assignment"),
        sa.UniqueConstraint("id", "application_id", "environment", name="uq_driver_device_credential_tenant"),
        sa.UniqueConstraint(
            "id",
            "assignment_id",
            "application_id",
            "environment",
            name="uq_driver_device_credential_assignment_tenant",
        ),
        sa.UniqueConstraint("public_id", name="uq_driver_device_credential_public"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_driver_device_credentials_tenant",
        "driver_device_credentials",
        ["application_id", "environment"],
    )
    op.create_table(
        "ride_location_updates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("update_id", sa.Uuid(), nullable=False),
        sa.Column("ride_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("device_credential_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("accuracy_meters", sa.Numeric(precision=7, scale=2), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "latitude >= -90 AND latitude <= 90",
            name="ck_ride_location_update_latitude",
        ),
        sa.CheckConstraint(
            "longitude >= -180 AND longitude <= 180",
            name="ck_ride_location_update_longitude",
        ),
        sa.CheckConstraint(
            "accuracy_meters > 0 AND accuracy_meters <= 100",
            name="ck_ride_location_update_accuracy",
        ),
        sa.CheckConstraint("environment = 'test'", name="ck_ride_location_update_test_only"),
        sa.ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id", "ride_id", "application_id", "environment"],
            [
                "ride_driver_assignments.id",
                "ride_driver_assignments.ride_id",
                "ride_driver_assignments.application_id",
                "ride_driver_assignments.environment",
            ],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["device_credential_id", "assignment_id", "application_id", "environment"],
            [
                "driver_device_credentials.id",
                "driver_device_credentials.assignment_id",
                "driver_device_credentials.application_id",
                "driver_device_credentials.environment",
            ],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "device_credential_id",
            "update_id",
            name="uq_ride_location_device_update",
        ),
    )
    op.create_index(
        "ix_ride_location_updates_latest",
        "ride_location_updates",
        ["ride_id", "application_id", "environment", "observed_at"],
    )


def downgrade():
    op.drop_table("ride_location_updates")
    op.drop_index("ix_driver_device_credentials_tenant", table_name="driver_device_credentials")
    op.drop_table("driver_device_credentials")
    op.create_table(
        "synthetic_drivers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("vehicle_summary", sa.JSON(), nullable=False),
        sa.Column("synthetic", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("id", "application_id", "environment"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_synthetic_drivers_tenant", "synthetic_drivers", ["application_id", "environment"])
    op.execute(
        sa.text(
            "INSERT INTO synthetic_drivers "
            "(id, application_id, environment, display_name, vehicle_summary, synthetic) "
            "SELECT id, application_id, environment, display_name, vehicle_summary, is_test_fixture FROM drivers"
        )
    )
    with op.batch_alter_table(
        "ride_driver_assignments",
        naming_convention={
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        },
    ) as batch_op:
        foreign_keys = sa.inspect(op.get_bind()).get_foreign_keys("ride_driver_assignments")
        driver_fk = next(fk for fk in foreign_keys if fk["referred_table"] == "drivers")
        batch_op.drop_constraint(
            driver_fk["name"] or "fk_ride_driver_assignments_driver_id_drivers",
            type_="foreignkey",
        )
        batch_op.create_foreign_key(
            "fk_ride_driver_assignments_driver_id_synthetic_drivers",
            "synthetic_drivers",
            ["driver_id", "application_id", "environment"],
            ["id", "application_id", "environment"],
            ondelete="RESTRICT",
        )
        batch_op.drop_constraint("uq_ride_driver_assignment_ride_tenant", type_="unique")
        batch_op.drop_constraint("uq_ride_driver_assignment_tenant", type_="unique")
        batch_op.create_unique_constraint("uq_driver_single_assignment", ["driver_id"])
    op.drop_index("ix_drivers_tenant", table_name="drivers")
    op.drop_table("drivers")
    op.create_table(
        "ride_locations",
        sa.Column("ride_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("synthetic", sa.Boolean(), nullable=False),
        sa.CheckConstraint("latitude >= -90 AND latitude <= 90", name="ck_ride_location_latitude"),
        sa.CheckConstraint("longitude >= -180 AND longitude <= 180", name="ck_ride_location_longitude"),
        sa.CheckConstraint("synthetic IS TRUE", name="ck_ride_location_synthetic"),
        sa.ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("ride_id"),
    )
    op.add_column(
        "ride_estimates",
        sa.Column("scenario", sa.String(length=24), nullable=False, server_default="normal"),
    )
    op.add_column(
        "rides",
        sa.Column("scenario", sa.String(length=24), nullable=False, server_default="normal"),
    )
