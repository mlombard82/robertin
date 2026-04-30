from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class WpEvent:
    id: int
    steam_id: str
    server_id: str
    message: str
    status: str
    created_at: datetime
    locked_at: Optional[datetime] = None
    processed_at: Optional[datetime] = None
    error: Optional[str] = None


@dataclass
class WpToken:
    token: str
    discord_user_id: str
    status: str
    assigned_steam_id: Optional[str]
    claimed_server_id: Optional[str]
    created_at: datetime
    claimed_at: Optional[datetime]


@dataclass
class WpDelivery:
    id: int
    steam_id: str
    server_id: str
    status: str
    entregar_en: datetime
    locked_at: Optional[datetime]
    entregado_en: Optional[datetime]
    created_at: datetime
    error: Optional[str]


@dataclass
class ScumChatLine:
    steam_id: str
    server_id: str
    message: str


@dataclass
class ScumLoginLine:
    steam_id: str
    server_id: str
    player_name: str
