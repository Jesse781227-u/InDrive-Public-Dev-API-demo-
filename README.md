# Ride & Delivery Platform

An independent concept for a developer platform spanning passenger rides and parcel delivery. The API brings together booking, quoting, lifecycle management, device location, and operational visibility.

This project is an independent concept and is not affiliated with Bolt.

Explore the platform:

- [Product and API contract](docs/api-contract.md)
- [Ride and delivery state machines](docs/ride-state-machine.md)
- [PostgreSQL schema and persistence design](docs/postgresql-schema.md)
- [API specification PDF](ride-delivery-platform-api-specification.pdf)

## Platform overview

- **Platform services:** PostgreSQL persists tenant-scoped applications, credentials, products, quotes, rides, deliveries, transitions, events, idempotency records, device assignments, location reports, and outbox jobs. Redis supports rate-limit counters.
- **Operator-entered:** operators configure products and pricebooks, assign driver summaries, and bind an authorized device to an eligible ride. Assignment details are operator-supplied, not fleet-verified.
- **Device-reported:** an enrolled, ride-bound device submits its location and lifecycle updates using a short-lived credential. Browser/OS geolocation may combine GPS, Wi-Fi, or other sources. The API validates the payload and records observation and receipt times; it cannot verify the device or sensor source.
- **Fixtures:** demo products, test pricebooks, and automated-test identities and coordinates are clearly identified as test data.
- **Not configured:** automated dispatch, courier assignment, routing/ETA, availability, external pricing, notifications, webhooks, and payments have no provider integration. These capabilities remain unavailable rather than returning simulated outcomes.

## Capabilities

- Scoped application authentication, tenant/environment isolation, stable JSON errors, request IDs, migrations, and Redis-backed rate limiting.
- Distinct ride and delivery quoting and booking flows, cursor-paginated resources and events, cancellation and rescheduling, guest time selection, and idempotent mutations.
- Operator-configured fixed pricebooks. Routing, distance, duration, and availability are not inferred.
- Ordered, freshness- and accuracy-validated device location reports, retry-safe persistence, and ride lifecycle updates under scoped device credentials.
- Browser location client at `/driver-client`; the driver explicitly requests a single OS/browser reading. Its short-lived credential is cleared before the request.
- PostgreSQL-backed request observations and protected `/internal/metrics` for request latency and errors, queue depth and age, location freshness, and ride transitions.

The platform separates current capabilities from planned extensions. Dispatch, courier operations, provider adapters, SMS/email, payment, webhook delivery, a native driver app, and full operator identity management are not implemented.

## Local setup

Requires Python 3.11 or later, PostgreSQL 15+, and Redis. Set stable `CREDENTIAL_PEPPER`, `GUEST_TOKEN_ENCRYPTION_KEY`, and `METRICS_TOKEN` values through a secret manager; the encryption key must decode to 32 bytes. Local seed products use a clearly labeled test-fixture pricebook.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
$env:DATABASE_URL = "postgresql+psycopg://localhost:5432/ride_sandbox"
$env:REDIS_URL = "redis://localhost:6379/0"
$env:APP_ENVIRONMENT = "test"
python -m flask --app bolt_sandbox:create_app db-upgrade
python -m flask --app bolt_sandbox:create_app sandbox-create-demo
python -m flask --app bolt_sandbox:create_app run --debug
```

Run the PostgreSQL outbox worker in a separate process for flexible-booking expiry and selected-time bookkeeping:

```powershell
python -m flask --app bolt_sandbox:create_app worker
```

## Deployment topology

Deploy the repository root as two Railway services sharing PostgreSQL and Redis. Railpack detects Python and installs the project dependencies, including Gunicorn.

- **API service:** use [`railpack.json`](railpack.json), which runs the Flask factory under Gunicorn and binds Railway's injected `PORT`. In the service's Railway settings, set the pre-deploy command to `python -m flask --app bolt_sandbox:create_app db-upgrade`, the healthcheck path to `/health/ready`, and a restart policy for failures.
- **Worker service:** set `RAILPACK_CONFIG_FILE=railpack.worker.json` to use [`railpack.worker.json`](railpack.worker.json). It runs the durable outbox worker as a separate process; do not run the worker in the API web process. Keep this service private and do not configure a public domain.

Configure the API pre-deploy command and healthcheck in Railway service settings; run migrations only from the API service. Railway-provided `postgres://` and `postgresql://` URLs are normalized to the installed psycopg 3 driver.

Set service variables in Railway (do not commit secrets):

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (reference the PostgreSQL service name in your project) |
| `REDIS_URL` | `${{Redis.REDIS_URL}}` (reference the Redis service name in your project) |
| `APP_ENVIRONMENT` | `live` |
| `CREDENTIAL_PEPPER` | Stable, high-entropy secret shared by the API and worker services |
| `GUEST_TOKEN_ENCRYPTION_KEY` | Stable URL-safe Base64 encoding of exactly 32 random bytes; shared by the API and worker |
| `METRICS_TOKEN` | High-entropy secret for `/internal/metrics` |
| `DRIVER_LOCATION_MAX_ACCURACY_METERS` | Optional; defaults to `500` metres |

Use the same `DATABASE_URL`, `REDIS_URL`, `APP_ENVIRONMENT`, and stable secrets on both application services. Set `PORT` only if overriding Railway's injected web-service port. Provision application credentials through the deployment's operator workflow; keep local demo fixtures separate.

For local diagnostics, `worker-once` processes one due outbox job. The operator assignment command can move an eligible pending ride into `SEARCHING`, assign an operator-provided driver summary, and issue a short-lived token:

```powershell
python -m flask --app bolt_sandbox:create_app driver-device-enroll `
  --ride-id ride_... `
  --display-name "Operator-supplied driver label" `
  --vehicle-description "Optional limited summary" `
  --device-name "Registered handset"
```

The command requires `CREDENTIAL_PEPPER` and prints a one-time device credential with a maximum 24-hour lifetime. Deliver the credential only to the authorized device over a secure channel. Never place it in logs, URLs, source control, or the application bearer-key store.

Open `/driver-client` in a secure browser context (HTTPS or `localhost`) on the authorized device. Enter the API base URL, assigned ride ID, and one-time token, then select **Share current location**. The browser requests permission and sends one device observation with coordinates, observation time, and reported accuracy. The default `DRIVER_LOCATION_MAX_ACCURACY_METERS=500` is an observation-acceptance ceiling, not a ride or delivery distance requirement; readings up to 500 m may support approximate driver visibility. Any future pickup/drop-off confirmation requires a separate, stricter rule and cannot rely on location alone. The API accepts device-reported data; browser/OS location may combine GPS, Wi-Fi, or other sources. The token is cleared before submission. The local HTTP development server is for localhost; remote device access requires HTTPS.

An authorized device posts each reading to `POST /v1/rides/{ride_id}/location` using `Authorization: DriverDevice <one-time-credential>` and JSON such as:

```json
{
  "update_id": "d23c7b3e-b49f-4d75-a559-f7d86ef9d003",
  "latitude": 52.5201,
  "longitude": 13.4051,
  "accuracy_meters": 8.5,
  "observed_at": "2026-10-16T12:00:00Z"
}
```

The device must generate a fresh UUID `update_id` per reading and set `observed_at` to the time the location was observed, not the request send time. The API accepts observations no older than 120 seconds, allows at most 30 seconds of future clock skew, and requires strictly increasing observation timestamps. The GET route returns the reported coordinate, accuracy, device observation time, and server receipt time only while the latest report remains fresh and the ride is location-eligible. No report means location is unavailable; there is no simulated fallback. The example values above are illustrative request shape only, not actual device readings.

The provisioning command creates a test application with two clearly test-fixture products and prints its API key once. Store it securely; only the credential digest is persisted. Database migrations must be applied before provisioning. Availability, routing, ETA, and external pricing remain unconfigured.

Set `METRICS_TOKEN` and scrape `GET /internal/metrics` with `Authorization: Bearer <token>`. Request counts, average latency (milliseconds), HTTP errors (status `400+`), ride transitions, and driver-assignment transitions are rolling-window values over `METRICS_WINDOW_SECONDS` (default 3600 seconds), exported as gauges because they can decrease as observations age out. Assignment transitions are operator/device-reported state changes, not dispatch outcomes. Pending queue depth and oldest age (seconds) are a current PostgreSQL snapshot; location freshness (seconds) is based on the latest persisted device observation. Demo/test is a separate environment series. No provider failure series is emitted because no provider is configured or called.

`GET /health/live` reports process liveness. `GET /health/ready` verifies PostgreSQL and Redis and returns `503` if either is unavailable. It does not expose dependency error details.

Run unit tests:

```powershell
python -m pytest
```

Regenerate the checked-in specification PDF from the contract and design documents with:

```powershell
python scripts\build_spec_pdf.py
```
