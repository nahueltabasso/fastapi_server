"""core/security/principal.py.

Catálogo: U-14.
"""

from __future__ import annotations

import uuid

import pytest

from fastapi_base.core.security.principal import Principal
from fastapi_base.modules.todo.permissions import TodoPermission
from fastapi_base.modules.users.permissions import UserPermission

SESSION_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")


def _principal(*permissions: str) -> Principal:
    return Principal(
        user_id=7, session_id=SESSION_ID, permissions=frozenset(permissions)
    )


@pytest.mark.parametrize(
    ("granted", "asked", "expected"),
    [
        ((TodoPermission.READ,), TodoPermission.READ, True),
        ((TodoPermission.READ,), TodoPermission.WRITE, False),
        ((), TodoPermission.READ, False),
        (
            (TodoPermission.READ, UserPermission.MANAGE),
            UserPermission.MANAGE,
            True,
        ),
        ((TodoPermission.READ,), "todos", False),
    ],
)
def test_has_answers_for_a_single_permission(
    granted: tuple[str, ...], asked: str, expected: bool
) -> None:
    """U-14."""
    assert _principal(*granted).has(asked) is expected


def test_the_principal_is_immutable() -> None:
    """U-14: frozen, so a request handler cannot widen its own privileges."""
    principal = _principal(TodoPermission.READ)

    with pytest.raises(AttributeError):
        principal.user_id = 99  # type: ignore[misc]
