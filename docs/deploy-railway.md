# Deploy the inDrive sandbox to Railway

This creates a shareable demo deployment. It runs the API and worker as two
services and uses Railway PostgreSQL and Redis. Ride and delivery activity is
simulated; this does not connect to live inDrive services.

## Create the Railway services

1. Push this repository to a GitHub repository you control.
2. In Railway, create a project and add PostgreSQL and Redis services.
3. Add a web service from the repository. In its Settings, set the Railway
   configuration file path to `/railway.web.json`.
4. Add a second service from the same repository for the worker. Set its
   configuration file path to `/railway.worker.json`.
5. In the web service's Variables, set `DATABASE_URL` to
   `${{Postgres.DATABASE_URL}}` and `REDIS_URL` to `${{Redis.REDIS_URL}}`.
   Use the actual service names if you named the database services differently.
6. Set the following shared environment variables on both the web and worker
   services. Use the same values for both processes:

   - `APP_ENVIRONMENT=test`
   - `CREDENTIAL_PEPPER`: a fresh random string of at least 32 characters
   - `GUEST_TOKEN_ENCRYPTION_KEY`: a fresh URL-safe base64 key encoding 32 bytes
   - `WEBHOOK_SECRET_ENCRYPTION_KEY`: another fresh URL-safe base64 key encoding
     32 bytes
   - `METRICS_TOKEN`: a fresh random token
   - `TRUSTED_PROXY=false` initially; only enable it when the trusted proxy
     headers and hop count are configured for the Railway edge

   Generate secrets locally rather than copying the example values from a
   document. For example, PowerShell can generate the encryption keys with:

   ```powershell
   python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
   ```

   Run it twice and use a different result for each encryption key. Generate
   the pepper and metrics token with:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

7. Deploy the web service first. Its pre-deploy command applies database
   migrations. Then deploy the worker service.
8. In the web service's Networking settings, generate a public domain. Visit
   `/health/ready` and confirm both checks report `true`.

## Seed demo products once

After the web service is running, open its Railway SSH command from the service
dashboard and run:

```sh
python -m flask --app indrive:create_app create-demo
```

The command prints a demo API key once. Save it somewhere private if you want
to use it. Run this only once: each invocation creates another demo app and a
new product catalogue.

## Try the public onboarding flow

Open `https://YOUR-RAILWAY-DOMAIN/developers`, create a sandbox app, and copy
its test key. Then use the API reference at `/docs` or the walkthrough in
[`developer-onboarding.md`](developer-onboarding.md) to list products, request
an estimate, and create a ride. Demo fares use NGN and `Africa/Lagos`.

The signup limit is per source address. If Railway presents all requests to
the app as one proxy address, signup attempts will share that limit; configure
trusted client IP handling for the Railway proxy before raising the limit.
