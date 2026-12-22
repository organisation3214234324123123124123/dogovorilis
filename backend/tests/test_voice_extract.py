"""Голосовой разбор: Qwen делит и формулирует поручения, правила ставят людей и сроки."""

import json
from datetime import date

import httpx
import pytest

from app.modules.asr import extract as voice

TODAY = date(2026, 12, 16)  # среда
MEMBERS = {"marina": "Марина Петрова", "ilya": "Илья Смирнов", "dima": "Дмитрий Орлов"}
TRANSCRIPT = (
    "Так, по отчёту. Марина Петрова, подготовь отчёт по продажам к пятнице, готово когда "
    "файл в общей папке. И ещё Дима обновит договор с подрядчиком до 25 декабря."
)
DECISIONS = [
    {
        "quote": (
            "Марина Петрова, подготовь отчёт по продажам к пятнице, готово когда файл в общей папке"
        ),
        "task": "подготовить отчёт по продажам",
        "done_criteria": "файл в общей папке",
    },
    {
        "quote": "Дима обновит договор с подрядчиком до 25 декабря",
        "task": "Обновить договор с подрядчиком",
        "done_criteria": None,
    },
]


@pytest.fixture(autouse=True)
def migrated_db():
    """These pure unit tests do not initialize the project's database fixture."""


def fake_model(monkeypatch, answer=None, *, status=200, error=None, finish_reason="stop"):
    requests = []
    real_client = httpx.Client
    answer = {"decisions": DECISIONS} if answer is None else answer

    def respond(request):
        requests.append(request)
        if error:
            raise error("unavailable", request=request)
        content = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        return httpx.Response(
            status,
            json={"choices": [{"message": {"content": content}, "finish_reason": finish_reason}]},
        )

    def create_client(**kwargs):
        return real_client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(voice.httpx, "Client", create_client)
    return requests


def one(monkeypatch, transcript: str, quote: str, task: str = "подготовить отчёт", **extra):
    fake_model(monkeypatch, {"decisions": [{"quote": quote, "task": task, **extra}]})
    (draft,) = voice.extract(transcript, MEMBERS, TODAY)
    return draft


def test_several_tasks_from_one_fragment(monkeypatch):
    requests = fake_model(monkeypatch)
    monkeypatch.delenv("ASR_QWEN_URL", raising=False)
    monkeypatch.delenv("ASR_QWEN_MODEL", raising=False)
    assert voice.extract(TRANSCRIPT, MEMBERS, TODAY) == [
        {
            "text": "Подготовить отчёт по продажам",
            "assignee_id": "marina",
            "due_date": "2026-12-18",
            "done_criteria": "файл в общей папке",
            "manual": False,
        },
        {
            "text": "Обновить договор с подрядчиком",
            "assignee_id": "dima",
            "due_date": "2026-12-25",
            "done_criteria": None,
            "manual": False,
        },
    ]
    (request,) = requests
    assert str(request.url) == "http://127.0.0.1:8080/v1/chat/completions"
    payload = json.loads(request.content)
    assert payload["model"] == "lfm2-1.2b"
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    # имена участников модели не нужны: людей ставят правила (BR-21)
    assert json.loads(payload["messages"][1]["content"]) == {"transcript": TRANSCRIPT}


def test_extract_honors_endpoint_model_and_timeout(monkeypatch):
    requests = fake_model(monkeypatch)
    monkeypatch.setenv("ASR_QWEN_URL", "http://llama.test:8081/v1/")
    monkeypatch.setenv("ASR_QWEN_MODEL", "local-qwen")
    monkeypatch.setenv("ASR_QWEN_TIMEOUT", "5")
    voice.extract(TRANSCRIPT, MEMBERS, TODAY)
    assert str(requests[0].url) == "http://llama.test:8081/v1/chat/completions"
    assert json.loads(requests[0].content)["model"] == "local-qwen"
    assert requests[0].extensions["timeout"]["read"] == 5


@pytest.mark.parametrize(
    "response, status, error, finish_reason",
    [
        (None, 503, None, "stop"),
        (None, 200, httpx.ConnectError, "stop"),
        ("bad JSON", 200, None, "stop"),
        (None, 200, None, "length"),
        ({"decisions": []}, 200, None, "stop"),
        ({"decisions": [{"quote": "этого не говорили", "task": "Сделать"}]}, 200, None, "stop"),
    ],
)
def test_unavailable_or_unchecked_answer_falls_back(
    monkeypatch, response, status, error, finish_reason
):
    fake_model(monkeypatch, response, status=status, error=error, finish_reason=finish_reason)
    assert voice.extract(TRANSCRIPT, MEMBERS, TODAY) == [
        {
            "text": TRANSCRIPT,
            "assignee_id": None,
            "due_date": None,
            "done_criteria": None,
            "manual": True,
        }
    ]


@pytest.mark.parametrize(
    "quote, task, expected",
    [
        (
            "отчёт за ноябрь надо доделать, Иван возьмёт",
            "Подготовить отчёт за ноябрь",
            "Подготовить отчёт за ноябрь",
        ),
        (
            "Катя, ты созвонишься с банком и пришлёшь протокол",
            "связаться с банком и отправить протокол",
            "Связаться с банком и отправить протокол",
        ),
        (
            "Ваня, посмотри логи падения оплаты до пятницы",
            "Проверить логи падения оплаты до пятницы",
            "Проверить логи падения оплаты",
        ),
    ],
)
def test_own_verbs_are_allowed(monkeypatch, quote, task, expected):
    assert one(monkeypatch, quote + ".", quote, task=task)["text"] == expected


def test_invented_wording_falls_back_to_rules(monkeypatch):
    draft = one(
        monkeypatch,
        "Илья, проверь логи оплаты завтра.",
        "Илья, проверь логи оплаты завтра",
        task="Назначить ответственного за выгрузку",
    )
    assert draft["text"] == "Проверить логи оплаты"
    assert (draft["assignee_id"], draft["due_date"]) == ("ilya", "2026-12-17")


@pytest.mark.parametrize(
    "quote, assignee, due",
    [
        ("Подготовить отчёт для Марины Петровой к пятнице", None, "2026-12-18"),
        ("Марины Петровой не будет, подготовить отчёт к пятнице", None, "2026-12-18"),
        ("Марина Петрова, подготовить отчёт на днях", "marina", None),
        ("Марина Петрова, подготовить отчёт на следующей неделе", "marina", None),
        ("Марина Петрова, подготовить отчёт не к пятнице", "marina", None),
        ("Марина Петрова, подготовить отчёт к пятнице или завтра", "marina", None),
        ("Дима с Ильёй подготовят отчёт к пятнице", None, "2026-12-18"),
    ],
)
def test_only_checked_people_and_dates(monkeypatch, quote, assignee, due):
    draft = one(monkeypatch, quote + ".", quote)
    assert (draft["assignee_id"], draft["due_date"]) == (assignee, due)
    assert draft["manual"] is True


def test_criteria_must_be_quoted(monkeypatch):
    text = "Дима, подготовь отчёт к пятнице."
    draft = one(monkeypatch, text, "Дима, подготовь отчёт к пятнице", done_criteria="файл в папке")
    assert draft["done_criteria"] is None
    assert draft["manual"] is False


def test_namesakes_require_a_surname(monkeypatch):
    fake_model(
        monkeypatch,
        {"decisions": [{"quote": "Марина, подготовить отчёт к пятнице", "task": "x"}]},
    )
    members = MEMBERS | {"second": "Марина Попова"}
    (draft,) = voice.extract("Марина, подготовить отчёт к пятнице.", members, TODAY)
    assert draft["assignee_id"] is None


def test_duplicates_and_extra_tasks_are_dropped(monkeypatch):
    item = {"quote": "Дима обновит договор", "task": "Обновить договор"}
    fake_model(monkeypatch, {"decisions": [item, item, "мусор", {"task": "без цитаты"}]})
    assert len(voice.extract("Дима обновит договор.", MEMBERS, TODAY)) == 1


def test_at_most_five_tasks_per_fragment(monkeypatch):
    many = [{"quote": f"Дима, пункт {n}", "task": f"Сделать пункт {n}"} for n in range(8)]
    fake_model(monkeypatch, {"decisions": many})
    text = " ".join(f"Дима, пункт {n}." for n in range(8))
    assert len(voice.extract(text, MEMBERS, TODAY)) == voice.MAX_DECISIONS


def test_empty_transcript_does_not_call_model(monkeypatch):
    requests = fake_model(monkeypatch)
    assert voice.extract(" \n", MEMBERS, TODAY)[0]["manual"] is True
    assert requests == []


def window(monkeypatch, decisions, before, text, after):
    fake_model(monkeypatch, {"decisions": decisions})
    return voice.extract_window(before, text, after, MEMBERS, TODAY)


def test_window_keeps_only_tasks_that_end_in_its_text(monkeypatch):
    before = "Илья, проверь логи завтра."
    text = "Дима обновит договор до 25 декабря. Марина, подготовь отчёт к пятнице,"
    after = "готово когда файл в папке. Дальше обсудим бюджет."
    found = window(
        monkeypatch,
        [
            {"quote": "Илья, проверь логи завтра", "task": "Проверить логи"},
            {"quote": "Дима обновит договор до 25 декабря", "task": "Обновить договор"},
            {
                "quote": "Марина, подготовь отчёт к пятнице, готово когда файл в папке",
                "task": "Подготовить отчёт",
            },
        ],
        before,
        text,
        after,
    )
    # первое - из прошлого окна, третье кончается в следующем и достанется ему
    assert [d["text"] for d in found] == ["Обновить договор"]
    assert (found[0]["assignee_id"], found[0]["due_date"]) == ("dima", "2026-12-25")


def test_task_that_started_in_previous_window_is_kept(monkeypatch):
    found = window(
        monkeypatch,
        [{"quote": "Марина, подготовь отчёт к пятнице", "task": "Подготовить отчёт"}],
        "Марина,",
        "подготовь отчёт к пятнице.",
        "",
    )
    assert [(d["text"], d["assignee_id"]) for d in found] == [("Подготовить отчёт", "marina")]


def test_task_wording_may_name_the_subject_from_context(monkeypatch):
    found = window(
        monkeypatch,
        [{"quote": "Марина, доделай её к пятнице", "task": "Доделать презентацию для клиента"}],
        "Мы смотрели презентацию для клиента.",
        "Марина, доделай её к пятнице.",
        "",
    )
    assert found[0]["text"] == "Доделать презентацию для клиента"


def test_window_without_tasks_is_empty_and_failure_keeps_text(monkeypatch):
    assert window(monkeypatch, [], "", "Обсудили релиз, всё хорошо.", "") == []
    fake_model(monkeypatch, status=503)
    (draft,) = voice.extract_window("", "Дима обновит договор.", "", MEMBERS, TODAY)
    assert draft == {
        "text": "Дима обновит договор.",
        "assignee_id": None,
        "due_date": None,
        "done_criteria": None,
        "manual": True,
    }


def test_reasoning_before_json_is_ignored(monkeypatch):
    item = {"quote": "Дима обновит договор", "task": "Обновить договор"}
    answer = "<think>ищу поручения</think>\n" + json.dumps({"decisions": [item]})
    fake_model(monkeypatch, answer)
    assert voice.extract("Дима обновит договор.", MEMBERS, TODAY)[0]["text"] == "Обновить договор"


@pytest.mark.parametrize(
    "text, assignee, expected",
    [
        (
            "У нас отвечает, пусть подготовит смету на двести тысяч",
            "Олег Кузнецов",
            "Подготовить смету на двести тысяч",
        ),
        (
            "Созвониться с банком и пришлёшь протокол",
            None,
            "Созвониться с банком и прислать протокол",
        ),
        ("Разослать приглашения от Ани", "Анна Смирнова", "Разослать приглашения"),
        ("А ты с юристами согласуй текст оферты", None, "Согласовать с юристами текст оферты"),
        (
            "Починить форму обратной связи, этим займётся, сделает",
            None,
            "Починить форму обратной связи",
        ),
        (
            "Доделать презентацию, чтобы цифры сходились",
            None,
            "Доделать презентацию, чтобы цифры сходились",
        ),
        (
            "Ещё нужно, чтобы проверила договор с подрядчиком",
            None,
            "Проверить договор с подрядчиком",
        ),
        ("Заказать, пожалуйста, пропуска для гостей", None, "Заказать пропуска для гостей"),
        ("После разбора обнови общий отчёт", None, "Обновить после разбора общий отчёт"),
    ],
)
def test_wording_is_cleaned(text, assignee, expected):
    assert voice._polish(text, assignee) == expected


def test_retold_quote_is_matched_to_real_sentence(monkeypatch):
    transcript = "Обсудили сайт. Олег, закажи пропуска для гостей на четверг. Дальше бюджет."
    fake_model(
        monkeypatch,
        {"decisions": [{"quote": "Олег должен заказать пропуска для гостей", "task": "x"}]},
    )
    members = MEMBERS | {"oleg": "Олег Кузнецов"}
    (draft,) = voice.extract(transcript, members, TODAY)
    assert (draft["text"], draft["assignee_id"], draft["due_date"]) == (
        "Заказать пропуска для гостей",
        "oleg",
        "2026-12-17",
    )


def test_small_talk_is_not_a_task(monkeypatch):
    transcript = "Вчера выкатили релиз. Кондиционер подождёт до весны. Вопросов нет, расходимся."
    talk = [
        {"quote": "Вопросов нет, расходимся", "task": "Разойтись"},
        {"quote": "Кондиционер подождёт до весны", "task": "Подождать"},
    ]
    fake_model(monkeypatch, {"decisions": talk})
    assert voice.extract(transcript, MEMBERS, TODAY)[0]["text"] == transcript


def test_explicit_commitment_skips_model_in_window(monkeypatch):
    def unused(_):
        raise AssertionError("модель не нужна")

    monkeypatch.setattr(voice, "_ask", unused)
    members = MEMBERS | {"ivan": "Иван Петров"}
    (draft,) = voice.extract_window(
        "", "Иван возьмёт на себя задачу подготовить отчёт на пятницу.", "", members, TODAY
    )
    assert (draft["text"], draft["assignee_id"], draft["due_date"]) == (
        "Подготовить отчёт",
        "ivan",
        "2026-12-18",
    )


def test_small_talk_window_does_not_wait_for_model(monkeypatch):
    def unused(_):
        raise AssertionError("модель не нужна")

    monkeypatch.setattr(voice, "_ask", unused)
    talk = "Вчера выкатили релиз. Всё прошло нормально, вопросов нет."
    assert voice.extract_window("", talk, "", MEMBERS, TODAY) == []


def test_doer_and_date_said_earlier_in_sentence(monkeypatch):
    transcript = "Марина, созвонись с банком завтра и пришли протокол."
    fake_model(
        monkeypatch, {"decisions": [{"quote": "пришли протокол", "task": "Прислать протокол"}]}
    )
    (draft,) = voice.extract(transcript, MEMBERS, TODAY)
    assert (draft["text"], draft["assignee_id"], draft["due_date"]) == (
        "Прислать протокол",
        "marina",
        "2026-12-17",
    )


def test_model_is_asked_for_short_fields_only():
    item = voice._SCHEMA["properties"]["decisions"]["items"]
    assert item["required"] == ["quote", "task"]
    assert item["properties"]["task"]["maxLength"] == 100
