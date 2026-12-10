"""Граница 60 дней от исходного срока и перенос спорного пункта (Б-6, BR-6, FR-31, FR-43).

Сейчас 20.11.2026 12:00 по Москве. Исходный срок пункта 01.12.2026, граница исполнителя 30.01.2027.
AC-13 закрепляют существующие тесты напоминаний: test_fr_31_link_actions.py::
test_decline_keeps_the_reminder_queued и test_disputed_item_still_gets_due_tomorrow_letter.
"""

import hashlib
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import select

from app.modules.items.models import ItemAction, ItemEvent, ItemStatus
from app.modules.notifications.models import NotificationStatus, NotificationType
from tests.acceptance.helpers import act
from tests.acceptance.helpers_items import API
from tests.factories import World, make_access_link, make_notification, notifications_for

pytestmark = pytest.mark.fr("FR-31")

NOW_ISO = "2026-11-20T09:00:00+00:00"
SENT_AT = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)
TOKEN = "b6-link-token-" + "q" * 24
URL = f"{API}/p/{TOKEN}"
HOST_DUE = date(2026, 12, 1)


@pytest.fixture(autouse=True)
def clock():
    with freeze_time(NOW_ISO):
        yield


@pytest.fixture
def link(world: World):
    token_hash = hashlib.sha256(TOKEN.encode()).digest()
    return make_access_link(world.db, world.person, world.meeting, token_hash=token_hash)


def item_of(world: World, *, status=ItemStatus.PENDING, due=HOST_DUE, host=HOST_DUE, **kw):
    return world.item(
        what="Подготовить отчёт",
        assignee_person_id=world.person.id,
        status=status,
        sent_at=SENT_AT,
        due_date=due,
        host_due_date=host,
        **kw,
    )


def refresh(world: World, item):
    world.db.refresh(item)
    return item


def ask(client: TestClient, item, due: date):
    """Исполнитель просит новый срок по ссылке."""
    csrf = client.get(URL).json()["csrf_token"]
    return client.post(
        f"{URL}/items/{item.id}/reschedule",
        json={"due_date": due.isoformat()},
        headers={"X-CSRF-Token": csrf},
    )


def page_item(client: TestClient, item) -> dict:
    (found,) = [i for i in client.get(URL).json()["items"] if i["id"] == str(item.id)]
    return found


def host_reschedule(client: TestClient, world: World, item, due: date):
    refresh(world, item)
    return act(client, item, "reschedule", due_date=due.isoformat())


# AC-1. Серия переносов не двигает границу.
def test_ac1_moved_due_does_not_move_the_limit(client: TestClient, world: World, link) -> None:
    item = item_of(world, status=ItemStatus.ACCEPTED, due=date(2026, 12, 20), reschedule_count=1)
    resp = ask(client, item, date(2027, 1, 31))
    assert resp.status_code == 422
    assert resp.json()["code"] == "DUE_TOO_LATE"
    assert refresh(world, item).due_date == date(2026, 12, 20)


# AC-2. Граница включительная.
def test_ac2_exactly_60_days_from_host_due_is_accepted(
    client: TestClient, world: World, link
) -> None:
    item = item_of(world, status=ItemStatus.ACCEPTED, due=date(2026, 12, 20), reschedule_count=1)
    resp = ask(client, item, date(2027, 1, 30))
    assert resp.status_code == 200
    item = refresh(world, item)
    assert item.status == ItemStatus.ACCEPTED
    assert item.reschedule_count == 2
    assert item.due_date == date(2027, 1, 30)


# AC-3. Граница не зависит от числа переносов.
def test_ac3_limit_holds_after_a_series_of_reschedules(
    client: TestClient, world: World, link
) -> None:
    item = item_of(world)
    for due in (date(2026, 12, 15), date(2027, 1, 10), date(2027, 1, 29)):
        assert ask(client, item, due).status_code == 200
    resp = ask(client, item, date(2027, 1, 31))
    assert resp.status_code == 422
    assert resp.json()["code"] == "DUE_TOO_LATE"
    assert refresh(world, item).host_due_date == HOST_DUE


# AC-4. Перенос ведущим сдвигает исходный срок.
def test_ac4_host_reschedule_moves_the_source_date(authed: TestClient, world: World, link) -> None:
    item = item_of(world)
    assert host_reschedule(authed, world, item, date(2026, 12, 15)).status_code == 200
    assert refresh(world, item).host_due_date == date(2026, 12, 15)
    assert ask(authed, item, date(2027, 2, 13)).status_code == 200
    resp = ask(authed, item, date(2027, 2, 14))
    assert resp.status_code == 422
    assert resp.json()["code"] == "DUE_TOO_LATE"
    assert refresh(world, item).host_due_date == date(2026, 12, 15)


# AC-5. Правка срока ведущим после рассылки сдвигает исходный срок.
def test_ac5_host_edit_after_send_moves_the_source_date(
    authed: TestClient, world: World, link
) -> None:
    item = item_of(world)
    refresh(world, item)
    resp = authed.patch(
        f"{API}/items/{item.id}",
        json={"due_date": "2026-12-15"},
        headers={"If-Match": str(item.version)},
    )
    assert resp.status_code == 200
    assert refresh(world, item).host_due_date == date(2026, 12, 15)
    assert page_item(authed, item)["max_due_date"] == "2027-02-13"


# AC-6. Пункт без срока: первый принятый срок становится исходным.
def test_ac6_item_without_due_gets_host_date_from_first_reschedule(
    client: TestClient, world: World, link
) -> None:
    item = item_of(world, due=None, host=None)
    assert page_item(client, item)["max_due_date"] is None
    assert ask(client, item, date(2026, 12, 10)).status_code == 200
    assert refresh(world, item).host_due_date == date(2026, 12, 10)
    resp = ask(client, item, date(2027, 2, 9))
    assert resp.status_code == 422
    assert resp.json()["code"] == "DUE_TOO_LATE"
    assert page_item(client, item)["max_due_date"] == "2027-02-08"


# AC-7. Нижняя граница сохранена.
def test_ac7_past_date_is_still_due_in_past(client: TestClient, world: World, link) -> None:
    item = item_of(world)
    resp = ask(client, item, date(2026, 11, 19))
    assert resp.status_code == 422
    assert resp.json()["code"] == "DUE_IN_PAST"
    assert refresh(world, item).due_date == HOST_DUE


# AC-8. Запасной вариант для старых строк без host_due_date.
def test_ac8_legacy_row_uses_current_due_and_stores_it(
    client: TestClient, world: World, link
) -> None:
    item = item_of(world, host=None)
    assert ask(client, item, date(2026, 12, 20)).status_code == 200
    item = refresh(world, item)
    assert item.host_due_date == HOST_DUE
    assert item.due_date == date(2026, 12, 20)
    resp = ask(client, item, date(2027, 1, 31))
    assert resp.status_code == 422
    assert resp.json()["code"] == "DUE_TOO_LATE"


# AC-9. Ведущий не ограничен 60 днями.
def test_ac9_host_may_set_any_future_date(authed: TestClient, world: World) -> None:
    item = item_of(world)
    resp = host_reschedule(authed, world, item, date(2027, 2, 28))
    assert resp.status_code == 200
    assert refresh(world, item).due_date == date(2027, 2, 28)


# AC-10. Перенос спорного пункта на сверке.
@pytest.mark.fr("FR-43")
def test_ac10_disputed_item_can_be_rescheduled_by_host(authed: TestClient, world: World) -> None:
    item = item_of(world, status=ItemStatus.DISPUTED)
    before = item.version
    resp = host_reschedule(authed, world, item, date(2026, 12, 15))
    assert resp.status_code == 200
    item = refresh(world, item)
    assert resp.json()["status"] == ItemStatus.DISPUTED
    assert item.status == ItemStatus.DISPUTED
    assert item.due_date == date(2026, 12, 15)
    assert item.reschedule_count == 1
    assert item.version == before + 1
    events = world.db.scalars(
        select(ItemEvent).where(
            ItemEvent.item_id == item.id, ItemEvent.action == ItemAction.RESCHEDULED
        )
    ).all()
    assert len(events) == 1


# AC-11. «Перенести» в списке действий спорного пункта.
@pytest.mark.fr("FR-43")
def test_ac11_disputed_card_offers_reschedule_and_not_done(
    authed: TestClient, world: World
) -> None:
    item = item_of(world, status=ItemStatus.DISPUTED)
    actions = authed.get(f"{API}/items/{item.id}").json()["allowed_actions"]
    assert set(actions) == {"edit", "reschedule", "cancel", "reassign"}


# AC-12. «Сделано» для спорного пункта по-прежнему запрещено.
@pytest.mark.fr("FR-43")
def test_ac12_done_on_disputed_item_is_invalid_transition(authed: TestClient, world: World) -> None:
    item = item_of(world, status=ItemStatus.DISPUTED)
    resp = act(authed, item, "done")
    assert resp.status_code == 409
    assert resp.json()["code"] == "INVALID_TRANSITION"


# AC-13. Напоминание у спорного пункта сохраняется (BR-8).
def test_ac13_decline_keeps_the_due_tomorrow_reminder(
    client: TestClient, world: World, link
) -> None:
    item = item_of(world)
    reminder = make_notification(
        world.db,
        type=NotificationType.DUE_TOMORROW,
        recipient_person_id=world.person.id,
        item_id=item.id,
        status=NotificationStatus.QUEUED,
        scheduled_for=datetime(2026, 11, 30, 6, tzinfo=UTC),
    )
    csrf = client.get(URL).json()["csrf_token"]
    resp = client.post(f"{URL}/items/{item.id}/decline", headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 200
    assert refresh(world, item).status == ItemStatus.DISPUTED
    world.db.refresh(reminder)
    assert reminder.status == NotificationStatus.QUEUED
    assert [n.id for n in notifications_for(world.db, item, NotificationType.DUE_TOMORROW)] == [
        reminder.id
    ]
