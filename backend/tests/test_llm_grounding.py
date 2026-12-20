"""Локальная модель небольшая и выдумывает поля: принимаем только подтверждённое строкой."""

from datetime import date

import pytest

from app.core.config import get_settings
from app.models import Person
from app.modules.llm import service
from app.modules.llm.client import LLMError, LLMTimeout
from tests.factories import make_person
from tests.llm_fakes import FakeLLM, reply
from tests.llm_helpers import activate_prompt

pytestmark = pytest.mark.fr("FR-12")

TODAY = date(2026, 12, 21)
NOTHING = {"assignee_id": None, "due_date": None, "due_text": None, "done_criteria": None}


@pytest.fixture
def persons(world) -> list[Person]:
    activate_prompt(world.db)
    world.person.full_name = "Анна Смирнова"
    others = [
        make_person(world.db, world.user, world.org, full_name=name)
        for name in ("Дмитрий Орлов", "Пётр Иванов")
    ]
    world.db.flush()
    return [world.person, *others]


@pytest.fixture(autouse=True)
def local_model(monkeypatch: pytest.MonkeyPatch, settings_reset: None) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "http://qwen:8080/v1")
    monkeypatch.setenv("LLM_MODEL", "qwen3.5-2b")
    get_settings.cache_clear()


def parse(world, persons, text: str, **answer):
    client = FakeLLM(reply(**{**NOTHING, "what": None, **answer}))
    return service.parse_text(
        world.db, client, meeting_id=world.meeting.id, text=text, today=TODAY, persons=persons
    )


@pytest.mark.parametrize(
    "text,index",
    [("Петя разберётся с выгрузкой", 2), ("Надо бы Ане обновить договор", 0), ("Поручим Диме", 1)],
)
def test_short_name_confirms_assignee(world, persons, text: str, index: int) -> None:
    result = parse(world, persons, text, assignee_id=f"p{index + 1}")
    assert result.assignee_id == str(persons[index].id)


@pytest.mark.parametrize(
    "text,answer",
    [
        ("Согласовать бюджет на январь", "p1"),  # никого не назвали
        ("Дима подготовит отчёт", "p1"),  # назван другой
        ("Антон отправит предложение завтра", "p1"),  # не из команды
        ("Анна передаст Дмитрию доступы", "p2"),  # двое: кто делает, решает ведущий
    ],
)
def test_unconfirmed_assignee_is_dropped(world, persons, text: str, answer: str) -> None:
    assert parse(world, persons, text, assignee_id=answer).assignee_id is None


def test_invented_deadline_is_dropped(world, persons) -> None:
    result = parse(
        world, persons, "Согласовать бюджет", due_date="2026-12-25", due_text="к пятнице"
    )
    assert (result.due_date, result.due_text) == (None, None)


def test_deadline_words_are_kept_without_wrong_date(world, persons) -> None:
    wrong = parse(world, persons, "Отчёт к пятнице", due_date="2026-12-21", due_text="к пятнице")
    assert (wrong.due_date, wrong.due_text) == (None, "к пятнице")
    right = parse(world, persons, "Отчёт к пятнице", due_date="2026-12-25", due_text="К пятнице")
    assert right.due_date == date(2026, 12, 25)


def test_criteria_and_action_must_come_from_text(world, persons) -> None:
    text = "Петя обновит договор, готово когда юрист подпишет"
    good = parse(world, persons, text, what="Обновить договор", done_criteria="юрист подпишет")
    assert (good.what, good.done_criteria) == ("Обновить договор", "юрист подпишет")
    bad = parse(world, persons, text, what="Назначить доступы", done_criteria="файл выгрузки")
    assert (bad.what, bad.done_criteria) == (None, None)


def test_busy_local_model_is_retried_but_broken_answer_is_not(
    world, persons, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.items import service as items_service
    from tests.acceptance.test_fr_12_llm_enrich import set_test_session

    item = world.item(raw_text="Петя разберётся с выгрузкой")
    set_test_session(monkeypatch, world.db)
    monkeypatch.setattr(items_service, "get_engine", lambda: None)
    monkeypatch.setattr(items_service, "get_llm_client", lambda: FakeLLM(LLMTimeout("timeout")))
    with pytest.raises(items_service.LocalModelBusy):
        items_service.enrich_item_background(item.id)
    monkeypatch.setattr(items_service, "get_llm_client", lambda: FakeLLM(LLMError("boom")))
    assert items_service.enrich_item_background(item.id) is False


def test_cloud_model_answer_is_not_filtered(
    world, persons, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "https://provider.example/v1")
    get_settings.cache_clear()
    result = parse(world, persons, "Анна передаст Дмитрию доступы", assignee_id="p1")
    assert result.assignee_id == str(persons[0].id)
