import logging
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.db import SessionLocal, get_cleanup_engine, get_engine
from app.modules.analytics import service
from app.modules.analytics.retention import (
    ANALYTICS_TTL,
    LINK_GRACE,
    MEETING_EVENTS_TTL,
    PAYLOAD_TTL,
    YEAR,
)
from app.modules.confirm import service as confirm_service
from app.modules.items import service as items_service
from app.modules.live import service as live_service
from app.modules.llm import service as llm_service
from app.modules.notifications import service as notifications_service
from app.modules.series import service as series_service
from app.worker import celery_app

logger = logging.getLogger(__name__)

BATCH = 5000
CLEANUP_ROLE = "leaderhelp_cleanup"


def _in_batches(step: Callable[[Session, int], int], engine: Engine | None = None) -> int:
    total = 0
    while True:
        with SessionLocal(bind=get_engine() if engine is None else engine) as db:
            done = step(db, BATCH)
            db.commit()
        total += done
        if done < BATCH:
            return total


def _purge_journal(now: datetime) -> dict[str, int]:
    """Журнал: llm_calls и item_events удаляются под служебной ролью (spec-4, 3.3).

    Роль проверяется до первой партии. Без CLEANUP_DATABASE_URL или под другой ролью
    поднимается RuntimeError, и ни одна строка журнала не удаляется. Пароль в ошибке не виден.
    """
    engine = get_cleanup_engine()
    with SessionLocal(bind=engine) as db:
        if not db.scalar(text("SELECT current_user = :role"), {"role": CLEANUP_ROLE}):
            raise RuntimeError(
                f"очистка журнала должна идти под ролью {CLEANUP_ROLE}: "
                "проверьте CLEANUP_DATABASE_URL"
            )
    steps: dict[str, Callable[[Session, int], int]] = {
        "llm_calls": lambda db, n: llm_service.purge_old_calls(db, now - YEAR, n),
        "item_events": lambda db, n: items_service.purge_old_events(db, now - YEAR, n),
    }
    return {name: _in_batches(step, engine) for name, step in steps.items()}


@celery_app.task(name="app.modules.analytics.tasks.cleanup_retention")
def cleanup_retention() -> dict[str, int]:
    """Сроки хранения из BR-20. Батчи по 5000 с commit, чтобы не держать длинную транзакцию;
    повторный запуск безопасен.

    Журнал (llm_calls, item_events) чистится служебным подключением, остальные шаги - под ролью
    приложения. Журнал идёт последним: если его настройка сломана, очистка персональных данных
    уже выполнена, а задача завершается ошибкой.
    """
    now = datetime.now(UTC)
    steps: dict[str, Callable[[Session, int], int]] = {
        "links": lambda db, n: confirm_service.purge_expired_links(db, now - LINK_GRACE, n),
        "payloads": lambda db, n: notifications_service.clear_old_payloads(
            db, now - PAYLOAD_TTL, n
        ),
        "events": lambda db, n: service.purge_old_events(db, now - ANALYTICS_TTL, n),
        "meeting_events": lambda db, n: live_service.purge_old_events(
            db, now - MEETING_EVENTS_TTL, n
        ),
        "archived_items": lambda db, n: items_service.purge_items_of_archived_series(
            db, now - YEAR, n
        ),
    }
    result = {name: _in_batches(step) for name, step in steps.items()}
    with SessionLocal(bind=get_engine()) as db:
        result["persons"] = series_service.retire_archived(db, now - YEAR)
        db.commit()
    result.update(_purge_journal(now))
    logger.info("retention cleanup done", extra={"deleted": result})
    return result
