"""Read local environment files, such as the .env.local that `neon deploy`
writes with the database's connection string.

Only for local development: a hosting platform sets real environment
variables, and those always win over a file. Values are never logged.
"""

from __future__ import annotations

import os
from pathlib import Path

FILES = (".env.local", ".env")


def _parse(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def load_env_files(directory: str | os.PathLike[str] | None = None) -> list[str]:
    """Load .env.local, then .env, from ``directory`` (the working directory
    by default) without overriding anything already set. Returns the names
    of the files that were read."""
    if os.environ.get("RIDEOPS_ENV_FILES", "").lower() in {"0", "off", "false", "no"}:
        return []
    base = Path(directory) if directory is not None else Path.cwd()
    loaded = []
    for name in FILES:
        path = base / name
        if not path.is_file():
            continue
        for key, value in _parse(path.read_text(encoding="utf-8")).items():
            os.environ.setdefault(key, value)
        loaded.append(name)
    return loaded
