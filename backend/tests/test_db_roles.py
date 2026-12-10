"""Роли БД и защита журнала item_events (spec-4, AC-1..AC-5, AC-9, AC-10).

Права и триггер проверяются поведением под реальными подключениями: приложения (DATABASE_URL),
служебной роли очистки (CLEANUP_DATABASE_URL) и владельца схемы (MIGRATION_DATABASE_URL).
Данные, которые нужны подключению другой роли, фиксируются коммитом и удаляются в конце теста.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.db import (
    SessionLocal,
    check_not_owner,
    get_cleanup_engine,
    get_engine,
)
from app.models import AnalyticsEvent
from app.modules.items import service as items_service
from app.modules.series.models import SeriesStatus
from tests.factories import (
    STRONG_DATABASE_URL,
    World,
    make_event,
    make_item,
    make_meeting,
    make_series,
    make_user,
)

pytestmark = pytest.mark.fr("BR-20")

APP_ROLE = "leaderhelp_app"
CLEANUP_ROLE = "leaderhelp_cleanup"
DENIED = "42501"  # insufficient_privilege
LONG_KEY = "k" * 32
YEAR = timedelta(days=365)


def _url(password: str) -> str:
    return f"postgresql+psycopg://role:{password}@localhost:5432/leaderhelp_test"


@pytest.fixture
def owner_db(migrated_db: None) -> Iterator[Session]:
    """Сессия владельца схемы; изменения откатываются в конце теста."""
    engine = create_engine(get_settings().migration_database_url)
    connection = engine.connect()
    outer = connection.begin()
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()
        engine.dispose()


@pytest.fixture
def cleanup_conn(migrated_db: None) -> Iterator[Connection]:
    """Подключение служебной роли очистки; изменения откатываются в конце теста."""
    engine = get_cleanup_engine()
    connection = engine.connect()
    outer = connection.begin()
    try:
        yield connection
    finally:
        outer.rollback()
        connection.close()


@pytest.fixture
def committed_old_event(migrated_db: None) -> Iterator[dict]:
    """Старое событие журнала, зафиксированное под ролью приложения; удаляется каскадом."""
    with SessionLocal(bind=get_engine()) as s:
        user = make_user(s)
        series = make_series(s, user)
        item = make_item(s, make_meeting(s, series))
        event = make_event(s, item, created_at=datetime.now(UTC) - timedelta(days=400))
        s.commit()
        data = {"user_id": user.id, "event_id": event.id}
    yield data
    with SessionLocal(bind=get_engine()) as s:
        s.execute(text("DELETE FROM users WHERE id = :id"), {"id": data["user_id"]})
        s.commit()


def _statement_error(conn: Session | Connection, sql: str) -> DBAPIError:
    """Выполняет SQL во вложенной транзакции и возвращает ошибку; внешняя транзакция живёт."""
    with pytest.raises(DBAPIError) as info, conn.begin_nested():
        conn.execute(text(sql))
    return info.value


def _privileges(db: Session, role: str, privileges: list[str]) -> set[tuple[str, str]]:
    """Пары (таблица, право), которые роль получает по каталогу PostgreSQL."""
    rows = db.execute(
        text(
            "SELECT t.tablename, p.priv, "
            "has_table_privilege(:role, format('public.%I', t.tablename), p.priv) "
            "FROM pg_tables t "
            "CROSS JOIN unnest(CAST(:privs AS text[])) AS p(priv) "
            "WHERE t.schemaname = 'public'"
        ),
        {"role": role, "privs": privileges},
    ).all()
    return {(table, priv) for table, priv, granted in rows if granted}


def _all_tables(db: Session) -> set[str]:
    return set(
        db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).scalars()
    )


# AC-1. Роли существуют и устроены правильно.


def test_roles_have_least_privilege_attributes(db: Session) -> None:
    rows = (
        db.execute(
            text(
                "SELECT rolname, rolcanlogin, rolsuper, rolcreaterole, rolcreatedb, rolinherit "
                "FROM pg_roles WHERE rolname IN ('leaderhelp_app', 'leaderhelp_cleanup')"
            )
        )
        .mappings()
        .all()
    )
    assert {r["rolname"] for r in rows} == {APP_ROLE, CLEANUP_ROLE}
    for row in rows:
        assert row["rolcanlogin"] is True
        assert row["rolsuper"] is False
        assert row["rolcreaterole"] is False
        assert row["rolcreatedb"] is False
        assert row["rolinherit"] is False


def test_roles_own_no_objects_in_public(db: Session) -> None:
    owned = db.execute(
        text(
            "SELECT count(*) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_roles r ON r.oid = c.relowner "
            "WHERE n.nspname = 'public' AND r.rolname IN ('leaderhelp_app', 'leaderhelp_cleanup')"
        )
    ).scalar_one()
    assert owned == 0


def test_roles_are_not_members_of_each_other(db: Session) -> None:
    memberships = db.execute(
        text(
            "SELECT count(*) FROM pg_auth_members m "
            "JOIN pg_roles mem ON mem.oid = m.member "
            "WHERE mem.rolname IN ('leaderhelp_app', 'leaderhelp_cleanup')"
        )
    ).scalar_one()
    assert memberships == 0


# AC-1, AC-4: права роли приложения по каталогу, включая будущие таблицы.


def test_app_role_has_exactly_the_journal_rules(db: Session) -> None:
    granted = _privileges(db, APP_ROLE, ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"])
    expected = set()
    for table in _all_tables(db):
        if table == "alembic_version":
            continue
        if table == "item_events":
            expected |= {(table, "SELECT"), (table, "INSERT")}
        else:
            expected |= {(table, p) for p in ("SELECT", "INSERT", "UPDATE", "DELETE")}
    assert "item_events" in _all_tables(db)
    assert granted == expected


def test_app_role_can_use_every_sequence(db: Session) -> None:
    sequences = (
        db.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relkind = 'S' AND n.nspname = 'public'"
            )
        )
        .scalars()
        .all()
    )
    assert sequences
    for name in sequences:
        for priv in ("USAGE", "SELECT"):
            assert db.execute(
                text("SELECT has_sequence_privilege(:role, :name, :priv)"),
                {"role": APP_ROLE, "name": f"public.{name}", "priv": priv},
            ).scalar_one(), (name, priv)


# AC-4. Права служебной роли минимальны.


def test_cleanup_role_has_only_select_and_delete_on_its_two_tables(db: Session) -> None:
    all_privs = ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"]
    granted = _privileges(db, CLEANUP_ROLE, all_privs)
    assert granted == {
        ("item_events", "SELECT"),
        ("item_events", "DELETE"),
        ("llm_calls", "SELECT"),
        ("llm_calls", "DELETE"),
    }


def test_cleanup_role_has_no_sequence_rights_and_only_schema_usage(db: Session) -> None:
    sequence_rights = db.execute(
        text(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind = 'S' AND n.nspname = 'public' AND ("
            "has_sequence_privilege(:role, c.oid, 'USAGE') "
            "OR has_sequence_privilege(:role, c.oid, 'SELECT') "
            "OR has_sequence_privilege(:role, c.oid, 'UPDATE'))"
        ),
        {"role": CLEANUP_ROLE},
    ).scalar_one()
    assert sequence_rights == 0
    assert db.execute(
        text("SELECT has_schema_privilege(:role, 'public', 'USAGE')"), {"role": CLEANUP_ROLE}
    ).scalar_one()
    assert not db.execute(
        text("SELECT has_schema_privilege(:role, 'public', 'CREATE')"), {"role": CLEANUP_ROLE}
    ).scalar_one()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM users",
        "DELETE FROM items",
        "UPDATE item_events SET action = action",
    ],
)
def test_cleanup_role_is_refused_outside_its_rights(cleanup_conn: Connection, sql: str) -> None:
    assert _statement_error(cleanup_conn, sql).orig.sqlstate == DENIED


# AC-2. Роль приложения: журнал только читается и пополняется.


def test_app_role_can_append_and_read_journal(db: Session) -> None:
    assert db.execute(text("SELECT current_user")).scalar_one() == APP_ROLE
    world = World(db)
    event = make_event(db, world.item())
    count = db.execute(
        text("SELECT count(*) FROM item_events WHERE id = :id"), {"id": event.id}
    ).scalar_one()
    assert count == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE item_events SET action = 'done'",
        "DELETE FROM item_events",
        "TRUNCATE item_events",
        "ALTER TABLE item_events DISABLE TRIGGER ALL",
        "SET session_replication_role = replica",
        f"SET ROLE {CLEANUP_ROLE}",
    ],
)
def test_app_role_is_refused_journal_mutations(db: Session, statement: str) -> None:
    world = World(db)
    make_event(db, world.item())
    assert _statement_error(db, statement).orig.sqlstate == DENIED


def test_retention_flag_does_not_unlock_journal_for_app_role(db: Session) -> None:
    # Флаг app.retention_cleanup больше не действует: DELETE отклоняется по правам.
    world = World(db)
    event = make_event(db, world.item())
    db.execute(text("SELECT set_config('app.retention_cleanup', 'on', true)"))
    error = _statement_error(db, f"DELETE FROM item_events WHERE id = '{event.id}'")
    assert error.orig.sqlstate == DENIED


# AC-3. Каскад не сломан.


def test_app_role_deleting_item_removes_its_journal(db: Session) -> None:
    world = World(db)
    item = world.item()
    make_event(db, item)
    make_event(db, item)
    db.execute(text("DELETE FROM items WHERE id = :id"), {"id": item.id})
    left = db.execute(
        text("SELECT count(*) FROM item_events WHERE item_id = :id"), {"id": item.id}
    ).scalar_one()
    assert left == 0


def test_app_role_archived_series_purge_removes_journal(db: Session) -> None:
    now = datetime.now(UTC)
    world = World(db)
    series = make_series(
        db,
        world.user,
        status=SeriesStatus.ARCHIVED,
        archived_at=now - YEAR - timedelta(days=30),
    )
    item = make_item(db, make_meeting(db, series))
    make_event(db, item)
    assert items_service.purge_items_of_archived_series(db, now - YEAR, 100) >= 1
    gone = db.execute(
        text("SELECT count(*) FROM items WHERE id = :id"), {"id": item.id}
    ).scalar_one()
    left = db.execute(
        text("SELECT count(*) FROM item_events WHERE item_id = :id"), {"id": item.id}
    ).scalar_one()
    assert (gone, left) == (0, 0)


# AC-5. Триггер проверяет роль, а не флаг.


def test_trigger_function_checks_role_not_flag(db: Session) -> None:
    definition = db.execute(
        text("SELECT pg_get_functiondef('item_events_no_direct_delete'::regproc)")
    ).scalar_one()
    assert "app.retention_cleanup" not in definition
    assert "leaderhelp_cleanup" in definition


def test_owner_cannot_change_or_delete_journal_even_with_flag(owner_db: Session) -> None:
    world = World(owner_db)
    event = make_event(owner_db, world.item())
    owner_db.execute(text("SET LOCAL app.retention_cleanup = 'on'"))
    delete = _statement_error(owner_db, f"DELETE FROM item_events WHERE id = '{event.id}'")
    update = _statement_error(
        owner_db, f"UPDATE item_events SET action = 'done' WHERE id = '{event.id}'"
    )
    assert "item_events is append-only" in str(delete.orig)
    assert "item_events is append-only" in str(update.orig)


def test_cleanup_role_delete_passes_trigger(committed_old_event: dict) -> None:
    event_id = committed_old_event["event_id"]
    with get_cleanup_engine().begin() as conn:
        assert conn.execute(text("SELECT current_user")).scalar_one() == CLEANUP_ROLE
        deleted = conn.execute(
            text("DELETE FROM item_events WHERE id = :id"), {"id": event_id}
        ).rowcount
    assert deleted == 1
    with SessionLocal(bind=get_engine()) as s:
        left = s.execute(
            text("SELECT count(*) FROM item_events WHERE id = :id"), {"id": event_id}
        ).scalar_one()
    assert left == 0


def test_cleanup_engine_requires_its_url(
    monkeypatch: pytest.MonkeyPatch, settings_reset: None
) -> None:
    monkeypatch.setenv("CLEANUP_DATABASE_URL", "")
    get_settings.cache_clear()
    get_cleanup_engine.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="CLEANUP_DATABASE_URL"):
            get_cleanup_engine()
    finally:
        monkeypatch.undo()
        get_cleanup_engine.cache_clear()


# AC-6. Очистка журнала идёт отдельным подключением; без него или под другой ролью - ошибка.


def test_cleanup_without_cleanup_url_keeps_journal_and_runs_app_steps(
    world: World, monkeypatch: pytest.MonkeyPatch, settings_reset: None
) -> None:
    from app.modules.analytics import tasks

    db = world.db
    now = datetime.now(UTC)
    old_event = make_event(db, world.item(), created_at=now - YEAR - timedelta(days=5))
    db.add(AnalyticsEvent(name="old_evt", created_at=now - timedelta(days=731)))
    db.flush()

    @contextmanager
    def shared(**_: object) -> Iterator[Session]:
        yield db

    monkeypatch.setattr(tasks, "SessionLocal", shared)
    monkeypatch.setenv("CLEANUP_DATABASE_URL", "")
    get_settings.cache_clear()
    get_cleanup_engine.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="CLEANUP_DATABASE_URL"):
            tasks.cleanup_retention()
        names = set(db.scalars(text("SELECT name FROM analytics_events")))
        journal_left = db.scalar(
            text("SELECT count(*) FROM item_events WHERE id = :id"), {"id": old_event.id}
        )
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        get_cleanup_engine.cache_clear()
    assert "old_evt" not in names  # шаг под ролью приложения выполнен до ошибки
    assert journal_left == 1  # журнал не тронут


def test_cleanup_under_app_role_refuses_journal(
    committed_old_event: dict, monkeypatch: pytest.MonkeyPatch, settings_reset: None
) -> None:
    from app.modules.analytics import tasks

    monkeypatch.setenv("CLEANUP_DATABASE_URL", get_settings().database_url)
    get_settings.cache_clear()
    get_cleanup_engine.cache_clear()
    try:
        with pytest.raises(RuntimeError, match=CLEANUP_ROLE):
            tasks.cleanup_retention()
        with SessionLocal(bind=get_engine()) as s:
            left = s.execute(
                text("SELECT count(*) FROM item_events WHERE id = :id"),
                {"id": committed_old_event["event_id"]},
            ).scalar_one()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        get_cleanup_engine.cache_clear()
    assert left == 1  # строка старше года не удалена подключением роли приложения


# AC-9. Слабые пароли в боевом режиме.


@pytest.mark.parametrize(
    ("field", "env_name"),
    [
        ("database_url", "DATABASE_URL"),
        ("cleanup_database_url", "CLEANUP_DATABASE_URL"),
        ("migration_database_url", "MIGRATION_DATABASE_URL"),
    ],
)
@pytest.mark.parametrize(
    "password", ["leaderhelp", "leaderhelp_app", "leaderhelp_cleanup", "short"]
)
def test_production_rejects_weak_db_password(field: str, env_name: str, password: str) -> None:
    # Остальные URL заданы явно: иначе в проверку попали бы значения из окружения тестов.
    overrides = {
        "database_url": STRONG_DATABASE_URL,
        "cleanup_database_url": _url("c" * 20),
        "migration_database_url": _url("m" * 20),
        field: _url(password),
    }
    with pytest.raises(ValueError, match=env_name) as info:
        Settings(dev_mode=False, app_version="1.2.3", secret_key=LONG_KEY, **overrides)
    assert _url(password) not in str(info.value)
    assert f":{password}@" not in str(info.value)


@pytest.mark.parametrize(
    ("field", "env_name"),
    [
        ("app_db_password", "APP_DB_PASSWORD"),
        ("cleanup_db_password", "CLEANUP_DB_PASSWORD"),
    ],
)
@pytest.mark.parametrize(
    "password", ["leaderhelp", "leaderhelp_app", "leaderhelp_cleanup", "short", "x" * 15]
)
def test_production_rejects_weak_role_password(field: str, env_name: str, password: str) -> None:
    # Пароли ролей ставит миграция 0014 (ALTER ROLE): слабый пароль не должен дойти до БД.
    # Второй пароль роли обнулён: иначе в проверку попал бы значение из окружения тестов.
    overrides = {
        "database_url": STRONG_DATABASE_URL,
        "cleanup_database_url": _url("c" * 20),
        "migration_database_url": _url("m" * 20),
        "app_db_password": "",
        "cleanup_db_password": "",
        field: password,
    }
    with pytest.raises(ValueError, match=env_name) as info:
        Settings(dev_mode=False, app_version="1.2.3", secret_key=LONG_KEY, **overrides)
    assert password not in str(info.value)


def test_production_accepts_strong_or_empty_role_passwords() -> None:
    # Пустой пароль роли означает «не менять», поэтому допустим.
    settings = Settings(
        dev_mode=False,
        app_version="1.2.3",
        secret_key=LONG_KEY,
        database_url=STRONG_DATABASE_URL,
        cleanup_database_url=_url("c" * 20),
        migration_database_url="",
        app_db_password="",
        cleanup_db_password="",
    )
    assert settings.app_db_password == ""
    strong = Settings(
        dev_mode=False,
        app_version="1.2.3",
        secret_key=LONG_KEY,
        database_url=STRONG_DATABASE_URL,
        cleanup_database_url=_url("c" * 20),
        migration_database_url="",
        app_db_password="Qv7rT2mNx9Lp4sWdKj8e",
        cleanup_db_password="Zt5hB8yGc3Rm6VnPw2Qa",
    )
    assert strong.cleanup_db_password == "Zt5hB8yGc3Rm6VnPw2Qa"


def test_production_accepts_strong_or_empty_db_urls() -> None:
    settings = Settings(
        dev_mode=False,
        app_version="1.2.3",
        secret_key=LONG_KEY,
        database_url=STRONG_DATABASE_URL,
        cleanup_database_url=_url("p" * 20),
        migration_database_url="",
        app_db_password="",
        cleanup_db_password="",
    )
    assert settings.migration_database_url == ""


def test_dev_mode_accepts_weak_db_passwords() -> None:
    settings = Settings(
        dev_mode=True,
        database_url=_url("leaderhelp_app"),
        cleanup_database_url=_url("leaderhelp_cleanup"),
        migration_database_url=_url("leaderhelp"),
    )
    assert settings.is_dev is True


def test_default_database_url_is_app_role() -> None:
    default = Settings.model_fields["database_url"].default
    assert default.startswith("postgresql+psycopg://leaderhelp_app:")


# AC-10. Приложение не работает под владельцем.


def test_app_connection_passes_owner_check(db: Session) -> None:
    check_not_owner(get_engine(), dev_mode=False)


def test_owner_connection_is_refused_in_production(migrated_db: None) -> None:
    engine = create_engine(get_settings().migration_database_url)
    try:
        with pytest.raises(RuntimeError, match="недопустимо"):
            check_not_owner(engine, dev_mode=False)
    finally:
        engine.dispose()


def test_owner_connection_only_warns_in_dev_mode(
    migrated_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    engine = create_engine(get_settings().migration_database_url)
    try:
        with caplog.at_level(logging.WARNING, logger="app.core.db"):
            check_not_owner(engine, dev_mode=True)
    finally:
        engine.dispose()
    assert "недопустимо" in caplog.text


# Недоступная БД: в DEV_MODE API стартует (health отвечает 503), в боевом режиме - нет.


def test_unreachable_db_does_not_block_dev_start(caplog: pytest.LogCaptureFixture) -> None:

    engine = create_engine("postgresql+psycopg://x:x@127.0.0.1:1/none")
    try:
        with caplog.at_level(logging.WARNING, logger="app.core.db"):
            check_not_owner(engine, dev_mode=True)
    finally:
        engine.dispose()
    assert "база недоступна" in caplog.text


def test_unreachable_db_fails_in_production() -> None:
    from sqlalchemy.exc import OperationalError

    engine = create_engine("postgresql+psycopg://x:x@127.0.0.1:1/none")
    try:
        with pytest.raises(OperationalError):
            check_not_owner(engine, dev_mode=False)
    finally:
        engine.dispose()


def test_dev_api_starts_with_unreachable_db_and_health_is_503(
    monkeypatch: pytest.MonkeyPatch, settings_reset: None
) -> None:
    from fastapi.testclient import TestClient

    from app.core.db import get_engine
    from app.main import create_app

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
    get_settings.cache_clear()
    get_engine.cache_clear()
    try:
        with TestClient(create_app()) as client:  # запускает lifespan с проверкой роли
            assert client.get("/api/v1/health").status_code == 503
    finally:
        get_engine.cache_clear()
