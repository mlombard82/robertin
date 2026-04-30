"""Tail SCUM logs and feed wp_players / wp_events."""
from __future__ import annotations

import asyncio
import logging

from . import db
from .config import get_settings
from .scum.log_tail import tail_lines
from .scum.parser import parse_chat, parse_login
from .tokens import is_wp_token

log = logging.getLogger(__name__)

_LOG_PREFIXES = ("chat_", "login_")


async def _record_login(steam_id: str, server_id: str) -> None:
    async with db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO wp_players (steam_id, server_id, last_seen_at)
            VALUES ($1, $2, NOW())
            ON CONFLICT (steam_id, server_id)
            DO UPDATE SET last_seen_at = NOW();
            """,
            steam_id,
            server_id,
        )


async def _record_event(steam_id: str, server_id: str, message: str) -> None:
    async with db.acquire() as conn:
        await conn.execute(
            "INSERT INTO wp_events (steam_id, server_id, message) VALUES ($1, $2, $3);",
            steam_id,
            server_id,
            message,
        )


async def run() -> None:
    settings = get_settings()
    await db.init_pool()
    pool = db.get_pool()
    server_id = settings.scum_server_id
    log.info(
        "log_parser: tailing %s (server_id=%s, poll=%.2fs)",
        settings.scum_log_dir,
        server_id,
        settings.scum_log_poll_interval,
    )
    try:
        async for file_name, line in tail_lines(
            settings.scum_log_dir,
            _LOG_PREFIXES,
            pool,
            poll_interval=settings.scum_log_poll_interval,
        ):
            try:
                if file_name.startswith("login_"):
                    li = parse_login(line, server_id)
                    if li:
                        await _record_login(li.steam_id, li.server_id)
                elif file_name.startswith("chat_"):
                    ch = parse_chat(line, server_id)
                    if ch and is_wp_token(ch.message.strip()):
                        await _record_event(ch.steam_id, ch.server_id, ch.message.strip())
            except Exception:
                log.exception("log_parser: error handling line %r", line)
    finally:
        await db.close_pool()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run())


if __name__ == "__main__":
    main()
