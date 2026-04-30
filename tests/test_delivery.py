from __future__ import annotations

import asyncio

import pytest

from wp.config import Settings
from wp.delivery_worker import run_once

pytestmark = pytest.mark.asyncio


def _settings() -> Settings:
    return Settings()


async def _insert_delivery(pool, *, due_offset_seconds: int, steam_id: str = "steam-1") -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "INSERT INTO wp_deliveries (steam_id, server_id, entregar_en) "
            "VALUES ($1, 'srv', NOW() + ($2 || ' seconds')::interval) RETURNING id;",
            steam_id,
            str(due_offset_seconds),
        )


async def test_future_delivery_not_picked_up(pool):
    await _insert_delivery(pool, due_offset_seconds=300)
    result = await run_once(pool, _settings(), rcon=None)
    assert result is None

    async with pool.acquire() as conn:
        status = await conn.fetchval("SELECT status FROM wp_deliveries;")
        assert status == "programado"


async def test_due_delivery_marked_entregado(pool):
    await _insert_delivery(pool, due_offset_seconds=-1)
    result = await run_once(pool, _settings(), rcon=None)
    assert result == "entregado"

    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT status, entregado_en FROM wp_deliveries;")
        assert row["status"] == "entregado"
        assert row["entregado_en"] is not None


async def test_concurrent_workers_deliver_each_row_once(pool):
    n = 20
    for i in range(n):
        await _insert_delivery(pool, due_offset_seconds=-1, steam_id=f"steam-{i}")

    settings = _settings()

    async def worker():
        results = []
        while True:
            r = await run_once(pool, settings, rcon=None)
            if r is None:
                return results
            results.append(r)

    outs = await asyncio.gather(*[worker() for _ in range(6)])
    flat = [r for sub in outs for r in sub]
    assert flat.count("entregado") == n

    async with pool.acquire() as conn:
        delivered = await conn.fetchval(
            "SELECT COUNT(*) FROM wp_deliveries WHERE status = 'entregado';"
        )
        assert delivered == n


async def test_lease_recovery_on_stale_entregando(pool):
    did = await _insert_delivery(pool, due_offset_seconds=-1)
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE wp_deliveries SET status = 'entregando', "
            "locked_at = NOW() - INTERVAL '10 minutes' WHERE id = $1;",
            did,
        )

    result = await run_once(pool, _settings(), rcon=None)
    assert result == "entregado"
