"""Async Source-style RCON client used to talk to the SCUM dedicated server.

SCUM exposes the standard Valve Source RCON protocol on its admin port:
  https://developer.valvesoftware.com/wiki/Source_RCON_Protocol

Packet wire format (little-endian):
    int32 size, int32 id, int32 type, body (utf-8, NUL-terminated), NUL pad

Types:
    SERVERDATA_AUTH               = 3   (client -> server)
    SERVERDATA_AUTH_RESPONSE      = 2   (server -> client)
    SERVERDATA_EXECCOMMAND        = 2   (client -> server)
    SERVERDATA_RESPONSE_VALUE     = 0   (server -> client)
"""
from __future__ import annotations

import asyncio
import logging
import struct
from typing import Optional

from ..config import get_settings

log = logging.getLogger(__name__)

SERVERDATA_AUTH = 3
SERVERDATA_AUTH_RESPONSE = 2
SERVERDATA_EXECCOMMAND = 2
SERVERDATA_RESPONSE_VALUE = 0

_HEADER = struct.Struct("<iii")  # size, id, type


def _pack(packet_id: int, packet_type: int, body: str) -> bytes:
    payload = body.encode("utf-8") + b"\x00\x00"
    size = 8 + len(payload)  # 4 (id) + 4 (type) + payload
    return struct.pack("<iii", size, packet_id, packet_type) + payload


async def _read_packet(reader: asyncio.StreamReader) -> tuple[int, int, str]:
    size_buf = await reader.readexactly(4)
    (size,) = struct.unpack("<i", size_buf)
    if size < 10:
        raise RuntimeError(f"RCON: bogus packet size {size}")
    rest = await reader.readexactly(size)
    packet_id, packet_type = struct.unpack("<ii", rest[:8])
    body = rest[8:-2].decode("utf-8", errors="replace")
    return packet_id, packet_type, body


class RconError(Exception):
    pass


class ScumRcon:
    """Lazily-(re)connecting RCON client. Safe under serialized async use.

    Holds a single TCP connection. If a command fails for any I/O reason, the
    connection is dropped and the next call will reconnect+reauthenticate.
    """

    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        password: Optional[str] = None,
        connect_timeout: float = 5.0,
        command_timeout: float = 5.0,
    ) -> None:
        s = get_settings()
        self.host = host or s.rcon_host
        self.port = port or s.rcon_port
        self.password = password if password is not None else s.rcon_password
        self.connect_timeout = connect_timeout
        self.command_timeout = command_timeout
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._lock = asyncio.Lock()
        self._next_id = 1

    def _alloc_id(self) -> int:
        self._next_id = (self._next_id % 2_000_000_000) + 1
        return self._next_id

    async def _connect(self) -> None:
        log.info("rcon: connecting to %s:%d", self.host, self.port)
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port),
            timeout=self.connect_timeout,
        )
        await self._auth()

    async def _auth(self) -> None:
        assert self._reader is not None and self._writer is not None
        auth_id = self._alloc_id()
        self._writer.write(_pack(auth_id, SERVERDATA_AUTH, self.password))
        await self._writer.drain()
        # Source RCON sends an empty RESPONSE_VALUE before AUTH_RESPONSE; consume both.
        for _ in range(2):
            packet_id, packet_type, _body = await asyncio.wait_for(
                _read_packet(self._reader), timeout=self.command_timeout
            )
            if packet_type == SERVERDATA_AUTH_RESPONSE:
                if packet_id == -1:
                    raise RconError("RCON authentication failed")
                if packet_id != auth_id:
                    raise RconError("RCON auth response id mismatch")
                return
        raise RconError("RCON auth response not received")

    async def _ensure(self) -> None:
        if self._writer is None or self._writer.is_closing():
            await self._connect()

    async def _drop(self) -> None:
        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
        self._reader = None
        self._writer = None

    async def execute(self, command: str) -> str:
        async with self._lock:
            try:
                await self._ensure()
                assert self._reader is not None and self._writer is not None
                cmd_id = self._alloc_id()
                self._writer.write(_pack(cmd_id, SERVERDATA_EXECCOMMAND, command))
                await self._writer.drain()
                packet_id, _packet_type, body = await asyncio.wait_for(
                    _read_packet(self._reader), timeout=self.command_timeout
                )
                if packet_id != cmd_id:
                    log.warning("rcon: response id mismatch (%d != %d)", packet_id, cmd_id)
                return body
            except (asyncio.TimeoutError, ConnectionError, RuntimeError, OSError) as exc:
                await self._drop()
                raise RconError(f"RCON command failed: {exc}") from exc

    async def broadcast(self, message: str) -> None:
        # SCUM exposes #announce for global chat broadcast.
        await self.execute(f"#announce {message}")

    async def deliver_pack(self, steam_id: str) -> None:
        template = get_settings().wp_reward_command_template
        cmd = template.format(steam_id=steam_id)
        await self.execute(cmd)

    async def close(self) -> None:
        async with self._lock:
            await self._drop()
