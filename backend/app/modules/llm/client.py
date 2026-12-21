import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import get_settings

RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "what": {"type": ["string", "null"]},
        "assignee_id": {"type": ["string", "null"]},
        "due_date": {"type": ["string", "null"]},
        "due_text": {"type": ["string", "null"]},
        "done_criteria": {"type": ["string", "null"]},
        "vague_action": {"type": "boolean"},
        "question": {"type": ["string", "null"]},
    },
    "required": [
        "what",
        "assignee_id",
        "due_date",
        "due_text",
        "done_criteria",
        "vague_action",
        "question",
    ],
    "additionalProperties": False,
}


# Локальной модели длину строк задаёт сама схема: иначе 1-2B модель пишет «question» без конца.
# Облачным провайдерам схема уходит без maxLength - строгий режим его не везде принимает.
LOCAL_RESULT_SCHEMA: dict[str, Any] = {
    **RESULT_SCHEMA,
    "properties": {
        name: {**field, "maxLength": 160} if "string" in field["type"] else field
        for name, field in RESULT_SCHEMA["properties"].items()
    },
}


logger = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class LLMRateLimited(LLMError):
    """Провайдер ответил 429: лимит исчерпан, повтор только тратит квоту."""


class LLMTimeout(LLMError):
    pass


@dataclass(frozen=True)
class LLMResponse:
    content: str
    input_tokens: int | None
    output_tokens: int | None


class LLMClient(Protocol):
    provider: str
    model: str

    def complete(self, system_prompt: str, payload: dict, *, timeout: float) -> LLMResponse: ...


class OpenAICompatClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        transport: httpx.BaseTransport | None = None,
        *,
        local: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.provider = httpx.URL(self.base_url).host
        self.transport = transport
        self.schema = LOCAL_RESULT_SCHEMA if local else RESULT_SCHEMA

    def _post(self, body: dict, timeout: float) -> httpx.Response:
        try:
            with httpx.Client(transport=self.transport, timeout=timeout) as http:
                return http.post(
                    f"{self.base_url}/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                )
        except httpx.TimeoutException as exc:
            raise LLMTimeout("timeout") from exc
        except httpx.HTTPError as exc:
            raise LLMError(type(exc).__name__) from exc

    def complete(self, system_prompt: str, payload: dict, *, timeout: float) -> LLMResponse:
        deadline = time.monotonic() + timeout
        body = {
            "model": self.model,
            "temperature": 0,
            # ответ - короткий JSON; маленькая локальная модель иначе пишет вопрос без конца,
            # обрезанный ответ не пройдёт проверку, и поля заполнят правила
            "max_tokens": 400,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "item_parse", "strict": True, "schema": self.schema},
            },
        }
        resp = self._post(body, max(0, deadline - time.monotonic()))
        if resp.status_code != 429 and 400 <= resp.status_code < 500:
            # провайдер не принял response_format: повтор без него, результат всё равно проверяется
            body.pop("response_format")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LLMTimeout("timeout")
            resp = self._post(body, remaining)
        if resp.status_code == 429:
            raise LLMRateLimited("http 429")
        if resp.status_code >= 400:
            raise LLMError(f"http {resp.status_code}")
        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("bad response") from exc
        if not isinstance(content, str):
            raise LLMError("bad response")
        usage = data.get("usage") if isinstance(data, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        return LLMResponse(content, usage.get("prompt_tokens"), usage.get("completion_tokens"))


class StubLLMClient:
    provider = "stub"
    model = "stub"

    def complete(self, system_prompt: str, payload: dict, *, timeout: float) -> LLMResponse:
        content = {
            "what": None,
            "assignee_id": None,
            "due_date": None,
            "due_text": None,
            "done_criteria": None,
            "vague_action": False,
            "question": None,
        }
        return LLMResponse(json.dumps(content), None, None)


def llm_configured() -> bool:
    """На стенде достаточно ключа и модели, а в боевой среде нужен ещё и договор.

    Локальной модели не нужны ни ключ, ни договор: текст не уходит наружу.
    """
    settings = get_settings()
    if not settings.llm_model.strip():
        return False
    if settings.llm_is_local:
        return True
    return bool(settings.llm_api_key) and (settings.is_dev or settings.llm_dpa_confirmed)


def get_llm_client() -> LLMClient:
    settings = get_settings()
    if not llm_configured():
        if settings.llm_api_key and not settings.llm_model.strip():
            logger.warning("LLM_API_KEY задан, но LLM_MODEL пуст: используется заглушка")
        elif settings.llm_api_key:
            logger.warning("Договор с провайдером не подтверждён: используется заглушка")
        return StubLLMClient()
    return OpenAICompatClient(
        settings.llm_base_url, settings.llm_api_key, settings.llm_model, local=settings.llm_is_local
    )
