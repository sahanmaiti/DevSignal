"""Stamp d2b1 only after the live catalog matches a supported fingerprint.

Empty databases are not stamped here. Run `python -m alembic upgrade head` for those.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alembic import command
from alembic.config import Config

from storage.legacy_bridge import apply_legacy_bridge
from storage.rehearsal import resolve_migration_url
from storage.schema_fingerprint import UnsafeSchemaError, fingerprint, load_fingerprints

BASELINE_REVISION = "d2b1_day1_baseline"


def _connect(url: str):
    import psycopg2

    connection = psycopg2.connect(url)
    connection.autocommit = False
    return connection


def stamp_baseline(url: str) -> None:
    os.environ["ALEMBIC_DATABASE_URL"] = url
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.stamp(config, BASELINE_REVISION)


def adopt(url: str | None = None) -> str:
    target = url or resolve_migration_url()
    os.environ["ALEMBIC_DATABASE_URL"] = target
    known = load_fingerprints()
    connection = _connect(target)
    try:
        current = fingerprint(connection)
        if current == known["empty"]:
            raise UnsafeSchemaError(
                "Empty database. Run python -m alembic upgrade head. Nothing was stamped."
            )
        if current == known["day1"]:
            action = "stamped d2b1_day1_baseline"
        elif current == known["legacy"]:
            apply_legacy_bridge(connection)
            reached = fingerprint(connection)
            if reached != known["day1"]:
                raise UnsafeSchemaError(
                    "Legacy bridge did not reach the Day 1 catalog. "
                    f"Nothing was stamped. digest={reached}"
                )
            connection.commit()
            action = "bridged legacy schema and stamped d2b1_day1_baseline"
        else:
            raise UnsafeSchemaError(
                "Unsupported schema fingerprint. Refusing to stamp or change DDL. "
                f"digest={current}"
            )
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    stamp_baseline(target)
    return action


def main() -> None:
    try:
        print(adopt())
    except UnsafeSchemaError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
