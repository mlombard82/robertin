"""initial WP schema

Revision ID: 0001
Revises:
Create Date: 2026-04-29
"""
from __future__ import annotations

from alembic import op


revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE wp_players (
            steam_id        TEXT NOT NULL,
            server_id       TEXT NOT NULL,
            discord_user_id TEXT,
            first_seen_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_seen_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (steam_id, server_id)
        );
        """
    )
    op.execute("CREATE INDEX wp_players_discord_idx ON wp_players(discord_user_id);")

    op.execute(
        """
        CREATE TABLE wp_tokens (
            token              TEXT PRIMARY KEY,
            discord_user_id    TEXT NOT NULL,
            status             TEXT NOT NULL DEFAULT 'unused'
                               CHECK (status IN ('unused','used')),
            assigned_steam_id  TEXT,
            claimed_server_id  TEXT,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            claimed_at         TIMESTAMPTZ
        );
        """
    )
    op.execute("CREATE INDEX wp_tokens_discord_idx ON wp_tokens(discord_user_id);")
    op.execute(
        "CREATE INDEX wp_tokens_unused_per_user_idx "
        "ON wp_tokens(discord_user_id) WHERE status = 'unused';"
    )

    op.execute(
        """
        CREATE TABLE wp_events (
            id           BIGSERIAL PRIMARY KEY,
            steam_id     TEXT NOT NULL,
            server_id    TEXT NOT NULL,
            message      TEXT NOT NULL,
            status       TEXT NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending','processing','done','duplicate','failed')),
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            locked_at    TIMESTAMPTZ,
            processed_at TIMESTAMPTZ,
            error        TEXT
        );
        """
    )
    op.execute(
        "CREATE INDEX wp_events_pending_idx "
        "ON wp_events(status, locked_at) "
        "WHERE status IN ('pending','processing');"
    )

    op.execute(
        """
        CREATE TABLE wp_deliveries (
            id            BIGSERIAL PRIMARY KEY,
            steam_id      TEXT NOT NULL,
            server_id     TEXT NOT NULL,
            status        TEXT NOT NULL DEFAULT 'programado'
                          CHECK (status IN ('programado','entregando','entregado','failed')),
            entregar_en   TIMESTAMPTZ NOT NULL,
            locked_at     TIMESTAMPTZ,
            entregado_en  TIMESTAMPTZ,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            error         TEXT
        );
        """
    )
    op.execute(
        "CREATE INDEX wp_deliveries_due_idx "
        "ON wp_deliveries(status, entregar_en) "
        "WHERE status IN ('programado','entregando');"
    )

    op.execute(
        """
        CREATE TABLE wp_log_cursor (
            file_name  TEXT PRIMARY KEY,
            offset_b   BIGINT NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )

    op.execute(
        """
        CREATE TABLE wp_meta (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )


def downgrade() -> None:
    for tbl in (
        "wp_meta",
        "wp_log_cursor",
        "wp_deliveries",
        "wp_events",
        "wp_tokens",
        "wp_players",
    ):
        op.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE;")
