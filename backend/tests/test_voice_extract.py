import json
from datetime import date

import httpx
import pytest

from app.modules.asr import extract as voice

TODAY = date(2026, 12, 16)
MEMBERS = {"marina": "Марина Петрова", "ilya": "Илья Смирнов"}
TRANSCRIPT = "Марина Петрова, подготовить отчёт к пятнице. Готово, когда файл в общей папке."
OUTPUT = {
    "text": "подготовить отчёт",
    "assignee_id": "marina",
    "assignee_quote": "Марина Петрова",
    "due_date": "2026-12-18",
    "due_quote": "к пятнице",
    "done_criteria": "файл в общей папке",
}


@pytest.fixture(autouse=True)
def migrated_db():
    """These pure unit tests do not initialize the project's database fixture."""


def fake_model(monkeypatch, answer=OUTPUT, *, status=200, error=None, finish_reason="stop"):
    requests = []
    real_client = httpx.Client

    def respond(request):
        requests.append(request)
        if error:
            raise error("unavailable", request=request)
        content = answer if isinstance(answer, str) else json.dumps(answer)
        return httpx.Response(
            status,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
            },
        )

    def create_client(**kwargs):
        return real_client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(voice.httpx, "Client", create_client)
    return requests


def test_extract_grounded_fields(monkeypatch):
    requests = fake_model(monkeypatch)
    monkeypatch.delenv("ASR_QWEN_URL", raising=False)
    monkeypatch.delenv("ASR_QWEN_MODEL", raising=False)

    assert voice.extract(TRANSCRIPT, MEMBERS, TODAY) == {
        "text": "подготовить отчёт",
        "assignee_id": "marina",
        "due_date": "2026-12-18",
        "done_criteria": "файл в общей папке",
        "manual": False,
    }
    (request,) = requests
    assert str(request.url) == "http://127.0.0.1:8080/v1/chat/completions"
    payload = json.loads(request.content)
    assert payload["model"] == "qwen3.5-2b"
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert json.loads(payload["messages"][1]["content"])["transcript"] == TRANSCRIPT


def test_extract_honors_endpoint_and_model(monkeypatch):
    requests = fake_model(monkeypatch)
    monkeypatch.setenv("ASR_QWEN_URL", "http://llama.test:8081/v1/")
    monkeypatch.setenv("ASR_QWEN_MODEL", "local-qwen")

    voice.extract(TRANSCRIPT, MEMBERS, TODAY)

    assert str(requests[0].url) == "http://llama.test:8081/v1/chat/completions"
    assert json.loads(requests[0].content)["model"] == "local-qwen"


@pytest.mark.parametrize(
    "response, status, error, finish_reason",
    [
        (OUTPUT, 503, None, "stop"),
        (OUTPUT, 200, httpx.ConnectError, "stop"),
        ("bad JSON", 200, None, "stop"),
        (OUTPUT, 200, None, "length"),
    ],
)
def test_unavailable_or_invalid_model_falls_back(
    monkeypatch, response, status, error, finish_reason
):
    fake_model(monkeypatch, response, status=status, error=error, finish_reason=finish_reason)
    transcript = f"  {TRANSCRIPT}\n"
    assert voice.extract(transcript, MEMBERS, TODAY) == {
        "text": transcript,
        "assignee_id": None,
        "due_date": None,
        "done_criteria": None,
        "manual": True,
    }


@pytest.mark.parametrize(
    "transcript, edits, expected_assignee, expected_due",
    [
        (TRANSCRIPT, {"assignee_id": "ilya", "due_date": "2026-12-19"}, None, None),
        (TRANSCRIPT, {"assignee_id": "unknown"}, None, "2026-12-18"),
        ("Подготовить отчёт для Марины Петровой к пятнице.",
         {"assignee_quote": "Марины Петровой"}, None, "2026-12-18"),
        ("Марины Петровой не будет. Подготовить отчёт к пятнице.",
         {"assignee_quote": "Марины Петровой"}, None, "2026-12-18"),
        ("Марина Петрова, подготовить отчёт на днях.",
         {"due_quote": "на днях"}, "marina", None),
        ("Марина Петрова, подготовить отчёт на следующей неделе.",
         {"due_quote": "на следующей неделе", "due_date": "2026-12-25"}, "marina", None),
        ("Марина Петрова, подготовить отчёт не к пятнице.", {}, "marina", None),
        ("Марина Петрова, подготовить отчёт к пятнице или завтра.", {}, "marina", None),
    ],
)
def test_only_grounded_fields_survive(
    monkeypatch, transcript, edits, expected_assignee, expected_due
):
    fake_model(monkeypatch, OUTPUT | edits)
    result = voice.extract(transcript, MEMBERS, TODAY)
    assert result["assignee_id"] == expected_assignee
    assert result["due_date"] == expected_due
    assert result["manual"] is True
    expected_criteria = OUTPUT["done_criteria"] if transcript == TRANSCRIPT else None
    assert result["done_criteria"] == expected_criteria


def test_namesakes_require_a_surname(monkeypatch):
    fake_model(monkeypatch, OUTPUT | {"assignee_quote": "Марина"})
    members = MEMBERS | {"second": "Марина Попова"}
    result = voice.extract("Марина, подготовить отчёт к пятнице.", members, TODAY)
    assert result["assignee_id"] is None
    assert result["manual"] is True


def test_explicit_iso_deadline(monkeypatch):
    fake_model(monkeypatch, OUTPUT | {"due_quote": "до 2026-12-18"})
    result = voice.extract("Марина Петрова, подготовить отчёт до 2026-12-18.", MEMBERS, TODAY)
    assert result["due_date"] == "2026-12-18"
    assert result["manual"] is False


def test_empty_transcript_does_not_call_model(monkeypatch):
    requests = fake_model(monkeypatch)
    assert voice.extract(" \n", MEMBERS, TODAY)["manual"] is True
    assert requests == []
