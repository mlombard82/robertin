from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    db_dsn: str = Field(default="postgresql://wp:wp@localhost:5432/wp")

    discord_token: str = Field(default="")
    wp_guild_id: int = Field(default=0)
    wp_channel_id: int = Field(default=0)
    wp_server_name: str = Field(default="Servidor")

    rcon_host: str = Field(default="127.0.0.1")
    rcon_port: int = Field(default=27015)
    rcon_password: str = Field(default="")

    wp_reward_command_template: str = Field(default="#GiveWelcomePack {steam_id}")

    scum_log_dir: str = Field(default="./scum-logs")
    scum_log_poll_interval: float = Field(default=1.0)
    scum_server_id: str = Field(default="default")

    worker_idle_sleep_min: float = Field(default=1.0)
    worker_idle_sleep_max: float = Field(default=3.0)
    worker_lease_minutes: int = Field(default=5)
    wp_delivery_delay_minutes: int = Field(default=5)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
