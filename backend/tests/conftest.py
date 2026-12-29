"""Shared pytest fixtures. The PostgreSQL ones give each test module its own
schema and run only when TEST_DATABASE_URL is set (see test_db.py).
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


@pytest.fixture
def integration_database(request, monkeypatch):
    """Bind TEST_DATABASE_URL's isolated schema to the API for Canton tests.

    The normal autouse fixture removes DATABASE_URL so ordinary tests cannot
    accidentally write to a developer database. Canton integration tests may
    opt into the disposable database by setting TEST_DATABASE_URL; this binds
    the already-isolated schema before FastAPI's lifespan starts. Without
    TEST_DATABASE_URL, the Canton fixture must explicitly enable its
    development-only in-memory idempotency fallback.
    """

    if not os.getenv("TEST_DATABASE_URL"):
        yield None
        return

    database = request.getfixturevalue("db")
    monkeypatch.setenv("DATABASE_URL", database.pool.conninfo)
    yield database
