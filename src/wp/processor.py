"""WP event processor.

Claims rows from `wp_events` with FOR UPDATE SKIP LOCKED + lease recovery,
atomically consumes the matching token, binds discord<->steam, schedules a
delivery row, and sends the in-game "5 minutes" notification.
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

NOTIFY_5_MIN = (
    "Tu Welcome Pack será entregado en 5 minutos. "
    "Por favor, muévete a un lugar seguro y abierto donde nadie pueda arrebatártelo."
)


class ClaimedEvent:
    __slots__ = ("id", "steam_id", "server_id", "message")

    def __init__(self, row: asyncpg.Record) -> None:
        self.id: int = row["id"]
        self.steam_id: str = row["steam_id"]
        self.server_id: str = row["server_id"]
        self.message: str = row["message"]


async def _claim_one(conn: asyncpg.Connection, lease_minutes: int) -> Optional[ClaimedEvent]:
    row = await conn.fetchrow(
        f"""
        WITH claimed AS (
            SELECT id FROM wp_events
            WHERE status = 'pending'
               OR (status = 'processing' AND locked_at < NOW() - INTERVAL '{lease_minutes} minutes')
            ORDER BY created_at
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        UPDATE wp_events e
        SET status = 'processing', locked_at = NOW()
        FROM claimed
        WHERE e.id = claimed.id
        RETURNING e.id, e.steam_id, e.server_id, e.message;
        """
    )
    return ClaimedEvent(row) if row else None


async def _finalize_status(
    conn: asyncpg.Connection, event_id: int, status: str, error: Optional[str] = None
) -> None:
    await conn.execute(
        "UPDATE wp_events SET status = $2, processed_at = NOW(), error = $3 WHERE id = $1;",
        event_id,
        status,
        error,
    )


async def _process_event(
    pool: asyncpg.Pool, event: ClaimedEvent, settings: Settings, rcon: Optional[ScumRcon]
) -> str:
    """Process a single claimed event. Returns the resulting status string."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            token_row = await conn.fetchrow(
                """
                UPDATE wp_tokens
                SET status = 'used',
                    assigned_steam_id = $1,
                    claimed_server_id = $2,
                    claimed_at = NOW()
                WHERE token = $3 AND status = 'unused'
                RETURNING discord_user_id;
                """,
                event.steam_id,
                event.server_id,
                event.message,
            )

            if token_row is None:
                exists = await conn.fetchrow(
                    "SELECT status FROM wp_tokens WHERE token = $1;", event.message
                )
                if exists is None:
                    await _finalize_status(conn, event.id, "failed", "unknown_token")
                    return "failed"
                await _finalize_status(conn, event.id, "duplicate")
                return "duplicate"

            discord_user_id: str = token_row["discord_user_id"]

            await conn.execute(
                """
                INSERT INTO wp_players (steam_id, server_id, discord_user_id, last_seen_at)
                VALUES ($1, $2, $3, NOW())
                ON CONFLICT (steam_id, server_id)
                DO UPDATE SET discord_user_id = EXCLUDED.discord_user_id, last_seen_at = NOW();
                """,
                event.steam_id,
                event.server_id,
                discord_user_id,
            )

            await conn.execute(
                f"""
                INSERT INTO wp_deliveries (steam_id, server_id, entregar_en)
                VALUES ($1, $2, NOW() + INTERVAL '{settings.wp_delivery_delay_minutes} minutes');
                """,
                event.steam_id,
                event.server_id,
            )

            await _finalize_status(conn, event.id, "done")

    if rcon is not None:
        try:
            await rcon.broadcast(NOTIFY_5_MIN)
        except RconError as exc:
            log.warning("processor: in-game notification failed (binding still committed): %s", exc)

    return "done"


async def run_once(
    pool: asyncpg.Pool, settings: Settings, rcon: Optional[ScumRcon] = None
) -> Optional[str]:
    """Claim and process at most one event. Returns the resulting status, or None if idle."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            event = await _claim_one(conn, settings.worker_lease_minutes)
    if event is None:
        return None
    return await _process_event(pool, event, settings, rcon)


async def run() -> None:
    settings = get_settings()
    await db.init_pool()
    pool = db.get_pool()
    rcon = ScumRcon()
    log.info("processor: started (lease=%dm)", settings.worker_lease_minutes)
    try:
        while True:
            try:
                result = await run_once(pool, settings, rcon)
            except Exception:
                log.exception("processor: unhandled error")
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
