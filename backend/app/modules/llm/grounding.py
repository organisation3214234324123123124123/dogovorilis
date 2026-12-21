"""Сверка ответа небольшой локальной модели с исходной строкой (BR-15, FR-12).

Небольшая локальная модель (1-2B) переносит в ответ примеры из промпта: называет исполнителя
и срок, которых в строке нет.
Поэтому принимаем только то, что подтверждается текстом, остальное остаётся пробелом для ведущего.
"""

import re
from collections.abc import Sequence
from datetime import date
from typing import Any

from app.models import Person
from app.modules.items.parsing import _lemmas, _norm, name_matches, parse_line

WORD = re.compile(r"[\w-]+")


def _mentioned(person: Person, words: list[str]) -> bool:
    parts = person.full_name.split()
    return bool(parts) and any(name_matches(parts[0], word) for word in words)


def quoted(value: str | None, text: str) -> bool:
    if not value:
        return False
    quote, source = (" ".join(_norm(part).split()) for part in (value, text))
    return re.search(rf"(?<!\w){re.escape(quote)}(?!\w)", source) is not None


def own_words(phrase: str | None, words: list[str]) -> bool:
    """Все значимые слова фразы есть в строке, пусть и в другой форме."""
    if not phrase:
        return False
    known = frozenset().union(*(_lemmas(_norm(word)) for word in words))
    return all(_lemmas(_norm(word)) & known for word in WORD.findall(phrase) if len(word) > 2)


def keep_grounded(
    fields: dict[str, Any], text: str, today: date, persons: Sequence[Person]
) -> dict[str, Any]:
    words = WORD.findall(text)
    mentioned = [str(p.id) for p in persons if _mentioned(p, words)]
    kept = dict(fields)
    # Названы двое - кто из них делает, модель такого размера путает: решает ведущий.
    if mentioned != [fields["assignee_id"]]:
        kept["assignee_id"] = None
    if not quoted(fields["due_text"], text):
        kept["due_text"] = kept["due_date"] = None
    elif fields["due_date"] != parse_line(fields["due_text"], today, ()).due_date:
        kept["due_date"] = None  # арифметику дат проверяем правилами
    if not quoted(fields["done_criteria"], text):
        kept["done_criteria"] = None
    if not own_words(fields["what"], words):
        kept["what"] = None
    return kept
