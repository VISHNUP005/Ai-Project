"""Settings from the platform's ``.env`` (git-ignored). Secrets are never printed."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path | None = None) -> dict[str, str]:
    env: dict[str, str] = {}
    p = path or ROOT / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("'\"")
    # real environment variables win over the file
    for k in list(env) + ["POSTGRES_HOST"]:
        if k in os.environ:
            env[k] = os.environ[k]
    return env


def pg_connect_args(env: dict[str, str] | None = None) -> dict:
    e = env or load_env()
    return {
        "host": e.get("POSTGRES_HOST", "127.0.0.1"),
        "port": int(e.get("POSTGRES_PORT", "5432")),
        "user": e["POSTGRES_USER"],
        "password": e["POSTGRES_PASSWORD"],
        "dbname": e["POSTGRES_DB"],
        "connect_timeout": 5,
    }
