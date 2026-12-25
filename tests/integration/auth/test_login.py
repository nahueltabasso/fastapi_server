"""login, the account lock, the rate limit and the bearer dependency.

Catálogo: I-20 a I-34.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
import time_machine
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.config import get_settings
from fastapi_base.core.rate_limit import InMemoryRateLimiter
from fastapi_base.core.security.tokens import hash_opaque_token
from fastapi_base.modules.auth.cookies import REFRESH_COOKIE_PATH
from fastapi_base.modules.auth.models import RefreshToken
from fastapi_base.modules.todo.permissions import TodoPermission
from fastapi_base.modules.users.models import LOCK_THRESHOLD
from tests.support.factories import (
    DEFAULT_PASSWORD,
    EMAIL_DOMAIN,
    UserAccount,
    UserFactory,
    auth_headers,
)

AUTH = "/api/v1/auth"
ME = "/api/v1/users/me"
WRONG_PASSWORD = "Wr0ng-Passw0rd!"
UNKNOWN_EMAIL = f"nobody-here@{EMAIL_DOMAIN}"
LOGIN_LIMIT = 10
"""auth/router.py: rate_limit_by_ip("login", limit=10, window_s=60)."""
LEEWAY_SECONDS = 10
TRANSPORT_IP = "127.0.0.1"
"""httpx's ASGITransport reports this as the client address."""


async def _login(
    client: AsyncClient,
    user: UserAccount,
    *,
    password: str | None = None,
    client_type: str = "mobile",
) -> Response:
    return await client.post(
        f"{AUTH}/login",
        json={
            "email": user.email,
            "password": password or user.password,
            "client_type": client_type,
        },
    )


# --------------------------------------------------------------------------- #
# I-20 a I-22: what a successful login hands back
# --------------------------------------------------------------------------- #
async def test_a_web_login_answers_with_the_refresh_token_in_the_body(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-20: besides the cookie, a deliberate decision since be89f38."""
    user = await users.make_user("web")

    response = await client.post(
        f"{AUTH}/login",
        json={"email": user.email, "password": user.password, "client_type": "web"},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == get_settings().access_token_ttl_minutes * 60
    assert body["refresh_token"]


async def test_the_login_email_is_case_insensitive(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-20."""
    user = await users.make_user("casing")

    response = await client.post(
        f"{AUTH}/login",
        json={"email": user.email.upper(), "password": user.password},
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    "attribute",
    ["HttpOnly", "Secure", "SameSite=strict", f"Path={REFRESH_COOKIE_PATH}"],
)
async def test_the_web_refresh_cookie_is_hardened(
    users: UserFactory, client: AsyncClient, attribute: str
) -> None:
    """I-20."""
    user = await users.make_user("webcookie")

    response = await client.post(
        f"{AUTH}/login",
        json={"email": user.email, "password": user.password, "client_type": "web"},
    )

    cookie = response.headers["set-cookie"]
    assert get_settings().refresh_cookie_name in cookie
    assert attribute in cookie


async def test_a_mobile_login_returns_the_refresh_token_in_the_body(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-21."""
    user = await users.make_user("mob")

    response = await _login(client, user, client_type="mobile")

    assert response.status_code == 200
    assert response.json()["refresh_token"]
    assert "set-cookie" not in response.headers


async def test_the_session_row_records_the_client_and_stores_only_a_hash(
    users: UserFactory, client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-22."""
    user = await users.make_user("recorded")

    result = await users.login(user, client_type="mobile")

    stored = await db_session.scalar(
        select(RefreshToken).where(RefreshToken.user_id == user.id)
    )
    assert stored is not None
    assert stored.client_type == "mobile"
    assert stored.ip == TRANSPORT_IP
    assert stored.user_agent
    assert result.refresh_token is not None
    assert stored.token_hash == hash_opaque_token(result.refresh_token)
    assert stored.token_hash != result.refresh_token


# --------------------------------------------------------------------------- #
# I-23 a I-29: refusals
# --------------------------------------------------------------------------- #
async def test_a_wrong_password_is_refused_and_counted(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-23."""
    user = await users.make_user("counted")

    response = await _login(client, user, password=WRONG_PASSWORD)

    assert response.status_code == 401
    assert response.json()["error_code"] == "INVALID_CREDENTIALS"
    assert (await users.reload(user.id)).failed_login_count == 1


async def test_an_unknown_address_is_answered_exactly_like_a_wrong_password(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-24: anything else would say which addresses are registered."""
    user = await users.make_user("silent")

    wrong = await _login(client, user, password=WRONG_PASSWORD)
    unknown = await client.post(
        f"{AUTH}/login", json={"email": UNKNOWN_EMAIL, "password": DEFAULT_PASSWORD}
    )

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["message"] == unknown.json()["message"]
    assert wrong.json()["error_code"] == unknown.json()["error_code"]


async def test_an_unverified_account_cannot_log_in(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-25: this answer is distinguishable from a wrong password; see X-05."""
    user = await users.make_user("unverified", verified=False, active=False)

    response = await _login(client, user)

    assert response.status_code == 403
    assert response.json()["error_code"] == "EMAIL_NOT_VERIFIED"


async def test_the_account_locks_after_the_fifth_failure(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-26: the correct password no longer helps once the lock is on."""
    user = await users.make_user("locked")
    for _ in range(LOCK_THRESHOLD):  # plumbing: the assertion is on what follows
        await _login(client, user, password=WRONG_PASSWORD)

    response = await _login(client, user)

    assert response.status_code == 423
    assert response.json()["error_code"] == "USER_LOCKED"


async def test_a_correct_password_clears_earlier_failures(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-27."""
    user = await users.make_user("recovers")
    await _login(client, user, password=WRONG_PASSWORD)
    await _login(client, user, password=WRONG_PASSWORD)

    response = await _login(client, user)

    assert response.status_code == 200
    assert (await users.reload(user.id)).failed_login_count == 0


async def test_a_deactivated_account_is_refused_with_the_right_password(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-28."""
    user = await users.make_user("dormant", active=False)

    response = await _login(client, user)

    assert response.status_code == 401
    assert response.json()["error_code"] == "INVALID_CREDENTIALS"


@pytest.mark.parametrize("client_type", ["desktop", "WEB", ""])
async def test_an_unknown_client_type_is_a_validation_error(
    users: UserFactory, client: AsyncClient, client_type: str
) -> None:
    """I-29."""
    user = await users.make_user("badclient")

    response = await _login(client, user, client_type=client_type)

    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# I-30: rate limit
# --------------------------------------------------------------------------- #
async def test_the_eleventh_login_from_one_ip_is_rate_limited(
    client: AsyncClient, rate_limited: InMemoryRateLimiter
) -> None:
    """I-30: the real InMemoryRateLimiter is installed for this test only."""
    payload = {"email": UNKNOWN_EMAIL, "password": DEFAULT_PASSWORD}
    allowed = [
        (await client.post(f"{AUTH}/login", json=payload)).status_code
        for _ in range(LOGIN_LIMIT)
    ]

    blocked = await client.post(f"{AUTH}/login", json=payload)

    assert 429 not in allowed
    assert blocked.status_code == 429
    assert blocked.json()["error_code"] == "RATE_LIMITED"


async def test_the_rate_limit_is_off_for_every_other_test(
    client: AsyncClient,
) -> None:
    """I-30: guards the NoOpRateLimiter default, without which the suite starves."""
    payload = {"email": UNKNOWN_EMAIL, "password": DEFAULT_PASSWORD}

    statuses = [
        (await client.post(f"{AUTH}/login", json=payload)).status_code
        for _ in range(LOGIN_LIMIT + 5)
    ]

    assert statuses == [401] * (LOGIN_LIMIT + 5)


# --------------------------------------------------------------------------- #
# I-31 a I-34: the access token on a protected route
# --------------------------------------------------------------------------- #
async def test_a_request_without_a_token_is_refused(client: AsyncClient) -> None:
    """I-31."""
    response = await client.get(ME)

    assert response.status_code == 401
    assert response.json()["message"] == "Missing credentials"


@pytest.mark.parametrize(
    "header",
    [
        {"Authorization": "Bearer not-a-jwt"},
        {"Authorization": "Bearer a.b.c"},
    ],
    ids=["garbage", "three-parts"],
)
async def test_a_malformed_bearer_token_is_refused(
    client: AsyncClient, header: dict[str, str]
) -> None:
    """I-32."""
    response = await client.get(ME, headers=header)

    assert response.status_code == 401
    assert response.json()["message"] == "Invalid token"


async def test_an_expired_access_token_is_refused_although_the_session_lives(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-33."""
    ttl_minutes = get_settings().access_token_ttl_minutes
    user = await users.make_user("expiring")
    session = await users.login(user)

    with time_machine.travel(
        timedelta(minutes=ttl_minutes, seconds=LEEWAY_SECONDS + 1), tick=False
    ):
        response = await client.get(ME, headers=session.headers)

    assert response.status_code == 401


async def test_me_describes_the_caller(users: UserFactory, client: AsyncClient) -> None:
    """I-34."""
    user = await users.make_user("whoami")
    session = await users.login(user)

    response = await client.get(ME, headers=auth_headers(session.access_token))

    body = response.json()
    assert response.status_code == 200
    assert body["id"] == user.id
    assert body["email"] == user.email
    assert body["has_password"] is True
    assert body["permissions"] == sorted([TodoPermission.READ, TodoPermission.WRITE])
