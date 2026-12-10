import logging
import os
from pathlib import Path

from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_init

from app.core.config import get_settings
from app.core.db import check_not_owner, get_engine

logger = logging.getLogger(__name__)

celery_app = Celery("leaderhelp", broker=get_settings().redis_url)
modules_dir = Path(__file__).parent / "modules"
celery_app.autodiscover_tasks(
    [f"app.modules.{path.parent.name}" for path in sorted(modules_dir.glob("*/tasks.py"))]
)
celery_app.conf.task_always_eager = os.environ.get("CELERY_EAGER") == "1"


@worker_init.connect
def _check_worker_role(**_: object) -> None:
    """Запрет работы под владельцем при старте воркера (spec-4, 3.5).

    Celery перехватывает обычные исключения обработчиков сигнала и только логирует их, поэтому
    отказ выражен SystemExit: воркер не стартует.
    """
    engine = None
    try:
        engine = get_engine()
        check_not_owner(engine, dev_mode=get_settings().is_dev)
    except Exception as exc:
        logger.critical("воркер не стартует: %s", exc)
        raise SystemExit(1) from None
    finally:
        # Соединения проверки не должны уйти в дочерние процессы prefork-пула.
        if engine is not None:
            engine.dispose()


celery_app.conf.beat_schedule = {
    "emit-overdue-events": {
        "task": "app.modules.items.tasks.emit_overdue_events",
        "schedule": crontab(minute="*/5"),
    },
    "send-due-mails": {
        "task": "app.modules.notifications.tasks.send_due_mails",
        "schedule": crontab(minute="*"),
    },
    "open-due-closures": {
        "task": "app.modules.series.tasks.open_closures",
        "schedule": crontab(minute="*"),
    },
    "cleanup-login-attempts": {
        "task": "app.modules.auth.tasks.cleanup_login_attempts",
        "schedule": 3600.0,
    },
    "cleanup-retention": {
        "task": "app.modules.analytics.tasks.cleanup_retention",
        "schedule": crontab(hour=3, minute=0),
        "options": {"queue": "maintenance"},
    },
}
