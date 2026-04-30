"""Scheduled delivery of Welcome Packs.

Polls `wp_deliveries` for due rows, runs the RCON reward command for each,
sends the in-game confirmation chat, and marks the row entregado. Concurrent
worker instances are safe via FOR UPDATE SKIP LOCKED + locked_at lease.
"""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Optional

import asyncpg

from . import db
from .config import Settings, get_settings
from .scum.rcon import RconError, ScumRcon

log = logging.getLogger(__name__)

CONFIRMATION = "Tu Welcome Pack ha sido entregado correctamente."


class ClaimedDelivery:
    __slots__ = ("id", "steam_id", "server_id")

    def __init__(self, row: asyncpg.Record) -> None:
        self.id: int = row["id"]
        self.steam_id: str = row["steam_id"]
        self.server_id: str = row["server_id"]


async def _claim_one(conn: asyncpg.Connection, lease_minutes: int) -> Optional[ClaimedDelivery]:
    row = await conn.fetchrow(
        f"""
        WITH claimed AS (
            SELECT id FROM wp_deliveries
            WHERE (status = 'programado' AND entregar_en <= NOW())
               OR (status = 'entregando' AND locked_at < NOW() - INTERVAL '{lease_minutes} minutes')
            ORDER BY entregar_en
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        UPDATE wp_deliveries d
        SET status = 'entregando', locked_at = NOW()
        FROM claimed
        WHERE d.id = claimed.id
        RETURNING d.id, d.steam_id, d.server_id;
        """
    )
    return ClaimedDelivery(row) if row else None


async def _mark_delivered(conn: asyncpg.Connection, delivery_id: int) -> None:
    await conn.execute(
        "UPDATE wp_deliveries SET status = 'entregado', entregado_en = NOW(), error = NULL "
        "WHERE id = $1;",
        delivery_id,
    )


async def _record_error(conn: asyncpg.Connection, delivery_id: int, msg: str) -> None:
    await conn.execute(
        "UPDATE wp_deliveries SET error = $2 WHERE id = $1;",
        delivery_id,
        msg,
    )


async def run_once(
    pool: asyncpg.Pool, settings: Settings, rcon: Optional[ScumRcon] = None
) -> Optional[str]:
    """Claim and process at most one delivery. Returns 'entregado'/'failed', or None if idle."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            d = await _claim_one(conn, settings.worker_lease_minutes)

    if d is None:
        return None

    if rcon is None:
        # Test/no-op mode: mark delivered without dispatching.
        async with pool.acquire() as conn:
            await _mark_delivered(conn, d.id)
        return "entregado"

    try:
        await rcon.deliver_pack(d.steam_id)
    except RconError as exc:
        log.warning("delivery: rcon failed for delivery=%d steam=%s: %s", d.id, d.steam_id, exc)
        async with pool.acquire() as conn:
            await _record_error(conn, d.id, str(exc))
        # Leave status='entregando' so lease expiry recovers it.
        return "failed"

    async with pool.acquire() as conn:
        await _mark_delivered(conn, d.id)

    try:
        await rcon.broadcast(CONFIRMATION)
    except RconError as exc:
        log.warning("delivery: confirmation chat failed (delivery already committed): %s", exc)

    return "entregado"


async def run() -> None:
    settings = get_settings()
    await db.init_pool()
    pool = db.get_pool()
    rcon = ScumRcon()
    log.info("delivery: started (lease=%dm)", settings.worker_lease_minutes)
    try:
        while True:
            try:
                result = await run_once(pool, settings, rcon)
            except Exception:
                log.exception("delivery: unhandled error")
                await asyncio.sleep(2.0)
                continue
            if result is None:
                await asyncio.sleep(
                    random.uniform(settings.worker_idle_sleep_min, settings.worker_idle_sleep_max)
                )
    finally:
        await rcon.close()
        await db.close_pool()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run())


if __name__ == "__main__":
    main()
