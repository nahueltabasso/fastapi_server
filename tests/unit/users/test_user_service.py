"""modules/users/service.py, with the repositories mocked.

Catálogo: U-112 a U-117.
"""

from __future__ import annotations

import uuid
from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.core.security.principal import Principal
from fastapi_base.modules.todo.permissions import TodoPermission
from fastapi_base.modules.users.models import Role, UserRole
from fastapi_base.modules.users.permissions import UserPermission
from fastapi_base.modules.users.repository import (
    RoleRepository,
    UserRepository,
    UserRoleRepository,
)
from fastapi_base.modules.users.schemas import AssignRoleDTO, UserUpdateDTO
from fastapi_base.modules.users.service import SessionRevoker, UserService
from tests.support.doubles import FakeSession
from tests.unit.auth.conftest import USER_ID, make_role, make_user

SESSION_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")
ROLE_ID = 1


def _principal(*permissions: str) -> Principal:
    return Principal(
        user_id=USER_ID, session_id=SESSION_ID, permissions=frozenset(permissions)
    )


def _service() -> tuple[
    UserService, AsyncMock, AsyncMock, AsyncMock, FakeSession, AsyncMock
]:
    """service, users, roles, user_roles, session, revoker."""
    users = AsyncMock(spec=UserRepository)
    users.get_by_id.return_value = None
    roles = AsyncMock(spec=RoleRepository)
    roles.find_by_role.return_value = None
    user_roles = AsyncMock(spec=UserRoleRepository)
    user_roles.get_assigment.return_value = None
    revoker = AsyncMock(spec=SessionRevoker)
    session = FakeSession()
    service = UserService(
        session=cast(AsyncSession, session),
        user_repository=users,
        role_repository=roles,
        user_role_repository=user_roles,
        revoker=revoker,
    )
    return service, users, roles, user_roles, session, revoker


# --------------------------------------------------------------------------- #
# U-112 a U-113
# --------------------------------------------------------------------------- #
async def test_me_reports_the_permissions_sorted_and_whether_a_password_exists() -> (
    None
):
    """U-112."""
    service, users, *_ = _service()
    users.get_by_id.return_value = make_user(password=None)
    principal = _principal(
        UserPermission.MANAGE, TodoPermission.READ, TodoPermission.WRITE
    )

    me = await service.get_me(principal)

    assert me.id == USER_ID
    assert me.has_password is False
    assert me.permissions == sorted(principal.permissions)


async def test_me_reports_a_password_when_the_account_has_one() -> None:
    """U-112."""
    service, users, *_ = _service()
    users.get_by_id.return_value = make_user(password="argon2-hash")

    assert (await service.get_me(_principal())).has_password is True


async def test_me_for_a_user_that_no_longer_exists_is_a_not_found() -> None:
    """U-113."""
    service, users, *_ = _service()
    users.get_by_id.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await service.get_me(_principal())

    assert error.value.error_code == ErrorCode.NOT_FOUND


# --------------------------------------------------------------------------- #
# U-114
# --------------------------------------------------------------------------- #
async def test_updating_me_changes_only_the_fields_that_were_sent() -> None:
    """U-114."""
    service, users, _, _, session, _ = _service()
    user = make_user(username="beatriz", password="argon2-hash")
    users.get_by_id.return_value = user

    me = await service.update_me(_principal(), UserUpdateDTO(username="renamed"))

    assert user.username == "renamed"
    assert user.password == "argon2-hash"
    assert me.username == "renamed"
    assert session.commits == 1


async def test_updating_me_with_an_empty_payload_touches_nothing() -> None:
    """U-114: exclude_unset means an omitted field is not a null."""
    service, users, *_ = _service()
    user = make_user(username="beatriz")
    users.get_by_id.return_value = user

    await service.update_me(_principal(), UserUpdateDTO())

    assert user.username == "beatriz"


# --------------------------------------------------------------------------- #
# U-115
# --------------------------------------------------------------------------- #
async def test_assigning_an_unknown_role_is_a_not_found() -> None:
    """U-115."""
    service, users, roles, user_roles, _, _ = _service()
    users.get_by_id.return_value = make_user()
    roles.find_by_role.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await service.assign_role(USER_ID, AssignRoleDTO(role="ghost"))

    assert error.value.error_code == ErrorCode.NOT_FOUND
    user_roles.save.assert_not_awaited()


async def test_assigning_a_role_the_user_already_has_is_a_no_op() -> None:
    """U-115: idempotent, so a retry cannot trip the unique index."""
    service, users, roles, user_roles, _, _ = _service()
    users.get_by_id.return_value = make_user()
    roles.find_by_role.return_value = make_role(role_id=ROLE_ID, role=Role.ADMIN)
    user_roles.get_assigment.return_value = UserRole(
        id=9, user_id=USER_ID, role_id=ROLE_ID, deleted=False
    )

    await service.assign_role(USER_ID, AssignRoleDTO(role=Role.ADMIN))

    user_roles.save.assert_not_awaited()


async def test_assigning_a_new_role_stores_the_assignment() -> None:
    """U-115."""
    service, users, roles, user_roles, session, _ = _service()
    users.get_by_id.return_value = make_user()
    roles.find_by_role.return_value = make_role(role_id=ROLE_ID, role=Role.ADMIN)

    await service.assign_role(USER_ID, AssignRoleDTO(role=Role.ADMIN))

    assignment: UserRole = user_roles.save.await_args.args[0]
    assert assignment.user_id == USER_ID
    assert assignment.role_id == ROLE_ID
    assert session.commits == 1


# --------------------------------------------------------------------------- #
# U-116
# --------------------------------------------------------------------------- #
async def test_removing_an_unknown_role_is_a_not_found() -> None:
    """U-116."""
    service, users, roles, user_roles, _, _ = _service()
    users.get_by_id.return_value = make_user()
    roles.find_by_role.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await service.remove_role(USER_ID, "ghost")

    assert error.value.error_code == ErrorCode.NOT_FOUND
    user_roles.delete.assert_not_awaited()


async def test_removing_a_role_the_user_does_not_have_is_a_no_op() -> None:
    """U-116."""
    service, users, roles, user_roles, _, _ = _service()
    users.get_by_id.return_value = make_user()
    roles.find_by_role.return_value = make_role()
    user_roles.get_assigment.return_value = None

    await service.remove_role(USER_ID, Role.USER)

    user_roles.delete.assert_not_awaited()


async def test_removing_an_assigned_role_deletes_the_assignment() -> None:
    """U-116."""
    service, users, roles, user_roles, session, _ = _service()
    users.get_by_id.return_value = make_user()
    roles.find_by_role.return_value = make_role(role_id=ROLE_ID)
    assignment = UserRole(id=9, user_id=USER_ID, role_id=ROLE_ID, deleted=False)
    user_roles.get_assigment.return_value = assignment

    await service.remove_role(USER_ID, Role.USER)

    user_roles.delete.assert_awaited_once_with(assignment)
    assert session.commits == 1


# --------------------------------------------------------------------------- #
# U-117
# --------------------------------------------------------------------------- #
async def test_deactivating_a_user_also_closes_their_sessions() -> None:
    """U-117: a flag alone would leave live access tokens behind."""
    service, users, _, _, session, revoker = _service()
    user = make_user(active=True)
    users.get_by_id.return_value = user

    await service.deactivate_user(USER_ID)

    assert user.is_active is False
    revoker.end_all.assert_awaited_once_with(USER_ID)
    assert session.commits == 1


async def test_deactivating_an_unknown_user_is_a_not_found() -> None:
    """U-117."""
    service, users, _, _, session, revoker = _service()
    users.get_by_id.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await service.deactivate_user(USER_ID)

    assert error.value.error_code == ErrorCode.NOT_FOUND
    revoker.end_all.assert_not_awaited()
    assert session.rollbacks == 1
