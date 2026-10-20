"""add downstream adapters, webhooks, and retention records

Revision ID: b8f2c4d6a1e3
Revises: d7e9f1a2b3c4
Create Date: 2026-10-20 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "b8f2c4d6a1e3"
down_revision = "d7e9f1a2b3c4"
branch_labels = None
depends_on = None


def upgrade():
    # --- Remove leftover fixture column ------------------------------------
    # `b4f20d6a9c11` dropped the scenario column from `delivery_quotes` but
    # left it on `deliveries`. The runtime contract states that no scenario
    # column exists, so the leftover column is removed here.
    op.drop_column("deliveries", "scenario")

    # --- Provenance of the price and the route -----------------------------
    for table in ("ride_estimates", "delivery_quotes", "rides", "deliveries"):
        op.add_column(table, sa.Column("pricing_source_version", sa.String(length=80), nullable=True))
        op.add_column(table, sa.Column("routing_source_version", sa.String(length=80), nullable=True))

    # --- Downstream booking reconciliation ---------------------------------
    op.add_column(
        "rides",
        sa.Column(
            "booking_provider",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'sandbox'"),
        ),
    )
    op.add_column(
        "rides",
        sa.Column(
            "booking_state",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'local'"),
        ),
    )
    op.add_column("rides", sa.Column("provider_booking_id", sa.String(length=128), nullable=True))
    op.add_column("rides", sa.Column("booking_error_code", sa.String(length=80), nullable=True))
    op.add_column("rides", sa.Column("booking_submitted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "rides",
        sa.Column(
            "booking_reconcile_attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column("rides", sa.Column("booking_last_reconciled_at", sa.DateTime(timezone=True), nullable=True))

    # --- Align the ride notes with the Bolt Ride Booker vocabulary ----------
    # The public Ride Booker workflow distinguishes a note for the driver from
    # an expense note that is reported back to the company. `pickup_note` is
    # renamed to `driver_note` and `expense_note` is added.
    op.alter_column("rides", "pickup_note", new_column_name="driver_note")
    op.add_column("rides", sa.Column("expense_note", sa.Text(), nullable=True))

    # --- Exact event bytes --------------------------------------------------
    op.add_column(
        "events",
        sa.Column("api_version", sa.String(length=8), nullable=False, server_default=sa.text("'v1'")),
    )
    op.add_column("events", sa.Column("body_bytes", sa.LargeBinary(), nullable=True))

    # --- Guest notification status ------------------------------------------
    op.add_column(
        "guest_actions",
        sa.Column(
            "notification_status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'not_sent'"),
        ),
    )
    op.add_column("guest_actions", sa.Column("notification_sent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("guest_actions", sa.Column("notification_error_code", sa.String(length=80), nullable=True))

    # --- A driver may now be supplied by the downstream system --------------
    with op.batch_alter_table("drivers") as batch:
        batch.drop_constraint("ck_driver_source", type_="check")
        batch.create_check_constraint(
            "ck_driver_source",
            "source IN ('operator_provided', 'provider_supplied', 'test_fixture')",
        )

    # --- Webhook endpoints, secrets, deliveries and attempts ----------------
    op.create_table(
        "webhook_endpoints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("url", sa.String(length=512), nullable=False),
        sa.Column("description", sa.String(length=160), nullable=True),
        sa.Column("event_types", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("environment IN ('test', 'live')", name="ck_webhook_endpoint_environment"),
        sa.ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "application_id", "environment", name="uq_webhook_endpoint_tenant"),
        sa.UniqueConstraint("public_id", name="uq_webhook_endpoint_public"),
    )
    op.create_index(
        "ix_webhook_endpoints_tenant",
        "webhook_endpoints",
        ["application_id", "environment"],
        unique=False,
    )

    op.create_table(
        "webhook_secret_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accept_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("version > 0", name="ck_webhook_secret_version"),
        sa.ForeignKeyConstraint(
            ["endpoint_id", "application_id", "environment"],
            ["webhook_endpoints.id", "webhook_endpoints.application_id", "webhook_endpoints.environment"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("endpoint_id", "version", name="uq_webhook_secret_version"),
        sa.UniqueConstraint("id", "application_id", "environment", name="uq_webhook_secret_tenant"),
    )

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("secret_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error_code", sa.String(length=80), nullable=True),
        sa.Column("response_excerpt", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'in_progress', 'succeeded', 'dead_lettered', 'cancelled')",
            name="ck_webhook_delivery_status",
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id", "application_id", "environment"],
            ["webhook_endpoints.id", "webhook_endpoints.application_id", "webhook_endpoints.environment"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("endpoint_id", "event_id", name="uq_webhook_delivery_endpoint_event"),
        sa.UniqueConstraint("id", "application_id", "environment", name="uq_webhook_delivery_tenant"),
        sa.UniqueConstraint("public_id", name="uq_webhook_delivery_public"),
    )
    op.create_index(
        "ix_webhook_deliveries_due",
        "webhook_deliveries",
        ["status", "next_attempt_at"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_deliveries_ordering",
        "webhook_deliveries",
        ["endpoint_id", "resource_id", "sequence"],
        unique=False,
    )

    op.create_table(
        "webhook_delivery_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(length=24), nullable=False, server_default=sa.text("'in_progress'")),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("response_excerpt", sa.String(length=512), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("secret_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.CheckConstraint("attempt_number > 0", name="ck_webhook_attempt_number"),
        sa.CheckConstraint(
            "outcome IN ('in_progress', 'succeeded', 'http_error', 'timeout', 'connection_error', 'invalid_response')",
            name="ck_webhook_attempt_outcome",
        ),
        sa.ForeignKeyConstraint(["delivery_id"], ["webhook_deliveries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("delivery_id", "attempt_number", name="uq_webhook_attempt_number"),
    )
    op.create_index(
        "ix_webhook_attempts_delivery",
        "webhook_delivery_attempts",
        ["delivery_id", "attempt_number"],
        unique=False,
    )

    # --- Retention audit trail ----------------------------------------------
    op.create_table(
        "retention_audit_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("policy", sa.String(length=64), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=False),
        sa.Column("affected_rows", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("action IN ('purge', 'redact', 'skip')", name="ck_retention_audit_action"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_retention_audit_run",
        "retention_audit_records",
        ["occurred_at"],
        unique=False,
    )

    # --- Downstream call outcomes -------------------------------------------
    op.create_table(
        "provider_call_outcomes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=24), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=True),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("external_booking_id", sa.String(length=128), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", "attempt", name="uq_provider_call_idempotency"),
    )
    op.create_index(
        "ix_provider_calls_resource",
        "provider_call_outcomes",
        ["resource_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_provider_calls_status",
        "provider_call_outcomes",
        ["status", "created_at"],
        unique=False,
    )


def downgrade():
    op.add_column(
        "deliveries",
        sa.Column("scenario", sa.String(length=24), nullable=False, server_default=sa.text("'normal'")),
    )
    op.drop_table("provider_call_outcomes")
    op.drop_table("retention_audit_records")
    op.drop_table("webhook_delivery_attempts")
    op.drop_table("webhook_deliveries")
    op.drop_table("webhook_secret_versions")
    op.drop_table("webhook_endpoints")

    with op.batch_alter_table("drivers") as batch:
        batch.drop_constraint("ck_driver_source", type_="check")
        batch.create_check_constraint(
            "ck_driver_source",
            "source IN ('operator_provided', 'test_fixture')",
        )

    op.drop_column("guest_actions", "notification_error_code")
    op.drop_column("guest_actions", "notification_sent_at")
    op.drop_column("guest_actions", "notification_status")
    op.drop_column("events", "body_bytes")
    op.drop_column("events", "api_version")

    op.drop_column("rides", "booking_last_reconciled_at")
    op.drop_column("rides", "booking_reconcile_attempts")
    op.drop_column("rides", "booking_submitted_at")
    op.drop_column("rides", "booking_error_code")
    op.drop_column("rides", "provider_booking_id")
    op.drop_column("rides", "booking_state")
    op.drop_column("rides", "booking_provider")
    op.drop_column("rides", "expense_note")
    op.alter_column("rides", "driver_note", new_column_name="pickup_note")

    for table in ("ride_estimates", "delivery_quotes", "rides", "deliveries"):
        op.drop_column(table, "routing_source_version")
        op.drop_column(table, "pricing_source_version")
