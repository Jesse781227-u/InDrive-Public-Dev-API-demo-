# Deploying for free

The whole product (the developer portal, the API, the console, the
simulation's worker, Postgres, and Redis) runs on **one Oracle Cloud Always
Free server**, with Caddy in front for HTTPS. The server never sleeps, and it
deploys `main` from GitHub by itself within a minute of each push.

| Piece | Where |
| --- | --- |
| Code | GitHub (private is fine; the server reads it with a deploy key). |
| Server | Oracle Cloud Always Free: an Ampere A1 (Arm) or E2.1.Micro (AMD) instance with Ubuntu. |
| Website + API | `web` container: gunicorn. |
| Simulation | `worker` container: `flask worker`. |
| Database, Redis | `postgres` and `redis` containers, on the same server. |
| HTTPS | `caddy` container, with a free certificate for `<ip>.sslip.io` or your own domain. |

Everything is defined in `deploy/docker-compose.yml`.

**For now** the product runs on Render's free plan as `dev-portal-indrive`
(<https://dev-portal-indrive.onrender.com>), from `render.yaml`, with Neon
Postgres and Upstash Redis, until the Oracle server is set up. It sleeps after
15 minutes without traffic and takes about a minute to wake. Do not keep it
awake with an uptime monitor or a cron job: the previous Render service
was suspended for that.

Render's free plan was dropped because it sleeps after 15 minutes and
suspends services that are kept awake. Neon's free Postgres was dropped
because the worker queries the database every second, so the database never
suspends and would use up the free plan's compute hours in about two weeks.

Plans change: check Oracle's Always Free page before relying on it. Oracle
may reclaim Always Free instances it considers idle; upgrading the account to
Pay As You Go stops that, and Always Free resources stay free.

## 1. Create the server

1. Sign up at <https://www.oracle.com/cloud/free/>. A card is asked for to
   verify you; Always Free resources are not charged.
2. **Compute → Instances → Create instance.** Image: **Ubuntu 24.04**. Shape:
   **Ampere A1 Flex** (1–2 OCPUs, 6–12 GB) or **VM.Standard.E2.1.Micro**,
   both marked "Always Free eligible". If Arm says "out of capacity", try the
   AMD shape or another availability domain.
3. Under **Add SSH keys**, let Oracle generate a key pair and download the
   private key, or upload your own public key.
4. After it starts, note the **public IP**.
5. Open the instance's subnet → **Security list → Add ingress rules**:
   source `0.0.0.0/0`, TCP, destination ports `80,443`.

## 2. Set it up

```sh
ssh -i <private-key> ubuntu@<public-ip>
nano server-setup.sh     # paste deploy/server-setup.sh; the repository is private, so it cannot be downloaded yet
bash server-setup.sh git@github.com:OWNER/REPO.git
```

The first run prints a deploy key. Add it to the repository under **Settings
→ Deploy keys** (read-only), and run the same command again. The second run
clones the repository, writes `/opt/rideops/deploy/.env` with fresh secrets,
and starts everything. It prints the address, such as
`https://203-0-113-7.sslip.io`.

**Copy `/opt/rideops/deploy/.env` somewhere safe.** Changing the pepper
invalidates every issued API key, and changing an encryption key makes the
data it protected unreadable.

To use your own domain, point its DNS A record at the server, set
`SITE_ADDRESS=api.example.com` in `.env`, and run
`cd /opt/rideops/deploy && docker compose up -d`.

## 3. Deploying changes

Push to `main`. `deploy/update.sh` runs every minute from cron, and when
`origin/main` has moved it resets to it and rebuilds. Its log is
`/opt/rideops/deploy/backups/deploy.log`.

## 4. Check it

- `/` shows the portal, and `/health/live` returns `{"status": "ok"}`.
- `/health/ready` returns `ready` once Postgres and Redis both answer.
- `docker compose ps` and `docker compose logs -f web worker` in
  `/opt/rideops/deploy` show the containers.

## Backups

`deploy/backup.sh` dumps the database at 02:30 every night into
`/opt/rideops/deploy/backups`, keeping 14 dumps. They are on the same server;
copy one off now and then. To restore:

```sh
gunzip -c backups/rideops-YYYY-MM-DD.sql.gz | docker compose exec -T postgres psql -U rideops rideops
```

## What a public deployment means

- The portal, the console, and the API are reachable by anyone with the
  link. Every page and response states that this is a personal concept and
  not an inDrive product, and every ride is simulated.
- The site uses inDrive's name and logo. inDrive could ask for them to be
  removed; `/about` says they will be.
- Sandbox keys are limited to 5 an hour per address and expire after 30
  days. Webhooks only deliver to public HTTPS addresses.
