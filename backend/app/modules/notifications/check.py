"""Проверка почты на сервере: отправляет одно тестовое письмо с текущими SMTP_*.

docker compose -f compose.yaml exec worker python -m app.modules.notifications.check you@example.ru
"""

import smtplib
import sys
from email.message import EmailMessage
from email.utils import formataddr
from urllib.parse import urlsplit

from app.core.config import get_settings
from app.modules.notifications.sender import FROM_NAME, MailError, smtp_session


def warnings() -> list[str]:
    settings = get_settings()
    found = []
    if urlsplit(settings.public_base_url).hostname in (None, "localhost", "127.0.0.1"):
        found.append(
            f"PUBLIC_BASE_URL={settings.public_base_url}: ссылки в письмах не откроются у адресатов"
        )
    if settings.mail_from.endswith(("@localhost", "@example.com")):
        found.append(f"MAIL_FROM={settings.mail_from}: укажите адрес, подтверждённый у провайдера")
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 1 or "@" not in argv[0]:
        print("Укажите адрес: python -m app.modules.notifications.check you@example.ru")
        return 2
    settings = get_settings()
    for line in warnings():
        print(f"Внимание: {line}")
    if not settings.smtp_host:
        print("SMTP_HOST пуст: письма только пишутся в лог")
        return 1
    message = EmailMessage()
    message["Subject"] = "Проверка почты"
    message["From"] = formataddr((FROM_NAME, settings.mail_from))
    message["To"] = argv[0]
    message.set_content("Почта сервиса «Договорились» настроена.")
    try:
        with smtp_session() as smtp:
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException, MailError) as exc:
        print(f"Не отправлено: {type(exc).__name__}: {exc}")
        return 1
    print(f"Письмо принято сервером {settings.smtp_host}:{settings.smtp_port}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
