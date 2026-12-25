"""forgot-password, reset-password and change-password.

Catálogo: I-44 a I-51.
"""

from __future__ import annotations

from datetime import timedelta

import time_machine
from httpx import AsyncClient

from fastapi_base.core.config import get_settings
from fastapi_base.core.rate_limit import InMemoryRateLimiter
from fastapi_base.modules.auth.cookies import CSRF_HEADER_VALUE
from tests.support.factories import DEFAULT_PASSWORD, EMAIL_DOMAIN, UserFactory
from tests.support.fakes import FakeEmailSender

AUTH = "/api/v1/auth"
ME = "/api/v1/users/me"
NEW_PASSWORD = "Rotated-Passw0rd!"
UNKNOWN_EMAIL = f"nobody-here@{EMAIL_DOMAIN}"
CSRF_HEADER = {"X-Requested-With": CSRF_HEADER_VALUE}
FORGOT_LIMIT = 20
"""auth/router.py: rate_limit_by_ip("forgot-password", limit=20, window_s=3600)."""


def _reset_body(
    token: str, *, new: str = NEW_PASSWORD, confirm: str | None = None
) -> dict[str, str]:
    return {
        "token": token,
        "new_password": new,
        "confirm_password": confirm if confirm is not None else new,
    }


def _change_body(
    *, old: str = DEFAULT_PASSWORD, new: str = NEW_PASSWORD, confirm: str | None = None
) -> dict[str, str]:
    return {
        "old_password": old,
        "new_password": new,
        "confirm_password": confirm if confirm is not None else new,
    }


async def _forgot(client: AsyncClient, email: str) -> None:
    response = await client.post(
        f"{AUTH}/password/forgot-password", params={"email": email}
    )
    assert response.status_code == 202, response.text


# --------------------------------------------------------------------------- #
# I-44 a I-45: forgot-password
# --------------------------------------------------------------------------- #
async def test_forgetting_a_password_mails_a_reset_link(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-44."""
    user = await users.make_user("forgot")

    await _forgot(client, user.email)

    message = emails.last_to(user.email)
    assert message.subject == "Reset your password"
    assert message.token


async def test_an_unverified_account_cannot_request_a_reset(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-45: an unknown address answers 404 instead; see X-04."""
    user = await users.make_user("notyet", verified=False, active=False)

    response = await client.post(
        f"{AUTH}/password/forgot-password", params={"email": user.email}
    )

    assert response.status_code == 401
    assert emails.messages == []


# --------------------------------------------------------------------------- #
# I-46 a I-48: reset-password
# --------------------------------------------------------------------------- #
async def test_a_reset_swaps_the_password(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-46."""
    user = await users.make_user("reset")
    await _forgot(client, user.email)

    response = await client.post(
        f"{AUTH}/password/reset-password",
        json=_reset_body(emails.token_for(user.email)),
    )

    assert response.status_code == 204
    old = await client.post(
        f"{AUTH}/login", json={"email": user.email, "password": DEFAULT_PASSWORD}
    )
    new = await client.post(
        f"{AUTH}/login", json={"email": user.email, "password": NEW_PASSWORD}
    )
    assert old.status_code == 401
    assert new.status_code == 200


async def test_a_reset_revokes_the_sessions_that_were_already_open(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-46: whoever reset it may not be who held those sessions."""
    user = await users.make_user("kicked")
    session = await users.login(user)
    assert (await client.get(ME, headers=session.headers)).status_code == 200
    await _forgot(client, user.email)

    await client.post(
        f"{AUTH}/password/reset-password",
        json=_reset_body(emails.token_for(user.email)),
    )

    assert (await client.get(ME, headers=session.headers)).status_code == 401


async def test_a_reset_notifies_the_account(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-46."""
    user = await users.make_user("notified")
    await _forgot(client, user.email)

    await client.post(
        f"{AUTH}/password/reset-password",
        json=_reset_body(emails.token_for(user.email)),
    )

    assert emails.last_to(user.email).subject == "Your password has been changed"


async def test_a_reset_unlocks_a_locked_account(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-46: today a reset is the only way back in; see the pending A2 policy."""
    user = await users.make_user("unlocked", locked=True, failed_logins=5)
    await _forgot(client, user.email)

    await client.post(
        f"{AUTH}/password/reset-password",
        json=_reset_body(emails.token_for(user.email)),
    )

    reloaded = await users.reload(user.id)
    assert reloaded.user_locked is False
    assert reloaded.failed_login_count == 0


async def test_a_reset_token_works_only_once(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-47."""
    user = await users.make_user("once")
    await _forgot(client, user.email)
    body = _reset_body(emails.token_for(user.email))
    await client.post(f"{AUTH}/password/reset-password", json=body)

    second = await client.post(f"{AUTH}/password/reset-password", json=body)

    assert second.status_code == 401
    assert second.json()["error_code"] == "INVALID_TOKEN"


async def test_a_reset_token_expires_after_its_ttl(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-47."""
    ttl_minutes = get_settings().password_reset_ttl_minutes
    user = await users.make_user("expired")
    await _forgot(client, user.email)
    body = _reset_body(emails.token_for(user.email))

    with time_machine.travel(timedelta(minutes=ttl_minutes, seconds=1), tick=False):
        response = await client.post(f"{AUTH}/password/reset-password", json=body)

    assert response.status_code == 401
    assert response.json()["error_code"] == "INVALID_TOKEN"


async def test_a_reset_with_a_mismatched_confirmation_is_refused(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-47."""
    user = await users.make_user("mismatch")
    await _forgot(client, user.email)

    response = await client.post(
        f"{AUTH}/password/reset-password",
        json=_reset_body(emails.token_for(user.email), confirm="S0mething-Different!"),
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == "PASSWORD_NOT_MATCH"


async def test_a_reset_refused_by_the_policy_leaves_the_token_usable(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-48: the rollback also puts the consumed token back."""
    user = await users.make_user("weakreset")
    await _forgot(client, user.email)
    token = emails.token_for(user.email)
    weak = f"{user.email.split('@')[0]}-1234"

    refused = await client.post(
        f"{AUTH}/password/reset-password", json=_reset_body(token, new=weak)
    )
    retry = await client.post(
        f"{AUTH}/password/reset-password", json=_reset_body(token)
    )

    assert refused.status_code == 400
    assert refused.json()["error_code"] == "PASSWORD_POLICY_VIOLATION"
    assert retry.status_code == 204


# --------------------------------------------------------------------------- #
# I-49 a I-50: change-password
# --------------------------------------------------------------------------- #
async def test_changing_the_password_closes_every_session_including_this_one(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-49: change_password calls end_all without `keep`."""
    user = await users.make_user("changer")
    session = await users.login(user)

    response = await client.post(
        f"{AUTH}/password/change-password",
        json=_change_body(),
        headers=session.headers,
    )

    assert response.status_code == 204
    assert (await client.get(ME, headers=session.headers)).status_code == 401


async def test_the_new_password_logs_in_and_the_old_one_does_not(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-49."""
    user = await users.make_user("changer2")
    session = await users.login(user)
    await client.post(
        f"{AUTH}/password/change-password",
        json=_change_body(),
        headers=session.headers,
    )

    old = await client.post(
        f"{AUTH}/login", json={"email": user.email, "password": DEFAULT_PASSWORD}
    )
    new = await client.post(
        f"{AUTH}/login", json={"email": user.email, "password": NEW_PASSWORD}
    )

    assert old.status_code == 401
    assert new.status_code == 200


async def test_a_password_change_notifies_the_account(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-49."""
    user = await users.make_user("told")
    session = await users.login(user)
    emails.clear()

    await client.post(
        f"{AUTH}/password/change-password",
        json=_change_body(),
        headers=session.headers,
    )

    assert emails.last_to(user.email).subject == "Your password has been changed"


async def test_a_web_password_change_clears_the_refresh_cookie(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-49: every session is closed, so the browser must not keep a dead cookie."""
    user = await users.make_user("webchange")
    session = await users.login(user, client_type="web")

    response = await client.post(
        f"{AUTH}/password/change-password",
        json=_change_body(),
        headers=session.headers,
    )

    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert (await client.post(f"{AUTH}/refresh", headers=CSRF_HEADER)).status_code == (
        401
    )


async def test_a_wrong_current_password_is_refused(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-50."""
    user = await users.make_user("wrongold")
    session = await users.login(user)

    response = await client.post(
        f"{AUTH}/password/change-password",
        json=_change_body(old="N0t-My-Passw0rd!"),
        headers=session.headers,
    )

    # 400, not 401: a 401 would make the client think the session expired.
    assert response.status_code == 400
    assert response.json()["error_code"] == "INVALID_CURRENT_PASSWORD"
    assert response.json()["message"] == "Invalid current password"
    assert (await client.get(ME, headers=session.headers)).status_code == 200


async def test_a_mismatched_confirmation_is_refused_on_change(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-50."""
    user = await users.make_user("mismatch2")
    session = await users.login(user)

    response = await client.post(
        f"{AUTH}/password/change-password",
        json=_change_body(confirm="S0mething-Different!"),
        headers=session.headers,
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == "PASSWORD_NOT_MATCH"


async def test_changing_the_password_needs_an_access_token(
    client: AsyncClient,
) -> None:
    """I-50."""
    response = await client.post(
        f"{AUTH}/password/change-password", json=_change_body()
    )

    assert response.status_code == 401


# --------------------------------------------------------------------------- #
# I-51: rate limit
# --------------------------------------------------------------------------- #
async def test_the_twenty_first_forgot_password_from_one_ip_is_rate_limited(
    client: AsyncClient, rate_limited: InMemoryRateLimiter
) -> None:
    """I-51: limit=20 per hour, so the 21st is refused."""
    allowed = [
        (
            await client.post(
                f"{AUTH}/password/forgot-password", params={"email": UNKNOWN_EMAIL}
            )
        ).status_code
        for _ in range(FORGOT_LIMIT)
    ]

    blocked = await client.post(
        f"{AUTH}/password/forgot-password", params={"email": UNKNOWN_EMAIL}
    )

    assert 429 not in allowed
    assert blocked.status_code == 429
    assert blocked.json()["error_code"] == "RATE_LIMITED"
