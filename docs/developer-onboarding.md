# inDrive Sandbox Developer Onboarding

This portfolio sandbox demonstrates how a third-party app can onboard and
call an inDrive-style versioned REST API from a website backend, mobile
service, or integration worker. Ride and delivery dispatch are simulated
locally; the sandbox does not connect to live inDrive services.

## Create a sandbox app

1. Run the service and worker, apply migrations, and run `create-demo` once to
   create the shared NGN product catalogue and the operator demo.
2. Open `/developers` and create a sandbox application. No email or personal
   profile is collected in this portfolio implementation.
3. Copy the returned `sk_test_...` key and store it in a server-side secret
   store. The raw key is shown only on creation. The registration endpoint is
   test-only and limited by source network (`DEVELOPER_SIGNUP_PER_HOUR`).
   Signup accepts a body `idempotency_key` UUID or `Idempotency-Key` header.
   Repeating the same request with the same key for 24 hours returns the same
   one-time API key; reusing it with different inputs returns a conflict. The
   retry record is scoped to the source network, so retry from the same client
   network and keep the encryption key stable during the retry window.
4. Call `GET /api/indrive/v1/products`, create an estimate, then create a ride
   using the estimate. Read the [API reference](/docs) and the OpenAPI document
   at `/openapi.json` for schemas, errors, and response headers.

Example:

```sh
curl -H 'Authorization: Bearer sk_test_YOUR_KEY' \
  'http://localhost:5055/api/indrive/v1/products?service_type=ride'
```

[`examples/indrive_client.py`](../examples/indrive_client.py) is a small
standard-library Python client. It sends bearer credentials from a server-side
application, adds idempotency keys to mutations, and exposes the structured
error reason and debug ID. Run it with `INDRIVE_API_KEY` set in the environment.
To create a simulated ride from your own backend:

```python
import os
from indrive_client import InDriveClient

client = InDriveClient(
    "http://localhost:5055/api/indrive/v1",
    os.environ["INDRIVE_API_KEY"],
)
products = client.request("GET", "/products?service_type=ride")["products"]
ride = client.create_on_demand_ride(products[0]["id"])
print(ride["id"], ride["status"], ride["fare"]["currency"])
```

Fare amounts use integer minor units. For NGN, `50000` represents ₦500.00.
Scheduled times default to the product's `Africa/Lagos` timezone; send the
IANA timezone explicitly for scheduled and flexible-date requests.

## Keys and usage

An API key can list its application's keys with `GET /keys` (`keys:read`),
create another scoped key with `POST /keys` (`keys:write`), and revoke a key
with `DELETE /keys/{key_id}` (`keys:write`). New secrets are returned once;
the secret response is encrypted for idempotent replay. Every key is limited
to its application's environment and to scopes that key already holds. A key
holder can manage all keys for that sandbox application, so treat the key as
an app management credential.

`GET /usage?days=7` (`usage:read`) reports requests and errors per endpoint
for that application and environment, up to a 30-day window. The current
request ceiling is `RATE_LIMIT_PER_MINUTE` per application and endpoint. The
usage display is operational telemetry; this prototype has no billing or
commercial quota system.

Webhook consumers should verify `X-inDrive-Signature` against the exact raw
body and `X-inDrive-Signature-Timestamp`, using HMAC-SHA256 over
`timestamp + "." + raw_body`. The example client includes a constant-time
signature comparison and a five-minute replay window helper.

The public signup creates only a `test` environment. Live credentials require
operator provisioning and a real downstream provider. There is no account
recovery or identity-backed developer organization in this portfolio build.

## Integrate through the provider seam

The `indrive.providers` contracts define where a future adapter for an
authorized ride or delivery service would fit. Implement a provider against
those contracts, configure it for the deployment, and reconcile uncertain
downstream outcomes before retrying. The current adapter is a simulation; this
portfolio sandbox has no live inDrive credentials, production endpoints, or
authorization.
