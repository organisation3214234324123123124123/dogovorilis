"""Уменьшительные имена разбирают правила: ответ сразу и без нейросети (FR-11)."""

from dataclasses import dataclass
from datetime import date

import pytest

from app.modules.items.parsing import parse_line

pytestmark = pytest.mark.fr("FR-11")


@dataclass(frozen=True)
class Member:
    id: str
    full_name: str


TEAM = [
    Member("anna", "Анна Смирнова"),
    Member("ivan", "Иван Петров"),
    Member("kate", "Екатерина Волкова"),
    Member("petr", "Пётр Иванов"),
    Member("sveta", "Светлана Орлова"),
]


def who(text: str, team: list[Member] = TEAM) -> str | None:
    return parse_line(text, date(2026, 12, 21), team).assignee_person_id


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Ваня пришлёт отчёт", "ivan"),
        ("Поручим Ване настроить бэкап", "ivan"),
        ("Надо бы Ане обновить договор", "anna"),
        ("Катя позвонит поставщику", "kate"),
        ("Петя разберётся с выгрузкой", "petr"),
        ("Отчёт за Светой", "sveta"),
    ],
)
def test_short_name_is_the_same_participant(text: str, expected: str) -> None:
    assert who(text) == expected


@pytest.mark.parametrize("text", ["Добавить света в зал", "Антоша отправит письмо", "Решили это"])
def test_common_word_or_stranger_is_not_a_participant(text: str) -> None:
    assert who(text) is None


def test_short_name_shared_by_two_people_is_left_to_the_host() -> None:
    team = [Member("m", "Евгений Попов"), Member("f", "Евгения Белова")]
    assert who("Женя подготовит план", team) is None


def test_two_mentioned_people_are_left_to_the_host() -> None:
    assert who("Ваня передаст Кате доступы") is None
