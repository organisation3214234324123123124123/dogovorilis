"""FR-51: выгрузка рассчитанных метрик PRD в CSV (spec-3, AC-1...AC-18).

Метрики на событиях (№2, №3, №6, №7, №8) проверяются через analytics_events с явным временем.
Метрики на items и журнале (№1, №4, №5, №9, №10) - через пункты и строки item_events с явным
временем (AC-6, AC-8, AC-9, AC-13) и сквозными тестами через настоящие вызовы API: встреча
закрывается по часам БД, пункт переназначается, на него отвечают по ссылке (AC-6 исходной задачи
для журнала). Сквозные тесты не замораживают часы БД: created_at журнала ставит now() PostgreSQL,
а заморозка этого времени не касается. Поэтому метрика считается на now = начало встречи + 40 суток.
"""

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AnalyticsEvent
from app.modules.items.models import ActorType, Item, ItemAction, ItemEvent, ItemStatus
from app.modules.items.repository import on_time_counts
from app.modules.series.models import Meeting, MeetingStatus
from tests.acceptance.helpers import act
from tests.acceptance.helpers_items import add_member as add_series_member
from tests.acceptance.helpers_mailing import (  # noqa: F401 - mailbox: autouse-фикстура писем
    add_participant,
    draft,
    mailbox,
    make_closing,
    send,
    token_of,
)
from tests.conftest import login_as
from tests.factories import (
    World,
    make_event,
    make_item,
    make_meeting,
    make_participant,
    make_person,
    make_series,
    make_user,
)

MOSCOW = ZoneInfo("Europe/Moscow")
pytestmark = pytest.mark.fr("FR-51")

URL = "/api/v1/admin/export/metrics.csv"
TOKEN = "m" * 32
NOW = datetime(2026, 11, 12, 12, 0, tzinfo=UTC)
HEADER = [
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
PRODUCT_ORDER = [
    "north_star_on_time",
    "items_with_gaps_before_closure",
    "items_without_gaps_at_send",
    "accepted_in_meeting",
    "confirmed_by_link_2wd",
    "closure_duration_median",
    "meetings_with_closure",
    "host_retention_4w",
    "reschedules_per_item",
    "disputed_after_accept_2wd",
]
SERIES_METRICS = [m for m in PRODUCT_ORDER if m != "host_retention_4w"]


@pytest.fixture
def admin(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    get_settings.cache_clear()
    return {"X-Admin-Token": TOKEN}


def add_event(w: World, name: str, at: datetime, props: dict | None = None, **ids: Any):
    row = AnalyticsEvent(name=name, created_at=at, props=props or {}, **ids)
    w.db.add(row)
    w.db.flush()
    return row


def call(
    client: TestClient,
    headers: dict[str, str],
    period_from: date | str,
    period_to: date | str,
    now: datetime = NOW,
):
    with freeze_time(now):
        return client.get(
            URL,
            headers=headers,
            params={"from": str(period_from), "to": str(period_to)},
        )


def fetch(
    client: TestClient,
    headers: dict[str, str],
    period_from: date | str,
    period_to: date | str,
    now: datetime = NOW,
) -> list[dict[str, str]]:
    resp = call(client, headers, period_from, period_to, now)
    assert resp.status_code == 200, resp.text
    return list(csv.DictReader(io.StringIO(resp.content.decode("utf-8"))))


def product(rows: list[dict[str, str]], metric: str) -> dict[str, str]:
    return next(r for r in rows if r["metric_id"] == metric and r["scope"] == "product")


def series_row(rows: list[dict[str, str]], metric: str, series_id) -> dict[str, str]:
    return next(
        r
        for r in rows
        if r["metric_id"] == metric and r["scope"] == "series" and r["series_id"] == str(series_id)
    )


def series_rows(rows: list[dict[str, str]], series_id) -> list[dict[str, str]]:
    return [r for r in rows if r["scope"] == "series" and r["series_id"] == str(series_id)]


def assert_values(row: dict[str, str], **expected: str) -> None:
    for key, value in expected.items():
        assert row[key] == value, f"{row['metric_id']}.{key}: {row[key]!r} != {value!r}"


def counted_queries(db: Session, action: Callable[[], Any]) -> int:
    """Число SQL-запросов за вызов: listener на соединении сессии (AC-17)."""
    statements: list[str] = []

    def before(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", before)
    try:
        action()
    finally:
        event.remove(connection, "before_cursor_execute", before)
    return len(statements)


# AC-1, AC-2: состав, порядок и формат файла


def test_header_and_product_rows_in_spec_order(client: TestClient, world: World, admin) -> None:
    resp = call(client, admin, "2026-11-01", "2026-11-07")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["content-disposition"] == (
        'attachment; filename="metrics_2026-11-01_2026-11-07.csv"'
    )
    text = resp.content.decode("utf-8")
    lines = text.splitlines()
    assert lines[0] == ",".join(HEADER)
    rows = list(csv.DictReader(io.StringIO(text)))
    product_rows = [r for r in rows if r["scope"] == "product"]
    assert [r["metric_id"] for r in product_rows] == PRODUCT_ORDER
    for r in rows:
        assert r["period_from"] == "2026-11-01"
        assert r["period_to"] == "2026-11-07"


def test_values_format_and_no_nulls(client: TestClient, world: World, admin) -> None:
    meeting = world.meeting
    item_done_at = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    add_event(
        world,
        "summary_sent",
        item_done_at,
        {"items_total": 3, "items_with_open_gaps": 1},
        series_id=world.series.id,
        meeting_id=meeting.id,
        user_id=world.user.id,
    )
    add_event(
        world,
        "closure_opened",
        item_done_at.replace(hour=11),
        series_id=world.series.id,
        meeting_id=meeting.id,
        user_id=world.user.id,
    )
    resp = call(client, admin, "2026-11-02", "2026-11-02")
    text = resp.content.decode("utf-8")
    assert "NaN" not in text and "None" not in text and "null" not in text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert product(rows, "items_without_gaps_at_send")["value"] == "0.6667"
    assert product(rows, "closure_duration_median")["value"] == "3600.0"
    assert product(rows, "closure_duration_median")["numerator"] == ""
    assert product(rows, "items_with_gaps_before_closure")["value"] == "0.0000"


# AC-3, AC-4: агрегация по сумме и строки серий


def test_percent_metric_is_summed_not_averaged(client: TestClient, world: World, admin) -> None:
    w = world
    other = make_series(w.db, w.user, title="Series B")
    meeting_b = make_meeting(w.db, other, planned_start=datetime(2026, 11, 2, 9, tzinfo=UTC))
    add_event(
        w,
        "summary_sent",
        datetime(2026, 11, 2, 12, tzinfo=UTC),
        {"items_total": 2, "items_with_open_gaps": 1},
        series_id=w.series.id,
        meeting_id=w.meeting.id,
        user_id=w.user.id,
    )
    add_event(
        w,
        "summary_sent",
        datetime(2026, 11, 2, 13, tzinfo=UTC),
        {"items_total": 10, "items_with_open_gaps": 1},
        series_id=other.id,
        meeting_id=meeting_b.id,
        user_id=w.user.id,
    )
    rows = fetch(client, admin, "2026-11-02", "2026-11-02")
    assert_values(
        product(rows, "items_without_gaps_at_send"),
        numerator="10",
        denominator="12",
        value="0.8333",
        pending="0",
        status="ok",
    )
    assert_values(
        series_row(rows, "items_without_gaps_at_send", w.series.id),
        numerator="1",
        denominator="2",
        value="0.5000",
        status="ok",
    )
    assert_values(
        series_row(rows, "items_without_gaps_at_send", other.id),
        numerator="9",
        denominator="10",
        value="0.9000",
        status="ok",
    )


def test_series_rows_only_for_series_with_data(client: TestClient, world: World, admin) -> None:
    w = world
    with_data = make_series(w.db, w.user, title="Title-with-data")
    no_data = make_series(w.db, w.user, title="Title-without-data")
    meeting_a = make_meeting(w.db, with_data, planned_start=datetime(2026, 11, 2, 9, tzinfo=UTC))
    add_event(
        w,
        "summary_sent",
        datetime(2026, 11, 2, 12, tzinfo=UTC),
        {"items_total": 4, "items_with_open_gaps": 0},
        series_id=with_data.id,
        meeting_id=meeting_a.id,
        user_id=w.user.id,
    )
    add_event(
        w,
        "summary_sent",
        datetime(2026, 11, 2, 13, tzinfo=UTC),
        {"items_total": 6, "items_with_open_gaps": 0},
        series_id=None,
        meeting_id=None,
        user_id=w.user.id,
    )
    resp = call(client, admin, "2026-11-02", "2026-11-02")
    text = resp.content.decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(text)))
    # Событие без серии входит в общий итог (4+6), но не в строки серий.
    assert_values(
        product(rows, "items_without_gaps_at_send"),
        numerator="10",
        denominator="10",
        value="1.0000",
    )
    ids = {r["series_id"] for r in rows if r["scope"] == "series"}
    assert ids == {str(with_data.id)}
    mine = series_rows(rows, with_data.id)
    assert [r["metric_id"] for r in mine] == SERIES_METRICS
    assert series_rows(rows, no_data.id) == []
    for text_value in (w.series.title, with_data.title, no_data.title, w.user.email):
        assert text_value not in text


def test_series_rows_sorted_by_series_id_string(client: TestClient, world: World, admin) -> None:
    w = world
    made = [make_series(w.db, w.user, title=f"S{i}") for i in range(3)]
    for i, s in enumerate(made):
        m = make_meeting(w.db, s, planned_start=datetime(2026, 11, 2, 9, tzinfo=UTC))
        add_event(
            w,
            "summary_sent",
            datetime(2026, 11, 2, 12 + i, tzinfo=UTC),
            {"items_total": 1, "items_with_open_gaps": 0},
            series_id=s.id,
            meeting_id=m.id,
            user_id=w.user.id,
        )
    rows = fetch(client, admin, "2026-11-02", "2026-11-02")
    order = [
        r["series_id"]
        for r in rows
        if r["scope"] == "series" and r["metric_id"] == "north_star_on_time"
    ]
    assert order == sorted(str(s.id) for s in made)


# AC-5: отнесение к периоду по поясу серии


def test_local_date_by_series_timezone(client: TestClient, world: World, admin) -> None:
    w = world
    # 2026-11-01 21:30 UTC - это 2026-11-02 00:30 в Москве.
    at = datetime(2026, 11, 1, 21, 30, tzinfo=UTC)
    add_event(
        w,
        "summary_sent",
        at,
        {"items_total": 4, "items_with_open_gaps": 0},
        series_id=w.series.id,
        meeting_id=w.meeting.id,
        user_id=w.user.id,
    )
    add_event(
        w,
        "summary_sent",
        at,
        {"items_total": 6, "items_with_open_gaps": 0},
        series_id=None,
        meeting_id=None,
        user_id=w.user.id,
    )
    day2 = fetch(client, admin, "2026-11-02", "2026-11-02")
    assert_values(product(day2, "items_without_gaps_at_send"), numerator="4", denominator="4")
    day1 = fetch(client, admin, "2026-11-01", "2026-11-01")
    assert_values(product(day1, "items_without_gaps_at_send"), numerator="6", denominator="6")
    assert series_rows(day1, w.series.id) == []


# AC-7: пробелы до закрытия


def test_gaps_before_closure_numerator_and_denominator(
    client: TestClient, world: World, admin
) -> None:
    w = world
    m1 = w.meeting
    m2 = make_meeting(w.db, w.series, planned_start=datetime(2026, 11, 2, 9, tzinfo=UTC))
    m3 = make_meeting(w.db, w.series, planned_start=datetime(2026, 11, 2, 9, tzinfo=UTC))
    p1, p2, p3, p4 = (
        make_item(w.db, m1),
        make_item(w.db, m1),
        make_item(w.db, m1),
        make_item(w.db, m3),
    )
    base = {"series_id": w.series.id, "user_id": w.user.id}
    # M1: итог в 12:00, items_total=5; два пробела у p1 до итога, один у p2, один у p3 после.
    add_event(
        w,
        "gap_detected",
        datetime(2026, 11, 2, 10, tzinfo=UTC),
        {"type": "a"},
        item_id=p1.id,
        meeting_id=m1.id,
        **base,
    )
    add_event(
        w,
        "gap_detected",
        datetime(2026, 11, 2, 10, 5, tzinfo=UTC),
        {"type": "b"},
        item_id=p1.id,
        meeting_id=m1.id,
        **base,
    )
    add_event(
        w,
        "gap_detected",
        datetime(2026, 11, 2, 11, tzinfo=UTC),
        {"type": "a"},
        item_id=p2.id,
        meeting_id=m1.id,
        **base,
    )
    add_event(
        w,
        "gap_detected",
        datetime(2026, 11, 2, 10, 30, tzinfo=UTC),
        {"type": "a"},
        item_id=None,
        meeting_id=m1.id,
        **base,
    )
    add_event(
        w,
        "summary_sent",
        datetime(2026, 11, 2, 12, tzinfo=UTC),
        {"items_total": 5, "items_with_open_gaps": 2},
        meeting_id=m1.id,
        **base,
    )
    add_event(
        w,
        "gap_detected",
        datetime(2026, 11, 2, 13, tzinfo=UTC),
        {"type": "a"},
        item_id=p3.id,
        meeting_id=m1.id,
        **base,
    )
    # M2: разослана, items_total=3, пробелов нет.
    add_event(
        w,
        "summary_sent",
        datetime(2026, 11, 2, 14, tzinfo=UTC),
        {"items_total": 3, "items_with_open_gaps": 0},
        meeting_id=m2.id,
        **base,
    )
    # M3: не разослана, но пункт p4 с пробелом - в знаменатель не входит.
    add_event(
        w,
        "gap_detected",
        datetime(2026, 11, 2, 9, tzinfo=UTC),
        {"type": "a"},
        item_id=p4.id,
        meeting_id=m3.id,
        **base,
    )
    rows = fetch(client, admin, "2026-11-02", "2026-11-02")
    assert_values(
        product(rows, "items_with_gaps_before_closure"),
        numerator="2",
        denominator="8",
        value="0.2500",
        status="ok",
    )


# AC-10: медиана времени закрытия


def test_closure_median_is_over_all_meetings(client: TestClient, world: World, admin) -> None:
    w = world
    series_b = make_series(w.db, w.user, title="B")
    started = datetime(2026, 11, 2, 9, tzinfo=UTC)

    def meeting_with_closure(series, minutes: int | None) -> None:
        """Итог через minutes минут после открытия режима; minutes=None - без открытия."""
        m = make_meeting(w.db, series, planned_start=started)
        opened = datetime(2026, 11, 2, 11, tzinfo=UTC)
        if minutes is not None:
            add_event(
                w, "closure_opened", opened, series_id=series.id, meeting_id=m.id, user_id=w.user.id
            )
        sent_at = opened + timedelta(minutes=minutes or 5)
        add_event(
            w,
            "summary_sent",
            sent_at,
            {"items_total": 1, "items_with_open_gaps": 0},
            series_id=series.id,
            meeting_id=m.id,
            user_id=w.user.id,
        )

    meeting_with_closure(w.series, 4)
    meeting_with_closure(w.series, 6)
    meeting_with_closure(w.series, None)  # разослана без closure_opened: в медиану не входит
    meeting_with_closure(series_b, 10)
    rows = fetch(client, admin, "2026-11-02", "2026-11-02")
    assert_values(
        product(rows, "closure_duration_median"),
        numerator="",
        denominator="3",
        value="360.0",
        unit="seconds",
    )
    # Медиана по всем встречам: (240, 360, 600) -> 360.0, а не медиана медиан (300, 600) -> 450.0.
    assert_values(
        series_row(rows, "closure_duration_median", w.series.id), denominator="2", value="300.0"
    )
    assert_values(
        series_row(rows, "closure_duration_median", series_b.id), denominator="1", value="600.0"
    )


# AC-11: встречи с закрытием


def test_meetings_with_closure_excludes_running_meetings(
    client: TestClient, world: World, admin
) -> None:
    w = world
    day = datetime(2026, 11, 10, 9, tzinfo=UTC)

    # Одна активная встреча на серию (uq_meetings_series_id_active): идущие - в разных сериях.
    other = make_series(w.db, w.user, title="Другая серия")

    def started(series, status: MeetingStatus, planned_end: datetime, sent: bool) -> Meeting:
        m = make_meeting(w.db, series, planned_start=day, planned_end=planned_end, status=status)
        add_event(
            w, "meeting_started", day, series_id=series.id, meeting_id=m.id, user_id=w.user.id
        )
        if sent:
            add_event(
                w,
                "summary_sent",
                day.replace(hour=10),
                {"items_total": 0, "items_with_open_gaps": 0},
                series_id=series.id,
                meeting_id=m.id,
                user_id=w.user.id,
            )
        return m

    started(w.series, MeetingStatus.SENT, day.replace(hour=10), sent=True)
    started(other, MeetingStatus.SENT, day.replace(hour=10), sent=True)
    started(w.series, MeetingStatus.LIVE, day.replace(hour=10), sent=False)  # плановое время ушло
    # идёт сейчас: плановое время позже now
    started(other, MeetingStatus.LIVE, datetime(2026, 11, 12, 13, tzinfo=UTC), sent=False)
    rows = fetch(client, admin, "2026-11-10", "2026-11-10")
    assert_values(
        product(rows, "meetings_with_closure"),
        numerator="2",
        denominator="3",
        pending="1",
        value="0.6667",
        status="ok",
    )


# AC-12: возвращаемость ведущих


def test_host_retention_counts_each_host_once(client: TestClient, world: World, admin) -> None:
    w = world
    host_x = world.user
    host_y = make_user(w.db)
    host_z = make_user(w.db)
    series_b = make_series(w.db, w.user, title="B")
    m_a = make_meeting(w.db, w.series, planned_start=datetime(2026, 10, 1, 9, tzinfo=UTC))
    m_b = make_meeting(w.db, series_b, planned_start=datetime(2026, 10, 15, 9, tzinfo=UTC))

    def start(user, at, series, meeting) -> None:
        add_event(
            w, "meeting_started", at, series_id=series.id, meeting_id=meeting.id, user_id=user.id
        )

    def sent(user, at, series, meeting) -> None:
        add_event(
            w,
            "summary_sent",
            at,
            {"items_total": 0, "items_with_open_gaps": 0},
            series_id=series.id,
            meeting_id=meeting.id,
            user_id=user.id,
        )

    # X: первая встреча 2026-10-01; три итога в окне 28 суток, четвёртый - 2026-11-05, вне окна.
    start(host_x, datetime(2026, 10, 1, 9, tzinfo=UTC), w.series, m_a)
    for day in (1, 10, 20):
        sent(host_x, datetime(2026, 10, day, 10, tzinfo=UTC), w.series, m_a)
    sent(host_x, datetime(2026, 11, 5, 10, tzinfo=UTC), w.series, m_a)
    start(host_x, datetime(2026, 10, 15, 9, tzinfo=UTC), series_b, m_b)  # вторая серия
    # Y: первая встреча 2026-10-02, два итога - мало.
    start(host_y, datetime(2026, 10, 2, 9, tzinfo=UTC), w.series, m_a)
    sent(host_y, datetime(2026, 10, 2, 10, tzinfo=UTC), w.series, m_a)
    sent(host_y, datetime(2026, 10, 10, 10, tzinfo=UTC), w.series, m_a)
    # Z: первая встреча 2026-10-31, окно ещё открыто (до 2026-11-28).
    start(host_z, datetime(2026, 10, 31, 9, tzinfo=UTC), w.series, m_a)

    rows = fetch(client, admin, "2026-10-01", "2026-10-31")
    assert_values(
        product(rows, "host_retention_4w"),
        numerator="1",
        denominator="2",
        pending="1",
        value="0.5000",
        status="ok",
    )
    assert not [r for r in rows if r["scope"] == "series" and r["metric_id"] == "host_retention_4w"]


# AC-14: период без данных


def test_empty_period_is_no_data(client: TestClient, world: World, admin) -> None:
    rows = fetch(client, admin, "2026-11-01", "2026-11-07")
    assert [r["metric_id"] for r in rows] == PRODUCT_ORDER
    for r in rows:
        assert r["scope"] == "product"
        assert r["status"] == "no_data"
        assert r["denominator"] == "0"
        assert r["value"] == ""
        assert r["pending"] == "0"
        if r["metric_id"] == "closure_duration_median":
            assert r["numerator"] == ""
        else:
            assert r["numerator"] == "0"


# AC-15: сроки хранения


@pytest.mark.parametrize(
    ("period_from", "expired_journal", "expired_events"),
    [
        ("2026-11-13", False, False),  # 364 суток: журнал ещё хранится
        ("2026-11-12", True, False),  # 365 суток: журнал уже мог быть удалён
        ("2025-11-13", True, False),  # 729 суток: события ещё хранятся
        ("2025-11-12", True, True),  # 730 суток: события удалены
    ],
)
def test_retention_expiry_by_period_start(
    client: TestClient,
    world: World,
    admin,
    period_from: str,
    expired_journal: bool,
    expired_events: bool,
) -> None:
    now = datetime(2027, 11, 12, 12, 0, tzinfo=UTC)
    rows = fetch(client, admin, period_from, "2027-11-12", now=now)
    journal = {
        "accepted_in_meeting",
        "confirmed_by_link_2wd",
        "reschedules_per_item",
        "disputed_after_accept_2wd",
    }
    events = {
        "items_with_gaps_before_closure",
        "items_without_gaps_at_send",
        "closure_duration_median",
        "meetings_with_closure",
        "host_retention_4w",
    }
    for r in rows:
        if r["metric_id"] in journal:
            expected = "retention_expired" if expired_journal else "no_data"
        elif r["metric_id"] in events:
            expected = "retention_expired" if expired_events else "no_data"
        else:
            expected = "no_data"  # north_star: items, срок свой, не проверяется
        assert r["status"] == expected, r["metric_id"]
        if expected == "retention_expired":
            assert (r["numerator"], r["denominator"], r["value"], r["pending"]) == ("",) * 4
            assert r["unit"] != ""


# AC-16: доступ и параметры


def test_without_token_is_unauthorized(client: TestClient, admin) -> None:
    resp = client.get(URL, params={"from": "2026-11-01", "to": "2026-11-07"})
    assert resp.status_code == 401
    assert resp.json()["code"] == "UNAUTHORIZED"


def test_wrong_token_is_unauthorized(client: TestClient, admin) -> None:
    resp = client.get(
        URL, headers={"X-Admin-Token": "z" * 32}, params={"from": "2026-11-01", "to": "2026-11-07"}
    )
    assert resp.json()["code"] == "UNAUTHORIZED"


def test_host_session_is_unauthorized(client: TestClient, world: World, admin) -> None:
    login_as(client, world.user)
    resp = client.get(URL, params={"from": "2026-11-01", "to": "2026-11-07"})
    assert resp.status_code == 401
    assert resp.json()["code"] == "UNAUTHORIZED"


def test_empty_admin_token_is_unauthorized(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_TOKEN", "")
    get_settings.cache_clear()
    resp = client.get(
        URL, headers={"X-Admin-Token": TOKEN}, params={"from": "2026-11-01", "to": "2026-11-07"}
    )
    assert resp.status_code == 401
    assert resp.json()["code"] == "UNAUTHORIZED"


@pytest.mark.parametrize(
    "params",
    [
        {"to": "2026-11-07"},
        {"from": "2026-11-01"},
        {"from": "01.11.2026", "to": "2026-11-07"},
        {"from": "2026-11-08", "to": "2026-11-07"},
    ],
)
def test_bad_period_is_validation_error(client: TestClient, admin, params: dict) -> None:
    resp = client.get(URL, headers=admin, params=params)
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"
    assert "text/csv" not in resp.headers["content-type"]


def test_same_day_period_is_valid(client: TestClient, admin) -> None:
    assert call(client, admin, "2026-11-01", "2026-11-01").status_code == 200


# AC-17: повторяемость и число запросов


def test_repeated_calls_are_byte_identical(client: TestClient, world: World, admin) -> None:
    w = world
    add_event(
        w,
        "summary_sent",
        datetime(2026, 11, 2, 12, tzinfo=UTC),
        {"items_total": 3, "items_with_open_gaps": 1},
        series_id=w.series.id,
        meeting_id=w.meeting.id,
        user_id=w.user.id,
    )
    first = call(client, admin, "2026-11-02", "2026-11-02").content
    second = call(client, admin, "2026-11-02", "2026-11-02").content
    assert first == second


def test_query_count_does_not_grow_with_series(client: TestClient, world: World, admin) -> None:
    w = world

    def run() -> None:
        resp = call(client, admin, "2026-11-02", "2026-11-02")
        assert resp.status_code == 200

    def add_series_with_data(title: str) -> None:
        s = make_series(w.db, w.user, title=title)
        m = make_meeting(w.db, s, planned_start=datetime(2026, 11, 2, 9, tzinfo=UTC))
        add_event(
            w,
            "summary_sent",
            datetime(2026, 11, 2, 12, tzinfo=UTC),
            {"items_total": 2, "items_with_open_gaps": 1},
            series_id=s.id,
            meeting_id=m.id,
            user_id=w.user.id,
        )

    add_event(
        w,
        "summary_sent",
        datetime(2026, 11, 2, 12, tzinfo=UTC),
        {"items_total": 2, "items_with_open_gaps": 1},
        series_id=w.series.id,
        meeting_id=w.meeting.id,
        user_id=w.user.id,
    )
    with freeze_time(NOW):
        one = counted_queries(w.db, run)
        for i in range(4):
            add_series_with_data(f"extra-{i}")
        five = counted_queries(w.db, run)
    assert one == five
    assert one > 0


# ---- Метрики на items и журнале (№1, №4, №5, №9, №10) ----


def msk(day: int, hour: int, month: int = 11) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=MOSCOW)


def journal(
    w: World,
    item: Item,
    action: ItemAction,
    at: datetime,
    data: dict | None = None,
    *,
    actor: ActorType = ActorType.HOST,
) -> ItemEvent:
    return make_event(w.db, item, action=action, created_at=at, actor_type=actor, data=data or {})


def sent(w: World, item: Item, at: datetime, status: str) -> ItemEvent:
    """Строка SENT в боевом формате: version и status (items/service.py::_journal)."""
    return journal(w, item, ItemAction.SENT, at, {"version": 1, "status": status})


def answer_link(w: World, item: Item, at: datetime, answer: str) -> AnalyticsEvent:
    return add_event(
        w,
        "link_answered",
        at,
        {"answer": answer},
        series_id=w.series.id,
        meeting_id=w.meeting.id,
        item_id=item.id,
    )


def set_meeting(w: World, started: datetime, summary_sent_at: datetime | None) -> None:
    w.meeting.started_at = started
    w.meeting.summary_sent_at = summary_sent_at
    w.db.flush()


# AC-6: North Star - тот же расчёт, что на странице серии


def test_north_star_matches_series_page_counts(client: TestClient, world: World, admin) -> None:
    w = world
    w.item(due_date=date(2026, 11, 10), status=ItemStatus.DONE, done_at=msk(10, 12))  # а
    w.item(due_date=date(2026, 11, 10), status=ItemStatus.DONE, done_at=msk(11, 10))  # б
    w.item(due_date=date(2026, 11, 10), status=ItemStatus.ACCEPTED)  # в
    w.item(due_date=date(2026, 11, 10), status=ItemStatus.CANCELLED, cancelled_at=msk(9, 10))  # г
    w.item(due_date=date(2026, 11, 10), status=ItemStatus.DRAFT)  # д
    w.item(due_date=date(2026, 11, 12), status=ItemStatus.ACCEPTED)  # е
    w.item(due_date=date(2026, 11, 13), status=ItemStatus.DONE, done_at=msk(11, 10))  # ж
    w.item(due_date=None, status=ItemStatus.ACCEPTED)  # з
    rows = fetch(client, admin, "2026-11-10", "2026-11-13")
    assert_values(
        product(rows, "north_star_on_time"),
        numerator="1",
        denominator="3",
        value="0.3333",
        pending="2",
        status="ok",
    )
    assert_values(
        series_row(rows, "north_star_on_time", w.series.id),
        numerator="1",
        denominator="3",
        value="0.3333",
        pending="2",
        status="ok",
    )
    # Тот же расчёт, что у страницы серии (FR-44) за тот же день срока.
    assert on_time_counts(
        w.db,
        w.series.id,
        w.series.timezone,
        due_from=date(2026, 11, 10),
        due_to=date(2026, 11, 10),
        assignee_person_id=None,
    ) == (1, 3)


# AC-8: «Принято на встрече» и «Оспорено» берут отметку на момент рассылки


def test_accepted_and_disputed_use_marks_at_send(client: TestClient, world: World, admin) -> None:
    w = world
    sent_at = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    set_meeting(w, datetime(2026, 11, 2, 9, 5, tzinfo=UTC), sent_at)
    ivan = w.person
    anna = make_person(w.db, w.user, w.org, full_name="Анна Смирнова")
    pyotr = make_person(w.db, w.user, w.org, full_name="Пётр Сидоров")
    make_participant(w.db, w.meeting, ivan)
    make_participant(w.db, w.meeting, anna)
    make_participant(w.db, w.meeting, pyotr, present=False)
    created = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)
    # А: Иван согласовал, во вторник ответил «Это не моё», в среду пункт переназначен на Анну.
    a = w.item(
        created_at=created,
        assignee_person_id=anna.id,
        status=ItemStatus.PENDING,
        sent_at=sent_at,
    )
    sent(w, a, sent_at, "accepted")
    answer_link(w, a, datetime(2026, 11, 3, 10, 0, tzinfo=UTC), "decline")
    journal(
        w,
        a,
        ItemAction.REASSIGNED,
        datetime(2026, 11, 4, 10, 0, tzinfo=UTC),
        {"status_from": "pending", "status_to": "pending", "assignee_from": str(ivan.id)},
    )
    b = w.item(created_at=created, assignee_person_id=anna.id, status=ItemStatus.PENDING)
    sent(w, b, sent_at, "pending")
    c = w.item(created_at=created, assignee_person_id=pyotr.id, status=ItemStatus.PENDING)
    sent(w, c, sent_at, "pending")
    w.item(created_at=created, assignee_person_id=None, status=ItemStatus.PENDING)  # Г
    rows = fetch(
        client, admin, "2026-11-02", "2026-11-02", now=datetime(2026, 11, 5, 12, tzinfo=UTC)
    )
    assert_values(
        product(rows, "accepted_in_meeting"), numerator="1", denominator="2", value="0.5000"
    )
    assert_values(
        product(rows, "disputed_after_accept_2wd"),
        numerator="1",
        denominator="1",
        value="1.0000",
        pending="0",
        status="ok",
    )
    early = fetch(
        client, admin, "2026-11-02", "2026-11-02", now=datetime(2026, 11, 3, 12, tzinfo=UTC)
    )
    assert_values(
        product(early, "disputed_after_accept_2wd"),
        denominator="0",
        pending="1",
        value="",
        status="observation_incomplete",
    )


# AC-9: «Подтверждено по ссылке за 2 рабочих дня»: окно и пустой знаменатель


def test_confirmed_by_link_window_and_empty_denominator(
    client: TestClient, world: World, admin
) -> None:
    w = world
    sent_at = msk(6, 10)  # пятница 2026-11-06, конец окна - вторник 2026-11-10
    items = {
        name: w.item(
            created_at=sent_at - timedelta(hours=1),
            assignee_person_id=w.person.id,
            status=ItemStatus.PENDING,
        )
        for name in ("p1", "p2", "p3", "p4")
    }
    for item in items.values():
        sent(w, item, sent_at, "pending")
    answer_link(w, items["p1"], msk(10, 23), "accept")  # во вторник вечером - в окне
    answer_link(w, items["p2"], msk(11, 12), "reschedule")  # в среду - после окна
    answer_link(w, items["p4"], msk(9, 12), "decline")  # «это не моё» не считается
    w.item(created_at=sent_at, assignee_person_id=None, status=ItemStatus.PENDING)  # П5
    # П6: согласован на встрече (accepted), в «по ссылке» не входит.
    p6 = w.item(created_at=sent_at, assignee_person_id=w.person.id, status=ItemStatus.ACCEPTED)
    sent(w, p6, sent_at, "accepted")

    rows = fetch(client, admin, "2026-11-06", "2026-11-06", now=msk(11, 12))
    assert_values(
        product(rows, "confirmed_by_link_2wd"),
        numerator="1",
        denominator="4",
        value="0.2500",
        pending="0",
        status="ok",
    )
    rows = fetch(client, admin, "2026-11-06", "2026-11-06", now=msk(10, 12))
    assert_values(
        product(rows, "confirmed_by_link_2wd"),
        numerator="0",
        denominator="0",
        value="",
        pending="4",
        status="observation_incomplete",
    )


def test_saturday_send_closes_window_on_tuesday(client: TestClient, world: World, admin) -> None:
    w = world
    sent_at = msk(7, 10)  # суббота: окно - понедельник и вторник
    item = w.item(
        created_at=sent_at - timedelta(hours=1),
        assignee_person_id=w.person.id,
        status=ItemStatus.PENDING,
    )
    sent(w, item, sent_at, "pending")
    answer_link(w, item, msk(10, 12), "accept")
    rows = fetch(client, admin, "2026-11-07", "2026-11-07", now=msk(10, 12))
    assert_values(product(rows, "confirmed_by_link_2wd"), denominator="0", pending="1")
    rows = fetch(client, admin, "2026-11-07", "2026-11-07", now=msk(11, 12))
    assert_values(
        product(rows, "confirmed_by_link_2wd"), numerator="1", denominator="1", value="1.0000"
    )


# AC-13: переносов на пункт


def test_reschedules_per_item_counts_changes_in_30_days(
    client: TestClient, world: World, admin
) -> None:
    w = world
    sent_at = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
    x3_edit = datetime(2026, 9, 30, 9, 0, tzinfo=UTC)
    x1 = w.item(created_at=sent_at, assignee_person_id=w.person.id, status=ItemStatus.ACCEPTED)
    x2 = w.item(created_at=sent_at, assignee_person_id=w.person.id, status=ItemStatus.ACCEPTED)
    x3 = w.item(created_at=sent_at, assignee_person_id=w.person.id, status=ItemStatus.DRAFT)
    x4 = w.item(created_at=sent_at, assignee_person_id=w.person.id, status=ItemStatus.ACCEPTED)
    # Х3: правка срока до отправки (data.status=draft) стоит раньше строки SENT по id.
    journal(w, x3, ItemAction.UPDATED, x3_edit, {"status": "draft", "fields": ["due_date"]})
    for item in (x1, x2, x3, x4):
        sent(w, item, sent_at, "accepted")
    journal(w, x1, ItemAction.RESCHEDULED, datetime(2026, 10, 2, 9, 0, tzinfo=UTC))
    journal(w, x1, ItemAction.RESCHEDULED, datetime(2026, 10, 3, 9, 0, tzinfo=UTC))
    journal(
        w,
        x1,
        ItemAction.UPDATED,
        datetime(2026, 10, 4, 9, 0, tzinfo=UTC),
        {"status": "accepted", "fields": ["due_date"]},
    )
    journal(
        w,
        x2,
        ItemAction.UPDATED,
        datetime(2026, 10, 2, 9, 0, tzinfo=UTC),
        {"status": "accepted", "fields": ["what"]},
    )
    # Х4: смена срока на 31-е сутки после отправки - мимо окна в 30 суток.
    journal(w, x4, ItemAction.RESCHEDULED, datetime(2026, 11, 1, 10, 0, tzinfo=UTC))
    # Х5: отправлен 2 ноября, окно ещё открыто на 12 ноября.
    x5 = w.item(
        created_at=datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
        assignee_person_id=w.person.id,
        status=ItemStatus.ACCEPTED,
    )
    sent(w, x5, datetime(2026, 11, 2, 10, 0, tzinfo=UTC), "accepted")

    now = datetime(2026, 11, 12, 12, 0, tzinfo=UTC)
    rows = fetch(client, admin, "2026-10-01", "2026-10-01", now=now)
    assert_values(
        product(rows, "reschedules_per_item"),
        numerator="3",
        denominator="4",
        value="0.7500",
        unit="per_item",
        pending="0",
        status="ok",
    )
    open_rows = fetch(client, admin, "2026-11-02", "2026-11-02", now=now)
    assert_values(
        product(open_rows, "reschedules_per_item"),
        denominator="0",
        pending="1",
        value="",
        status="observation_incomplete",
    )


# AC-15 для №1: срок хранения items не ограничивает расчёт, журнальные метрики - ограничивают


def test_north_star_is_not_limited_by_journal_retention(
    client: TestClient, world: World, admin
) -> None:
    w = world
    w.item(
        due_date=date(2025, 11, 20),
        status=ItemStatus.DONE,
        done_at=datetime(2025, 11, 19, 12, tzinfo=MOSCOW),
    )
    now = datetime(2027, 11, 12, 12, 0, tzinfo=UTC)
    rows = fetch(client, admin, "2025-11-12", "2025-11-20", now=now)
    assert_values(product(rows, "north_star_on_time"), numerator="1", denominator="1", status="ok")
    assert_values(product(rows, "accepted_in_meeting"), status="retention_expired")


# ---- Сквозные тесты через настоящие вызовы API (№4, №5, №9, №10) ----

REAL_CLOCK_DAYS_TO_METRICS = 40


@dataclass
class Live:
    w: World
    ivan: Any
    anna: Any
    absent: Any
    pending: Item
    agreed: Item
    unassigned: Item
    moved: Item
    started: datetime


def live_meeting(client: TestClient, w: World) -> Live:
    """Встреча закрывается «сейчас» по часам БД; пункты разосланы через API (POST send)."""
    login_as(client, w.user)
    start = datetime.now(UTC) + timedelta(minutes=30)
    make_closing(w, start=start)
    started = start - timedelta(minutes=30)
    ivan = w.person
    ivan.full_name = "Иван Петров"
    anna = add_participant(w, "Анна Смирнова")
    make_participant(w.db, w.meeting, ivan)
    absent = make_person(w.db, w.user, w.org, full_name="Пётр Сидоров")
    add_series_member(w, absent, present=False)
    due = started.astimezone(MOSCOW).date() + timedelta(days=5)
    live = Live(
        w=w,
        ivan=ivan,
        anna=anna,
        absent=absent,
        pending=draft(w, ivan, due, what="Выгрузка отчёта по оттоку"),
        agreed=draft(w, anna, due, agreed=True, what="Согласовать договор"),
        unassigned=draft(w, None, None, what="Найти подрядчика"),
        moved=draft(w, ivan, due, what="Перенести созвон с подрядчиком"),
        started=started,
    )
    w.db.flush()
    send(client, w)
    return live


def answer(client: TestClient, w: World, person: Any, item: Item, action: str, body=None):
    """Ответ исполнителя по ссылке из письма (как в test_fr_31_link_actions.py)."""
    token = token_of(w.db, person, w.meeting)
    csrf = client.get(f"/api/v1/p/{token}").json()["csrf_token"]
    return client.post(
        f"/api/v1/p/{token}/items/{item.id}/{action}",
        json=body,
        headers={"X-CSRF-Token": csrf},
    )


def host_act(client: TestClient, w: World, item: Item, action: str, **body):
    w.db.refresh(item)
    return act(client, item, action, **body)


def live_rows(client: TestClient, admin, live: Live) -> list[dict[str, str]]:
    day = live.started.astimezone(MOSCOW).date()
    return fetch(
        client, admin, day, day, now=live.started + timedelta(days=REAL_CLOCK_DAYS_TO_METRICS)
    )


def journal_rows(w: World, item: Item, *actions: ItemAction) -> list[ItemEvent]:
    stmt = (
        select(ItemEvent)
        .where(ItemEvent.item_id == item.id, ItemEvent.action.in_(actions))
        .order_by(ItemEvent.id)
    )
    return list(w.db.scalars(stmt))


def test_sent_row_has_production_format(client: TestClient, world: World) -> None:
    live = live_meeting(client, world)
    pending = journal_rows(world, live.pending, ItemAction.SENT)
    agreed = journal_rows(world, live.agreed, ItemAction.SENT)
    assert len(pending) == 1 and len(agreed) == 1
    assert set(pending[0].data) == {"version", "status"}
    assert pending[0].data["status"] == "pending"
    assert isinstance(pending[0].data["version"], int)
    assert agreed[0].data["status"] == "accepted"


def test_reassign_writes_assignee_from_as_text(client: TestClient, world: World) -> None:
    live = live_meeting(client, world)
    resp = host_act(client, world, live.pending, "reassign", assignee_person_id=str(live.absent.id))
    assert resp.status_code == 200, resp.text
    resp = host_act(
        client, world, live.unassigned, "reassign", assignee_person_id=str(live.absent.id)
    )
    assert resp.status_code == 200, resp.text
    (from_ivan,) = journal_rows(world, live.pending, ItemAction.REASSIGNED)
    assert from_ivan.data["assignee_from"] == str(live.ivan.id)
    (from_nobody,) = journal_rows(world, live.unassigned, ItemAction.REASSIGNED)
    assert from_nobody.data["assignee_from"] == "None"


def test_journal_metrics_follow_api_actions(client: TestClient, world: World, admin) -> None:
    live = live_meeting(client, world)
    w = world
    # Иван принимает пункт по ссылке; затем ведущий переназначает его на отсутствующего.
    assert answer(client, w, live.ivan, live.pending, "accept").status_code == 200
    assert answer(client, w, live.anna, live.agreed, "decline").status_code == 200
    assert (
        host_act(
            client, w, live.pending, "reassign", assignee_person_id=str(live.absent.id)
        ).status_code
        == 200
    )

    rows = live_rows(client, admin, live)
    # №4: исполнитель на момент рассылки - Иван (из REASSIGNED), он присутствовал.
    # Знаменатель: pending (Иван), agreed (Анна), moved (Иван); числитель: agreed.
    assert_values(
        product(rows, "accepted_in_meeting"), numerator="1", denominator="3", value="0.3333"
    )
    # №5: pending по ссылке и moved; ответил на pending принятием.
    assert_values(
        product(rows, "confirmed_by_link_2wd"), numerator="1", denominator="2", value="0.5000"
    )
    # №10: agreed был согласован на встрече; Анна ответила «Это не моё».
    assert_values(
        product(rows, "disputed_after_accept_2wd"),
        numerator="1",
        denominator="1",
        value="1.0000",
    )
    # №9: без смен срока; четыре отправленных пункта.
    assert_values(
        product(rows, "reschedules_per_item"), numerator="0", denominator="4", value="0.0000"
    )
    assert_values(series_row(rows, "accepted_in_meeting", w.series.id), denominator="3")


def test_reschedules_match_reschedule_count_through_api(
    client: TestClient, world: World, admin
) -> None:
    live = live_meeting(client, world)
    w = world
    m = live.moved
    base = live.started.astimezone(MOSCOW).date()
    # Три смены срока тремя путями: «Перенести» ведущего, правка срока карточкой, ответ по ссылке.
    assert (
        host_act(
            client, w, m, "reschedule", due_date=(base + timedelta(10)).isoformat()
        ).status_code
        == 200
    )
    w.db.refresh(m)
    patched = client.patch(
        f"/api/v1/items/{m.id}",
        json={"due_date": (base + timedelta(12)).isoformat()},
        headers={"If-Match": str(m.version)},
    )
    assert patched.status_code == 200, patched.text
    assert (
        answer(
            client, w, live.ivan, m, "reschedule", {"due_date": (base + timedelta(14)).isoformat()}
        ).status_code
        == 200
    )
    w.db.refresh(m)
    assert m.reschedule_count == 3

    sent_id = journal_rows(w, m, ItemAction.SENT)[0].id
    counted = [
        e
        for e in journal_rows(w, m, ItemAction.RESCHEDULED, ItemAction.UPDATED)
        if e.id > sent_id
        and (e.action == ItemAction.RESCHEDULED or "due_date" in e.data.get("fields", []))
    ]
    assert len(counted) == m.reschedule_count == 3

    rows = live_rows(client, admin, live)
    assert_values(
        product(rows, "reschedules_per_item"), numerator="3", denominator="4", value="0.7500"
    )
    assert_values(series_row(rows, "reschedules_per_item", w.series.id), numerator="3")
