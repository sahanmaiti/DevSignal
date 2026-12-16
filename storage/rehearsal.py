"""Guards for disposable migration databases."""

from __future__ import annotations

import os
from urllib.parse import urlparse

from dotenv import load_dotenv


def database_name(url: str) -> str:
    return urlparse(url).path.lstrip("/").split("?", 1)[0]


def is_rehearsal_database(name: str) -> bool:
    return name == "devsignal_test" or name.startswith("devsignal_mig_")


def resolve_migration_url() -> str:
    """Return the migration URL, refusing anything except disposable test databases."""
    load_dotenv()
    url = os.environ.get("ALEMBIC_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("ALEMBIC_DATABASE_URL or DATABASE_URL is required")
    name = database_name(url)
    if not is_rehearsal_database(name):
        raise RuntimeError(
            f"Refusing to migrate database {name!r}. "
            "Use a devsignal_test or devsignal_mig_* database."
        )
    return url


def with_database(url: str, name: str) -> str:
    if not is_rehearsal_database(name):
        raise RuntimeError(f"Refusing to target database {name!r}.")
    parsed = urlparse(url)
    return parsed._replace(path=f"/{name}").geturl()
