"""Продуктовые метрики PRD для выгрузки CSV (FR-51, spec-3, 3.2-3.7).

Реестр REGISTRY задаёт состав и порядок метрик. Добавление метрики - запись в реестре и тест.
Расчёт (SQL) лежит в metrics_repository.py. Здесь: сроки хранения, статусы, формат чисел и CSV.

Функция расчёта: compute(db, period_from, period_to, now) -> {series_id | None: Counts}.
Ключ None - общий итог по продукту. now берётся один раз за запрос (router).
"""

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.modules.analytics import metrics_repository as repo
from app.modules.analytics.metrics_repository import Counts
from app.modules.analytics.retention import EVENTS_LOOKBACK, JOURNAL_LOOKBACK

CSV_HEADER = [
    "metric_id",
    "scope",
    "series_id",
    "period_from",
    "period_to",
    "numerator",
    "denominator",
    "value",
    "unit",
    "pending",
    "status",
]
# Срок хранения данных, на которых считается метрика (spec-3, 3.8).
RETENTION_LOOKBACK = {"journal": JOURNAL_LOOKBACK, "events": EVENTS_LOOKBACK}

Compute = Callable[[Session, date, date, datetime], dict[UUID | None, Counts]]


@dataclass(frozen=True)
class MetricDef:
    metric_id: str
    unit: str  # ratio | seconds | per_item
    has_series: bool  # есть строки по сериям
    compute: Compute
    retention: str  # events | journal | items (items - без проверки срока)


REGISTRY: tuple[MetricDef, ...] = (
    MetricDef("north_star_on_time", "ratio", True, repo.north_star_on_time, "items"),
    MetricDef(
        "items_with_gaps_before_closure",
        "ratio",
        True,
        repo.items_with_gaps_before_closure,
        "events",
    ),
    MetricDef(
        "items_without_gaps_at_send", "ratio", True, repo.items_without_gaps_at_send, "events"
    ),
    MetricDef("accepted_in_meeting", "ratio", True, repo.accepted_in_meeting, "journal"),
    MetricDef("confirmed_by_link_2wd", "ratio", True, repo.confirmed_by_link_2wd, "journal"),
    MetricDef("closure_duration_median", "seconds", True, repo.closure_duration_median, "events"),
    MetricDef("meetings_with_closure", "ratio", True, repo.meetings_with_closure, "events"),
    MetricDef("host_retention_4w", "ratio", False, repo.host_retention_4w, "events"),
    MetricDef("reschedules_per_item", "per_item", True, repo.reschedules_per_item, "journal"),
    MetricDef(
        "disputed_after_accept_2wd", "ratio", True, repo.disputed_after_accept_2wd, "journal"
    ),
)


def is_expired(retention: str, period_from: date, now: datetime) -> bool:
    """Начало периода старше срока хранения (п. 3.8): сегодня по UTC минус срок."""
    if retention == "items":
        return False
    return period_from < (now.astimezone(UTC) - RETENTION_LOOKBACK[retention]).date()


def _format_value(metric: MetricDef, counts: Counts) -> str:
    """Значение: секунды с одним знаком, доли и переносы на пункт - с четырьмя; нет - пусто."""
    value = counts.value
    if value is None:
        return ""
    return f"{value:.1f}" if metric.unit == "seconds" else f"{value:.4f}"


def _status(counts: Counts) -> str:
    if counts.denominator > 0:
        return "ok"
    if counts.pending > 0:
        return "observation_incomplete"
    return "no_data"


def _row(
    metric: MetricDef,
    series_id: UUID | None,
    period_from: date,
    period_to: date,
    counts: Counts,
    expired: bool,
) -> list[str]:
    scope = "product" if series_id is None else "series"
    head = [
        metric.metric_id,
        scope,
        "" if series_id is None else str(series_id),
        period_from.isoformat(),
        period_to.isoformat(),
    ]
    if expired:
        return [*head, "", "", "", metric.unit, "", "retention_expired"]
    # У медианы числитель не выводится; пустой знаменатель - значения нет (п. 3.7).
    numerator = "" if metric.unit == "seconds" else str(counts.numerator)
    return [
        *head,
        numerator,
        str(counts.denominator),
        _format_value(metric, counts),
        metric.unit,
        str(counts.pending),
        _status(counts),
    ]


def build_rows(db: Session, period_from: date, period_to: date, now: datetime) -> list[list[str]]:
    """Строки файла: 10 строк продукта, затем серии по возрастанию series_id (п. 3.6)."""
    results: dict[str, dict[UUID | None, Counts] | None] = {}
    for metric in REGISTRY:
        expired = is_expired(metric.retention, period_from, now)
        results[metric.metric_id] = (
            None if expired else metric.compute(db, period_from, period_to, now)
        )

    # Серия попадает в файл, если в одной из метрик с сериями denominator или pending больше 0.
    series_ids = {
        sid
        for metric in REGISTRY
        if metric.has_series and results[metric.metric_id]
        for sid, counts in results[metric.metric_id].items()
        if sid is not None and (counts.denominator > 0 or counts.pending > 0)
    }

    rows: list[list[str]] = []
    for metric in REGISTRY:
        values = results[metric.metric_id]
        counts = Counts() if values is None else values.get(None, Counts())
        rows.append(_row(metric, None, period_from, period_to, counts, values is None))
    for series_id in sorted(series_ids, key=str):
        for metric in REGISTRY:
            if not metric.has_series:
                continue
            values = results[metric.metric_id]
            counts = Counts() if values is None else values.get(series_id, Counts())
            rows.append(_row(metric, series_id, period_from, period_to, counts, values is None))
    return rows


def export_metrics_csv(db: Session, period_from: date, period_to: date, now: datetime) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    writer.writerows(build_rows(db, period_from, period_to, now))
    return buffer.getvalue()
