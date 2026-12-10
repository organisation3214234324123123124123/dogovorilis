import importlib
from pathlib import Path

import pytest

pytestmark = pytest.mark.fr("infra")

MODULES_DIR = Path(__file__).resolve().parents[1] / "app" / "modules"


def _modules_with_tasks() -> set[str]:
    return {p.parent.name for p in MODULES_DIR.glob("*/tasks.py")}


def test_registered_tasks_come_only_from_modules_with_tasks_py() -> None:
    from app.worker import celery_app

    celery_app.loader.import_default_modules()
    expected = _modules_with_tasks()
    registered = {
        name.split(".")[2] for name in celery_app.tasks if name.startswith("app.modules.")
    }
    assert registered <= expected


def test_every_module_with_tasks_py_is_discovered() -> None:
    from app.worker import celery_app

    celery_app.loader.import_default_modules()
    for name in _modules_with_tasks():
        importlib.import_module(f"app.modules.{name}.tasks")
        assert any(t.startswith(f"app.modules.{name}.") for t in celery_app.tasks), name


@pytest.fixture
def owner_engine_for_worker(monkeypatch: pytest.MonkeyPatch, settings_reset: None):
    """Подменяет движок воркера на подключение владельца схемы (spec-4, 3.5)."""
    from sqlalchemy import create_engine

    from app.core.config import get_settings

    owner = create_engine(get_settings().migration_database_url)
    monkeypatch.setattr("app.worker.get_engine", lambda: owner)
    yield owner
    owner.dispose()


def test_worker_init_exits_under_owner_in_production(
    owner_engine_for_worker, monkeypatch: pytest.MonkeyPatch, settings_reset: None
) -> None:
    from celery.signals import worker_init

    from app.core.config import get_settings
    from tests.factories import use_strong_db_urls

    use_strong_db_urls(monkeypatch)
    monkeypatch.setenv("DEV_MODE", "0")
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    get_settings.cache_clear()
    # Celery проглатывает обычные исключения обработчиков; SystemExit - нет.
    with pytest.raises(SystemExit):
        worker_init.send(sender=None)


def test_worker_init_only_warns_under_owner_in_dev(
    owner_engine_for_worker, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from celery.signals import worker_init

    worker_init.send(sender=None)
    assert "недопустимо" in caplog.text
