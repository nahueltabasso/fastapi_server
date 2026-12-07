"""refresh, reuse detection and the two logouts.

Catálogo: I-35 a I-43.
"""

from __future__ import annotations

from datetime import timedelta

import time_machine
from httpx import AsyncClient, Response

from fastapi_base.core.config import get_settings
from fastapi_base.modules.auth.sessions import REUSE_GRACE
from tests.support.factories import CSRF_HEADER, UserFactory

AUTH = "/api/v1/auth"
ME = "/api/v1/users/me"


async def _refresh(client: AsyncClient, token: str) -> Response:
    return await client.post(f"{AUTH}/refresh", json={"refresh_token": token})


async def _refresh_at(client: AsyncClient, token: str, offset: timedelta) -> Response:
    with time_machine.travel(offset, tick=False):
        return await _refresh(client, token)


# --------------------------------------------------------------------------- #
# I-35 a I-37: rotation
# --------------------------------------------------------------------------- #
async def test_a_mobile_client_refreshes_through_the_body(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-35."""
    session = await users.login(await users.make_user("rot"))
    assert session.refresh_token is not None

    response = await _refresh(client, session.refresh_token)

    body = response.json()
    assert response.status_code == 200
    assert body["refresh_token"] != session.refresh_token
    assert body["access_token"] != session.access_token


async def test_the_rotated_access_token_works(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-35."""
    session = await users.login(await users.make_user("rot2"))
    assert session.refresh_token is not None

    rotated = (await _refresh(client, session.refresh_token)).json()

    me = await client.get(
        ME, headers={"Authorization": f"Bearer {rotated['access_token']}"}
    )
    assert me.status_code == 200


async def test_a_web_client_refreshes_through_the_cookie_with_the_csrf_header(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-36."""
    user = await users.make_user("webrot")
    await users.login(user, client_type="web")

    response = await client.post(f"{AUTH}/refresh", headers=CSRF_HEADER)

    assert response.status_code == 200
    assert response.json()["refresh_token"] is None
    assert get_settings().refresh_cookie_name in response.headers["set-cookie"]


async def test_the_cookie_alone_is_refused_without_the_csrf_header(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-37: otherwise the cookie would ride along on a cross-site request."""
    user = await users.make_user("csrf")
    await users.login(user, client_type="web")

    response = await client.post(f"{AUTH}/refresh")

    assert response.status_code == 401
    assert response.json()["message"] == "Missing CSRF header"


async def test_refreshing_with_neither_cookie_nor_body_is_refused(
    client: AsyncClient,
) -> None:
    """I-37."""
    response = await client.post(f"{AUTH}/refresh")

    assert response.status_code == 401
    assert response.json()["message"] == "Missing refresh token"


async def test_logging_out_with_neither_cookie_nor_body_is_refused(
    client: AsyncClient,
) -> None:
    """I-37: /logout reads the token the same way."""
    response = await client.post(f"{AUTH}/logout")

    assert response.status_code == 401
    assert response.json()["message"] == "Missing refresh token"


# --------------------------------------------------------------------------- #
# I-38 a I-40: reuse and expiry
# --------------------------------------------------------------------------- #
async def test_a_replay_inside_the_grace_window_spares_the_family(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-38: a client that retried must not be logged out everywhere."""
    session = await users.login(await users.make_user("grace"))
    assert session.refresh_token is not None
    rotated = (await _refresh(client, session.refresh_token)).json()

    replay = await _refresh(client, session.refresh_token)

    assert replay.status_code == 401
    assert (await _refresh(client, rotated["refresh_token"])).status_code == 200


async def test_a_replay_after_the_grace_window_burns_the_family(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-39: a replayed token is treated as stolen."""
    session = await users.login(await users.make_user("stolen"))
    assert session.refresh_token is not None
    rotated = (await _refresh(client, session.refresh_token)).json()
    past_grace = REUSE_GRACE + timedelta(seconds=1)

    replay = await _refresh_at(client, session.refresh_token, past_grace)

    assert replay.status_code == 401
    assert (await _refresh(client, rotated["refresh_token"])).status_code == 401


async def test_a_burnt_family_also_kills_its_access_token(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-39."""
    session = await users.login(await users.make_user("revoked"))
    assert session.refresh_token is not None
    rotated = (await _refresh(client, session.refresh_token)).json()
    headers = {"Authorization": f"Bearer {rotated['access_token']}"}
    assert (await client.get(ME, headers=headers)).status_code == 200

    await _refresh_at(client, session.refresh_token, REUSE_GRACE + timedelta(seconds=1))

    assert (await client.get(ME, headers=headers)).status_code == 401


async def test_an_expired_refresh_token_is_refused(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-40."""
    ttl_days = get_settings().refresh_token_ttl_days
    session = await users.login(await users.make_user("stale"))
    assert session.refresh_token is not None

    response = await _refresh_at(
        client, session.refresh_token, timedelta(days=ttl_days, seconds=1)
    )

    assert response.status_code == 401


async def test_an_unknown_refresh_token_is_refused(client: AsyncClient) -> None:
    """I-40."""
    assert (await _refresh(client, "z" * 43)).status_code == 401


# --------------------------------------------------------------------------- #
# I-41 a I-43: logout
# --------------------------------------------------------------------------- #
async def test_logout_kills_the_session_it_was_given(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-41."""
    session = await users.login(await users.make_user("out"))
    assert session.refresh_token is not None
    assert (await client.get(ME, headers=session.headers)).status_code == 200

    response = await client.post(
        f"{AUTH}/logout", json={"refresh_token": session.refresh_token}
    )

    assert response.status_code == 204
    assert (await _refresh(client, session.refresh_token)).status_code == 401
    assert (await client.get(ME, headers=session.headers)).status_code == 401


async def test_a_web_logout_clears_the_cookie(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-41."""
    user = await users.make_user("webout")
    await users.login(user, client_type="web")

    response = await client.post(f"{AUTH}/logout", headers=CSRF_HEADER)

    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert (await client.post(f"{AUTH}/refresh", headers=CSRF_HEADER)).status_code == (
        401
    )


async def test_logging_out_an_unknown_token_says_nothing(client: AsyncClient) -> None:
    """I-42: answering differently would confirm a token exists."""
    response = await client.post(f"{AUTH}/logout", json={"refresh_token": "z" * 43})

    assert response.status_code == 204


async def test_logout_all_closes_every_session_of_the_user(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-43."""
    user = await users.make_user("everywhere")
    phone = await users.login(user)
    laptop = await users.login(user)
    assert phone.refresh_token is not None
    assert laptop.refresh_token is not None

    response = await client.post(f"{AUTH}/logout-all", headers=laptop.headers)

    assert response.status_code == 204
    assert (await client.get(ME, headers=phone.headers)).status_code == 401
    assert (await client.get(ME, headers=laptop.headers)).status_code == 401
    assert (await _refresh(client, phone.refresh_token)).status_code == 401
    assert (await _refresh(client, laptop.refresh_token)).status_code == 401


async def test_logout_all_needs_an_access_token(client: AsyncClient) -> None:
    """I-43."""
    assert (await client.post(f"{AUTH}/logout-all")).status_code == 401


async def test_logout_all_spares_other_users(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-43."""
    mine = await users.login(await users.make_user("mine"))
    theirs = await users.login(await users.make_user("theirs"))

    await client.post(f"{AUTH}/logout-all", headers=mine.headers)

    assert (await client.get(ME, headers=theirs.headers)).status_code == 200
