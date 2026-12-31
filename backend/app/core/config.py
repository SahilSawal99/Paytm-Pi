import base64
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")


class Settings(BaseSettings):
    """Read from environment variables, then from .env in the repository root."""

    model_config = ENV_FILE

    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5434
    redis_url: str = "redis://127.0.0.1:6380/0"
    # Where pg_dump and pg_restore are: in the database's container, or beside this code, as in the
    # server's backup container.
    postgres_tools: Literal["container", "installed"] = "container"

    jwt_secret: SecretStr = Field(min_length=32)
    session_hours: int = Field(default=8, ge=1, le=24)
    # Turn off only for plain-HTTP use on your own machine.
    cookie_secure: bool = True
    # For each API key: this many at once, then this many every second.
    decisions_per_second: int = Field(default=100, ge=1)
    # A case someone has taken is free again this long after they took it or last added a note.
    case_take_hours: int = Field(default=2, ge=1, le=24)
    # A held payment that nobody has decided on by then doesn't go ahead. For new ones only.
    case_decide_hours: int = Field(default=24, ge=1, le=168)
    # Where the dashboard is served. Browser writes from anywhere else are refused.
    allowed_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


class SeedSettings(BaseSettings):
    """Accounts and API key created by `python -m app.seed`. The API itself never reads these."""

    model_config = ENV_FILE

    seed_admin_email: str
    seed_admin_password: SecretStr = Field(min_length=12)
    seed_analyst_email: str
    seed_analyst_password: SecretStr = Field(min_length=12)
    # Used by the simulator and for trying the decision API by hand.
    seed_api_key: SecretStr = Field(min_length=32)


class BackupSettings(BaseSettings):
    """For the server's daily backup."""

    model_config = ENV_FILE

    # Files older than this are removed from the server.
    backup_days: int = Field(default=14, ge=1)
    # Where the copies go. Empty means no copies.
    backup_bucket: str = ""


class AlertSettings(BaseSettings):
    """For the program that sends alerts."""

    # Otherwise a mistake in the address would be shown together with the address.
    model_config = SettingsConfigDict(**ENV_FILE, hide_input_in_errors=True)

    # Anyone who has this address can post to the channel. Empty means that alerts are only saved.
    slack_webhook_url: SecretStr = SecretStr("")
    # A case that has been open for longer than this needs attention.
    alert_case_hours: int = Field(default=4, ge=1, le=168)

    @field_validator("slack_webhook_url")
    @classmethod
    def is_slack(cls, url: SecretStr) -> SecretStr:
        # The second one is for trying it out with a pretend Slack on the same computer.
        if url.get_secret_value() and not url.get_secret_value().startswith(
            ("https://hooks.slack.com/", "http://127.0.0.1:")
        ):
            raise ValueError("must start with https://hooks.slack.com/")
        return url


class MessageSettings(BaseSettings):
    """For the program that tells the payment system when it can ask about a held payment."""

    # Otherwise a mistake would be shown together with the address or the secret.
    model_config = SettingsConfigDict(**ENV_FILE, hide_input_in_errors=True)

    # Kept in .env and not in the dashboard, so nobody who signs in can make the server send
    # something to an address of their choice. Empty means that no messages are sent.
    payment_system_url: SecretStr = SecretStr("")
    # Signs the messages. The payment system has the same one.
    payment_system_secret: SecretStr = SecretStr("")

    @field_validator("payment_system_url")
    @classmethod
    def is_safe(cls, url: SecretStr) -> SecretStr:
        if address := url.get_secret_value():
            try:
                parts = urlsplit(address)
                valid = bool(parts.hostname) and (parts.port is None or parts.port > 0)
            except ValueError:
                valid = False
            if not valid or not (
                parts.scheme == "https"
                # To try it out on the same computer.
                or (parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost"})
            ):
                raise ValueError("must be a web address that starts with https://")
        return url

    @model_validator(mode="after")
    def has_a_secret(self) -> Self:
        if self.payment_system_url.get_secret_value():
            secret = self.payment_system_secret.get_secret_value()
            try:
                key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
            except ValueError:
                key = b""
            if not secret.startswith("whsec_") or not 24 <= len(key) <= 64:
                raise ValueError(
                    "PAYMENT_SYSTEM_SECRET is missing or wrong. Make one with:"
                    ' echo "whsec_$(openssl rand -base64 32)"'
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
