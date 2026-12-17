"""Shared pytest fixtures.

The PostgreSQL fixtures run only when TEST_DATABASE_URL is set, for example to
the local Compose database. Each test module that uses them gets its own
schema with every file in db/migrations/ applied, and the schema is dropped at
the end, so existing tables and data are never touched:

    TEST_DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton pytest -q -m database
"""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from backend.db import Database


MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"


@pytest.fixture(autouse=True)
def no_database_url(monkeypatch):
    """Keep the API from recording into a developer's database while tests run.

    The API opens PostgreSQL at startup when DATABASE_URL is set. A test that
    wants recording sets it to the test schema with monkeypatch.setenv.
    """

    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(scope="module")
def database():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to run the PostgreSQL tests")
    schema = f"test_{uuid4().hex[:12]}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        admin.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        for path in sorted(MIGRATIONS.glob("*.sql")):
            admin.execute(path.read_text(encoding="utf-8"))
    db = Database(make_conninfo(url, options=f"-c search_path={schema}"))
    try:
        with db.transaction() as conn:
            # Every query uses unqualified table names, so make sure they resolve to the test schema.
            assert conn.execute("SELECT current_schema() AS s").fetchone()["s"] == schema
        yield db
    finally:
        db.close()
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def db(database):
    yield database
    with database.transaction() as conn:
        # The search_path holds only the test schema, so these names cannot reach the real tables.
        conn.execute("TRUNCATE audit_events, transaction_log, trades, idempotency_keys")
