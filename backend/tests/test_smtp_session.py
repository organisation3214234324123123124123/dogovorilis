"""Соединение с почтовым сервером: STARTTLS до входа, пароль не уходит открытым текстом."""

import smtplib
import ssl
import uuid
from typing import Any

import pytest

from app.core.config import get_settings
from app.modules.notifications import check, sender
from app.modules.notifications.models import NotificationType
from tests.factories import World, make_notification

pytestmark = pytest.mark.fr("infra")


class Server:
    """Как настоящий smtplib: расширения известны только после приветствия."""

    starttls_offered = True
    login_error: Exception | None = None

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.context: ssl.SSLContext | None = None

    def __call__(self, *_a: Any, **_kw: Any) -> "Server":
        self.greeted = False
        return self

    def __enter__(self) -> "Server":
        return self

    def __exit__(self, *_exc: Any) -> None: ...

    def ehlo_or_helo_if_needed(self) -> None:
        self.greeted = True

    def has_extn(self, name: str) -> bool:
        return self.greeted and self.starttls_offered and name == "starttls"

    def starttls(self, *, context: ssl.SSLContext) -> None:
        self.context = context
        self.calls.append("starttls")

    def login(self, *_a: Any) -> None:
        if self.login_error:
            raise self.login_error
        self.calls.append("login")

    def send_message(self, _message: Any) -> None:
        self.calls.append("send")


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, settings_reset: None) -> Server:
    fake = Server()
    monkeypatch.setattr(smtplib, "SMTP", fake)
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "mailer")
    monkeypatch.setenv("SMTP_PASSWORD", "test-only")
    get_settings.cache_clear()
    return fake


def reset_mail(world: World):
    return make_notification(
        world.db,
        id=uuid.uuid4(),
        type=NotificationType.PASSWORD_RESET,
        recipient_user_id=world.user.id,
        payload={"url": "http://app.test/reset-password?token=t"},
    )


def test_starttls_goes_before_login_and_checks_certificate(world: World, server: Server) -> None:
    sender.deliver(reset_mail(world))
    assert server.calls == ["starttls", "login", "send"]
    assert server.context is not None
    assert server.context.verify_mode == ssl.CERT_REQUIRED
    assert server.context.check_hostname


def test_password_is_not_sent_without_encryption(world: World, server: Server) -> None:
    server.starttls_offered = False
    with pytest.raises(sender.TransientMailError, match="STARTTLS"):
        sender.deliver(reset_mail(world))
    assert server.calls == []


def test_wrong_smtp_password_keeps_mail_for_retry(world: World, server: Server) -> None:
    server.login_error = smtplib.SMTPAuthenticationError(535, b"bad credentials")
    with pytest.raises(sender.TransientMailError, match="535"):
        sender.deliver(reset_mail(world))


def test_check_command_sends_letter_and_warns_about_links(
    server: Server, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8080")
    get_settings.cache_clear()
    assert check.main(["me@mail.test"]) == 0
    assert server.calls == ["starttls", "login", "send"]
    assert "PUBLIC_BASE_URL" in capsys.readouterr().out


def test_check_command_reports_failure_without_password(
    server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    server.login_error = smtplib.SMTPAuthenticationError(535, b"bad credentials")
    assert check.main(["me@mail.test"]) == 1
    out = capsys.readouterr().out
    assert "535" in out
    assert "test-only" not in out


def test_check_command_without_server(
    monkeypatch: pytest.MonkeyPatch, settings_reset: None, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SMTP_HOST", "")
    get_settings.cache_clear()
    assert check.main(["me@mail.test"]) == 1
    assert check.main([]) == 2
    assert "SMTP_HOST" in capsys.readouterr().out
