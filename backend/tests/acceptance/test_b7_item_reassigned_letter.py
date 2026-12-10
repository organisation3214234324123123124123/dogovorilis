# ruff: noqa: F811
# ruff: noqa: E501  (эталонные письма AC-7 сверяются дословно, их строки не переносим)
"""Б-7: письмо «Пункт больше не на вас» (FR-43): содержание по payload, слияние писем одного
получателя, заголовки письма и неизменность остальных типов писем (AC-1…AC-7)."""

import re
import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from app.modules.items.models import Item, ItemStatus
from app.modules.notifications import content
from app.modules.notifications.models import NotificationType
from app.modules.notifications.render import render
from tests.acceptance.helpers import act, frozen
from tests.acceptance.helpers_mailing import mailbox  # noqa: F401
from tests.factories import World, add_member, make_person, notifications_for

pytestmark = pytest.mark.fr("FR-43")

NOW = "2026-10-15 09:00:00+00:00"
NOW_AT = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
DUE = date(2026, 10, 30)
MEETING_START = datetime(2026, 11, 12, 10, 0, tzinfo=UTC)  # 12.11.2026, 13:00 по Москве
SERIES = "Планёрка"
WHAT = "Согласовать договор с юристами"
OTHER_WHAT = "Подготовить отчёт для совета"
NEW_NAME = "Новиков Новый"
TOKEN = "T" * 43
LEAD = "Пункт больше не на вас."
WHAT_LINE = f"Пункт: {WHAT}"
MEETING_LINE = f"Встреча: «{SERIES}», 12.11.2026"
PAYLOAD = {
    "what": WHAT,
    "series_title": SERIES,
    "timezone": "Europe/Moscow",
    "meeting_start": "2026-11-12T10:00:00+00:00",
}
# Слова и сведения, которых в письме ITEM_REASSIGNED быть не должно (AC-1, AC-2).
FORBIDDEN = ("срока нет", "30.10", "срок", "/p/", "token", "Открыть страницу", "Принимаю")


def tokens_free(*texts: str) -> None:
    for text in texts:
        for word in FORBIDDEN:
            assert word.lower() not in text.lower(), f"в письме есть {word!r}"


def lines_of(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


# --- AC-1, AC-2: содержание по payload ---


def test_ac1_letter_has_lead_item_series_and_meeting_date() -> None:
    got = render([(NotificationType.ITEM_REASSIGNED, PAYLOAD)], lambda _id: TOKEN)
    assert got.subject == f"Пункт больше не на вас: {WHAT}"
    assert got.text == "\n".join([LEAD, WHAT_LINE, MEETING_LINE])
    for line in (LEAD, WHAT_LINE, MEETING_LINE):
        assert f"<p>{line}</p>" in got.html
    tokens_free(got.text, got.html)


def test_ac2_letter_has_no_links_buttons_or_extra_fields() -> None:
    got = render([(NotificationType.ITEM_REASSIGNED, PAYLOAD)], lambda _id: TOKEN)
    assert "<a " not in got.html
    assert set(PAYLOAD) == {"what", "series_title", "timezone", "meeting_start"}


def test_meeting_date_is_taken_in_series_timezone() -> None:
    # 11.11 22:30 UTC - это уже 12.11 в Москве
    late = {**PAYLOAD, "meeting_start": "2026-11-11T22:30:00+00:00"}
    got = render([(NotificationType.ITEM_REASSIGNED, late)], lambda _id: TOKEN)
    assert MEETING_LINE in got.text.splitlines()


def test_old_payload_with_what_only_prints_item_line() -> None:
    got = render([(NotificationType.ITEM_REASSIGNED, {"what": WHAT})], lambda _id: TOKEN)
    assert got.text == f"{LEAD}\n{WHAT_LINE}"
    assert "Встреча" not in got.html
    assert "срока нет" not in got.html


def test_merged_letter_gives_each_item_its_own_lines() -> None:
    second = {**PAYLOAD, "what": OTHER_WHAT, "meeting_start": "2026-11-19T10:00:00+00:00"}
    got = render(
        [(NotificationType.ITEM_REASSIGNED, PAYLOAD), (NotificationType.ITEM_REASSIGNED, second)],
        lambda _id: TOKEN,
    )
    assert got.subject == f"Пункт больше не на вас: {WHAT} и ещё 1"
    lines = lines_of(got.text)
    assert lines.index(WHAT_LINE) + 1 == lines.index(MEETING_LINE)
    second_at = lines.index(f"Пункт: {OTHER_WHAT}")
    assert lines[second_at + 1] == f"Встреча: «{SERIES}», 19.11.2026"
    assert [x for x in lines if x.startswith("Встреча")] == [
        MEETING_LINE,
        f"Встреча: «{SERIES}», 19.11.2026",
    ]


# --- AC-3, AC-4, AC-5, AC-6: сквозной путь переназначение -> отправщик ---


def second_person(world: World):
    person = make_person(world.db, world.user, world.org, full_name=NEW_NAME)
    add_member(world.db, world.series, person)
    return person


def make(world: World, what: str = WHAT, due: date | None = DUE) -> Item:
    return world.item(
        assignee_person_id=world.person.id,
        status=ItemStatus.ACCEPTED,
        due_date=due,
        what=what,
        sent_at=datetime(2026, 10, 10, tzinfo=UTC),
    )


@pytest.fixture
def case(world: World) -> World:
    world.series.title = SERIES
    world.meeting.planned_start = MEETING_START
    add_member(world.db, world.series, world.person)
    world.db.flush()
    return world


def reassign(authed: TestClient, world: World, item: Item, new) -> None:
    with frozen(authed, world.user, NOW):
        resp = act(authed, item, "reassign", assignee_person_id=str(new.id))
    assert resp.status_code == 200, resp.text


def letter_to_previous(mailbox, world: World) -> dict:
    mailbox.run(NOW_AT)
    (letter,) = [x for x in mailbox.to(world.person) if x["subject"].startswith("Пункт больше")]
    return letter


def test_ac1_ac2_reassign_queues_letter_without_links(
    authed: TestClient, case: World, mailbox
) -> None:
    item = make(case)
    reassign(authed, case, item, second_person(case))
    (told,) = notifications_for(case.db, item, NotificationType.ITEM_REASSIGNED)
    assert set(told.payload or {}) == {"what", "series_title", "timezone", "meeting_start"}
    assert datetime.fromisoformat(told.payload["meeting_start"]) == MEETING_START
    letter = letter_to_previous(mailbox, case)
    assert letter["subject"] == f"Пункт больше не на вас: {WHAT}"
    assert lines_of(letter["text"]) == [LEAD, WHAT_LINE, MEETING_LINE]
    tokens_free(letter["subject"], letter["text"], letter["html"])


def test_ac3_new_assignee_is_not_named(authed: TestClient, case: World, mailbox) -> None:
    item = make(case)
    reassign(authed, case, item, second_person(case))
    (told,) = notifications_for(case.db, item, NotificationType.ITEM_REASSIGNED)
    assert "Новиков" not in str(told.payload)
    letter = letter_to_previous(mailbox, case)
    assert NEW_NAME not in letter["subject"] + letter["text"] + letter["html"]
    assert "Новиков" not in letter["subject"] + letter["text"] + letter["html"]


def test_ac4_item_without_due_date_gives_the_same_letter(
    authed: TestClient, case: World, mailbox
) -> None:
    item = make(case, due=None)
    reassign(authed, case, item, second_person(case))
    letter = letter_to_previous(mailbox, case)
    assert lines_of(letter["text"]) == [LEAD, WHAT_LINE, MEETING_LINE]
    assert "срока нет" not in letter["text"]


def test_ac5_two_items_of_one_host_merge_into_one_letter(
    authed: TestClient, case: World, mailbox
) -> None:
    first = make(case, what=WHAT)
    second = make(case, what=OTHER_WHAT)
    new = second_person(case)
    reassign(authed, case, first, new)
    reassign(authed, case, second, new)
    letter = letter_to_previous(mailbox, case)
    assert re.fullmatch(
        rf"Пункт больше не на вас: (?:{WHAT}|{OTHER_WHAT}) и ещё 1", letter["subject"]
    )
    lines = lines_of(letter["text"])
    assert lines.count(MEETING_LINE) == 2
    for what in (WHAT, OTHER_WHAT):
        assert lines[lines.index(f"Пункт: {what}") + 1] == MEETING_LINE


def test_ac6_letter_headers_and_both_parts(authed: TestClient, case: World, mailbox) -> None:
    from app.core.config import get_settings

    item = make(case)
    reassign(authed, case, item, second_person(case))
    letter = letter_to_previous(mailbox, case)
    message = letter["message"]
    sender = message["From"].addresses[0]
    assert sender.display_name == f"{case.user.full_name} через Договорились"
    assert sender.addr_spec == get_settings().mail_from
    assert message["Reply-To"].addresses[0].addr_spec == case.user.email
    assert message.get_content_type() == "multipart/alternative"
    assert LEAD in letter["text"] and LEAD in letter["html"]


# --- AC-7: остальные типы писем собираются так же, как до Б-7 ---

IID = uuid.UUID("11111111-1111-1111-1111-111111111111")
IID2 = uuid.UUID("22222222-2222-2222-2222-222222222222")
META = {
    "series_title": SERIES,
    "host_name": "Ведущий",
    "timezone": "Europe/Moscow",
    "meeting_start": "2026-11-12T10:00:00+00:00",
}


def _entry(what: str, due: str | None, status: str, who: str | None, item_id=IID) -> dict:
    return {
        "id": str(item_id),
        "what": what,
        "due_date": due,
        "done_criteria": None,
        "assignee_name": who,
        "status": status,
    }


def golden_cases() -> dict[str, tuple[NotificationType, dict]]:
    one = _entry("Согласовать договор", "2026-11-20", "pending", "Иван Петров")
    two = _entry("Подготовить отчёт", None, "accepted", "Анна Смирнова", IID2)
    return {
        "SUMMARY": (
            NotificationType.SUMMARY,
            {
                **META,
                "items": [{**one, "mine": True}, {**two, "mine": False}],
                "link_id": "lk-1",
                "buttons": content.buttons(
                    ("accept", "reschedule", "decline"), NotificationType.SUMMARY, IID
                )
                + content.buttons(("reschedule", "decline"), NotificationType.SUMMARY, IID2),
            },
        ),
        "SUMMARY_EMPTY": (NotificationType.SUMMARY, {**META, "items": [], "no_items": True}),
        "CONFIRM_REQUEST": (
            NotificationType.CONFIRM_REQUEST,
            {
                **META,
                "item": {**one, "assignee_name": None},
                "link_id": "lk-1",
                "buttons": content.buttons(
                    content.CONFIRM_ACTIONS, NotificationType.CONFIRM_REQUEST, IID
                ),
            },
        ),
        "CONFIRM_REPEAT": (
            NotificationType.CONFIRM_REPEAT,
            {
                **META,
                "items": [{**one, "assignee_name": None}, {**two, "assignee_name": None}],
                "link_id": "lk-1",
                "buttons": content.buttons(
                    content.CONFIRM_ACTIONS, NotificationType.CONFIRM_REPEAT, IID
                )
                + content.buttons(content.CONFIRM_ACTIONS, NotificationType.CONFIRM_REPEAT, IID2),
            },
        ),
        "DUE_TOMORROW": (
            NotificationType.DUE_TOMORROW,
            {
                **META,
                "item": {**one, "status": "accepted"},
                "link_id": "lk-1",
                "buttons": content.buttons(
                    ("done", "reschedule"), NotificationType.DUE_TOMORROW, IID
                ),
            },
        ),
        "ITEM_CHANGED": (
            NotificationType.ITEM_CHANGED,
            {
                "item_id": str(IID),
                "meeting_id": str(uuid.UUID("33333333-3333-3333-3333-333333333333")),
                "what": "Согласовать договор",
                "changes": {
                    "due_date": {"from": "2026-11-20", "to": "2026-11-27"},
                    "status": {"from": "pending", "to": "accepted"},
                },
                "buttons": content.open_buttons(IID, NotificationType.ITEM_CHANGED),
                "link_id": "lk-1",
            },
        ),
        "HOST_RESPONSE": (
            NotificationType.HOST_RESPONSE,
            {
                "kind": "reschedule",
                "person_name": "Иван Петров",
                "series_title": SERIES,
                "item": {**one, "assignee_name": None},
                "due_date": "2026-11-27",
                "comment": "Не успею до пятницы",
                "card_url": f"http://app.test/items/{IID}",
            },
        ),
        "PASSWORD_RESET": (
            NotificationType.PASSWORD_RESET,
            {"url": "http://app.test/reset/abc"},
        ),
    }


# Вывод render() до Б-7 (HEAD c7f9f03): тема, text/plain, HTML.
GOLDEN: dict[str, tuple[str, str, str]] = {
    "SUMMARY": (
        "Итоги встречи «Планёрка»",
        "Итоги встречи «Планёрка». Ведущий: Ведущий.\n→ Согласовать договор — Иван Петров, 20.11.2026\nПодготовить отчёт — Анна Смирнова, срока нет\nПринимаю — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=accept&item=11111111-1111-1111-1111-111111111111&n=SUMMARY\nНужен другой срок — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&item=11111111-1111-1111-1111-111111111111&n=SUMMARY\nЭто не моё — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&item=11111111-1111-1111-1111-111111111111&n=SUMMARY\nНужен другой срок — Подготовить отчёт: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&item=22222222-2222-2222-2222-222222222222&n=SUMMARY\nЭто не моё — Подготовить отчёт: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&item=22222222-2222-2222-2222-222222222222&n=SUMMARY",
        '<html><body><p>Итоги встречи «Планёрка». Ведущий: Ведущий.</p><p>→ Согласовать договор — Иван Петров, 20.11.2026</p><p>Подготовить отчёт — Анна Смирнова, срока нет</p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=accept&amp;item=11111111-1111-1111-1111-111111111111&amp;n=SUMMARY">Принимаю — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&amp;item=11111111-1111-1111-1111-111111111111&amp;n=SUMMARY">Нужен другой срок — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&amp;item=11111111-1111-1111-1111-111111111111&amp;n=SUMMARY">Это не моё — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&amp;item=22222222-2222-2222-2222-222222222222&amp;n=SUMMARY">Нужен другой срок — Подготовить отчёт</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&amp;item=22222222-2222-2222-2222-222222222222&amp;n=SUMMARY">Это не моё — Подготовить отчёт</a></p></body></html>',
    ),
    "SUMMARY_EMPTY": (
        "Итоги встречи «Планёрка»",
        "Итоги встречи «Планёрка». Ведущий: Ведущий.\nПо итогам встречи решений не зафиксировано.",
        "<html><body><p>Итоги встречи «Планёрка». Ведущий: Ведущий.</p><p>По итогам встречи решений не зафиксировано.</p></body></html>",
    ),
    "CONFIRM_REQUEST": (
        "Подтвердите договорённость: Согласовать договор",
        "Ведущий просит подтвердить договорённость.\nСогласовать договор — 20.11.2026\nПринимаю — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=accept&item=11111111-1111-1111-1111-111111111111&n=CONFIRM_REQUEST\nНужен другой срок — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&item=11111111-1111-1111-1111-111111111111&n=CONFIRM_REQUEST\nЭто не моё — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&item=11111111-1111-1111-1111-111111111111&n=CONFIRM_REQUEST",
        '<html><body><p>Ведущий просит подтвердить договорённость.</p><p>Согласовать договор — 20.11.2026</p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=accept&amp;item=11111111-1111-1111-1111-111111111111&amp;n=CONFIRM_REQUEST">Принимаю — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&amp;item=11111111-1111-1111-1111-111111111111&amp;n=CONFIRM_REQUEST">Нужен другой срок — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&amp;item=11111111-1111-1111-1111-111111111111&amp;n=CONFIRM_REQUEST">Это не моё — Согласовать договор</a></p></body></html>',
    ),
    "CONFIRM_REPEAT": (
        "Напоминание: подтвердите договорённости",
        "Вы ещё не подтвердили договорённости со встречи.\nСогласовать договор — 20.11.2026\nПодготовить отчёт — срока нет\nПринимаю — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=accept&item=11111111-1111-1111-1111-111111111111&n=CONFIRM_REPEAT\nНужен другой срок — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&item=11111111-1111-1111-1111-111111111111&n=CONFIRM_REPEAT\nЭто не моё — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&item=11111111-1111-1111-1111-111111111111&n=CONFIRM_REPEAT\nПринимаю — Подготовить отчёт: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=accept&item=22222222-2222-2222-2222-222222222222&n=CONFIRM_REPEAT\nНужен другой срок — Подготовить отчёт: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&item=22222222-2222-2222-2222-222222222222&n=CONFIRM_REPEAT\nЭто не моё — Подготовить отчёт: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&item=22222222-2222-2222-2222-222222222222&n=CONFIRM_REPEAT",
        '<html><body><p>Вы ещё не подтвердили договорённости со встречи.</p><p>Согласовать договор — 20.11.2026</p><p>Подготовить отчёт — срока нет</p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=accept&amp;item=11111111-1111-1111-1111-111111111111&amp;n=CONFIRM_REPEAT">Принимаю — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&amp;item=11111111-1111-1111-1111-111111111111&amp;n=CONFIRM_REPEAT">Нужен другой срок — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&amp;item=11111111-1111-1111-1111-111111111111&amp;n=CONFIRM_REPEAT">Это не моё — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=accept&amp;item=22222222-2222-2222-2222-222222222222&amp;n=CONFIRM_REPEAT">Принимаю — Подготовить отчёт</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&amp;item=22222222-2222-2222-2222-222222222222&amp;n=CONFIRM_REPEAT">Нужен другой срок — Подготовить отчёт</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=decline&amp;item=22222222-2222-2222-2222-222222222222&amp;n=CONFIRM_REPEAT">Это не моё — Подготовить отчёт</a></p></body></html>',
    ),
    "DUE_TOMORROW": (
        "Завтра срок: Согласовать договор",
        "Завтра срок по договорённости.\nСогласовать договор — Иван Петров, 20.11.2026\nСделано — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=done&item=11111111-1111-1111-1111-111111111111&n=DUE_TOMORROW\nНужен другой срок — Согласовать договор: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&item=11111111-1111-1111-1111-111111111111&n=DUE_TOMORROW",
        '<html><body><p>Завтра срок по договорённости.</p><p>Согласовать договор — Иван Петров, 20.11.2026</p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=done&amp;item=11111111-1111-1111-1111-111111111111&amp;n=DUE_TOMORROW">Сделано — Согласовать договор</a></p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?action=reschedule&amp;item=11111111-1111-1111-1111-111111111111&amp;n=DUE_TOMORROW">Нужен другой срок — Согласовать договор</a></p></body></html>',
    ),
    "ITEM_CHANGED": (
        "Изменился пункт: Согласовать договор",
        "Ведущий изменил пункт «Согласовать договор».\nСрок: 20.11.2026 → 27.11.2026\nСтатус: Ждёт подтверждения → В работе\nОткрыть страницу: http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?item=11111111-1111-1111-1111-111111111111&n=ITEM_CHANGED",
        '<html><body><p>Ведущий изменил пункт «Согласовать договор».</p><p>Срок: 20.11.2026 → 27.11.2026</p><p>Статус: Ждёт подтверждения → В работе</p><p><a href="http://app.test/p/TTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT?item=11111111-1111-1111-1111-111111111111&amp;n=ITEM_CHANGED">Открыть страницу</a></p></body></html>',
    ),
    "HOST_RESPONSE": (
        "Иван Петров ответил(а) по пункту «Согласовать договор»",
        "Иван Петров предлагает новый срок 27.11.2026: Согласовать договор.\nКомментарий: Не успею до пятницы\nОткрыть пункт: http://app.test/items/11111111-1111-1111-1111-111111111111",
        "<html><body><p>Иван Петров предлагает новый срок 27.11.2026: Согласовать договор.</p><p>Комментарий: Не успею до пятницы</p><p>Открыть пункт: http://app.test/items/11111111-1111-1111-1111-111111111111</p></body></html>",
    ),
    "PASSWORD_RESET": (
        "Сброс пароля в «Договорились»",
        "Чтобы задать новый пароль, откройте ссылку.\nhttp://app.test/reset/abc",
        "<html><body><p>Чтобы задать новый пароль, откройте ссылку.</p><p>http://app.test/reset/abc</p></body></html>",
    ),
}


@pytest.mark.parametrize("name", sorted(golden_cases()))
def test_ac7_other_letter_types_render_as_before(mailbox, name: str) -> None:
    kind, payload = golden_cases()[name]
    got = render([(kind, payload)], lambda _id: TOKEN)
    assert (got.subject, got.text, got.html) == GOLDEN[name]
