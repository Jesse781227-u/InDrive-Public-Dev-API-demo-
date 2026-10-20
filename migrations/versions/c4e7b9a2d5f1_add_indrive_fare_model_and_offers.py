"""add the inDrive fare model, driver offers, and house-style API

Revision ID: c4e7b9a2d5f1
Revises: b8f2c4d6a1e3
Create Date: 2026-10-20 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "c4e7b9a2d5f1"
down_revision = "b8f2c4d6a1e3"
branch_labels = None
depends_on = None

# inDrive's fare is peer to peer: the platform publishes a recommended minimum
# bidding fare, the rider proposes what to pay, and a driver may counter.
# There is therefore a recommended amount, an offered amount, and an agreed
# amount - not a minimum and a maximum.

_ESTIMATE_CHECK = "recommended_fare_minor > 0"
_QUOTE_CHECK = "recommended_fare_minor > 0"
_RIDE_CHECK = "recommended_fare_minor > 0"
_RIDE_OFFERED_CHECK = "offered_fare_minor >= recommended_fare_minor"

_MODE_STATUS = (
    "(booking_mode = 'on_demand' AND status IN "
    "('REQUESTED', 'OFFERED', 'COUNTERED', 'SEARCHING', 'DRIVER_ASSIGNED', "
    "'DRIVER_ARRIVING', 'DRIVER_ARRIVED', 'TRIP_STARTED', 'COMPLETED', 'CANCELLED', "
    "'NO_DRIVERS_AVAILABLE', 'FAILED')) OR "
    "(booking_mode = 'scheduled' AND status IN "
    "('SCHEDULED', 'DISPATCH_WINDOW_OPEN', 'OFFERED', 'COUNTERED', 'SEARCHING', "
    "'DRIVER_ASSIGNED', 'DRIVER_ARRIVING', 'DRIVER_ARRIVED', 'TRIP_STARTED', "
    "'COMPLETED', 'CANCELLED', 'NO_DRIVERS_AVAILABLE', 'FAILED')) OR "
    "(booking_mode = 'flexible_date' AND status IN "
    "('FLEXIBLE_BOOKING_OPEN', 'FLEXIBLE_TIME_SELECTED', 'SCHEDULED', "
    "'DISPATCH_WINDOW_OPEN', 'OFFERED', 'COUNTERED', 'SEARCHING', "
    "'DRIVER_ASSIGNED', 'DRIVER_ARRIVING', 'DRIVER_ARRIVED', 'TRIP_STARTED', "
    "'COMPLETED', 'CANCELLED', 'EXPIRED', 'NO_DRIVERS_AVAILABLE', 'FAILED'))"
)

_OLD_MODE_STATUS = (
    "(booking_mode = 'on_demand' AND status IN "
    "('REQUESTED', 'SEARCHING', 'DRIVER_ASSIGNED', 'DRIVER_ARRIVING', "
    "'DRIVER_ARRIVED', 'TRIP_STARTED', 'COMPLETED', 'CANCELLED', "
    "'NO_DRIVERS_AVAILABLE', 'FAILED')) OR "
    "(booking_mode = 'scheduled' AND status IN "
    "('SCHEDULED', 'DISPATCH_WINDOW_OPEN', 'SEARCHING', 'DRIVER_ASSIGNED', "
    "'DRIVER_ARRIVING', 'DRIVER_ARRIVED', 'TRIP_STARTED', 'COMPLETED', "
    "'CANCELLED', 'NO_DRIVERS_AVAILABLE', 'FAILED')) OR "
    "(booking_mode = 'flexible_date' AND status IN "
    "('FLEXIBLE_BOOKING_OPEN', 'FLEXIBLE_TIME_SELECTED', 'SCHEDULED', "
    "'DISPATCH_WINDOW_OPEN', 'SEARCHING', 'DRIVER_ASSIGNED', 'DRIVER_ARRIVING', "
    "'DRIVER_ARRIVED', 'TRIP_STARTED', 'COMPLETED', 'CANCELLED', 'EXPIRED', "
    "'NO_DRIVERS_AVAILABLE', 'FAILED'))"
)


def upgrade():
    # --- Quotes: a recommended amount, not a range --------------------------
    with op.batch_alter_table("ride_estimates") as batch:
        batch.drop_constraint("ck_ride_estimate_fare", type_="check")
        batch.alter_column("fare_minimum", new_column_name="recommended_fare_minor")
        batch.drop_column("fare_maximum")
        batch.create_check_constraint("ck_ride_estimate_fare", _ESTIMATE_CHECK)

    with op.batch_alter_table("delivery_quotes") as batch:
        batch.drop_constraint("ck_delivery_quote_fare", type_="check")
        batch.alter_column("fare_minimum", new_column_name="recommended_fare_minor")
        batch.drop_column("fare_maximum")
        batch.create_check_constraint("ck_delivery_quote_fare", _QUOTE_CHECK)

    # --- Rides: recommended, offered, and agreed -----------------------------
    with op.batch_alter_table("rides") as batch:
        batch.drop_constraint("ck_ride_fare", type_="check")
        batch.alter_column("fare_minimum", new_column_name="recommended_fare_minor")
        batch.alter_column("fare_maximum", new_column_name="offered_fare_minor")
        batch.add_column(sa.Column("agreed_fare_minor", sa.BigInteger(), nullable=True))
        batch.create_check_constraint("ck_ride_fare", _RIDE_CHECK)
        batch.create_check_constraint("ck_ride_offered_fare", _RIDE_OFFERED_CHECK)
        batch.drop_constraint("ck_ride_mode_status", type_="check")
        batch.create_check_constraint("ck_ride_mode_status", _MODE_STATUS)

    with op.batch_alter_table("deliveries") as batch:
        batch.alter_column("fare_minimum", new_column_name="recommended_fare_minor")
        batch.alter_column("fare_maximum", new_column_name="offered_fare_minor")
        batch.add_column(sa.Column("agreed_fare_minor", sa.BigInteger(), nullable=True))

    # --- Driver offers -------------------------------------------------------
    op.create_table(
        "ride_offers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("ride_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("external_offer_id", sa.String(length=128), nullable=False),
        sa.Column("driver_label", sa.String(length=80), nullable=False),
        sa.Column("driver_rating", sa.Numeric(3, 2), nullable=True),
        sa.Column("vehicle_summary", sa.JSON(), nullable=False),
        sa.Column("offered_fare_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("arrival_estimate_seconds", sa.Integer(), nullable=True),
        sa.Column("distance_meters", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("source", sa.String(length=32), nullable=False, server_default=sa.text("'indrive'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'expired')",
            name="ck_ride_offer_status",
        ),
        sa.CheckConstraint("offered_fare_minor > 0", name="ck_ride_offer_fare"),
        sa.ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "application_id", "environment", name="uq_ride_offer_tenant"),
        sa.UniqueConstraint("public_id", name="uq_ride_offer_public"),
        sa.UniqueConstraint("ride_id", "external_offer_id", name="uq_ride_offer_external"),
    )
    op.create_index(
        "ix_ride_offers_ride",
        "ride_offers",
        ["ride_id", "status", "created_at"],
        unique=False,
    )


def downgrade():
    op.drop_table("ride_offers")

    with op.batch_alter_table("rides") as batch:
        batch.drop_constraint("ck_ride_offered_fare", type_="check")
        batch.drop_constraint("ck_ride_fare", type_="check")
        batch.drop_constraint("ck_ride_mode_status", type_="check")
        batch.drop_column("agreed_fare_minor")
        batch.alter_column("offered_fare_minor", new_column_name="fare_maximum")
        batch.alter_column("recommended_fare_minor", new_column_name="fare_minimum")
        batch.create_check_constraint("ck_ride_fare", "fare_minimum <= fare_maximum")
        batch.create_check_constraint("ck_ride_mode_status", _OLD_MODE_STATUS)

    with op.batch_alter_table("deliveries") as batch:
        batch.drop_column("agreed_fare_minor")
        batch.alter_column("offered_fare_minor", new_column_name="fare_maximum")
        batch.alter_column("recommended_fare_minor", new_column_name="fare_minimum")

    with op.batch_alter_table("delivery_quotes") as batch:
        batch.drop_constraint("ck_delivery_quote_fare", type_="check")
        batch.alter_column("recommended_fare_minor", new_column_name="fare_minimum")
        batch.add_column(sa.Column("fare_maximum", sa.BigInteger(), nullable=False, server_default="0"))
        batch.create_check_constraint("ck_delivery_quote_fare", "fare_minimum <= fare_maximum")

    with op.batch_alter_table("ride_estimates") as batch:
        batch.drop_constraint("ck_ride_estimate_fare", type_="check")
        batch.alter_column("recommended_fare_minor", new_column_name="fare_minimum")
        batch.add_column(sa.Column("fare_maximum", sa.BigInteger(), nullable=False, server_default="0"))
        batch.create_check_constraint("ck_ride_estimate_fare", "fare_minimum <= fare_maximum")
