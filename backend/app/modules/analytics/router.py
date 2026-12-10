from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import Response, StreamingResponse

from app.core.db import SessionDep, StreamSessionDep
from app.core.errors import ADMIN_401, errors
from app.core.security import AdminAccess
from app.modules.analytics import metrics, service
from app.modules.analytics.schemas import EventsExportQuery, MetricsExportQuery

CSV_HEADER = "name,created_at,user_id,series_id,meeting_id,item_id,props"
METRICS_CSV_HEADER = ",".join(metrics.CSV_HEADER)

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[AdminAccess])


@router.get(
    "/export/events.csv",
    summary="Выгрузка событий в CSV",
    description="События analytics_events без ПДн за период. Служебный доступ: "
    "заголовок `X-Admin-Token`; сессия ведущего не подходит.",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/csv": {"example": CSV_HEADER}}},
        **errors(401, notes=ADMIN_401),
    },
)
def export_events(
    query: Annotated[EventsExportQuery, Query()], db: StreamSessionDep
) -> StreamingResponse:
    return StreamingResponse(service.export_events_csv(db, query), media_type="text/csv")


@router.get(
    "/export/metrics.csv",
    summary="Выгрузка продуктовых метрик в CSV",
    description="Рассчитанные метрики PRD за период: одна строка на метрику и область "
    "(весь продукт или серия). Доли - от 0 до 1, пустая ячейка - значения нет. Метрика, "
    "у которой начало периода старше срока хранения данных, получает статус retention_expired. "
    "Служебный доступ: заголовок `X-Admin-Token`; сессия ведущего не подходит. "
    "<small>Требования: FR-51</small>",
    response_class=Response,
    responses={
        200: {
            "content": {"text/csv": {"example": METRICS_CSV_HEADER}},
            "description": "CSV-файл метрик",
            "headers": {
                "Content-Disposition": {
                    "description": 'attachment; filename="metrics_<from>_<to>.csv"',
                    "schema": {"type": "string"},
                }
            },
        },
        **errors(401, 422, notes=ADMIN_401),
    },
)
def export_metrics(query: Annotated[MetricsExportQuery, Query()], db: SessionDep) -> Response:
    now = datetime.now(UTC)
    text = metrics.export_metrics_csv(db, query.period_from, query.period_to, now)
    filename = f"metrics_{query.period_from.isoformat()}_{query.period_to.isoformat()}.csv"
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
