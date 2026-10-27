from rideops.envfile import load_env_files

# Before the configuration is read: a local .env.local (written by
# `neon deploy`) or .env supplies settings that are not already set.
load_env_files()

from rideops.app import create_app

__all__ = ["create_app"]
