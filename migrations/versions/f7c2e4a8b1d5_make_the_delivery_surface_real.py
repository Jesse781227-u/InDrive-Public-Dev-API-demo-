"""make the delivery surface real

Revision ID: f7c2e4a8b1d5
Revises: e6b3d5f7a9c1
Create Date: 2026-10-21 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "f7c2e4a8b1d5"
down_revision = "e6b3d5f7a9c1"
branch_labels = None
depends_on = None


def upgrade():
    # --- The delivery carries the same dispatch state as a ride --------------
    op.add_column("deliveries", sa.Column("stops", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.add_column("delivery_quotes", sa.Column("stops", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.add_column(
        "deliveries",
        sa.Column(
            "dispatch_mode",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'simulated'"),
        ),
    )
    op.add_column(
        "deliveries",
        sa.Column(
            "dispatch_state",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
    )
    op.add_column("deliveries", sa.Column("dispatch_order_id", sa.String(length=128), nullable=True))
    op.add_column("deliveries", sa.Column("dispatch_error_code", sa.String(length=80), nullable=True))
    op.add_column("deliveries", sa.Column("dispatch_started_at", sa.DateTime(timezone=True), nullable=True))

    # --- Couriers ------------------------------------------------------------
    op.create_table(
        "delivery_couriers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("rating", sa.Numeric(3, 2), nullable=True),
        sa.Column("vehicle_summary", sa.JSON(), nullable=False),
        sa.Column(
            "source",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'simulation'"),
        ),
        sa.CheckConstraint(
            "source IN ('operator_provided', 'simulation', 'test_fixture')",
            name="ck_delivery_courier_source",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "application_id", "environment", name="uq_delivery_courier_tenant"),
    )
    op.create_index(
        "ix_delivery_couriers_tenant",
        "delivery_couriers",
        ["application_id", "environment"],
        unique=False,
    )

    # --- A courier may carry more than one delivery --------------------------
    # The assignment table was never used by a workflow, and it pointed at the
    # legacy courier table. It is recreated against the real one rather than
    # altered, so the constraint is exactly what the model expects.
    op.drop_table("delivery_courier_assignments")
    op.create_table(
        "delivery_courier_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("courier_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["delivery_id", "application_id", "environment"],
            ["deliveries.id", "deliveries.application_id", "deliveries.environment"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["courier_id", "application_id", "environment"],
            ["delivery_couriers.id", "delivery_couriers.application_id", "delivery_couriers.environment"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("delivery_id", name="uq_delivery_courier_assignment"),
    )

    # The legacy courier table was never used by a workflow; the courier
    # assignment now points at the real one.
    op.drop_table("synthetic_couriers")

    # --- A courier's response to a delivery's offer -------------------------
    op.create_table(
        "delivery_offers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("external_offer_id", sa.String(length=128), nullable=False),
        sa.Column("courier_label", sa.String(length=80), nullable=False),
        sa.Column("courier_rating", sa.Numeric(3, 2), nullable=True),
        sa.Column("vehicle_summary", sa.JSON(), nullable=False),
        sa.Column("offered_fare_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("arrival_estimate_seconds", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("source", sa.String(length=32), nullable=False, server_default=sa.text("'simulated'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'expired')",
            name="ck_delivery_offer_status",
        ),
        sa.CheckConstraint("offered_fare_minor > 0", name="ck_delivery_offer_fare"),
        sa.ForeignKeyConstraint(
            ["delivery_id", "application_id", "environment"],
            ["deliveries.id", "deliveries.application_id", "deliveries.environment"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "application_id", "environment", name="uq_delivery_offer_tenant"),
        sa.UniqueConstraint("public_id", name="uq_delivery_offer_public"),
        sa.UniqueConstraint("delivery_id", "external_offer_id", name="uq_delivery_offer_external"),
    )
    op.create_index(
        "ix_delivery_offers_delivery",
        "delivery_offers",
        ["delivery_id", "status", "created_at"],
        unique=False,
    )


def downgrade():
    op.drop_table("delivery_offers")
    op.create_table(
        "synthetic_couriers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("synthetic", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "application_id", "environment", name="uq_synthetic_courier_tenant"),
    )
    op.create_index(
        "ix_synthetic_couriers_tenant",
        "synthetic_couriers",
        ["application_id", "environment"],
        unique=False,
    )
    op.drop_table("delivery_courier_assignments")
    op.create_table(
        "delivery_courier_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("courier_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["delivery_id", "application_id", "environment"],
            ["deliveries.id", "deliveries.application_id", "deliveries.environment"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["courier_id", "application_id", "environment"],
            ["synthetic_couriers.id", "synthetic_couriers.application_id", "synthetic_couriers.environment"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("delivery_id", name="uq_delivery_courier_assignment"),
        sa.UniqueConstraint("courier_id", name="uq_courier_single_assignment"),
    )
    op.drop_table("delivery_couriers")
    op.drop_column("deliveries", "dispatch_started_at")
    op.drop_column("deliveries", "dispatch_error_code")
    op.drop_column("deliveries", "dispatch_order_id")
    op.drop_column("deliveries", "dispatch_state")
    op.drop_column("deliveries", "dispatch_mode")
    op.drop_column("deliveries", "stops")
    op.drop_column("delivery_quotes", "stops")
