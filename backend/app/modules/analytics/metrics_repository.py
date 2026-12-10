"""SQL-расчёт метрик PRD (FR-51, spec-3, 3.2). Здесь только выборки и суммы по единицам.

Окна наблюдения, статусы и формат строк считает metrics.py. Импорт items.service и
series.service запрещён: они импортируют analytics.service (циклический импорт).

Каждая функция делает фиксированное число запросов, независимо от числа серий (AC-17).
Все возвращают словарь: ключ - series_id, ключ None - общий итог по продукту (включая
единицы с удалённой серией, у которых series_id пуст; они считаются по поясу UTC).
"""

import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ColumnElement,
    Date,
    Numeric,
    Select,
    Subquery,
    and_,
    case,
    cast,
    distinct,
    exists,
    extract,
    func,
    not_,
    or_,
    select,
)
from sqlalchemy.orm import Session, aliased

from app.core.business_days import add_business_days
from app.modules.analytics.models import AnalyticsEvent
from app.modules.items import repository as items_repository
from app.modules.items.models import Item, ItemAction, ItemEvent
from app.modules.series.models import Meeting, MeetingParticipant, MeetingStatus, Series

ENGAGEMENT_WINDOW = timedelta(days=28)
ENGAGEMENT_MIN_SUMMARIES = 3
# Окно «2 рабочих дня» у ответов по ссылке (spec-3, 3.2.0) и окно смен срока (№9).
LINK_WINDOW_BUSINESS_DAYS = 2
RESCHEDULE_WINDOW = timedelta(days=30)
# Ответы по ссылке (analytics link_answered): «принимаю» и «другой срок» - для №5,
# «это не моё» и «другой срок» - для №10.
CONFIRM_ANSWERS = frozenset({"accept", "reschedule"})
DISPUTE_ANSWERS = frozenset({"decline", "reschedule"})
# Локальная дата момента: по поясу серии, для удалённой серии (series_id пуст) - UTC.
SERIES_TZ = func.coalesce(Series.timezone, "UTC")


@dataclass(frozen=True)
class Counts:
    """Итог метрики по одной области (продукт или серия).

    numerator и denominator - суммы по единицам, pending - единицы с незакрытым окном
    наблюдения (в них не входят). median заполняется только для №6: там числитель пуст.
    """

    numerator: int = 0
    denominator: int = 0
    pending: int = 0
    median: float | None = None

    @property
    def value(self) -> float | None:
        """Значение метрики: медиана для №6, иначе доля числитель / знаменатель; без данных None."""
        if self.median is not None:
            return self.median
        if self.denominator > 0:
            return self.numerator / self.denominator
        return None


def _total(parts: Iterable[Counts]) -> Counts:
    parts = list(parts)
    return Counts(
        numerator=sum(p.numerator for p in parts),
        denominator=sum(p.denominator for p in parts),
        pending=sum(p.pending for p in parts),
    )


def by_scope(groups: dict[UUID | None, Counts]) -> dict[UUID | None, Counts]:
    """Группы по series_id -> строки серий и общий итог под ключом None.

    Группа без серии (None) входит только в общий итог: ключ None занят итогом.
    """
    result = {sid: c for sid, c in groups.items() if sid is not None}
    result[None] = _total(groups.values())
    return result


def _median_by_scope(groups: dict[UUID | None, list[float]]) -> dict[UUID | None, Counts]:
    """Медиана по каждой серии и медиана по всем встречам продукта (не медиана медиан)."""

    def counts(values: list[float]) -> Counts:
        median = float(statistics.median(values)) if values else None
        return Counts(denominator=len(values), median=median)

    everything = [v for values in groups.values() for v in values]
    result = {sid: counts(v) for sid, v in groups.items() if sid is not None}
    result[None] = counts(everything)
    return result


def _window(period_from: date, period_to: date) -> tuple[datetime, datetime]:
    """Грубый фильтр по UTC, чтобы не читать лишние строки.

    Смещение пояса от UTC - от -12 до +14 часов, поэтому запас в сутки с каждой стороны
    гарантирует, что все моменты с локальной датой из периода попадут в выборку.
    Точное попадание в период проверяется по локальной дате.
    """
    lo = datetime.combine(period_from - timedelta(days=1), time.min, tzinfo=UTC)
    hi = datetime.combine(period_to + timedelta(days=2), time.min, tzinfo=UTC)
    return lo, hi


def _local_in(
    created_at: ColumnElement[datetime], period_from: date, period_to: date
) -> ColumnElement[bool]:
    """Локальная дата момента по поясу серии лежит в периоде (границы включительно)."""
    local = cast(func.timezone(SERIES_TZ, created_at), Date)
    return local.between(period_from, period_to)


def _number(prop: ColumnElement) -> ColumnElement:
    return case((func.jsonb_typeof(prop) == "number", cast(prop.astext, Numeric)), else_=None)


def _sent(period_from: date, period_to: date, *, numeric_only: bool) -> Subquery:
    """Итоги рассылки (summary_sent) за период: одна строка на встречу.

    numeric_only: оставить только события с числовыми items_total и items_with_open_gaps.
    track отбрасывает недопустимые props, но событие без числа не должно попасть в знаменатель.
    """
    lo, hi = _window(period_from, period_to)
    # Нечисловые props дают NULL, а не ошибку приведения всего запроса.
    total = _number(AnalyticsEvent.props["items_total"])
    open_gaps = _number(AnalyticsEvent.props["items_with_open_gaps"])
    conditions = [
        AnalyticsEvent.name == "summary_sent",
        AnalyticsEvent.created_at >= lo,
        AnalyticsEvent.created_at < hi,
        _local_in(AnalyticsEvent.created_at, period_from, period_to),
    ]
    if numeric_only:
        conditions += [
            func.jsonb_typeof(AnalyticsEvent.props["items_total"]) == "number",
            func.jsonb_typeof(AnalyticsEvent.props["items_with_open_gaps"]) == "number",
        ]
    stmt = (
        select(
            AnalyticsEvent.id,
            AnalyticsEvent.meeting_id,
            AnalyticsEvent.series_id,
            AnalyticsEvent.created_at,
            total.label("total"),
            open_gaps.label("open_gaps"),
        )
        .select_from(AnalyticsEvent)
        .outerjoin(Series, Series.id == AnalyticsEvent.series_id)
        .where(*conditions)
    )
    return stmt.subquery("sent")


def items_without_gaps_at_send(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№3: (пунктов всего - с незакрытыми пробелами) / пунктов всего, по summary_sent."""
    sent = _sent(period_from, period_to, numeric_only=True)
    rows = db.execute(
        select(
            sent.c.series_id,
            func.sum(sent.c.total),
            func.sum(sent.c.total - sent.c.open_gaps),
        ).group_by(sent.c.series_id)
    ).all()
    groups = {
        sid: Counts(denominator=int(den or 0), numerator=int(num or 0)) for sid, den, num in rows
    }
    return by_scope(groups)


def items_with_gaps_before_closure(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№2: решения с gap_detected до рассылки / все решения (items_total) во встречах с итогом."""
    sent = _sent(period_from, period_to, numeric_only=True)
    den_rows = db.execute(
        select(sent.c.series_id, func.sum(sent.c.total)).group_by(sent.c.series_id)
    ).all()
    gap = aliased(AnalyticsEvent)
    num_rows = db.execute(
        select(sent.c.series_id, func.count(distinct(gap.item_id)))
        .select_from(sent)
        .join(
            gap,
            and_(
                gap.meeting_id == sent.c.meeting_id,
                gap.name == "gap_detected",
                gap.item_id.is_not(None),
                gap.created_at <= sent.c.created_at,
            ),
        )
        .group_by(sent.c.series_id)
    ).all()
    groups: dict[UUID | None, Counts] = {
        sid: Counts(denominator=int(den or 0)) for sid, den in den_rows
    }
    for sid, num in num_rows:
        groups[sid] = Counts(numerator=int(num), denominator=groups[sid].denominator)
    return by_scope(groups)


def closure_duration_median(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№6: медиана (summary_sent - closure_opened) в секундах, по встречам с обоими событиями."""
    sent = _sent(period_from, period_to, numeric_only=False)
    opened = (
        select(AnalyticsEvent.meeting_id, func.min(AnalyticsEvent.created_at).label("at"))
        .where(AnalyticsEvent.name == "closure_opened", AnalyticsEvent.meeting_id.is_not(None))
        .group_by(AnalyticsEvent.meeting_id)
        .subquery("opened")
    )
    rows = db.execute(
        select(
            sent.c.series_id,
            extract("epoch", sent.c.created_at - opened.c.at),
        )
        .select_from(sent)
        .join(opened, opened.c.meeting_id == sent.c.meeting_id)
    ).all()
    groups: dict[UUID | None, list[float]] = {}
    for sid, seconds in rows:
        groups.setdefault(sid, []).append(float(seconds))
    return _median_by_scope(groups)


def meetings_with_closure(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№7: встречи с summary_sent / встречи с meeting_started по дате начала.

    Встреча, которая идёт сейчас (live или closing, плановое время не вышло), в расчёт не
    входит и считается в pending. Встреча с вышедшим плановым временем без итога - неразосланная.
    """
    started = aliased(AnalyticsEvent)
    sent = aliased(AnalyticsEvent)
    lo, hi = _window(period_from, period_to)
    has_summary = exists().where(sent.name == "summary_sent", sent.meeting_id == started.meeting_id)
    is_open = func.coalesce(
        and_(
            Meeting.status.in_([MeetingStatus.LIVE, MeetingStatus.CLOSING]),
            Meeting.planned_end > now,
        ),
        False,
    )
    rows = db.execute(
        select(
            started.series_id,
            func.count(started.id).filter(not_(is_open)),
            func.count(started.id).filter(and_(not_(is_open), has_summary)),
            func.count(started.id).filter(is_open),
        )
        .select_from(started)
        .outerjoin(Series, Series.id == started.series_id)
        .outerjoin(Meeting, Meeting.id == started.meeting_id)
        .where(
            started.name == "meeting_started",
            started.created_at >= lo,
            started.created_at < hi,
            _local_in(started.created_at, period_from, period_to),
        )
        .group_by(started.series_id)
    ).all()
    groups = {
        sid: Counts(denominator=int(den), numerator=int(num), pending=int(pending))
        for sid, den, num, pending in rows
    }
    return by_scope(groups)


def host_retention_4w(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№8: ведущие с 3+ summary_sent за 28 суток от первой встречи / все начавшие ведущие.

    Единица - ведущий. Первая встреча - самое раннее meeting_started этого ведущего среди всех
    хранимых событий (не только за период). Строк по сериям нет: только общий итог.
    """
    lo, hi = _window(period_from, period_to)
    first = (
        select(AnalyticsEvent.user_id, AnalyticsEvent.created_at, AnalyticsEvent.series_id)
        .where(AnalyticsEvent.name == "meeting_started", AnalyticsEvent.user_id.is_not(None))
        .distinct(AnalyticsEvent.user_id)
        .order_by(AnalyticsEvent.user_id, AnalyticsEvent.created_at, AnalyticsEvent.id)
        .subquery("first")
    )
    later = aliased(AnalyticsEvent)
    horizon = first.c.created_at + ENGAGEMENT_WINDOW
    rows = db.execute(
        select(first.c.created_at, Series.timezone, func.count(later.id))
        .select_from(first)
        .outerjoin(Series, Series.id == first.c.series_id)
        .outerjoin(
            later,
            and_(
                later.user_id == first.c.user_id,
                later.name == "summary_sent",
                later.created_at >= first.c.created_at,
                later.created_at < horizon,
            ),
        )
        .where(first.c.created_at >= lo, first.c.created_at < hi)
        .group_by(first.c.user_id, first.c.created_at, Series.timezone)
    ).all()
    denominator = numerator = pending = 0
    for first_at, tz, summaries in rows:
        local = first_at.astimezone(ZoneInfo(tz or "UTC")).date()
        if not period_from <= local <= period_to:
            continue
        if now < first_at + ENGAGEMENT_WINDOW:
            pending += 1
            continue
        denominator += 1
        numerator += int(summaries >= ENGAGEMENT_MIN_SUMMARIES)
    return {None: Counts(numerator=numerator, denominator=denominator, pending=pending)}


# ---- №1: пункты в срок (items, FR-44) ----


def north_star_on_time(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№1: пункты со сроком в периоде, сделанные в срок / закрытые пункты (спец. 3.2, AC-6).

    Условия «в срок» и знаменатель - из items.repository, та же функция, что у страницы серии.
    Пункты со сроком сегодня и позже - pending.
    """
    rows = items_repository.on_time_counts_by_series(db, period_from, period_to, now)
    return by_scope(
        {
            sid: Counts(numerator=on_time, denominator=closed, pending=pending)
            for sid, (on_time, closed, pending) in rows.items()
        }
    )


# ---- Метрики на журнале item_events (№4, №5, №9, №10) ----


@dataclass(frozen=True)
class _Send:
    """Первая отправка пункта (строка SENT по id) с полями, которые нужны журнальным метрикам."""

    item_id: UUID
    series_id: UUID
    tz: str
    sent_id: int
    sent_at: datetime
    status_at_send: str | None
    item_created_at: datetime
    meeting_id: UUID
    started_at: datetime | None
    summary_sent_at: datetime | None
    assignee_at_send: UUID | None


def _acc(
    groups: dict[UUID, Counts],
    series_id: UUID,
    *,
    num: int = 0,
    den: int = 0,
    pending: int = 0,
) -> None:
    """Прибавляет единицу к группе серии (сумма числителя и знаменателя, не среднее долей)."""
    c = groups.get(series_id, Counts())
    groups[series_id] = Counts(
        numerator=c.numerator + num,
        denominator=c.denominator + den,
        pending=c.pending + pending,
    )


def _local_date(at: datetime, tz: str) -> date:
    return at.astimezone(ZoneInfo(tz)).date()


def _in_period(day: date, period_from: date, period_to: date) -> bool:
    return period_from <= day <= period_to


def _meetings_started(period_from: date, period_to: date) -> Select:
    """Встречи, начатые в грубом UTC-окне периода; точная локальная дата - в Python."""
    lo, hi = _window(period_from, period_to)
    return select(Meeting.id).where(Meeting.started_at >= lo, Meeting.started_at < hi)


def _pool_by_sent(period_from: date, period_to: date) -> Select:
    """Пункты с отправкой в грубом UTC-окне (для №5 и №9: дата отнесения - sent_at)."""
    lo, hi = _window(period_from, period_to)
    return select(ItemEvent.item_id).where(
        ItemEvent.action == ItemAction.SENT,
        ItemEvent.created_at >= lo,
        ItemEvent.created_at < hi,
    )


def _pool_by_meeting(period_from: date, period_to: date) -> Select:
    """Пункты встреч, начатых в периоде (для №4 и №10: дата отнесения - started_at)."""
    return select(Item.id).where(Item.meeting_id.in_(_meetings_started(period_from, period_to)))


def _sends(db: Session, pool: Select) -> list[_Send]:
    """Первая строка SENT каждого пункта из pool (по id) и поля пункта, встречи и серии.

    Одна выборка на метрику независимо от числа серий. Исполнитель на момент отправки: если
    есть REASSIGNED, то assignee_from его первой строки ('None' - исполнителя не было), иначе
    текущий исполнитель пункта (после отправки он меняется только «Переназначить», AC-8).
    """
    first = (
        select(
            ItemEvent.id.label("sent_id"),
            ItemEvent.item_id,
            ItemEvent.created_at.label("sent_at"),
            ItemEvent.data["status"].astext.label("status"),
        )
        .where(ItemEvent.action == ItemAction.SENT, ItemEvent.item_id.in_(pool))
        .distinct(ItemEvent.item_id)
        .order_by(ItemEvent.item_id, ItemEvent.id)
        .subquery("first_sent")
    )
    reassigned = (
        select(
            ItemEvent.item_id,
            ItemEvent.data["assignee_from"].astext.label("assignee_from"),
        )
        .where(ItemEvent.action == ItemAction.REASSIGNED, ItemEvent.item_id.in_(pool))
        .distinct(ItemEvent.item_id)
        .order_by(ItemEvent.item_id, ItemEvent.id)
        .subquery("first_reassigned")
    )
    rows = db.execute(
        select(
            first.c.sent_id,
            first.c.item_id,
            first.c.sent_at,
            first.c.status,
            Item.series_id,
            Item.created_at,
            Item.assignee_person_id,
            Item.meeting_id,
            Meeting.started_at,
            Meeting.summary_sent_at,
            Series.timezone,
            reassigned.c.assignee_from,
            reassigned.c.item_id.is_not(None).label("reassigned"),
        )
        .select_from(first)
        .join(Item, Item.id == first.c.item_id)
        .join(Meeting, Meeting.id == Item.meeting_id)
        .join(Series, Series.id == Item.series_id)
        .outerjoin(reassigned, reassigned.c.item_id == first.c.item_id)
    ).all()
    sends: list[_Send] = []
    for r in rows:
        if r.reassigned:
            # str() при записи: у пункта без исполнителя assignee_from - строка 'None'.
            assignee = None if r.assignee_from in (None, "None") else UUID(r.assignee_from)
        else:
            assignee = r.assignee_person_id
        sends.append(
            _Send(
                item_id=r.item_id,
                series_id=r.series_id,
                tz=r.timezone,
                sent_id=r.sent_id,
                sent_at=r.sent_at,
                status_at_send=r.status,
                item_created_at=r.created_at,
                meeting_id=r.meeting_id,
                started_at=r.started_at,
                summary_sent_at=r.summary_sent_at,
                assignee_at_send=assignee,
            )
        )
    return sends


def _link_answers(db: Session, pool: Select) -> dict[UUID, list[tuple[datetime, str | None]]]:
    """Ответы по ссылке (link_answered) пунктов из pool: (created_at, answer) по item_id."""
    rows = db.execute(
        select(
            AnalyticsEvent.item_id,
            AnalyticsEvent.created_at,
            AnalyticsEvent.props["answer"].astext,
        ).where(AnalyticsEvent.name == "link_answered", AnalyticsEvent.item_id.in_(pool))
    ).all()
    answers: dict[UUID, list[tuple[datetime, str | None]]] = {}
    for item_id, at, answer in rows:
        answers.setdefault(item_id, []).append((at, answer))
    return answers


def _answered_in_window(
    answers: list[tuple[datetime, str | None]],
    send: _Send,
    deadline: date,
    kinds: frozenset[str],
) -> bool:
    """Есть ответ нужного вида не раньше отправки и не позже конца окна (по дате пояса серии)."""
    return any(
        answer in kinds and at >= send.sent_at and _local_date(at, send.tz) <= deadline
        for at, answer in answers
    )


def _window_deadline(send: _Send) -> date:
    """Конец окна «2 рабочих дня»: add_business_days от локальной даты отправки (spec-3, 3.2.0)."""
    return add_business_days(_local_date(send.sent_at, send.tz), LINK_WINDOW_BUSINESS_DAYS)


def _today(now: datetime, tz: str) -> date:
    return now.astimezone(ZoneInfo(tz)).date()


def accepted_in_meeting(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№4: пункты, согласованные на встрече / пункты исполнителей, присутствовавших на встрече.

    Пункты встречи на момент рассылки (created_at не позже summary_sent_at). Знаменатель:
    исполнитель на момент отправки назначен и present в составе встречи. Числитель: в строке
    SENT status = accepted. Встреча без рассылки в расчёт не входит и в pending не считается.
    """
    meetings = _meetings_started(period_from, period_to)
    present = {
        (meeting_id, person_id)
        for meeting_id, person_id in db.execute(
            select(MeetingParticipant.meeting_id, MeetingParticipant.person_id).where(
                MeetingParticipant.present.is_(True),
                MeetingParticipant.meeting_id.in_(meetings),
            )
        ).all()
    }
    groups: dict[UUID, Counts] = {}
    for send in _sends(db, _pool_by_meeting(period_from, period_to)):
        if send.started_at is None or send.summary_sent_at is None:
            continue
        if not _in_period(_local_date(send.started_at, send.tz), period_from, period_to):
            continue
        if send.item_created_at > send.summary_sent_at:
            continue
        if send.assignee_at_send is None or (send.meeting_id, send.assignee_at_send) not in present:
            continue
        _acc(
            groups,
            send.series_id,
            den=1,
            num=int(send.status_at_send == "accepted"),
        )
    return by_scope(groups)


def confirmed_by_link_2wd(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№5: пункты с ответом «принимаю» или «другой срок» за 2 рабочих дня / пункты по ссылке.

    По ссылке - status_at_send pending и назначенный исполнитель на момент отправки. Дата
    отнесения - локальная дата sent_at. Окно закрыто, когда сегодня позже конца окна.
    """
    pool = _pool_by_sent(period_from, period_to)
    answers = _link_answers(db, pool)
    groups: dict[UUID, Counts] = {}
    for send in _sends(db, pool):
        if send.status_at_send != "pending" or send.assignee_at_send is None:
            continue
        if not _in_period(_local_date(send.sent_at, send.tz), period_from, period_to):
            continue
        deadline = _window_deadline(send)
        if _today(now, send.tz) <= deadline:
            _acc(groups, send.series_id, pending=1)
            continue
        _acc(
            groups,
            send.series_id,
            den=1,
            num=int(
                _answered_in_window(answers.get(send.item_id, []), send, deadline, CONFIRM_ANSWERS)
            ),
        )
    return by_scope(groups)


def reschedules_per_item(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№9: смены срока в течение 30 суток после отправки / отправленные пункты.

    Смена срока - строка RESCHEDULED или UPDATED с due_date в fields, позже строки SENT и раньше
    sent_at + 30 суток. Окно закрыто, когда now не раньше sent_at + 30 суток.
    """
    pool = _pool_by_sent(period_from, period_to)
    sends = _sends(db, pool)
    changes = db.execute(
        select(ItemEvent.item_id, ItemEvent.id, ItemEvent.created_at).where(
            ItemEvent.item_id.in_(pool),
            or_(
                ItemEvent.action == ItemAction.RESCHEDULED,
                and_(
                    ItemEvent.action == ItemAction.UPDATED,
                    ItemEvent.data["fields"].contains(["due_date"]),
                ),
            ),
        )
    ).all()
    by_item: dict[UUID, list[tuple[int, datetime]]] = {}
    for item_id, event_id, at in changes:
        by_item.setdefault(item_id, []).append((event_id, at))

    groups: dict[UUID, Counts] = {}
    for send in sends:
        if not _in_period(_local_date(send.sent_at, send.tz), period_from, period_to):
            continue
        horizon = send.sent_at + RESCHEDULE_WINDOW
        if now < horizon:
            _acc(groups, send.series_id, pending=1)
            continue
        num = sum(
            1
            for event_id, at in by_item.get(send.item_id, [])
            if event_id > send.sent_id and at < horizon
        )
        _acc(groups, send.series_id, num=num, den=1)
    return by_scope(groups)


def disputed_after_accept_2wd(
    db: Session, period_from: date, period_to: date, now: datetime
) -> dict[UUID | None, Counts]:
    """№10: пункты, согласованные на встрече, по которым пришло «это не моё» или «другой срок»
    за 2 рабочих дня / все пункты с отметкой «Согласовано».

    Дата отнесения - локальная дата started_at встречи; окно - от sent_at (п. 3.2, №10).
    Пункты встреч, начатых в периоде, с отправкой (SENT) и status_at_send = accepted.
    """
    pool = _pool_by_meeting(period_from, period_to)
    answers = _link_answers(db, pool)
    groups: dict[UUID, Counts] = {}
    for send in _sends(db, pool):
        if send.status_at_send != "accepted" or send.started_at is None:
            continue
        if not _in_period(_local_date(send.started_at, send.tz), period_from, period_to):
            continue
        deadline = _window_deadline(send)
        if _today(now, send.tz) <= deadline:
            _acc(groups, send.series_id, pending=1)
            continue
        _acc(
            groups,
            send.series_id,
            den=1,
            num=int(
                _answered_in_window(answers.get(send.item_id, []), send, deadline, DISPUTE_ANSWERS)
            ),
        )
    return by_scope(groups)
