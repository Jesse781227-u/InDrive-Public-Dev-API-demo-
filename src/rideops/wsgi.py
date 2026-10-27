"""The entry point for a web server such as gunicorn.

    gunicorn 'rideops.wsgi:app'

A deployment normally runs the durable worker as its own process (``flask
worker``). A free hosting plan usually allows only one process, so with
``RUN_WORKER_IN_PROCESS=true`` the worker runs in a background thread of the
web process instead. Run gunicorn with a single worker process in that mode,
so there is one worker thread; jobs are claimed with ``SKIP LOCKED``, so even
two would not process the same job twice.
"""

from __future__ import annotations

# Load the IDNA codec now, in the main thread. Hostname lookups (the
# database's, for one) need it, and Python loads it on first use. If the
# worker thread and a request thread both use it for the first time at once,
# one of them can see it half-loaded, and Python then caches the failure:
# every request after that fails with "unknown encoding: idna".
import encodings.idna  # noqa: F401
import logging
import threading
import time

from rideops import create_app
from rideops.config import env_flag

logger = logging.getLogger(__name__)

app = create_app()


def _supervise_worker(flask_app) -> None:
    """Keep the worker running. A database that is waking up, or a dropped
    connection, stops one loop; the next starts after a short pause."""
    from rideops.worker import run_worker

    engine = flask_app.extensions["database_engine"]
    pause = 2.0
    while True:
        try:
            with flask_app.app_context():
                run_worker(
                    engine,
                    poll_interval=1.0,
                    providers=flask_app.extensions["providers"],
                    retention_interval=float(flask_app.config["RETENTION_RUN_INTERVAL_SECONDS"]),
                )
        except Exception:
            logger.exception("The in-process worker stopped; restarting in %.0f s", pause)
            time.sleep(pause)
            pause = min(pause * 2, 60.0)
        else:
            pause = 2.0


def _start_worker() -> None:
    threading.Thread(target=_supervise_worker, args=(app,), name="rideops-worker", daemon=True).start()
    logger.info("The durable worker is running inside the web process.")


if env_flag("RUN_WORKER_IN_PROCESS", False):
    # Started a moment after this module has finished importing: a thread
    # that does work while its own module is still being imported can trip
    # over imports in flight.
    _timer = threading.Timer(2.0, _start_worker)
    _timer.daemon = True
    _timer.start()
