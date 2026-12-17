from logging.config import fileConfig
import os
import sys
from urllib.parse import urlparse

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from storage.rehearsal import resolve_migration_url

config = context.config


def _sqlalchemy_url(url: str) -> str:
    """Keep Alembic on psycopg2.

    SQLAlchemy 2.1 treats a bare postgresql:// URL as the psycopg 3 dialect.
    This project installs psycopg2-binary and does not install psycopg.
    """
    parsed = urlparse(url)
    if parsed.scheme in {"postgres", "postgresql"}:
        parsed = parsed._replace(scheme="postgresql+psycopg2")
    return parsed.geturl()


config.set_main_option(
    "sqlalchemy.url",
    _sqlalchemy_url(resolve_migration_url()).replace("%", "%%"),
)

# Interpret the config file for Python logging.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Raw SQL revisions only. There is no ORM metadata to autogenerate from.
target_metadata = None


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
