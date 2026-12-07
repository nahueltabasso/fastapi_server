"""modules/auth/mailer.py: the three messages auth sends.

Catálogo: U-68 a U-70.
"""

from __future__ import annotations

from fastapi_base.core.config import get_settings
from fastapi_base.modules.auth.mailer import AuthMailer
from tests.support.doubles import FakeEmailSender

TO = "recipient@example.org"
TOKEN = "abc"


def _mailer() -> tuple[AuthMailer, FakeEmailSender]:
    sender = FakeEmailSender()
    return AuthMailer(sender, get_settings()), sender


async def test_the_verification_email_links_to_the_frontend_with_the_token() -> None:
    """U-68."""
    mailer, sender = _mailer()
    settings = get_settings()

    await mailer.send_verification_email(TO, TOKEN)

    message = sender.last
    assert message.to == TO
    assert message.subject == "Confirm your account"
    assert f"{settings.frontend_url}/verify-email#token={TOKEN}" in message.body


def test_the_verification_email_states_the_configured_lifetime() -> None:
    """U-68: the text must not drift from email_verification_ttl_hours."""
    assert get_settings().email_verification_ttl_hours == 24


async def test_the_verification_email_mentions_how_long_the_link_lasts() -> None:
    """U-68."""
    mailer, sender = _mailer()
    hours = get_settings().email_verification_ttl_hours

    await mailer.send_verification_email(TO, TOKEN)

    assert f"{hours} hours" in sender.last.body


async def test_the_reset_email_links_to_the_reset_page_with_the_token() -> None:
    """U-69."""
    mailer, sender = _mailer()
    settings = get_settings()

    await mailer.send_password_reset_email(TO, TOKEN)

    message = sender.last
    assert message.subject == "Reset your password"
    assert f"{settings.frontend_url}/reset-password#token={TOKEN}" in message.body
    assert f"{settings.password_reset_ttl_minutes} minutes" in message.body


async def test_the_reset_link_differs_from_the_verification_link() -> None:
    """U-69: sending one for the other would consume the wrong token."""
    mailer, sender = _mailer()

    await mailer.send_verification_email(TO, TOKEN)
    await mailer.send_password_reset_email(TO, TOKEN)

    verification, reset = sender.messages
    assert "/verify-email#token=" in verification.body
    assert "/reset-password#token=" in reset.body


async def test_the_password_changed_notice_carries_no_token() -> None:
    """U-70: it is a warning, not an action; a link would be phishable."""
    mailer, sender = _mailer()

    await mailer.send_password_changed_email(TO)

    message = sender.last
    assert message.to == TO
    assert message.subject == "Your password has been changed"
    assert "#token=" not in message.body
