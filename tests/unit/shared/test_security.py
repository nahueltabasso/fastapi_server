"""shared/security.py: the bearer dependency and the permission gate.

Catálogo: U-49 a U-54.
"""

from __future__ import annotations

import uuid
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.core.security.principal import Principal
from fastapi_base.core.security.tokens import create_access_token
from fastapi_base.modules.todo.permissions import TodoPermission
from fastapi_base.modules.users.permissions import UserPermission
from fastapi_base.shared.security import get_principal, require
from tests.support.asgi import build_request

USER_ID = 42
SESSION_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")


def _principal(*permissions: str) -> Principal:
    return Principal(
        user_id=USER_ID, session_id=SESSION_ID, permissions=frozenset(permissions)
    )


def _credentials(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


class RecordingLoader:
    """Stands in for app.state.principal_loader and remembers its arguments."""

    def __init__(self, principal: Principal | None) -> None:
        self.principal = principal
        self.calls: list[tuple[int, uuid.UUID]] = []

    async def __call__(
        self, session: AsyncSession, user_id: int, session_id: uuid.UUID
    ) -> Principal | None:
        self.calls.append((user_id, session_id))
        return self.principal


def _request_with(loader: RecordingLoader) -> Request:
    app = FastAPI()
    app.state.principal_loader = loader
    return build_request(app=app)


async def _call_get_principal(
    loader: RecordingLoader, credentials: HTTPAuthorizationCredentials | None
) -> Principal:
    """The dependency as FastAPI would call it, with no session to reach."""
    return await get_principal(
        request=_request_with(loader),
        credentials=credentials,
        session=cast(AsyncSession, None),
    )


# --------------------------------------------------------------------------- #
# U-49
# --------------------------------------------------------------------------- #
async def test_require_lets_through_a_principal_that_holds_every_permission() -> None:
    """U-49."""
    principal = _principal(TodoPermission.READ, TodoPermission.WRITE)

    assert await require(TodoPermission.READ, TodoPermission.WRITE)(principal) is (
        principal
    )


async def test_require_accepts_a_principal_with_more_than_it_asks_for() -> None:
    """U-49."""
    principal = _principal(TodoPermission.READ, UserPermission.MANAGE)

    assert await require(TodoPermission.READ)(principal) is principal


async def test_require_with_no_permissions_lets_anyone_through() -> None:
    """U-49."""
    principal = _principal()

    assert await require()(principal) is principal


# --------------------------------------------------------------------------- #
# U-50
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("granted", "required"),
    [
        ((), (UserPermission.MANAGE,)),
        ((TodoPermission.READ,), (UserPermission.MANAGE,)),
        ((TodoPermission.READ,), (TodoPermission.READ, TodoPermission.WRITE)),
    ],
)
async def test_require_rejects_a_principal_missing_any_permission(
    granted: tuple[str, ...], required: tuple[str, ...]
) -> None:
    """U-50: the status this maps to is the defect X-02 (401 today, 403 wanted)."""
    with pytest.raises(BusinessLogicError) as error:
        await require(*required)(_principal(*granted))

    assert error.value.message == "Insufficient permissions"


# --------------------------------------------------------------------------- #
# U-51
# --------------------------------------------------------------------------- #
async def test_a_request_without_credentials_is_unauthorized() -> None:
    """U-51."""
    loader = RecordingLoader(_principal())

    with pytest.raises(BusinessLogicError) as error:
        await _call_get_principal(loader, None)

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Missing credentials"
    assert loader.calls == []


# --------------------------------------------------------------------------- #
# U-52
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "token",
    ["not-a-jwt", "a.b.c", "", "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxIn0."],
    ids=["garbage", "three-parts", "empty", "alg-none"],
)
async def test_an_unusable_token_is_rejected_before_the_database(token: str) -> None:
    """U-52: a forged token must never reach the loader."""
    loader = RecordingLoader(_principal())

    with pytest.raises(BusinessLogicError) as error:
        await _call_get_principal(loader, _credentials(token))

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Invalid token"
    assert loader.calls == []


# --------------------------------------------------------------------------- #
# U-53
# --------------------------------------------------------------------------- #
async def test_a_valid_token_for_a_revoked_session_is_rejected() -> None:
    """U-53: the loader is what turns a logout into a dead access token."""
    token, _ = create_access_token(USER_ID, SESSION_ID)
    loader = RecordingLoader(None)

    with pytest.raises(BusinessLogicError) as error:
        await _call_get_principal(loader, _credentials(token))

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Invalid or revoke session"


# --------------------------------------------------------------------------- #
# U-54
# --------------------------------------------------------------------------- #
async def test_a_valid_token_yields_the_principal_the_loader_built() -> None:
    """U-54."""
    token, _ = create_access_token(USER_ID, SESSION_ID)
    expected = _principal(TodoPermission.READ)
    loader = RecordingLoader(expected)

    assert await _call_get_principal(loader, _credentials(token)) is expected


async def test_the_loader_receives_the_claims_already_parsed() -> None:
    """U-54: sub arrives as int and sid as UUID, not as the raw strings."""
    token, _ = create_access_token(USER_ID, SESSION_ID)
    loader = RecordingLoader(_principal())

    await _call_get_principal(loader, _credentials(token))

    assert loader.calls == [(USER_ID, SESSION_ID)]
    user_id, session_id = loader.calls[0]
    assert isinstance(user_id, int)
    assert isinstance(session_id, uuid.UUID)
