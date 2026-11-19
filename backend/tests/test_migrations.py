"""
The migration chain, run the way production runs it: ``alembic upgrade head``
on an empty database. The rest of the suite builds its schema straight from
the models, so without these tests a migration could drift from the models,
fail to undo, or lose rows, and only a deployment would find out.

Each test gets a database of its own, created next to the test database and
dropped afterwards, so the schema the other tests use is never touched.
"""

import asyncio
import os
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest

BACKEND = Path(__file__).resolve().parents[1]
RAW_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/fleet_test_db")
SERVER_URL, _, BASE_NAME = RAW_URL.split("?")[0].rpartition("/")

# The revision before telemetry becomes a hypertable: the riskiest step, since
# it rebuilds the table and its key around existing rows.
BEFORE_HYPERTABLE = "d2b7f4a1c8e3"


def _run(coro):
    return asyncio.run(coro)


async def _admin(sql: str) -> None:
    conn = await asyncpg.connect(f"{SERVER_URL}/{BASE_NAME}")
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


@pytest.fixture
def migration_db():
    name = f"{BASE_NAME}_migrations_{uuid.uuid4().hex[:8]}"
    _run(_admin(f'CREATE DATABASE "{name}"'))
    try:
        yield f"{SERVER_URL}/{name}"
    finally:
        _run(_admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def alembic(db_url: str, *args: str) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL": db_url, "ENV_FILE": ""},
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    )
    return result


async def _query(db_url: str, sql: str, *params):
    conn = await asyncpg.connect(db_url)
    try:
        return await conn.fetch(sql, *params)
    finally:
        await conn.close()


async def _tables(db_url: str) -> set[str]:
    rows = await _query(
        db_url,
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'",
    )
    return {r["tablename"] for r in rows}


def test_upgrade_builds_the_schema_the_models_describe(migration_db):
    alembic(migration_db, "upgrade", "head")
    # `alembic check` fails if autogenerate would emit any operation, that is
    # if the migrated database and the models disagree anywhere.
    alembic(migration_db, "check")


def test_every_migration_can_be_undone_and_redone(migration_db):
    alembic(migration_db, "upgrade", "head")
    head_tables = _run(_tables(migration_db))
    assert {"robots", "telemetry", "telemetry_lines", "alarms"} <= head_tables

    alembic(migration_db, "downgrade", "base")
    assert _run(_tables(migration_db)) == set()

    alembic(migration_db, "upgrade", "head")
    assert _run(_tables(migration_db)) == head_tables


# A value of each column type the early schema uses, to fill required columns.
_SAMPLE = {
    "integer": 1,
    "bigint": 1,
    "smallint": 1,
    "double precision": 1.0,
    "real": 1.0,
    "numeric": 1,
    "boolean": False,
    "character varying": "x",
    "text": "x",
    "json": "{}",
    "jsonb": "{}",
}


async def _insert(db_url: str, table: str, values: dict) -> None:
    """Insert a row, filling every other required column with a sample value."""
    required = await _query(
        db_url,
        """
        SELECT column_name, data_type FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
          AND is_nullable = 'NO' AND column_default IS NULL
        """,
        table,
    )
    row = {c["column_name"]: _SAMPLE.get(c["data_type"]) for c in required}
    row.update(values)
    columns = ", ".join(row)
    params = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    conn = await asyncpg.connect(db_url)
    try:
        await conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({params})", *row.values())
    finally:
        await conn.close()


def test_readings_survive_the_move_to_a_hypertable(migration_db):
    from datetime import UTC, datetime, timedelta

    alembic(migration_db, "upgrade", BEFORE_HYPERTABLE)
    now = datetime.now(UTC).replace(microsecond=0, tzinfo=None)
    stamps = [now - timedelta(minutes=m) for m in (1, 2, 3)]
    _run(_insert(migration_db, "robots", {"id": 7}))
    for stamp in stamps:
        _run(_insert(migration_db, "telemetry", {"robot_id": 7, "timestamp": stamp}))

    alembic(migration_db, "upgrade", "head")

    rows = _run(
        _query(migration_db, 'SELECT "timestamp" FROM telemetry WHERE robot_id = 7 ORDER BY 1 DESC')
    )
    assert [r["timestamp"].replace(tzinfo=None) for r in rows] == stamps
    hypertables = _run(
        _query(migration_db, "SELECT hypertable_name FROM timescaledb_information.hypertables")
    )
    assert "telemetry" in {r["hypertable_name"] for r in hypertables}
