"""rename the booking columns to dispatch and record simulation settings

Revision ID: d5a8c1e3f7b9
Revises: c4e7b9a2d5f1
Create Date: 2026-10-20 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "d5a8c1e3f7b9"
down_revision = "c4e7b9a2d5f1"
branch_labels = None
depends_on = None

# The product is standalone: rides, driver responses, and progress are
# produced by a local simulation. The columns are renamed from `booking_*` to
# `dispatch_*` so that nothing in the schema implies an outside system owns
# the ride.

_RENAMES = (
    ("booking_provider", "dispatch_mode"),
    ("booking_state", "dispatch_state"),
    ("provider_booking_id", "dispatch_order_id"),
    ("booking_error_code", "dispatch_error_code"),
    ("booking_submitted_at", "dispatch_started_at"),
    ("booking_reconcile_attempts", "dispatch_attempts"),
    ("booking_last_reconciled_at", "dispatch_updated_at"),
)

_INDEX_RENAMES = (
    ("ix_provider_calls_resource", "ix_dispatch_calls_resource"),
    ("ix_provider_calls_status", "ix_dispatch_calls_status"),
)

_INDEX_COLUMNS = {
    "ix_provider_calls_resource": ["resource_id", "created_at"],
    "ix_provider_calls_status": ["status", "created_at"],
}


def _rename_ride_columns(pairs):
    with op.batch_alter_table("rides") as batch:
        for old, new in pairs:
            batch.alter_column(old, new_column_name=new)


def _set_defaults(mode_default: str, state_default: str):
    with op.batch_alter_table("rides") as batch:
        batch.alter_column(
            "dispatch_mode",
            existing_type=sa.String(length=24),
            server_default=sa.text("'%s'" % mode_default),
        )
        batch.alter_column(
            "dispatch_state",
            existing_type=sa.String(length=24),
            server_default=sa.text("'%s'" % state_default),
        )


def upgrade():
    _rename_ride_columns(_RENAMES)
    _set_defaults("simulated", "pending")

    # The simulated driver summary is neither operator-provided nor a real
    # driver's own summary.
    with op.batch_alter_table("drivers") as batch:
        batch.drop_constraint("ck_driver_source", type_="check")
        batch.create_check_constraint(
            "ck_driver_source",
            "source IN ('operator_provided', 'simulation', 'test_fixture')",
        )

    op.rename_table("provider_call_outcomes", "dispatch_call_outcomes")
    # SQLite cannot rename an index in place, so the indexes are recreated
    # under their new names.
    for old, new in _INDEX_RENAMES:
        op.drop_index(old, table_name="dispatch_call_outcomes")
        op.create_index(new, "dispatch_call_outcomes", _INDEX_COLUMNS[old], unique=False)
    with op.batch_alter_table("dispatch_call_outcomes") as batch:
        batch.drop_constraint("uq_provider_call_idempotency", type_="unique")
        batch.create_unique_constraint(
            "uq_dispatch_call_idempotency", ["idempotency_key", "attempt"]
        )


def downgrade():
    op.rename_table("dispatch_call_outcomes", "provider_call_outcomes")
    for old, new in _INDEX_RENAMES:
        op.drop_index(new, table_name="provider_call_outcomes")
        op.create_index(old, "provider_call_outcomes", _INDEX_COLUMNS[old], unique=False)
    with op.batch_alter_table("provider_call_outcomes") as batch:
        batch.drop_constraint("uq_dispatch_call_idempotency", type_="unique")
        batch.create_unique_constraint(
            "uq_provider_call_idempotency", ["idempotency_key", "attempt"]
        )

    with op.batch_alter_table("drivers") as batch:
        batch.drop_constraint("ck_driver_source", type_="check")
        batch.create_check_constraint(
            "ck_driver_source",
            "source IN ('operator_provided', 'provider_supplied', 'test_fixture')",
        )

    _rename_ride_columns(tuple((new, old) for old, new in _RENAMES))
    _set_defaults("sandbox", "local")
