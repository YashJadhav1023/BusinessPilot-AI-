"""Alembic environment. Migrations run as the migrator role, never the runtime app role.

Migrations are hand-written SQL (RLS policies, triggers and composite keys do
not autogenerate well). tests/test_migrations.py checks ORM models against the
migrated schema.
"""

import os

from sqlalchemy import create_engine, pool

from alembic import context

config = context.config


def _url() -> str:
    url = config.attributes.get("url") or os.environ.get("ALEMBIC_DATABASE_URL")
    if not url:
        raise RuntimeError("ALEMBIC_DATABASE_URL is not set")
    return str(url)


def run_migrations_offline() -> None:
    context.configure(url=_url(), literal_binds=True, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
