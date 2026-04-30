from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from wp.config import Settings
from wp.processor import run_once

pytestmark = pytest.mark.asyncio


def _settings() -> Settings:
    return Settings()


async def _seed_token(pool, token: str, discord_user_id: str = "discord-user-1") -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO wp_tokens (token, discord_user_id) VALUES ($1, $2);",
            token,
            discord_user_id,
        )


async def _insert_event(pool, steam_id: str, message: str, server_id: str = "srv") -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "INSERT INTO wp_events (steam_id, server_id, message) "
            "VALUES ($1, $2, $3) RETURNING id;",
            steam_id,
            server_id,
            message,
        )


async def test_happy_path(pool):
    await _seed_token(pool, "welcomepackAaAaAa11", "discord-1")
    await _insert_event(pool, "steam-1", "welcomepackAaAaAa11")

    result = await run_once(pool, _settings(), rcon=None)
    assert result == "done"

    async with pool.acquire() as conn:
        ev = await conn.fetchrow("SELECT status FROM wp_events;")
        assert ev["status"] == "done"
        tok = await conn.fetchrow("SELECT status, assigned_steam_id FROM wp_tokens;")
        assert tok["status"] == "used"
        assert tok["assigned_steam_id"] == "steam-1"
        delivery = await conn.fetchrow("SELECT status, entregar_en FROM wp_deliveries;")
        assert delivery["status"] == "programado"
        assert delivery["entregar_en"] is not None
        player = await conn.fetchrow(
            "SELECT discord_user_id FROM wp_players WHERE steam_id = $1;", "steam-1"
        )
        assert player["discord_user_id"] == "discord-1"


async def test_unknown_token_marks_failed(pool):
    await _insert_event(pool, "steam-x", "welcomepackZzZzZz99")
    result = await run_once(pool, _settings(), rcon=None)
    assert result == "failed"

    async with pool.acquire() as conn:
        ev = await conn.fetchrow("SELECT status, error FROM wp_events;")
        assert ev["status"] == "failed"
        assert ev["error"] == "unknown_token"
        d = await conn.fetchval("SELECT COUNT(*) FROM wp_deliveries;")
        assert d == 0


async def test_duplicate_token_marks_duplicate_and_no_extra_delivery(pool):
    await _seed_token(pool, "welcomepackBbBbBb22")
    await _insert_event(pool, "steam-1", "welcomepackBbBbBb22")
    await _insert_event(pool, "steam-2", "welcomepackBbBbBb22")

    first = await run_once(pool, _settings(), rcon=None)
    second = await run_once(pool, _settings(), rcon=None)
    assert {first, second} == {"done", "duplicate"}

    async with pool.acquire() as conn:
        d = await conn.fetchval("SELECT COUNT(*) FROM wp_deliveries;")
        assert d == 1


async def test_lease_recovery_on_stale_processing(pool):
    await _seed_token(pool, "welcomepackCcCcCc33")
    eid = await _insert_event(pool, "steam-1", "welcomepackCcCcCc33")
    # Simulate a crashed worker holding the row in 'processing' for too long.
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE wp_events SET status = 'processing', "
            "locked_at = NOW() - INTERVAL '10 minutes' WHERE id = $1;",
            eid,
        )

    result = await run_once(pool, _settings(), rcon=None)
    assert result == "done"

    async with pool.acquire() as conn:
        status = await conn.fetchval("SELECT status FROM wp_events WHERE id = $1;", eid)
        assert status == "done"


async def test_concurrent_workers_no_double_processing(pool):
    n = 30
    for i in range(n):
        await _seed_token(pool, f"welcomepack{i:08d}", f"discord-{i}")
        await _insert_event(pool, f"steam-{i}", f"welcomepack{i:08d}")

    settings = _settings()

    async def worker():
        results = []
        while True:
            r = await run_once(pool, settings, rcon=None)
            if r is None:
                return results
            results.append(r)

    outs = await asyncio.gather(*[worker() for _ in range(8)])
    flat = [r for sub in outs for r in sub]
    assert len(flat) == n
    assert flat.count("done") == n

    async with pool.acquire() as conn:
        dn = await conn.fetchval("SELECT COUNT(*) FROM wp_deliveries;")
        assert dn == n
        used = await conn.fetchval("SELECT COUNT(*) FROM wp_tokens WHERE status = 'used';")
        assert used == n


# silence unused timedelta import if it gets stripped later
_ = timedelta
