"""Tests never read a developer's .env.local: they run against in-memory
SQLite whatever database the developer has configured locally."""

import os

os.environ["RIDEOPS_ENV_FILES"] = "off"
