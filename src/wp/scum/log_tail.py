"""Async tail of SCUM log files with rotation handling and DB-persisted offsets.

Produces a stream of `(file_name, line)` tuples. Per-file byte offsets are
persisted in `wp_log_cursor` so a restart resumes exactly where we stopped.

SCUM rotates logs by creating new timestamped files (chat_*, login_*). We
discover and follow all matching files in the directory.
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, AsyncIterator, Iterable

if TYPE_CHECKING:
    import asyncpg

log = logging.getLogger(__name__)


async def _load_offsets(conn: "asyncpg.Connection") -> dict[str, int]:
    rows = await conn.fetch("SELECT file_name, offset_b FROM wp_log_cursor;")
    return {r["file_name"]: r["offset_b"] for r in rows}


async def _save_offset(conn: "asyncpg.Connection", file_name: str, offset: int) -> None:
    await conn.execute(
        """
        INSERT INTO wp_log_cursor (file_name, offset_b, updated_at)
        VALUES ($1, $2, NOW())
        ON CONFLICT (file_name)
        DO UPDATE SET offset_b = EXCLUDED.offset_b, updated_at = NOW();
        """,
        file_name,
        offset,
    )


def _discover(log_dir: Path, prefixes: Iterable[str]) -> list[Path]:
    if not log_dir.exists():
        return []
    out: list[Path] = []
    for p in sorted(log_dir.iterdir()):
        if not p.is_file():
            continue
        if any(p.name.startswith(prefix) for prefix in prefixes):
            out.append(p)
    return out


async def tail_lines(
    log_dir: str,
    prefixes: Iterable[str],
    pool: "asyncpg.Pool",
    poll_interval: float = 1.0,
) -> AsyncIterator[tuple[str, str]]:
    """Yield `(file_name, line)` indefinitely."""
    log_path = Path(log_dir)
    async with pool.acquire() as conn:
        offsets = await _load_offsets(conn)

    while True:
        files = _discover(log_path, prefixes)
        progressed = False

        for f in files:
            try:
                stat = f.stat()
            except FileNotFoundError:
                continue

            current_offset = offsets.get(f.name, 0)
            # File was truncated/rotated under same name -> reset.
            if stat.st_size < current_offset:
                current_offset = 0

            if stat.st_size <= current_offset:
                continue

            try:
                with open(f, "rb") as fh:
                    fh.seek(current_offset)
                    chunk = fh.read(stat.st_size - current_offset)
            except FileNotFoundError:
                continue

            # Decode then split on newlines; keep partial trailing line for next round.
            try:
                text = chunk.decode("utf-8", errors="replace")
            except Exception as exc:  # pragma: no cover
                log.warning("decode error in %s: %s", f.name, exc)
                offsets[f.name] = stat.st_size
                continue

            lines = text.split("\n")
            if not text.endswith("\n"):
                # Stash partial: rewind offset by len of last fragment so we re-read it next tick.
                partial = lines.pop().encode("utf-8")
                consumed = len(chunk) - len(partial)
            else:
                lines.pop()  # trailing empty after split
                consumed = len(chunk)

            new_offset = current_offset + consumed
            for line in lines:
                line = line.rstrip("\r")
                if not line:
                    continue
                yield (f.name, line)

            offsets[f.name] = new_offset
            progressed = True

            async with pool.acquire() as conn:
                await _save_offset(conn, f.name, new_offset)

        if not progressed:
            await asyncio.sleep(poll_interval)


def split_complete_lines(buf: bytes) -> tuple[list[str], int]:
    """Helper exposed for testing: split a buffer into complete lines + bytes consumed."""
    text = buf.decode("utf-8", errors="replace")
    if not text:
        return [], 0
    parts = text.split("\n")
    if text.endswith("\n"):
        complete = parts[:-1]
        consumed = len(buf)
    else:
        complete = parts[:-1]
        partial = parts[-1].encode("utf-8")
        consumed = len(buf) - len(partial)
    return [p.rstrip("\r") for p in complete if p.strip()], consumed


__all__ = ["tail_lines", "split_complete_lines"]


# Suppress unused-import warning in static checkers
_ = os
