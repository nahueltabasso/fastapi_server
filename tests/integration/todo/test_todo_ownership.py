"""/todo: a todo belongs to one user, and nobody else can reach it.

Catálogo: I-69 a I-71.

These are the end-to-end cases for the IDOR fix (X-03). The unit tests pin the
two halves in place — the owner clause on every read (U-36b) and the stamp on
every write (U-36c) — and these walk the same guarantee through the real router,
the real dependency wiring and the real database.

The answer to a stranger is 404, not 403: a 403 would confirm the id exists.

`DELETE` here is the soft-delete route. The todo router is built with
`allow_hard_delete` left at its default, so `DELETE /todo/{id}` is not
registered at all and `DELETE /todo/soft/{id}` is the only one a client has.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.modules.todo.models import Todo
from tests.support.factories import UserFactory

TODO = "/api/v1/todo"


async def _make_todo(
    client: AsyncClient,
    headers: dict[str, str],
    *,
    title: str = "mine",
    state: str = "PENDING",
) -> int:
    """Create a todo over HTTP as whoever `headers` belongs to, and return its id."""
    response = await client.post(
        TODO, json={"title": title, "state": state}, headers=headers
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


# --------------------------------------------------------------------------- #
# I-69: the owner's own access, so the 404s below mean what they say
# --------------------------------------------------------------------------- #
async def test_the_owner_reaches_their_own_todo(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-69: the control. Without this a 404 could just be a wrong URL."""
    owner = await users.make_user("owner")
    headers = await users.headers_for(owner)
    todo_id = await _make_todo(client, headers, title="mine")

    response = await client.get(f"{TODO}/{todo_id}", headers=headers)

    assert response.status_code == 200
    assert response.json()["title"] == "mine"
    assert response.json()["owner_id"] == owner.id


async def test_creating_stamps_the_caller_as_the_owner(
    users: UserFactory, client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-69: the owner comes from the access token, and reaches the row."""
    owner = await users.make_user("stamped")
    headers = await users.headers_for(owner)

    todo_id = await _make_todo(client, headers)

    stored = await db_session.get(Todo, todo_id)
    assert stored is not None
    assert stored.owner_id == owner.id


# --------------------------------------------------------------------------- #
# I-70: a stranger gets 404 on every route that takes an id
# --------------------------------------------------------------------------- #
async def test_another_user_gets_a_404_reading_someone_elses_todo(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-70: GET."""
    owner = await users.make_user("owner-get")
    stranger = await users.make_user("stranger-get")
    todo_id = await _make_todo(client, await users.headers_for(owner), title="secret")

    response = await client.get(
        f"{TODO}/{todo_id}", headers=await users.headers_for(stranger)
    )

    assert response.status_code == 404
    body = response.json()
    assert body["error_code"] == "NOT_FOUND"
    assert "secret" not in response.text


async def test_another_user_gets_a_404_patching_someone_elses_todo(
    users: UserFactory, client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-70: PATCH, and the row is untouched afterwards."""
    owner = await users.make_user("owner-patch")
    stranger = await users.make_user("stranger-patch")
    todo_id = await _make_todo(client, await users.headers_for(owner), title="mine")

    response = await client.patch(
        f"{TODO}/{todo_id}",
        json={"title": "hijacked"},
        headers=await users.headers_for(stranger),
    )

    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"
    db_session.expire_all()
    stored = await db_session.get(Todo, todo_id)
    assert stored is not None
    assert stored.title == "mine"
    assert stored.owner_id == owner.id


async def test_another_user_gets_a_404_deleting_someone_elses_todo(
    users: UserFactory, client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-70: DELETE (the soft-delete route), and the row survives."""
    owner = await users.make_user("owner-delete")
    stranger = await users.make_user("stranger-delete")
    todo_id = await _make_todo(client, await users.headers_for(owner))

    response = await client.delete(
        f"{TODO}/soft/{todo_id}", headers=await users.headers_for(stranger)
    )

    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"
    db_session.expire_all()
    stored = await db_session.get(Todo, todo_id)
    assert stored is not None
    assert stored.deleted is False


async def test_the_owner_still_reaches_the_todo_a_stranger_was_refused(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-70: the refusal is about who asks, not about the row being broken."""
    owner = await users.make_user("owner-after")
    stranger = await users.make_user("stranger-after")
    headers = await users.headers_for(owner)
    todo_id = await _make_todo(client, headers)
    await client.get(f"{TODO}/{todo_id}", headers=await users.headers_for(stranger))

    response = await client.patch(
        f"{TODO}/{todo_id}", json={"title": "renamed"}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["title"] == "renamed"


# --------------------------------------------------------------------------- #
# I-71: the body cannot name an owner at all
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field", ["owner_id", "user_id"])
async def test_creating_with_an_owner_in_the_body_is_a_validation_error(
    users: UserFactory, client: AsyncClient, field: str
) -> None:
    """I-71: POST. `extra="forbid"` answers before any service code runs."""
    owner = await users.make_user("owner-body")
    stranger = await users.make_user("stranger-body")

    response = await client.post(
        TODO,
        json={"title": "not mine", "state": "PENDING", field: owner.id},
        headers=await users.headers_for(stranger),
    )

    assert response.status_code == 422
    body = response.json()
    assert body["error_code"] == "VALIDATION_ERROR"
    assert [error["type"] for error in body["errors"]] == ["extra_forbidden"]
    assert body["errors"][0]["loc"][-1] == field


@pytest.mark.parametrize("field", ["owner_id", "user_id"])
async def test_patching_an_owner_into_the_body_is_a_validation_error(
    users: UserFactory, client: AsyncClient, db_session: AsyncSession, field: str
) -> None:
    """I-71: PATCH is the other way in, and it is shut the same way."""
    owner = await users.make_user("owner-repatch")
    stranger = await users.make_user("stranger-repatch")
    headers = await users.headers_for(owner)
    todo_id = await _make_todo(client, headers)

    response = await client.patch(
        f"{TODO}/{todo_id}",
        json={"title": "given away", field: stranger.id},
        headers=headers,
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "VALIDATION_ERROR"
    db_session.expire_all()
    stored = await db_session.get(Todo, todo_id)
    assert stored is not None
    assert stored.owner_id == owner.id


async def test_no_todo_is_ever_stored_under_the_owner_the_body_asked_for(
    users: UserFactory, client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-71: the damage check. The refused POST left nothing behind."""
    owner = await users.make_user("owner-none")
    stranger = await users.make_user("stranger-none")

    await client.post(
        TODO,
        json={"title": "not mine", "state": "PENDING", "owner_id": owner.id},
        headers=await users.headers_for(stranger),
    )

    stored = (
        await db_session.scalars(select(Todo).where(Todo.owner_id == owner.id))
    ).all()
    assert stored == []
