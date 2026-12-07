"""/users: the profile, the admin-only search, deactivation and role removal.

Catálogo: I-58 a I-68.

"Denegado" is the answer `require` gives today (401); the status it should give
is the defect X-02, which is out of scope here.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.modules.users.models import Role
from tests.support.factories import DEFAULT_PASSWORD, UserFactory

USERS = "/api/v1/users"
TODO = "/api/v1/todo"
AUTH = "/api/v1/auth"
DEFAULT_LIMIT = 10
DENIED = 401
"""require() raises UNAUTHORIZED; see X-02."""


# --------------------------------------------------------------------------- #
# I-58 a I-60: the profile
# --------------------------------------------------------------------------- #
async def test_updating_my_username_is_reflected_and_audited(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-58."""
    user = await users.make_user("renamer")
    headers = await users.headers_for(user)

    response = await client.patch(
        f"{USERS}/me", json={"username": "renamed"}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["username"] == "renamed"
    reloaded = await users.reload(user.id)
    assert reloaded.username == "renamed"
    assert reloaded.updated_user == str(user.id)


async def test_the_change_is_visible_on_the_next_request(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-58."""
    user = await users.make_user("renamer2")
    headers = await users.headers_for(user)
    await client.patch(f"{USERS}/me", json={"username": "renamed2"}, headers=headers)

    response = await client.get(f"{USERS}/me", headers=headers)

    assert response.json()["username"] == "renamed2"


@pytest.mark.parametrize(
    ("body", "case"),
    [
        ({"username": "ab"}, "username under min_length"),
        ({"username": "u" * 51}, "username over max_length"),
        ({"email": "new@example.org"}, "the e-mail cannot be changed here"),
    ],
)
async def test_an_invalid_profile_update_is_refused(
    users: UserFactory, client: AsyncClient, body: dict[str, str], case: str
) -> None:
    """I-59."""
    headers = await users.headers_for(await users.make_user("badpatch"))

    response = await client.patch(f"{USERS}/me", json=body, headers=headers)

    assert response.status_code == 422, case


async def test_taking_another_users_username_conflicts(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-60."""
    taken = await users.make_user("taken")
    headers = await users.headers_for(await users.make_user("thief"))

    response = await client.patch(
        f"{USERS}/me", json={"username": taken.username}, headers=headers
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "DB_ERROR"


# --------------------------------------------------------------------------- #
# I-61 a I-64: search
# --------------------------------------------------------------------------- #
async def test_an_admin_can_search_users(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-61."""
    admin = await users.make_admin("searchadmin")
    await users.make_user("listed")
    headers = await users.headers_for(admin)

    response = await client.get(f"{USERS}/search", headers=headers)

    body = response.json()
    assert response.status_code == 200
    assert body["limit"] == DEFAULT_LIMIT
    assert body["offset"] == 0
    assert body["total"] >= 2


async def test_a_soft_deleted_user_is_left_out_of_the_total(
    users: UserFactory, client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-61: base_query filters `deleted`, which is what `total` counts."""
    admin = await users.make_admin("searchadmin2")
    gone = await users.make_user("ghost")
    headers = await users.headers_for(admin)
    before = (await client.get(f"{USERS}/search", headers=headers)).json()["total"]

    row = await users.reload(gone.id)
    row.deleted = True
    await db_session.flush()  # the harness session has autoflush off

    after = (await client.get(f"{USERS}/search", headers=headers)).json()
    assert after["total"] == before - 1
    assert gone.id not in [item["id"] for item in after["items"]]


async def test_a_page_holds_only_what_was_asked_for(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-62."""
    admin = await users.make_admin("pager")
    await users.make_user("page1")
    await users.make_user("page2")
    headers = await users.headers_for(admin)

    first = await client.get(f"{USERS}/search", params={"limit": 1}, headers=headers)
    second = await client.get(
        f"{USERS}/search", params={"limit": 1, "offset": 1}, headers=headers
    )

    assert len(first.json()["items"]) == 1
    assert first.json()["total"] == second.json()["total"]
    assert first.json()["items"][0]["id"] != second.json()["items"][0]["id"]


@pytest.mark.parametrize("sort", ["email", "-email"])
async def test_search_sorts_by_a_valid_column(
    users: UserFactory, client: AsyncClient, sort: str
) -> None:
    """I-62."""
    admin = await users.make_admin("sorter")
    await users.make_user("sorted1")
    await users.make_user("sorted2")
    headers = await users.headers_for(admin)

    response = await client.get(
        f"{USERS}/search", params={"sort": sort, "limit": 100}, headers=headers
    )

    addresses = [item["email"] for item in response.json()["items"]]
    assert addresses == sorted(addresses, reverse=sort.startswith("-"))


async def test_sorting_by_an_unknown_column_is_refused(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-63: the only thing between a query param and the ORDER BY."""
    headers = await users.headers_for(await users.make_admin("badsort"))

    response = await client.get(
        f"{USERS}/search", params={"sort": "no_existe"}, headers=headers
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == "COLUMN_NOT_FOUND"


@pytest.mark.parametrize(
    ("param", "value"),
    [("limit", 101), ("limit", 0), ("offset", -1), ("unknown", "x")],
)
async def test_an_invalid_page_request_is_refused(
    users: UserFactory, client: AsyncClient, param: str, value: int | str
) -> None:
    """I-63."""
    headers = await users.headers_for(await users.make_admin("badpage"))

    response = await client.get(
        f"{USERS}/search", params={param: value}, headers=headers
    )

    assert response.status_code == 422


async def test_a_plain_user_cannot_search(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-64."""
    headers = await users.headers_for(await users.make_user("nosy"))

    response = await client.get(f"{USERS}/search", headers=headers)

    assert response.status_code == DENIED


# --------------------------------------------------------------------------- #
# I-65 a I-66: deactivate
# --------------------------------------------------------------------------- #
async def test_deactivating_a_user_closes_their_session(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-65."""
    admin_headers = await users.headers_for(await users.make_admin("deactivator"))
    target = await users.make_user("deactivated")
    session = await users.login(target)
    assert (await client.get(f"{USERS}/me", headers=session.headers)).status_code == 200

    response = await client.post(
        f"{USERS}/deactivate/{target.id}", headers=admin_headers
    )

    assert response.status_code == 204
    assert (await client.get(f"{USERS}/me", headers=session.headers)).status_code == 401


async def test_a_deactivated_user_can_neither_log_in_nor_refresh(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-65."""
    admin_headers = await users.headers_for(await users.make_admin("deactivator2"))
    target = await users.make_user("deactivated2")
    session = await users.login(target)
    assert session.refresh_token is not None

    await client.post(f"{USERS}/deactivate/{target.id}", headers=admin_headers)

    login = await client.post(
        f"{AUTH}/login", json={"email": target.email, "password": DEFAULT_PASSWORD}
    )
    refresh = await client.post(
        f"{AUTH}/refresh", json={"refresh_token": session.refresh_token}
    )
    assert login.status_code == 401
    assert refresh.status_code == 401


async def test_deactivating_an_unknown_user_is_a_not_found(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-66."""
    headers = await users.headers_for(await users.make_admin("deactivator3"))

    response = await client.post(f"{USERS}/deactivate/99999999", headers=headers)

    assert response.status_code == 404


async def test_deactivating_id_zero_is_a_validation_error(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-66: the path parameter is constrained to ge=1."""
    headers = await users.headers_for(await users.make_admin("deactivator4"))

    response = await client.post(f"{USERS}/deactivate/0", headers=headers)

    assert response.status_code == 422


async def test_a_plain_user_cannot_deactivate_anybody(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-66."""
    target = await users.make_user("victim")
    headers = await users.headers_for(await users.make_user("notadmin"))

    response = await client.post(f"{USERS}/deactivate/{target.id}", headers=headers)

    assert response.status_code == DENIED
    assert (await users.reload(target.id)).is_active is True


# --------------------------------------------------------------------------- #
# I-67 a I-68: remove-role
# --------------------------------------------------------------------------- #
async def test_removing_a_role_empties_the_permissions_on_the_next_request(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-67."""
    admin_headers = await users.headers_for(await users.make_admin("remover"))
    target = await users.make_user("demoted")
    target_headers = await users.headers_for(target)
    assert (await client.get(f"{USERS}/me", headers=target_headers)).json()[
        "permissions"
    ]

    response = await client.delete(
        f"{USERS}/{target.id}/roles/{Role.USER}", headers=admin_headers
    )

    assert response.status_code == 204
    assert (await client.get(f"{USERS}/me", headers=target_headers)).json()[
        "permissions"
    ] == []


async def test_a_user_without_their_role_loses_access_to_the_module_routes(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-67."""
    admin_headers = await users.headers_for(await users.make_admin("remover2"))
    target = await users.make_user("demoted2")
    target_headers = await users.headers_for(target)
    assert (
        await client.get(f"{TODO}/filter/PENDING", headers=target_headers)
    ).status_code == 200

    await client.delete(f"{USERS}/{target.id}/roles/{Role.USER}", headers=admin_headers)

    response = await client.get(f"{TODO}/filter/PENDING", headers=target_headers)
    assert response.status_code == DENIED


async def test_removing_an_unknown_role_is_a_not_found(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-68."""
    admin_headers = await users.headers_for(await users.make_admin("remover3"))
    target = await users.make_user("untouched")

    response = await client.delete(
        f"{USERS}/{target.id}/roles/not-a-role", headers=admin_headers
    )

    assert response.status_code == 404


async def test_removing_a_role_the_user_does_not_have_is_idempotent(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-68."""
    admin_headers = await users.headers_for(await users.make_admin("remover4"))
    target = await users.make_user("plain")

    response = await client.delete(
        f"{USERS}/{target.id}/roles/{Role.ADMIN}", headers=admin_headers
    )

    assert response.status_code == 204
