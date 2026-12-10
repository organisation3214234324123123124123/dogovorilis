from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

DEFAULT_SECRET_KEY = "dev-secret-change-me"
# Пароли ролей БД из compose и тестов по умолчанию: это не секреты, но в боевом режиме не годятся.
DEFAULT_DB_PASSWORDS = frozenset({"leaderhelp", "leaderhelp_app", "leaderhelp_cleanup"})
MIN_DB_PASSWORD_LENGTH = 16


class Settings(BaseSettings):
    # hide_input_in_errors: в тексте ошибки валидации не печатаются значения (в них пароли БД).
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    app_version: str = "dev"
    # DEV_MODE=1 включает режим разработки: служебный вход /auth/token и Bearer, загрузку
    # демо-данных, cookie без Secure и слабые секреты. Включается только явно, по умолчанию
    # выключен (боевой режим).
    dev_mode: bool = False
    # Роль приложения: API, воркер, beat. Владелец схемы сюда не подключается (spec-4, 3.5).
    database_url: str = (
        "postgresql+psycopg://leaderhelp_app:leaderhelp_app@localhost:5432/leaderhelp"
    )
    # Владелец схемы: только миграции (alembic). Пустое значение - миграции не запустятся.
    migration_database_url: str = ""
    # Служебная роль очистки журнала и логов (BR-20). Пустое значение - очистка журнала недоступна.
    cleanup_database_url: str = ""
    # Пароли ролей для миграции: задают пароль ролей leaderhelp_app и leaderhelp_cleanup.
    # Пустое значение - пароль роли не меняется.
    app_db_password: str = ""
    cleanup_db_password: str = ""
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

    @property
    def is_dev(self) -> bool:
        return self.dev_mode

    @property
    def demo_team_email_list(self) -> list[str]:
        return [e for e in (part.strip() for part in self.demo_team_emails.split(",")) if e]

    @model_validator(mode="after")
    def check_db_passwords(self) -> "Settings":
        if self.is_dev:
            return self
        urls = {
            "DATABASE_URL": self.database_url,
            "CLEANUP_DATABASE_URL": self.cleanup_database_url,
            "MIGRATION_DATABASE_URL": self.migration_database_url,
        }
        for name, url in urls.items():
            if url and _is_weak_db_password(make_url(url).password or ""):
                raise ValueError(_weak_password_message(name))
        # Пароли, которые миграция 0014 ставит ролям приложения и очистки (ALTER ROLE).
        # Пустое значение - пароль роли не меняется, поэтому его не проверяем.
        role_passwords = {
            "APP_DB_PASSWORD": self.app_db_password,
            "CLEANUP_DB_PASSWORD": self.cleanup_db_password,
        }
        for name, password in role_passwords.items():
            if password and _is_weak_db_password(password):
                raise ValueError(_weak_password_message(name))
        return self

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


def _is_weak_db_password(password: str) -> bool:
    """Пароль слабый: значение по умолчанию или короче минимума. Пароль не выводится."""
    return password in DEFAULT_DB_PASSWORDS or len(password) < MIN_DB_PASSWORD_LENGTH


def _weak_password_message(name: str) -> str:
    # Сообщение называет переменную окружения, но не значение пароля.
    return (
        f"{name}: пароль должен быть не короче {MIN_DB_PASSWORD_LENGTH} символов "
        "и не совпадать со значением по умолчанию"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
