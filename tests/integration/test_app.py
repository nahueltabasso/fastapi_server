"""The application shell: health, middleware, CORS, docs, error shape, seed.

Catálogo: I-01 a I-07.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.database.seed import ROLE_PERMISSIONS, seed_roles
from fastapi_base.modules.users.models import Role, RolePermission
from tests.integration.conftest import BOOM_PATH, INTERNAL_DETAIL

AUTH = "/api/v1/auth"
ALLOWED_ORIGIN = "http://localhost:4200"
BODY_KEYS = {"status", "message", "error_code", "method", "url"}


async def test_health_answers_ok(client: AsyncClient) -> None:
    """I-01."""
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_a_request_without_a_request_id_gets_a_fresh_uuid(
    client: AsyncClient,
) -> None:
    """I-02."""
    response = await client.get("/health")

    assert uuid.UUID(response.headers["x-request-id"]).version == 4


async def test_a_valid_request_id_is_echoed_back(client: AsyncClient) -> None:
    """I-02: a caller's correlation id must survive the round trip."""
    response = await client.get("/health", headers={"x-request-id": "trace-42"})

    assert response.headers["x-request-id"] == "trace-42"


async def test_a_preflight_from_an_allowed_origin_is_accepted(
    client: AsyncClient,
) -> None:
    """I-03."""
    response = await client.options(
        f"{AUTH}/login",
        headers={
            "origin": ALLOWED_ORIGIN,
            "access-control-request-method": "POST",
        },
    )

    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"


async def test_a_preflight_from_an_unlisted_origin_gets_no_permission(
    client: AsyncClient,
) -> None:
    """I-03: the cookie-based refresh flow depends on this staying closed."""
    response = await client.options(
        f"{AUTH}/login",
        headers={
            "origin": "https://evil.example",
            "access-control-request-method": "POST",
        },
    )

    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("path", ["/docs", "/openapi.json"])
async def test_the_documentation_is_served_outside_production(
    client: AsyncClient, path: str
) -> None:
    """I-04."""
    assert (await client.get(path)).status_code == 200


async def test_an_invalid_body_is_reported_in_the_shared_shape(
    client: AsyncClient,
) -> None:
    """I-05."""
    response = await client.post(f"{AUTH}/register", json={"username": "only-this"})

    body = response.json()
    assert response.status_code == 422
    assert set(body) == BODY_KEYS | {"errors"}
    assert body["error_code"] == "VALIDATION_ERROR"
    assert body["method"] == "POST"
    assert body["url"] == f"{AUTH}/register"
    assert {"loc", "msg", "type"} <= set(body["errors"][0])


async def test_an_unhandled_error_answers_500_without_leaking_details(
    lenient_client: AsyncClient,
) -> None:
    """I-06: the route exists only in the harness; nothing else raises on purpose."""
    response = await lenient_client.get(BOOM_PATH)

    body = response.json()
    assert response.status_code == 500
    assert body["error_code"] == "INTERNAL_SERVER_ERROR"
    assert body["message"] == "Internal server error"
    assert INTERNAL_DETAIL not in response.text


async def test_the_lifespan_seeded_both_roles_with_their_permissions(
    db_session: AsyncSession,
) -> None:
    """I-07."""
    rows = await db_session.execute(
        select(Role.role, RolePermission.permission).join(
            RolePermission, RolePermission.role_id == Role.id
        )
    )
    seeded: dict[str, set[str]] = {}
    for role, permission in rows.all():
        seeded.setdefault(role, set()).add(permission)

    assert seeded == {role: set(perms) for role, perms in ROLE_PERMISSIONS.items()}


async def test_seeding_again_creates_no_duplicates(db_session: AsyncSession) -> None:
    """I-07: seed_roles runs on every boot, so it has to be idempotent."""
    before = await db_session.scalar(select(func.count()).select_from(RolePermission))

    await seed_roles(db_session)

    assert (
        await db_session.scalar(select(func.count()).select_from(RolePermission))
    ) == before
    assert (await db_session.scalar(select(func.count()).select_from(Role))) == len(
        ROLE_PERMISSIONS
    )
