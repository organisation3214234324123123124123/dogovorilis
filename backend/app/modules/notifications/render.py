from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.modules.confirm.tokens import new_token
from app.modules.notifications.models import NotificationType

SUBJECT_MAX = 150
SUBJECTS = {
    NotificationType.SUMMARY: "Итоги встречи «{series_title}»",
    NotificationType.CONFIRM_REQUEST: "Подтвердите договорённость: {what}",
    NotificationType.CONFIRM_REPEAT: "Напоминание: подтвердите договорённости",
    NotificationType.DUE_TOMORROW: "Завтра срок: {what}",
    NotificationType.HOST_RESPONSE: "{person_name} ответил(а) по пункту «{what}»",
    NotificationType.ITEM_CHANGED: "Изменился пункт: {what}",
    NotificationType.ITEM_REASSIGNED: "Пункт больше не на вас: {what}",
    NotificationType.PASSWORD_RESET: "Сброс пароля в «Договорились»",
}
FIELD_LABELS = {
    "what": "Что сделать",
    "due_date": "Срок",
    "done_criteria": "Критерий готовности",
    "status": "Статус",
}
STATUS_LABELS = {"done": "Сделано", "accepted": "В работе", "pending": "Ждёт подтверждения"}
EMPTY = "не указано"
# Единственная строка тела SUMMARY пустой встречи (Б-1); её же берёт «Скопировать итог».
NO_DECISIONS = "По итогам встречи решений не зафиксировано."
LEADS = {
    NotificationType.SUMMARY: "Итоги встречи «{series_title}». Ведущий: {host_name}.",
    NotificationType.CONFIRM_REQUEST: "{host_name} просит подтвердить договорённость.",
    NotificationType.CONFIRM_REPEAT: "Вы ещё не подтвердили договорённости со встречи.",
    NotificationType.DUE_TOMORROW: "Завтра срок по договорённости.",
    NotificationType.ITEM_CHANGED: "Ведущий изменил пункт «{what}».",
    NotificationType.ITEM_REASSIGNED: "Пункт больше не на вас.",
    NotificationType.PASSWORD_RESET: "Чтобы задать новый пароль, откройте ссылку.",
}


@dataclass
class Rendered:
    subject: str
    text: str
    html: str


TokenFor = Callable[[str], str]


def _url(token_for: TokenFor, payload: dict[str, Any], query: str = "") -> str:
    token = token_for(payload["link_id"])
    return f"{get_settings().public_base_url.rstrip('/')}/p/{token}{query}"


def _subject(text: str) -> str:
    return " ".join(text.split())[:SUBJECT_MAX]


def _date(value: str | None) -> str:
    return date.fromisoformat(value).strftime("%d.%m.%Y") if value else "срока нет"


def _meeting_day(payload: dict[str, Any]) -> str:
    """Дата встречи по поясу серии (ДД.ММ.ГГГГ): в письме она та же, что у ведущего."""
    start = datetime.fromisoformat(payload["meeting_start"])
    return start.astimezone(ZoneInfo(payload.get("timezone") or "UTC")).strftime("%d.%m.%Y")


def _change_value(field: str, value: str | None) -> str:
    if value is None:
        return "срока нет" if field == "due_date" else EMPTY
    if field == "due_date":
        return _date(value)
    return STATUS_LABELS.get(value, value) if field == "status" else value


def _what(payload: dict[str, Any]) -> str:
    item = payload.get("item") or {}
    return item.get("what") or payload.get("what") or "пункт"


def _item_line(item: dict[str, Any]) -> str:
    who = item.get("assignee_name")
    return f"{item['what']} — {who + ', ' if who else ''}{_date(item.get('due_date'))}"


def _body(token_for: TokenFor, kind: NotificationType, payload: dict[str, Any]) -> list[str]:
    lead = LEADS.get(kind, "")
    lines = (
        [lead.format(**{"series_title": "", "host_name": "", "what": _what(payload), **payload})]
        if lead
        else []
    )
    if kind == NotificationType.HOST_RESPONSE:
        what = (
            f"предлагает новый срок {_date(payload.get('due_date'))}"
            if payload["kind"] == "reschedule"
            else "считает, что пункт не его"
        )
        lines.append(f"{payload['person_name']} {what}: {_what(payload)}.")
        if payload.get("comment"):
            lines.append(f"Комментарий: {payload['comment']}")
        lines.append(f"Открыть пункт: {payload['card_url']}")
    elif kind == NotificationType.PASSWORD_RESET:
        lines.append(payload["url"])
    elif kind == NotificationType.ITEM_CHANGED:
        for field, change in (payload.get("changes") or {}).items():
            before, after = (_change_value(field, change[k]) for k in ("from", "to"))
            lines.append(f"{FIELD_LABELS.get(field, field)}: {before} → {after}")
    elif kind == NotificationType.ITEM_REASSIGNED:
        # Письмо без ссылки (Б-7). Старый payload, где только what, даёт одну строку пункта.
        lines.append(f"Пункт: {_what(payload)}")
        if payload.get("series_title") and payload.get("meeting_start"):
            lines.append(f"Встреча: «{payload['series_title']}», {_meeting_day(payload)}")
    elif kind == NotificationType.SUMMARY and payload.get("no_items"):
        lines.append(NO_DECISIONS)
    else:
        # Фиктивный пункт «пункт» не подставляется для SUMMARY: пустой итог помечен no_items (Б-1).
        fallback = (
            []
            if kind == NotificationType.SUMMARY
            else [payload.get("item") or {"what": _what(payload)}]
        )
        for item in payload.get("items") or fallback:
            lines.append(("→ " if item.get("mine") else "") + _item_line(item))
        if payload.get("link_id") and not payload.get("buttons"):
            lines.append(f"Открыть страницу: {_url(token_for, payload)}")
    return lines


def render(
    parts: list[tuple[NotificationType, dict[str, Any]]],
    issue_token: TokenFor | None = None,
) -> Rendered:
    """Одно письмо из одной или нескольких слитых строк (BR-16) либо дайджест (BR-11). На каждую
    ссылку выпускается свой токен, `issue_token(link_id)` обязан сохранить его хеш.
    """
    issued: dict[str, str] = {}
    make = issue_token or (lambda _link_id: new_token())

    def token_for(link_id: str) -> str:
        if link_id not in issued:
            issued[link_id] = make(link_id)
        return issued[link_id]

    kind, payload = parts[0]
    first = {**payload, "what": _what(payload)}
    subject = SUBJECTS[kind].format(**{"series_title": "", "person_name": "", **first})
    if len(parts) > 1:
        subject = f"{subject} и ещё {len(parts) - 1}"
    text: list[str] = []
    html: list[str] = []
    for kind, payload in parts:
        body = _body(token_for, kind, payload)
        buttons = payload.get("buttons") or []
        names = {
            i["id"]: i["what"]
            for i in payload.get("items") or [payload.get("item") or {}]
            if "id" in i and "what" in i
        }
        links = [
            (
                f"{b['label']} — {names[b['item_id']]}" if b["item_id"] in names else b["label"],
                _url(token_for, payload, b["query"]),
            )
            for b in buttons
        ]
        text.extend([*body, *(f"{label}: {url}" for label, url in links), ""])
        html.extend(f"<p>{escape(line)}</p>" for line in body)
        html.extend(f'<p><a href="{escape(url)}">{escape(label)}</a></p>' for label, url in links)
    return Rendered(
        _subject(subject), "\n".join(text).strip(), f"<html><body>{''.join(html)}</body></html>"
    )
