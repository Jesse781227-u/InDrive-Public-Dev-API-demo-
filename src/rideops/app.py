import re
import secrets
import hmac
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import Flask, Response, current_app, g, jsonify, request, send_from_directory
from flask.cli import with_appcontext
import click
from alembic import command
from alembic.config import Config as AlembicConfig
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import case, create_engine, event, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from rideops.auth import credential_digest
from rideops.config import Config, validate_configuration
from rideops.driver_devices import enroll_device_for_ride
from rideops.db import (
    ApiCredential,
    Application,
    ApplicationEnvironment,
    ApplicationScope,
    Base,
    CredentialScope,
    Product,
    DispatchCallOutcome,
    RequestObservation,
    OutboxJob,
    Ride,
    RideLocationUpdate,
    RideTransition,
    WebhookDelivery,
    utcnow,
)
from rideops.errors import register_error_handlers
from rideops.console import console_credential
from rideops.providers import build_providers
from sqlalchemy.orm import Session

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def create_app(overrides: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(Config.from_mapping(overrides))
    validate_configuration(app.config)

    engine: Engine = create_engine(
        app.config["DATABASE_URL"],
        pool_pre_ping=True,
        future=True,
    )
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_sqlite_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    redis_client = app.config.get("REDIS_CLIENT") or Redis.from_url(
        app.config["REDIS_URL"],
        socket_connect_timeout=1,
        socket_timeout=1,
        health_check_interval=30,
    )
    app.extensions["database_engine"] = engine
    app.extensions["redis_client"] = redis_client
    app.extensions["providers"] = build_providers(app.config)
    if app.config.get("AUTO_CREATE_SCHEMA"):
        Base.metadata.create_all(engine)

    @app.before_request
    def assign_request_id() -> None:
        request.environ["request_started_at"] = time.perf_counter()
        supplied = request.headers.get("X-Request-Id", "")
        request.environ["request_id"] = (
            supplied
            if _REQUEST_ID_PATTERN.fullmatch(supplied)
            else f"req_{secrets.token_urlsafe(18)}"
        )

    @app.after_request
    def add_response_headers(response):
        response.headers["X-Request-Id"] = request.environ.get("request_id", "")
        if request.endpoint != "metrics" and hasattr(request, "environ"):
            principal = getattr(g, "principal", None)
            device = getattr(g, "device_principal", None)
            source = "driver_device" if device else "application" if principal else "public"
            environment = (
                device.environment if device
                else principal.environment if principal
                else app.config["ENVIRONMENT"]
            )
            started = request.environ.get("request_started_at")
            if started is not None:
                observation = RequestObservation(
                    environment=environment,
                    source=source,
                    route=request.endpoint or "unmatched",
                    method=request.method,
                    status_code=response.status_code,
                    latency_ms=max(0.0, (time.perf_counter() - started) * 1000),
                    occurred_at=utcnow(),
                )
                try:
                    with Session(engine) as session, session.begin():
                        session.add(observation)
                except SQLAlchemyError:
                    app.logger.exception("Could not persist request observation")
        return response

    @app.get("/internal/metrics")
    def metrics():
        configured_token = app.config["METRICS_TOKEN"]
        supplied = request.headers.get("Authorization", "")
        if not configured_token:
            return jsonify({"error": {"code": "metrics_unconfigured", "message": "Metrics access is not configured."}}), 503
        if not hmac.compare_digest(supplied, f"Bearer {configured_token}"):
            return jsonify({"error": {"code": "metrics_authentication_required", "message": "A metrics bearer token is required."}}), 401

        cutoff = datetime.now(timezone.utc) - timedelta(seconds=app.config["METRICS_WINDOW_SECONDS"])
        lines = [
            "# HELP api_requests_in_window Persisted HTTP request observations in the configured rolling window.",
            "# TYPE api_requests_in_window gauge",
            "# HELP api_request_latency_ms_avg Average observed request latency in milliseconds in the configured rolling window.",
            "# TYPE api_request_latency_ms_avg gauge",
            "# HELP api_request_errors_in_window Persisted HTTP observations with status 400 or higher in the configured rolling window.",
            "# TYPE api_request_errors_in_window gauge",
            "# HELP outbox_pending_jobs Pending durable PostgreSQL outbox jobs.",
            "# TYPE outbox_pending_jobs gauge",
            "# HELP outbox_oldest_pending_age_seconds Age of the oldest pending PostgreSQL outbox job.",
            "# TYPE outbox_oldest_pending_age_seconds gauge",
            "# HELP driver_location_latest_age_seconds Age of the latest accepted device observation.",
            "# TYPE driver_location_latest_age_seconds gauge",
            "# HELP ride_state_transitions_in_window Persisted ride transitions in the configured rolling window.",
            "# TYPE ride_state_transitions_in_window gauge",
            "# HELP ride_assignment_transitions_in_window Operator- or device-reported driver assignment transitions in the configured rolling window; not dispatch outcomes.",
            "# TYPE ride_assignment_transitions_in_window gauge",
            "# HELP dispatch_provider_configured Whether a dispatch provider adapter is configured.",
            "# TYPE dispatch_provider_configured gauge",
            f'dispatch_provider_configured{{service="ride",source="configuration"}} '
            f"{1 if app.extensions['providers'].booking_is_external else 0}",
            'dispatch_provider_configured{service="delivery",source="configuration"} 0',
            "# HELP provider_call_total Recorded downstream provider calls in the configured rolling window.",
            "# TYPE provider_call_total gauge",
            "# HELP provider_call_failures_total Recorded downstream provider calls that did not succeed.",
            "# TYPE provider_call_failures_total gauge",
            "# HELP ride_dispatch_state Rides by downstream booking reconciliation state.",
            "# TYPE ride_dispatch_state gauge",
            "# HELP webhook_deliveries Queued webhook deliveries by status.",
            "# TYPE webhook_deliveries gauge",
            "# HELP webhook_delivery_oldest_pending_age_seconds Age of the oldest pending webhook delivery.",
            "# TYPE webhook_delivery_oldest_pending_age_seconds gauge",
        ]
        with Session(engine) as session:
            observations = session.execute(
                select(
                    RequestObservation.environment,
                    RequestObservation.source,
                    RequestObservation.route,
                    func.count(),
                    func.avg(RequestObservation.latency_ms),
                    func.sum(case((RequestObservation.status_code >= 400, 1), else_=0)),
                )
                .where(RequestObservation.occurred_at >= cutoff)
                .group_by(
                    RequestObservation.environment,
                    RequestObservation.source,
                    RequestObservation.route,
                )
            ).all()
            for environment, source, route, count, average, errors in observations:
                labels = f'environment="{environment}",source="{source}",route="{route}"'
                lines.append(f"api_requests_in_window{{{labels},window_seconds=\"{app.config['METRICS_WINDOW_SECONDS']}\"}} {count}")
                lines.append(f"api_request_latency_ms_avg{{{labels},window_seconds=\"{app.config['METRICS_WINDOW_SECONDS']}\"}} {float(average or 0):.3f}")
                lines.append(f"api_request_errors_in_window{{{labels},window_seconds=\"{app.config['METRICS_WINDOW_SECONDS']}\"}} {int(errors or 0)}")

            jobs = session.execute(
                select(
                    OutboxJob.environment,
                    OutboxJob.job_type,
                    func.count(),
                    func.min(OutboxJob.created_at),
                )
                .where(OutboxJob.status == "pending")
                .group_by(OutboxJob.environment, OutboxJob.job_type)
            ).all()
            now = datetime.now(timezone.utc)
            for environment, job_type, count, oldest in jobs:
                age = max(0.0, (now - (oldest.replace(tzinfo=timezone.utc) if oldest.tzinfo is None else oldest)).total_seconds())
                labels = f'environment="{environment}",job_type="{job_type}",source="postgresql"'
                lines.append(f"outbox_pending_jobs{{{labels}}} {count}")
                lines.append(f"outbox_oldest_pending_age_seconds{{{labels}}} {age:.3f}")

            latest_locations = session.execute(
                select(
                    RideLocationUpdate.environment,
                    func.max(RideLocationUpdate.observed_at),
                ).group_by(RideLocationUpdate.environment)
            ).all()
            for environment, observed_at in latest_locations:
                observed_at = observed_at.replace(tzinfo=timezone.utc) if observed_at.tzinfo is None else observed_at
                age = max(0.0, (now - observed_at).total_seconds())
                lines.append(f'driver_location_latest_age_seconds{{environment="{environment}",source="driver_device"}} {age:.3f}')

            transitions = session.execute(
                select(
                    Ride.environment,
                    RideTransition.actor,
                    RideTransition.to_status,
                    func.count(),
                )
                .join(Ride, Ride.id == RideTransition.ride_id)
                .where(RideTransition.occurred_at >= cutoff)
                .group_by(Ride.environment, RideTransition.actor, RideTransition.to_status)
            ).all()
            for environment, actor, target, count in transitions:
                lines.append(
                    f'ride_state_transitions_in_window{{environment="{environment}",source="{actor}",state="{target}",window_seconds="{app.config["METRICS_WINDOW_SECONDS"]}"}} {count}'
                )
                if target == "DRIVER_ASSIGNED":
                    lines.append(
                        f'ride_assignment_transitions_in_window{{environment="{environment}",actor="{actor}",source="persisted_transition",window_seconds="{app.config["METRICS_WINDOW_SECONDS"]}"}} {count}'
                    )

            provider_calls = session.execute(
                select(
                    DispatchCallOutcome.provider,
                    DispatchCallOutcome.operation,
                    DispatchCallOutcome.status,
                    func.count(),
                )
                .where(DispatchCallOutcome.created_at >= cutoff)
                .group_by(
                    DispatchCallOutcome.provider,
                    DispatchCallOutcome.operation,
                    DispatchCallOutcome.status,
                )
            ).all()
            for provider, operation, status, count in provider_calls:
                labels = (
                    f'provider="{provider}",operation="{operation}",status="{status}",'
                    f'window_seconds="{app.config["METRICS_WINDOW_SECONDS"]}"'
                )
                lines.append(f"provider_call_total{{{labels}}} {count}")
                if status not in {"succeeded"}:
                    lines.append(f"provider_call_failures_total{{{labels}}} {count}")

            dispatch_states = session.execute(
                select(Ride.environment, Ride.dispatch_state, func.count())
                .group_by(Ride.environment, Ride.dispatch_state)
            ).all()
            for environment, dispatch_state, count in dispatch_states:
                lines.append(
                    f'ride_dispatch_state{{environment="{environment}",state="{dispatch_state}"}} {count}'
                )

            webhook_counts = session.execute(
                select(WebhookDelivery.environment, WebhookDelivery.status, func.count())
                .group_by(WebhookDelivery.environment, WebhookDelivery.status)
            ).all()
            for environment, status, count in webhook_counts:
                lines.append(
                    f'webhook_deliveries{{environment="{environment}",status="{status}"}} {count}'
                )
            oldest_pending = session.execute(
                select(WebhookDelivery.environment, func.min(WebhookDelivery.next_attempt_at))
                .where(WebhookDelivery.status.in_(("pending", "in_progress")))
                .group_by(WebhookDelivery.environment)
            ).all()
            for environment, oldest in oldest_pending:
                if oldest is None:
                    continue
                value = oldest.replace(tzinfo=timezone.utc) if oldest.tzinfo is None else oldest
                age = max(0.0, (now - value).total_seconds())
                lines.append(
                    f'webhook_delivery_oldest_pending_age_seconds{{environment="{environment}"}} {age:.3f}'
                )
        return Response("\n".join(lines) + "\n", content_type="text/plain; version=0.0.4")

    @app.get("/health/live")
    def liveness():
        return jsonify({"status": "ok"})

    @app.get("/driver-client")
    def driver_client():
        return send_from_directory(app.static_folder, "driver-client.html")

    @app.get("/docs")
    def docs():
        """The rendered API reference."""
        return send_from_directory(app.static_folder, "reference.html")

    @app.get("/openapi.json")
    def openapi_document():
        """The OpenAPI description of this API.

        It is served from the checked-in document, so the description a client
        reads is the one the test suite verifies against the application.
        """
        from pathlib import Path

        document = Path(__file__).parent / "openapi.json"
        if not document.is_file():
            return jsonify(
                {
                    "meta": {
                        "code": 404,
                        "reason": "resource_not_found",
                        "message": "The API description is not available.",
                        "title": "Not found",
                    }
                }
            ), 404
        return Response(
            document.read_text(encoding="utf-8"),
            content_type="application/json",
        )

    @app.get("/console")
    def console():
        """The ride operations console.

        The page is a shell: it carries no data and no credential. The
        browser asks ``/console/session`` for a short-lived, console-scoped
        API credential.
        """
        if not app.config.get("CONSOLE_ENABLED", True):
            return jsonify(
                {
                    "meta": {
                        "code": 404,
                        "reason": "console_disabled",
                        "message": "The console is not enabled for this deployment.",
                        "title": "Not found",
                    }
                }
            ), 404
        return send_from_directory(app.static_folder, "console.html")

    @app.get("/console/session")
    def console_session():
        """Mint a short-lived credential for the console.

        The console is an operator surface. When ``CONSOLE_ACCESS_TOKEN`` is
        configured, the caller must present it in the ``X-Console-Token``
        header - never in a URL, where it would end up in access logs.
        """
        if not app.config.get("CONSOLE_ENABLED", True):
            return jsonify(
                {
                    "meta": {
                        "code": 404,
                        "reason": "console_disabled",
                        "message": "The console is not enabled for this deployment.",
                        "title": "Not found",
                    }
                }
            ), 404
        expected = app.config.get("CONSOLE_ACCESS_TOKEN", "")
        if expected:
            supplied = request.headers.get("X-Console-Token", "")
            if not hmac.compare_digest(supplied, expected):
                return jsonify(
                    {
                        "meta": {
                            "code": 401,
                            "reason": "console_authentication_required",
                            "message": "A console access token is required.",
                            "title": "Sign in",
                        }
                    }
                ), 401
        try:
            credential = console_credential(engine)
        except Exception:
            current_app.logger.exception("Could not mint a console credential")
            return jsonify(
                {
                    "meta": {
                        "code": 503,
                        "reason": "console_unavailable",
                        "message": "The console could not open a session.",
                        "title": "Unavailable",
                    }
                }
            ), 503
        return jsonify({"data": {"token": credential, "expires_in_minutes": 30}})

    @app.get("/health/ready")
    def readiness():
        checks = {"postgresql": False, "redis": False}
        try:
            with current_app.extensions["database_engine"].connect() as connection:
                connection.execute(text("SELECT 1"))
            checks["postgresql"] = True
        except SQLAlchemyError:
            current_app.logger.exception("PostgreSQL readiness check failed")

        try:
            current_app.extensions["redis_client"].ping()
            checks["redis"] = True
        except RedisError:
            current_app.logger.exception("Redis readiness check failed")

        ready = all(checks.values())
        return jsonify({"status": "ok" if ready else "not_ready", "checks": checks}), (
            200 if ready else 503
        )

    @app.cli.command("db-upgrade")
    @with_appcontext
    def db_upgrade():
        """Apply versioned database migrations."""
        alembic_config = AlembicConfig("alembic.ini")
        alembic_config.set_main_option("sqlalchemy.url", app.config["DATABASE_URL"])
        command.upgrade(alembic_config, "head")

    @app.cli.command("create-demo")
    @with_appcontext
    def sandbox_create_demo():
        """Create a local demo application, products, scopes, and one-time API key."""
        pepper = app.config["CREDENTIAL_PEPPER"]
        if not pepper:
            raise RuntimeError("Set CREDENTIAL_PEPPER before issuing an API key.")
        scopes = {
            "products:read",
            "ride_estimates:write",
            "delivery_quotes:write",
            "rides:read",
            "rides:write",
            "deliveries:read",
            "deliveries:write",
            "events:read",
            "webhooks:read",
            "webhooks:write",
        }
        app_row = Application(public_id=f"app_{secrets.token_urlsafe(12)}", display_name="Synthetic demo application")
        app_public_id = app_row.public_id
        with Session(engine) as session, session.begin():
            session.add(app_row)
            session.flush()
            session.add(ApplicationEnvironment(application_id=app_row.id, environment="test", enabled=True))
            session.add_all(
                ApplicationScope(
                    application_id=app_row.id,
                    environment="test",
                    scope=scope,
                )
                for scope in scopes
            )
            session.flush()
            secret = secrets.token_urlsafe(36)
            credential_public_id = secrets.token_urlsafe(12)
            credential = ApiCredential(
                public_id=credential_public_id,
                application_id=app_row.id,
                environment="test",
                name="Local demo key",
                secret_hash=credential_digest(secret, pepper),
            )
            session.add(credential)
            session.flush()
            session.add_all(
                CredentialScope(
                    credential_id=credential.id,
                    application_id=app_row.id,
                    environment="test",
                    scope=scope,
                )
                for scope in scopes
            )
            session.add_all(
                [
                    Product(
                        public_id=f"prd_ride_{secrets.token_urlsafe(8)}",
                        environment="test",
                        service_type="ride",
                        display_name="Passenger ride",
                        currency="EUR",
                        timezone_name="Europe/Berlin",
                        capabilities={
                            "booking_modes": ["on_demand", "scheduled", "flexible_date"],
                            "stops_supported": True,
                            "vehicle_classes": ["comfort", "xl"],
                            "fare_table": {
                                "recommended_minor": 500,
                                "source": "test_fixture",
                            },
                            "booking_policy": {
                                "quote_ttl_seconds": 300,
                                "min_schedule_lead_minutes": 30,
                                "max_schedule_days": 90,
                                "dispatch_lead_minutes": 30,
                                "flexible_booking_expiry_hours": 24,
                            },
                        },
                    ),
                    Product(
                        public_id=f"prd_delivery_{secrets.token_urlsafe(8)}",
                        environment="test",
                        service_type="delivery",
                        display_name="Parcel delivery",
                        currency="EUR",
                        timezone_name="Europe/Berlin",
                        capabilities={
                            "package_constraints": {
                                "length": 800,
                                "width": 600,
                                "height": 500,
                                "weight_grams": 20000,
                            },
                            "fare_table": {
                                "recommended_minor": 600,
                                "source": "test_fixture",
                            },
                            "booking_policy": {"quote_ttl_seconds": 300},
                        },
                    ),
                ]
            )
        app.logger.info("Created demo app %s; API key secret is returned once below.", app_public_id)
        print(f"Application: {app_public_id}")
        print(f"API key (store securely; shown once): sk_test_{credential_public_id}.{secret}")

    @app.cli.command("driver-device-enroll")
    @click.option("--ride-id", required=True)
    @click.option("--display-name", required=True)
    @click.option("--vehicle-description", default="")
    @click.option("--device-name", required=True)
    @click.option("--expires-in-hours", type=click.IntRange(1, 24), default=12)
    @with_appcontext
    def driver_device_enroll(
        ride_id: str,
        display_name: str,
        vehicle_description: str,
        device_name: str,
        expires_in_hours: int,
    ):
        """Operator-assign a driver/device to a pending ride and issue a one-time token."""
        pepper = app.config["CREDENTIAL_PEPPER"]
        if not pepper:
            raise click.ClickException("Set CREDENTIAL_PEPPER before issuing a device credential.")
        if not display_name.strip() or len(display_name) > 80:
            raise click.ClickException("--display-name must be 1-80 characters.")
        if len(vehicle_description) > 120 or not device_name.strip() or len(device_name) > 80:
            raise click.ClickException(
                "--vehicle-description must be at most 120 characters and --device-name 1-80."
            )
        try:
            with Session(engine) as session, session.begin():
                device_token = enroll_device_for_ride(
                    session,
                    ride_public_id=ride_id,
                    display_name=display_name.strip(),
                    vehicle_description=vehicle_description.strip(),
                    device_name=device_name.strip(),
                    expires_in_hours=expires_in_hours,
                    pepper=pepper,
                )
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        click.echo("Driver device credential (shown once; do not log or share):")
        click.echo(device_token)

    @app.cli.command("worker-once")
    @with_appcontext
    def worker_once():
        """Process one due lifecycle job."""
        from rideops.worker import process_one

        click.echo("processed" if process_one(engine, app.extensions["providers"]) else "idle")

    @app.cli.command("worker")
    @click.option("--poll-interval", type=click.FloatRange(min=0.05), default=0.5)
    @with_appcontext
    def worker_command(poll_interval: float):
        """Run the durable lifecycle worker until interrupted."""
        from rideops.worker import run_worker

        run_worker(
            engine,
            poll_interval=poll_interval,
            providers=app.extensions["providers"],
            retention_interval=float(app.config["RETENTION_RUN_INTERVAL_SECONDS"]),
        )

    @app.cli.command("retention-run")
    @with_appcontext
    def retention_run():
        """Apply the retention and deletion policies and report the result."""
        from rideops.worker import run_retention_for_all_environments

        results = run_retention_for_all_environments(engine)
        if not results:
            click.echo("no retention policies applied")
            return
        for result in results:
            click.echo(
                f"{result.action} {result.affected_rows} {result.resource_type} "
                f"(policy {result.policy}, {result.retention_days} days)"
            )

    @app.cli.command("provider-status")
    @with_appcontext
    def provider_status():
        """Report the configured downstream adapters."""
        providers = app.extensions["providers"]
        click.echo(f"provider: {providers.name}")
        click.echo(f"external booking system: {providers.booking_is_external}")
        click.echo(f"external messaging: {providers.notifications_are_external}")
        click.echo(f"delivery surface enabled: {app.config['DELIVERY_SURFACE_ENABLED']}")

    from rideops.api import api

    app.register_blueprint(api)
    register_error_handlers(app)
    return app
