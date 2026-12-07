"""core/email.py: the SMTP sender, without an SMTP server.

Catálogo: U-26 a U-28.
"""

from __future__ import annotations

from email.message import EmailMessage
from typing import Any
from unittest.mock import AsyncMock

import aiosmtplib
import pytest
from pydantic import SecretStr

from fastapi_base.core.config import Settings, get_settings
from fastapi_base.core.email import SmtpEmailSender

TO = "recipient@example.org"
SUBJECT = "Confirm your account"
BODY = "Click the link"
PASSWORD = "smtp-secret"


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Replace aiosmtplib.send for the duration of the test."""
    mock = AsyncMock(return_value=None)
    monkeypatch.setattr(aiosmtplib, "send", mock)
    return mock


def _await(send: AsyncMock) -> Any:
    """The recorded call, once we know there was one."""
    assert send.await_args is not None, "aiosmtplib.send was never awaited"
    return send.await_args


def _settings(*, password: str | None = PASSWORD) -> Settings:
    return get_settings().model_copy(
        update={
            "smtp_host": "smtp.example.org",
            "smtp_port": 2525,
            "smtp_username": "mailer",
            "smtp_password": None if password is None else SecretStr(password),
            "smtp_start_tls": True,
            "mail_from": "FastAPI Base <no-reply@example.org>",
        }
    )


async def test_without_a_password_nothing_is_sent(send: AsyncMock) -> None:
    """U-26: a relay that needs no authentication never receives anything."""
    sender = SmtpEmailSender(settings=_settings(password=None))

    await sender.send(TO, SUBJECT, BODY)

    send.assert_not_awaited()


async def test_the_message_is_handed_to_aiosmtplib_with_the_configured_server(
    send: AsyncMock,
) -> None:
    """U-27."""
    sender = SmtpEmailSender(settings=_settings())

    await sender.send(TO, SUBJECT, BODY)

    send.assert_awaited_once()
    kwargs: dict[str, Any] = dict(_await(send).kwargs)
    assert kwargs["hostname"] == "smtp.example.org"
    assert kwargs["port"] == 2525
    assert kwargs["username"] == "mailer"
    assert kwargs["password"] == PASSWORD
    assert kwargs["start_tls"] is True


async def test_the_message_carries_the_expected_headers_and_body(
    send: AsyncMock,
) -> None:
    """U-27."""
    sender = SmtpEmailSender(settings=_settings())

    await sender.send(TO, SUBJECT, BODY)

    message: EmailMessage = _await(send).args[0]
    assert message["From"] == "FastAPI Base <no-reply@example.org>"
    assert message["To"] == TO
    assert message["Subject"] == SUBJECT
    assert message.get_content().strip() == BODY


async def test_the_plaintext_password_never_reaches_the_message(
    send: AsyncMock,
) -> None:
    """U-27: it belongs in the SMTP handshake, not in the e-mail."""
    sender = SmtpEmailSender(settings=_settings())

    await sender.send(TO, SUBJECT, BODY)

    message: EmailMessage = _await(send).args[0]
    assert PASSWORD not in str(message)


@pytest.mark.parametrize(
    "error",
    [
        aiosmtplib.SMTPException("relay refused"),
        aiosmtplib.SMTPConnectError("no route"),
        OSError("connection reset"),
    ],
    ids=["smtp", "connect", "os"],
)
async def test_a_delivery_failure_is_swallowed(
    send: AsyncMock, error: Exception
) -> None:
    """U-28: a bounced e-mail must not fail the request that triggered it."""
    send.side_effect = error
    sender = SmtpEmailSender(settings=_settings())

    await sender.send(TO, SUBJECT, BODY)
