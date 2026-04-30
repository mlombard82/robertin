"""Test fixtures.

The token + parser tests are pure-unit and need nothing.
The processor + delivery tests require an ephemeral Postgres provided by
testcontainers. If Docker isn't available, those tests are skipped.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _docker_available() -> bool:
    try:
        import docker  # type: ignore
        client = docker.from_env()
        client.ping()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="session")
def pg_dsn():
    if not _docker_available():
        pytest.skip("Docker not available; skipping integration tests")
    from testcontainers.postgres import PostgresContainer  # type: ignore

    with PostgresContainer("postgres:16-alpine") as pg:
        # testcontainers default driver is psycopg2; we want a plain libpq DSN.
        raw = pg.get_connection_url()
        # raw: postgresql+psycopg2://test:test@host:port/test
        dsn = raw.replace("postgresql+psycopg2://", "postgresql://")
        os.environ["DB_DSN"] = dsn
        yield dsn


@pytest.fixture
async def pool(pg_dsn):
    import asyncpg

    from wp import db as wpdb

    pool = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=4)
    # Apply migration manually (raw SQL — keeps tests independent of alembic runner).
    schema_path = ROOT / "migrations" / "versions" / "0001_initial.py"
    schema_src = schema_path.read_text()
    # Extract the SQL inside the upgrade() body — simplest: import and exec via a fake op.
    sql_statements = _extract_upgrade_sql(schema_src)
    async with pool.acquire() as conn:
        for stmt in sql_statements:
            await conn.execute(stmt)

    # Inject pool into the wp.db module so production code paths work in tests.
    wpdb._pool = pool

    yield pool

    async with pool.acquire() as conn:
        await conn.execute(
            "DROP TABLE IF EXISTS "
            "wp_meta, wp_log_cursor, wp_deliveries, wp_events, wp_tokens, wp_players CASCADE;"
        )
    await pool.close()
    wpdb._pool = None


def _extract_upgrade_sql(src: str) -> list[str]:
    """Pull every op.execute("...") block out of the migration file.

    Crude but adequate: the migration uses triple-quoted strings inside op.execute().
    """
    import re

    out: list[str] = []
    # match op.execute( "..." )  with single or triple double-quoted body
    pattern = re.compile(r'op\.execute\(\s*("""[\s\S]*?"""|"[^"]*")\s*\)')
    for m in pattern.finditer(src):
        body = m.group(1)
        if body.startswith('"""'):
            body = body[3:-3]
        else:
            body = body[1:-1]
        out.append(body.strip())
    return out
