"""Роли БД leaderhelp_app и leaderhelp_cleanup, права и триггер журнала по роли, а не по флагу (№4).

Роли кластерные: тесты миграций создают отдельные базы в том же кластере, поэтому всё
идемпотентно. Пароли берутся из APP_DB_PASSWORD и CLEANUP_DB_PASSWORD и передаются через
set_config (транзакционный параметр), в текст SQL не попадают. Пустой пароль - роль не
трогаем. Роли при downgrade не удаляются (DROP ROLE ломает соседние базы кластера).

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

APP_ROLE = "leaderhelp_app"
CLEANUP_ROLE = "leaderhelp_cleanup"

# Пароль передаётся через транзакционный параметр, а не строкой SQL: так он не попадает
# в текст запроса и в журнал Alembic.
APP_PASSWORD_SETTING = "leaderhelp.app_db_password"
CLEANUP_PASSWORD_SETTING = "leaderhelp.cleanup_db_password"

ROLE_SQL = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
        CREATE ROLE {role};
    END IF;
    ALTER ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    IF coalesce(current_setting('{setting}', true), '') <> '' THEN
        EXECUTE format('ALTER ROLE {role} PASSWORD %L', current_setting('{setting}'));
    END IF;
END
$$;
"""

GRANT_SQL = """
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO leaderhelp_app, leaderhelp_cleanup;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO leaderhelp_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO leaderhelp_app;
REVOKE ALL ON alembic_version FROM leaderhelp_app;
REVOKE UPDATE, DELETE ON item_events FROM leaderhelp_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO leaderhelp_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO leaderhelp_app;
GRANT SELECT, DELETE ON item_events, llm_calls TO leaderhelp_cleanup;
"""

# Прямой DELETE разрешён только служебной роли очистки; каскад от пункта (pg_trigger_depth() > 1)
# проходит, как и раньше. UPDATE запрещён триггером item_events_no_update всегда.
NEW_FUNCTION = """
CREATE OR REPLACE FUNCTION item_events_no_direct_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF pg_trigger_depth() <= 1 AND current_user <> 'leaderhelp_cleanup' THEN
        RAISE EXCEPTION 'item_events is append-only: rows go only with their item';
    END IF;
    RETURN OLD;
END;
$$;
"""

# Функция из 0006 с флагом app.retention_cleanup: так выглядит состояние до этой ревизии.
OLD_FUNCTION = """
CREATE OR REPLACE FUNCTION item_events_no_direct_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF pg_trigger_depth() <= 1 AND coalesce(current_setting('app.retention_cleanup', true), '') <> 'on' THEN
        RAISE EXCEPTION 'item_events is append-only: rows go only with their item';
    END IF;
    RETURN OLD;
END;
$$;
"""

REVOKE_SQL = """
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM leaderhelp_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE USAGE, SELECT ON SEQUENCES FROM leaderhelp_app;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM leaderhelp_app, leaderhelp_cleanup;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM leaderhelp_app, leaderhelp_cleanup;
REVOKE USAGE ON SCHEMA public FROM leaderhelp_app, leaderhelp_cleanup;
"""


def _create_role(role: str, setting: str, password: str) -> None:
    """Создаёт роль, если её нет, выставляет атрибуты и пароль (если переменная задана)."""
    op.get_bind().execute(
        sa.text("SELECT set_config(:name, :value, true)"), {"name": setting, "value": password}
    )
    op.execute(ROLE_SQL.format(role=role, setting=setting))


def upgrade() -> None:
    settings = get_settings()
    _create_role(APP_ROLE, APP_PASSWORD_SETTING, settings.app_db_password)
    _create_role(CLEANUP_ROLE, CLEANUP_PASSWORD_SETTING, settings.cleanup_db_password)
    op.execute(GRANT_SQL)
    op.execute(NEW_FUNCTION)


def downgrade() -> None:
    # Роли не удаляются: остальные базы кластера могут ими пользоваться.
    op.execute(OLD_FUNCTION)
    op.execute(REVOKE_SQL)
