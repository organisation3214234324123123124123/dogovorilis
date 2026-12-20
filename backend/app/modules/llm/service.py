import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFound
from app.models import Item, Person
from app.modules.llm import repository
from app.modules.llm.client import LLMClient, LLMError, LLMRateLimited, LLMResponse, LLMTimeout
from app.modules.llm.grounding import keep_grounded
from app.modules.llm.models import LlmCall, LlmOutcome, LlmPrompt, LlmTask
from app.modules.llm.schemas import PromptCreate

RETRY_PAUSE_SECONDS = 0.3
QUESTION_MAX = 120
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
INFINITIVE = re.compile(r"^[а-яё]+(?:ть|ти|чь)(?:ся|сь)?$")
# существительные на -ть/-ти/-чь (и слова, похожие на инфинитив), которые не глаголы
NOT_INFINITIVES = frozenset(
    {
        "часть",
        "сеть",
        "путь",
        "пути",
        "связь",
        "область",
        "власть",
        "новость",
        "честь",
        "жизнь",
        "мысль",
        "помощь",
        "ночь",
        "дочь",
        "вещь",
        "речь",
        "печь",
        "очередь",
        "запись",
        "цель",
        "роль",
        "кисть",
        "плоть",
        "масть",
        "пасть",
        "страсть",
        "радость",
        "болезнь",
        "точность",
        "готовность",
        "возможность",
        "скорость",
        "сложность",
        "зависимость",
        "стоимость",
        "мощь",
        "смесь",
        "лесть",
        "участь",
        "напасть",
        "зависть",
        "ненависть",
        "кость",
        "горсть",
        "цепь",
        "память",
        "пять",
        "десять",
        "суть",
        "жуть",
        "муть",
        "прыть",
        "подать",
        "рать",
        "ответственность",
        "лопасть",
        "снасть",
        "сласть",
        "верность",
        "гласность",
        "плеть",
        "клеть",
        "нить",
        "степень",
        "ступень",
    }
)


@dataclass
class ParseResult:
    outcome: LlmOutcome
    what: str | None = None
    assignee_id: str | None = None
    due_date: date | None = None
    due_text: str | None = None
    done_criteria: str | None = None
    vague_action: bool | None = None
    question: str | None = None


def list_prompts(db: Session, task: LlmTask | None = None) -> list[LlmPrompt]:
    return repository.list_prompts(db, task)


def get_active_prompt(db: Session, task: LlmTask) -> LlmPrompt | None:
    return repository.get_active_prompt(db, task)


def create_prompt(db: Session, body: PromptCreate) -> LlmPrompt:
    repository.lock_task(db, body.task)
    prompt = LlmPrompt(
        task=body.task,
        version=repository.next_version(db, body.task),
        text=body.text,
        is_active=False,
    )
    return repository.add_prompt(db, prompt)


def activate_prompt(db: Session, prompt_id: uuid.UUID) -> LlmPrompt:
    prompt = repository.get_prompt(db, prompt_id)
    if prompt is None:
        raise NotFound("Версия промпта не найдена")
    repository.lock_task(db, prompt.task)
    db.refresh(prompt)
    if not prompt.is_active:
        repository.activate_prompt(db, prompt)
    return prompt


def _first_name(person: Person) -> str:
    parts = person.full_name.split()
    return parts[0] if parts else ""


def _has_namesake(assignee_id: str | None, persons: list[Person]) -> bool:
    """Модель видит имена без фамилий, тёзок не различит: её выбор среди них отбрасываем (OQ-08)."""
    chosen = next((p for p in persons if str(p.id) == assignee_id), None)
    if chosen is None:
        return False
    first = _first_name(chosen).lower().replace("ё", "е")
    return sum(_first_name(p).lower().replace("ё", "е") == first for p in persons) > 1


def _text(value: Any, limit: int) -> str | None:
    if isinstance(value, str) and value.strip() and len(value) <= limit:
        return value
    return None


def _what(value: Any) -> str | None:
    text = _text(value, 500)
    if text is None:
        return None
    first = text.split()[0].strip(".,:;!?\"'«»()").lower()
    return text if INFINITIVE.match(first) and first not in NOT_INFINITIVES else None


def _due_date(value: Any, today: date) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed >= today else None


def _validate(data: dict, today: date, participant_ids: dict[str, str]) -> dict[str, Any]:
    assignee = data.get("assignee_id")
    vague = data.get("vague_action")
    return {
        "what": _what(data.get("what")),
        "assignee_id": participant_ids.get(assignee) if isinstance(assignee, str) else None,
        "due_date": _due_date(data.get("due_date"), today),
        "due_text": _text(data.get("due_text"), 100),
        "done_criteria": _text(data.get("done_criteria"), 500),
        "vague_action": vague if isinstance(vague, bool) else None,
        "question": _text(data.get("question"), QUESTION_MAX),
    }


def _load(content: str) -> dict | None:
    try:
        data = json.loads(content)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _run(
    db: Session,
    client: LLMClient,
    prompt: LlmPrompt,
    meeting_id: uuid.UUID | None,
    payload: dict,
    *,
    attempts_share_deadline: bool = False,
) -> tuple[LlmOutcome, dict | None]:
    settings = get_settings()
    started = time.perf_counter()
    deadline = time.monotonic() + settings.llm_timeout_seconds
    attempt_seconds = settings.llm_timeout_seconds
    # Локальная модель на CPU считает дольше половины срока: оборванный ответ пришлось бы
    # считать заново, поэтому первой попытке отдаём весь срок.
    if attempts_share_deadline and not settings.llm_is_local:
        attempt_seconds /= 2
    tokens_in: int | None = None
    tokens_out: int | None = None
    outcome = LlmOutcome.INVALID_OUTPUT
    data: dict | None = None
    for attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            response: LLMResponse = client.complete(
                prompt.text, payload, timeout=min(attempt_seconds, remaining)
            )
        except LLMTimeout:
            outcome = LlmOutcome.TIMEOUT
        except LLMRateLimited:
            outcome = LlmOutcome.INVALID_OUTPUT
            break
        except LLMError:
            outcome = LlmOutcome.INVALID_OUTPUT
        else:
            if response.input_tokens is not None:
                tokens_in = (tokens_in or 0) + response.input_tokens
            if response.output_tokens is not None:
                tokens_out = (tokens_out or 0) + response.output_tokens
            data = _load(response.content)
            if data is not None:
                outcome = LlmOutcome.OK
                break
            outcome = LlmOutcome.INVALID_OUTPUT
        if attempt == 0 and deadline - time.monotonic() > RETRY_PAUSE_SECONDS:
            time.sleep(RETRY_PAUSE_SECONDS)
    repository.add_call(
        db,
        LlmCall(
            meeting_id=meeting_id,
            task=prompt.task,
            provider=client.provider,
            model=client.model,
            prompt_id=prompt.id,
            latency_ms=round((time.perf_counter() - started) * 1000),
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            outcome=outcome,
        ),
    )
    return outcome, data


def parse_text(
    db: Session,
    client: LLMClient,
    *,
    meeting_id: uuid.UUID | None,
    text: str,
    today: date,
    persons: list[Person],
) -> ParseResult:
    prompt = repository.get_active_prompt(db, LlmTask.PARSE)
    if prompt is None:
        return ParseResult(LlmOutcome.INVALID_OUTPUT)
    payload = {
        "text": text,
        "today": today.isoformat(),
        "weekday": WEEKDAYS[today.weekday()],
        "participants": [{"id": f"p{i}", "name": _first_name(p)} for i, p in enumerate(persons, 1)],
    }
    outcome, data = _run(db, client, prompt, meeting_id, payload, attempts_share_deadline=True)
    if outcome != LlmOutcome.OK or data is None:
        return ParseResult(outcome)
    ids = {f"p{i}": str(p.id) for i, p in enumerate(persons, 1)}
    fields = _validate(data, today, ids)
    if get_settings().llm_is_local:
        fields = keep_grounded(fields, text, today, persons)
    if _has_namesake(fields["assignee_id"], persons):
        fields["assignee_id"] = None
    return ParseResult(outcome, **fields)


def fields_to_fill(item: Item, result: ParseResult) -> dict[str, Any]:
    """Поле, которое ведущий очистил вручную, тоже оставляем пустым"""
    if result.outcome != LlmOutcome.OK:
        return {}
    manual = set(item.manual_fields or [])
    candidates = {
        "what": result.what,
        "assignee_person_id": uuid.UUID(result.assignee_id) if result.assignee_id else None,
        "due_date": result.due_date,
        "due_text": result.due_text,
        "done_criteria": result.done_criteria,
    }
    return {
        field: value
        for field, value in candidates.items()
        if value is not None and field not in manual and getattr(item, field) in (None, "")
    }


def match_agenda(
    db: Session,
    client: LLMClient,
    *,
    meeting_id: uuid.UUID,
    agenda: list[dict[str, str]],
    decisions: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Один запрос на всю повестку (FR-27). Чужие id отбрасывает вызывающий."""
    prompt = repository.get_active_prompt(db, LlmTask.AGENDA)
    if prompt is None:
        return []
    outcome, data = _run(db, client, prompt, meeting_id, {"agenda": agenda, "decisions": decisions})
    pairs = data.get("pairs") if outcome == LlmOutcome.OK and data else None
    if not isinstance(pairs, list):
        return []
    return [p for p in pairs if isinstance(p, dict)]


def purge_old_calls(db: Session, cutoff: datetime, limit: int) -> int:
    return repository.delete_calls_before(db, cutoff, limit)


def recent_calls(db: Session, limit: int, owner_id: uuid.UUID) -> list[LlmCall]:
    return repository.recent_calls(db, limit, owner_id)


def latest_calls(db: Session, limit: int) -> list[LlmCall]:
    return repository.latest_calls(db, limit)


def try_check_lock(db: Session) -> bool:
    return repository.try_check_lock(db)


def standalone_window(db: Session, window_sec: int) -> tuple[int, datetime | None, datetime]:
    return repository.standalone_window(db, window_sec)
