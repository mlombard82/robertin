"""Regexes for SCUM log lines.

The exact format varies across SCUM patches; the patterns below match the
canonical form documented for chat and login logs. Adjust the regexes if your
server emits a different shape — the rest of the system is regex-agnostic.

Chat line example:
    2026.04.29-12.34.56: '76561198000000000:PlayerName(42)' 'Global: hello world'

Login line examples:
    2026.04.29-12.34.56: '76561198000000000:PlayerName(42)' logged in at: X=... Y=...
    2026.04.29-12.34.56: '76561198000000000:PlayerName(42)' logged out at: X=... Y=...
"""
from __future__ import annotations

import re
from typing import Optional

from ..models import ScumChatLine, ScumLoginLine

_STEAM = r"(?P<steam_id>7656119\d{10})"
_NAME = r"(?P<name>[^:'()]+)"
_PLAYER_NUM = r"\(\d+\)"

CHAT_RE = re.compile(
    rf"'{_STEAM}:{_NAME}{_PLAYER_NUM}'\s+"
    r"'(?P<channel>Global|Local|Squad|Admin):\s*(?P<message>.*?)'\s*$"
)

LOGIN_RE = re.compile(
    rf"'{_STEAM}:{_NAME}{_PLAYER_NUM}'\s+logged in"
)


def parse_chat(line: str, server_id: str) -> Optional[ScumChatLine]:
    m = CHAT_RE.search(line)
    if not m:
        return None
    if m.group("channel") != "Global":
        return None
    return ScumChatLine(
        steam_id=m.group("steam_id"),
        server_id=server_id,
        message=m.group("message"),
    )


def parse_login(line: str, server_id: str) -> Optional[ScumLoginLine]:
    m = LOGIN_RE.search(line)
    if not m:
        return None
    return ScumLoginLine(
        steam_id=m.group("steam_id"),
        server_id=server_id,
        player_name=m.group("name"),
    )
