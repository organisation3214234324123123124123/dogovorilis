from alembic import context
from sqlalchemy import create_engine

from app.core.config import get_settings
from app.models import Base

target_metadata = Base.metadata


def _migration_url() -> str:
    """Миграции идут под владельцем схемы (MIGRATION_DATABASE_URL), не под ролью приложения."""
    url = get_settings().migration_database_url
    if not url:
        raise RuntimeError(
            "MIGRATION_DATABASE_URL не задан: миграции запускаются под владельцем схемы"
        )
    return url


def run_migrations_offline() -> None:
    context.configure(
        url=_migration_url(),
        target_metadata=target_metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_migration_url())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
