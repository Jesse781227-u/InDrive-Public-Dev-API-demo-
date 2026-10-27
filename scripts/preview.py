"""Run the whole site locally with nothing to install but the Python packages.

    python scripts/preview.py

Then open http://localhost:5055/. The preview keeps its data in a SQLite file
next to this script's project (preview.db, ignored by git), stands in for
Redis in memory, and runs the simulation's worker in the same process, so
drivers respond without a second shell.

If DATABASE_URL points at Postgres (for example the Neon database that
`neon deploy` writes into .env.local), the preview uses that database
instead, after applying the migrations to it. It is for looking at the product,
not for deploying it: a deployment uses PostgreSQL, Redis, and a separate
worker, as the README describes.
"""

import argparse
import base64
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rideops import create_app  # noqa: E402
from rideops.worker import process_one  # noqa: E402


class MemoryRedis:
    """Enough of Redis for the rate limits and the readiness check."""

    def __init__(self):
        self.counters = {}

    def eval(self, _script, _key_count, key):
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def ttl(self, _key):
        return 3600

    def ping(self):
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=5055)
    parser.add_argument("--reset", action="store_true", help="start from an empty database")
    args = parser.parse_args()

    configured = os.environ.get("DATABASE_URL", "")
    use_postgres = configured.startswith(("postgres://", "postgresql://", "postgresql+psycopg://"))
    if use_postgres:
        from alembic import command
        from alembic.config import Config as AlembicConfig

        from rideops.config import normalize_database_url

        database_url = normalize_database_url(configured)
        migrations = AlembicConfig(str(ROOT / "alembic.ini"))
        migrations.set_main_option("script_location", str(ROOT / "migrations"))
        migrations.set_main_option("sqlalchemy.url", database_url)
        command.upgrade(migrations, "head")
        print("  Using the Postgres database in DATABASE_URL (migrations applied).")
    else:
        database = ROOT / "preview.db"
        if args.reset and database.exists():
            database.unlink()
        database_url = f"sqlite+pysqlite:///{database}"

    app = create_app(
        {
            "DATABASE_URL": database_url,
            "REDIS_CLIENT": MemoryRedis(),
            "AUTO_CREATE_SCHEMA": not use_postgres,
            "CREDENTIAL_PEPPER": "local-preview-pepper",
            "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"g" * 32).decode(),
            "WEBHOOK_SECRET_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"w" * 32).decode(),
            "METRICS_TOKEN": "local-preview",
            # Page edits show up on the next reload, without a restart.
            "TEMPLATES_AUTO_RELOAD": True,
        }
    )

    def work():
        engine = app.extensions["database_engine"]
        while True:
            with app.app_context():
                try:
                    if not process_one(engine):
                        time.sleep(1)
                except Exception:
                    app.logger.exception("The preview worker failed a step")
                    time.sleep(2)

    threading.Thread(target=work, daemon=True).start()
    print(f"\n  inDrive Open API Nigeria (personal concept) is running at http://localhost:{args.port}/\n")
    app.run(port=args.port, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
