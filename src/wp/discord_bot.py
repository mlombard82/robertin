"""Discord bot: posts a Welcome Pack button in the WP channel and DMs tokens."""
from __future__ import annotations

import logging

import asyncpg
import discord
from discord.ext import commands

from . import db
from .config import get_settings
from .tokens import generate_token

log = logging.getLogger(__name__)

_WP_BUTTON_CUSTOM_ID = "wp:claim"
_WP_PROMPT_TEXT = "Pulsa el botón para recibir tu Welcome Pack."
_WP_META_KEY = "wp_button_message_id"
_TOKEN_RETRY = 5


async def _get_or_create_unused_token(conn: asyncpg.Connection, discord_user_id: str) -> str:
    existing = await conn.fetchrow(
        "SELECT token FROM wp_tokens WHERE discord_user_id = $1 AND status = 'unused' "
        "ORDER BY created_at DESC LIMIT 1;",
        discord_user_id,
    )
    if existing:
        return existing["token"]

    for _ in range(_TOKEN_RETRY):
        token = generate_token()
        try:
            await conn.execute(
                "INSERT INTO wp_tokens (token, discord_user_id) VALUES ($1, $2);",
                token,
                discord_user_id,
            )
            return token
        except asyncpg.UniqueViolationError:
            continue
    raise RuntimeError("failed to allocate unique token after retries")


async def _meta_get(conn: asyncpg.Connection, key: str) -> str | None:
    row = await conn.fetchrow("SELECT value FROM wp_meta WHERE key = $1;", key)
    return row["value"] if row else None


async def _meta_set(conn: asyncpg.Connection, key: str, value: str) -> None:
    await conn.execute(
        "INSERT INTO wp_meta (key, value) VALUES ($1, $2) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;",
        key,
        value,
    )


class WelcomePackView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Welcome Pack", style=discord.ButtonStyle.primary, custom_id=_WP_BUTTON_CUSTOM_ID)
    async def claim(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = get_settings()
        discord_user_id = str(interaction.user.id)

        async with db.acquire() as conn:
            try:
                token = await _get_or_create_unused_token(conn, discord_user_id)
            except Exception as exc:
                log.exception("token allocation failed for %s", discord_user_id)
                await interaction.followup.send(f"Error: {exc}", ephemeral=True)
                return

        dm_text = (
            f"Bienvenido a #{settings.wp_server_name}.\n"
            f"Introduce este código en el chat del servidor SCUM para recibir tu Welcome Pack:\n\n"
            f"{token}"
        )

        try:
            dm = await interaction.user.create_dm()
            await dm.send(dm_text)
        except discord.Forbidden:
            await interaction.followup.send(
                "No pude enviarte un DM. Activa los DMs del servidor y vuelve a pulsar el botón.",
                ephemeral=True,
            )
            return

        await interaction.followup.send("Te envié tu Welcome Pack por DM.", ephemeral=True)


async def _ensure_button_message(bot: commands.Bot) -> None:
    settings = get_settings()
    channel = bot.get_channel(settings.wp_channel_id) or await bot.fetch_channel(settings.wp_channel_id)
    if channel is None:
        log.warning("WP channel %s not found", settings.wp_channel_id)
        return

    async with db.acquire() as conn:
        existing_id = await _meta_get(conn, _WP_META_KEY)

    if existing_id:
        try:
            await channel.fetch_message(int(existing_id))
            return
        except (discord.NotFound, discord.HTTPException):
            log.info("stored WP button message no longer exists; reposting")

    msg = await channel.send(_WP_PROMPT_TEXT, view=WelcomePackView())
    async with db.acquire() as conn:
        await _meta_set(conn, _WP_META_KEY, str(msg.id))


def build_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = False
    intents.members = False
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.event
    async def on_ready() -> None:  # noqa: D401
        log.info("discord bot ready as %s", bot.user)
        bot.add_view(WelcomePackView())  # persistent view registration
        try:
            await _ensure_button_message(bot)
        except Exception:
            log.exception("ensure_button_message failed")

    return bot


async def run() -> None:
    settings = get_settings()
    await db.init_pool()
    bot = build_bot()
    try:
        await bot.start(settings.discord_token)
    finally:
        await bot.close()
        await db.close_pool()
