"""database/seed.py: the permission matrix the whole authorisation rests on.

Catálogo: U-121.
"""

from __future__ import annotations

import pytest

from fastapi_base.database.seed import ROLE_PERMISSIONS
from fastapi_base.modules.todo.permissions import TodoPermission
from fastapi_base.modules.users.models import Role
from fastapi_base.modules.users.permissions import UserPermission


def test_only_the_two_documented_roles_are_seeded() -> None:
    """U-121."""
    assert set(ROLE_PERMISSIONS) == {Role.USER, Role.ADMIN}


def test_a_plain_user_can_only_work_on_todos() -> None:
    """U-121: guards against the privilege escalation X-01 builds on."""
    assert ROLE_PERMISSIONS[Role.USER] == {TodoPermission.READ, TodoPermission.WRITE}


@pytest.mark.parametrize("permission", list(UserPermission), ids=lambda p: p.value)
def test_no_user_management_permission_reaches_the_default_role(
    permission: UserPermission,
) -> None:
    """U-121: every account starts with `user`, so this is the blast radius."""
    assert permission not in ROLE_PERMISSIONS[Role.USER]


@pytest.mark.parametrize("permission", list(UserPermission), ids=lambda p: p.value)
def test_an_admin_holds_every_user_management_permission(
    permission: UserPermission,
) -> None:
    """U-121."""
    assert permission in ROLE_PERMISSIONS[Role.ADMIN]


def test_an_admin_keeps_everything_a_user_can_do() -> None:
    """U-121."""
    assert ROLE_PERMISSIONS[Role.USER] <= ROLE_PERMISSIONS[Role.ADMIN]
