# ruff: noqa: F811
"""Б-1: встреча без решений - признак is_empty, подтверждение confirm_empty, письмо с одной
фразой, «Скопировать итог» (FR-28, FR-35, FR-36, BR-5)."""

import pytest
from sqlalchemy import select

from app.models import AccessLink, MeetingParticipant
from app.modules.items.models import Item
from app.modules.live import service as live_service
from app.modules.notifications.models import NotificationStatus
from app.modules.series.models import MeetingStatus
from tests.acceptance.helpers_mailing import (  # noqa: F401
    API,
    DUE_FRIDAY,
    TUESDAY,
    Scenario,
    add_participant,
    draft,
    events,
    frozen,
    host,
    mailbox,
    mails,
    make_closing,
    sc,
    tokens_in,
)
from tests.factories import World, add_member

pytestmark = pytest.mark.fr("FR-28")

EMPTY_PHRASE = "По итогам встречи решений не зафиксировано."
EMPTY_DETAIL = "За встречу не зафиксировано ни одного решения. Подтвердите отправку пустого итога"
FORBIDDEN_IN_EMPTY_LETTER = (
    "срока нет",
    "пункт —",
    "/p/",
    "Принимаю",
    "Нужен другой срок",
    "Это не моё",
    "Открыть страницу",
)


class EmptyMeeting:
    """Закрытие во вторник: три участника, ни одного пункта."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.ivan = world.person
        self.ivan.full_name = "Иван Петров"
        self.anna = add_participant(world, "Анна Смирнова")
        self.oleg = add_participant(world, "Олег Орлов")
        world.db.add(MeetingParticipant(meeting_id=world.meeting.id, person_id=self.ivan.id))
        make_closing(world)
        world.db.flush()


@pytest.fixture
def empty(frozen, world: World) -> EmptyMeeting:
    return EmptyMeeting(world)


@pytest.fixture
def live_calls(monkeypatch) -> list[dict]:
    calls: list[dict] = []
    monkeypatch.setattr(
        live_service, "publish_after_commit", lambda _db, _id, event: calls.append(event)
    )
    return calls


def get_meeting(host, world: World) -> dict:
    resp = host.get(f"{API}/meetings/{world.meeting.id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def send_raw(host, world: World, body: dict):
    return host.post(f"{API}/meetings/{world.meeting.id}/send", json=body)


def links_of_meeting(db, meeting) -> list[AccessLink]:
    return list(db.scalars(select(AccessLink).where(AccessLink.meeting_id == meeting.id)))


# --- AC-1..AC-3: признак is_empty ---


def test_ac1_meeting_without_items_is_empty(host, empty: EmptyMeeting) -> None:
    body = get_meeting(host, empty.world)
    assert body["is_empty"] is True
    assert body["items"] == []
    assert body["open_gaps_count"] == 0


def test_ac2_meeting_with_item_is_not_empty(host, empty: EmptyMeeting) -> None:
    draft(empty.world, empty.anna, DUE_FRIDAY, what="Согласовать договор")
    assert get_meeting(host, empty.world)["is_empty"] is False


def test_ac3_meeting_is_empty_again_after_all_items_deleted(host, empty: EmptyMeeting) -> None:
    item = draft(empty.world, empty.anna, DUE_FRIDAY, what="Согласовать договор")
    empty.world.db.flush()
    resp = host.delete(f"{API}/items/{item.id}", headers={"If-Match": str(item.version)})
    assert resp.status_code == 204, resp.text
    assert get_meeting(host, empty.world)["is_empty"] is True


# --- AC-4, AC-5: отказ без подтверждения и рассылка с подтверждением ---


@pytest.mark.parametrize("status", [MeetingStatus.CLOSING, MeetingStatus.LIVE])
@pytest.mark.parametrize("body", [{}, {"confirm_open_gaps": True}])
def test_ac4_send_without_confirm_empty_is_rejected(
    host, empty: EmptyMeeting, live_calls: list[dict], status: MeetingStatus, body: dict
) -> None:
    meeting = empty.world.meeting
    meeting.status = status
    empty.world.db.flush()
    resp = send_raw(host, empty.world, body)
    assert resp.status_code == 422
    assert resp.json()["code"] == "EMPTY_MEETING"
    assert resp.json()["detail"] == EMPTY_DETAIL
    empty.world.db.refresh(meeting)
    assert meeting.status == status
    assert meeting.summary_sent_at is None
    assert mails(empty.world.db, meeting=meeting) == []
    assert events(empty.world.db, "summary_sent", meeting_id=meeting.id) == []
    assert live_calls == []


def test_ac5_send_with_confirm_empty_queues_one_summary_per_participant(
    host, empty: EmptyMeeting, live_calls: list[dict]
) -> None:
    meeting = empty.world.meeting
    resp = send_raw(host, empty.world, {"confirm_empty": True})
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["already_sent"] is False
    assert result["items_sent"] == 0
    assert result["items_total"] == 0
    assert result["notifications_queued"] == 3
    assert result["status"] == "sent"

    empty.world.db.refresh(meeting)
    assert meeting.status == MeetingStatus.SENT
    assert meeting.summary_sent_at is not None

    summaries = mails(empty.world.db, "SUMMARY", meeting=meeting)
    assert len(summaries) == 3
    assert {m.recipient_person_id for m in summaries} == {
        empty.ivan.id,
        empty.anna.id,
        empty.oleg.id,
    }
    assert {m.dedupe_key for m in summaries} == {
        f"{meeting.id}:SUMMARY:{p.id}" for p in (empty.ivan, empty.anna, empty.oleg)
    }
    assert all(m.status == NotificationStatus.QUEUED for m in summaries)
    assert {m.type for m in mails(empty.world.db, meeting=meeting)} == {"SUMMARY"}
    assert links_of_meeting(empty.world.db, meeting) == []

    (event,) = events(empty.world.db, "summary_sent", meeting_id=meeting.id)
    assert event.props["items_total"] == 0
    assert event.props["items_with_open_gaps"] == 0
    assert event.props["recipients"] == 3

    assert [e["type"] for e in live_calls] == ["meeting.sent"]


# --- AC-6: текст письма ---


def test_ac6_empty_summary_letter_has_only_the_phrase(host, empty: EmptyMeeting, mailbox) -> None:
    send_raw(host, empty.world, {"confirm_empty": True})
    summaries = mails(empty.world.db, "SUMMARY", meeting=empty.world.meeting)
    assert len(summaries) == 3
    for mail in summaries:
        letter = mailbox.letter_for(mail)
        assert letter["subject"] == f"Итоги встречи «{empty.world.series.title}»"
        assert EMPTY_PHRASE in letter["text"]
        assert EMPTY_PHRASE in letter["html"]
        assert f"Итоги встречи «{empty.world.series.title}». Ведущий:" in letter["text"]
        for text in (letter["text"], letter["html"]):
            for forbidden in FORBIDDEN_IN_EMPTY_LETTER:
                assert forbidden not in text, forbidden
        assert tokens_in(mailbox.text_of(letter)) == []


# --- AC-7: идемпотентность ---


@pytest.mark.parametrize("body", [{}, {"confirm_empty": True}])
def test_ac7_repeat_send_of_empty_meeting_is_already_sent(
    host, empty: EmptyMeeting, body: dict
) -> None:
    assert send_raw(host, empty.world, {"confirm_empty": True}).status_code == 200
    before = {m.dedupe_key for m in mails(empty.world.db, meeting=empty.world.meeting)}
    resp = send_raw(host, empty.world, body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["already_sent"] is True
    assert resp.json()["notifications_queued"] == 0
    after = {m.dedupe_key for m in mails(empty.world.db, meeting=empty.world.meeting)}
    assert after == before


# --- AC-8: встреча с решениями не затронута ---


@pytest.mark.parametrize("body", [{}, {"confirm_empty": True}])
def test_ac8_meeting_with_items_ignores_confirm_empty(host, sc: Scenario, body: dict) -> None:
    resp = send_raw(host, sc.world, body)
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["items_total"] == 3
    assert result["items_sent"] == 3
    assert result["already_sent"] is False
    summaries = mails(sc.world.db, "SUMMARY", meeting=sc.world.meeting)
    assert len(summaries) == 3
    assert {m.recipient_person_id for m in summaries} == {sc.ivan.id, sc.anna.id, sc.oleg.id}


# --- AC-9: пункт после пустой рассылки ---


def test_ac9_item_added_after_empty_send_is_pending_without_new_summary(
    host, empty: EmptyMeeting
) -> None:
    add_member(empty.world.db, empty.world.series, empty.oleg)
    assert send_raw(host, empty.world, {"confirm_empty": True}).status_code == 200
    summaries_before = len(mails(empty.world.db, "SUMMARY", meeting=empty.world.meeting))

    resp = host.post(
        f"{API}/meetings/{empty.world.meeting.id}/items",
        json={"raw_text": "Олег подготовит акт к пятнице"},
    )
    assert resp.status_code == 201, resp.text
    empty.world.db.expire_all()
    body = get_meeting(host, empty.world)
    (item,) = body["items"]
    assert body["is_empty"] is False
    assert item["status"] == "pending"
    assert item["sent_at"] is not None
    assert empty.world.db.get(Item, item["id"]).assignee_person_id == empty.oleg.id
    assert len(mails(empty.world.db, "CONFIRM_REQUEST", item_id=item["id"])) == 1
    assert len(mails(empty.world.db, "SUMMARY", meeting=empty.world.meeting)) == summaries_before


# --- «Скопировать итог» (FR-36) ---


def test_summary_text_of_empty_meeting_has_phrase_on_second_line(host, empty: EmptyMeeting) -> None:
    resp = host.post(f"{API}/meetings/{empty.world.meeting.id}/summary-text")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["items_total"] == 0
    lines = body["text"].splitlines()
    assert len(lines) == 2
    assert lines[0].startswith(f"Итоги встречи «{empty.world.series.title}»")
    assert lines[1] == EMPTY_PHRASE
