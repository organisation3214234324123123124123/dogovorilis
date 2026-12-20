from functools import lru_cache
from ipaddress import ip_address
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET_KEY = "dev-secret-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    app_version: str = "dev"
    # DEV_MODE=1 включает режим разработки: служебный вход /auth/token и Bearer, загрузку
    # демо-данных, cookie без Secure и слабые секреты. Включается только явно, по умолчанию
    # выключен (боевой режим).
    dev_mode: bool = False
    database_url: str = "postgresql+psycopg://leaderhelp:leaderhelp@localhost:5432/leaderhelp"
    redis_url: str = "redis://localhost:6379/0"
    live_bus: Literal["memory", "redis"] = "redis"  # при пустом REDIS_URL - memory (FR-14)
    secret_key: str = DEFAULT_SECRET_KEY
    cors_origins: list[str] = ["http://localhost:5173"]
    admin_token: str = ""
    demo_data: str = "0"  # "1": load --if-empty загружает демо
    demo_team_emails: str = ""
    public_base_url: str = "http://localhost:8080"
    demo_mailbox_url: str = ""  # HTTP API Mailpit для /demo/mailbox, например http://mailpit:8025

    llm_api_key: str = ""
    llm_base_url: str = "https://llm.api.cloud.yandex.net/v1"
    llm_model: str = ""
    llm_dpa_confirmed: bool = False
    # Общий срок одного разбора. Локальной модели на CPU нужно больше, чем облачной.
    llm_timeout_seconds: float = Field(default=8, ge=1, le=60)

    asr_enabled: bool = False
    asr_model: Literal["small"] = "small"
    asr_model_dir: str = ""
    asr_max_concurrent: int = Field(default=1, ge=1, le=4)

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = "noreply@localhost"

    @field_validator("dev_mode", mode="before")
    @classmethod
    def empty_dev_mode_is_off(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return False
        return value

    @field_validator("llm_dpa_confirmed", mode="before")
    @classmethod
    def empty_llm_dpa_confirmation_is_off(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return False
        return value

    @property
    def is_dev(self) -> bool:
        return self.dev_mode

    @property
    def llm_is_local(self) -> bool:
        """Модель в нашем контуре: сервис compose (имя без точек) или частный IP-адрес."""
        host = urlsplit(self.llm_base_url).hostname or ""
        try:
            address = ip_address(host)
        except ValueError:
            return bool(host) and "." not in host
        return address.is_loopback or (address.is_private and not address.is_unspecified)

    @property
    def demo_team_email_list(self) -> list[str]:
        return [e for e in (part.strip() for part in self.demo_team_emails.split(",")) if e]

    @model_validator(mode="after")
    def check_secret_key(self) -> "Settings":
        if not self.redis_url:
            self.live_bus = "memory"
        weak = self.secret_key == DEFAULT_SECRET_KEY or len(self.secret_key) < 32
        if not self.is_dev and weak:
            raise ValueError("SECRET_KEY must be 32+ characters unless DEV_MODE is on")
        if not self.is_dev and 0 < len(self.admin_token) < 32:
            raise ValueError("ADMIN_TOKEN must be empty or 32+ characters unless DEV_MODE is on")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
