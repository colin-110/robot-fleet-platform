"""
Alembic environment configuration for async SQLAlchemy migrations.
"""

import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from app.config import get_settings
from app.database import Base

# Import all models so Alembic can detect them
from app.models import Robot, RobotCommand, Telemetry  # noqa: F401

config = context.config
settings = get_settings()

# Override sqlalchemy.url with the actual async URL from settings
config.set_main_option("sqlalchemy.url", settings.async_database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    """Leave out the time index TimescaleDB adds to every hypertable.

    ``create_hypertable`` creates ``<table>_<time column>_idx`` by itself. It
    is not in the models, so autogenerate would otherwise propose dropping it.
    """
    if type_ == "index" and reflected and compare_to is None:
        columns = [c.name for c in obj.columns]
        if len(columns) == 1 and name == f"{obj.table.name}_{columns[0]}_idx":
            return False
    return True


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):
    """Run migrations against a given connection."""
    context.configure(
        connection=connection, target_metadata=target_metadata, include_object=include_object
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations in 'online' mode with async engine."""
    connectable = create_async_engine(
        settings.async_database_url,
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
