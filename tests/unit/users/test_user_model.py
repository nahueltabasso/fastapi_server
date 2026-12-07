"""modules/users/models.py: the failed-login counter and the account lock.

A freshly constructed User has None in these columns: their defaults are applied
by the database at INSERT. These tests build the user the way a loaded row looks.

Catálogo: U-55, U-56.
"""

from __future__ import annotations

import pytest

from fastapi_base.modules.users.models import LOCK_THRESHOLD, User


def _user(*, failed_login_count: int = 0, user_locked: bool = False) -> User:
    return User(
        username="user",
        email="user@example.org",
        password="irrelevant-hash",
        failed_login_count=failed_login_count,
        user_locked=user_locked,
    )


@pytest.mark.parametrize(
    ("previous_failures", "expected_count", "expected_locked"),
    [
        (0, 1, False),
        (LOCK_THRESHOLD - 3, LOCK_THRESHOLD - 2, False),
        (LOCK_THRESHOLD - 2, LOCK_THRESHOLD - 1, False),
        (LOCK_THRESHOLD - 1, LOCK_THRESHOLD, True),
        (LOCK_THRESHOLD, LOCK_THRESHOLD + 1, True),
    ],
)
def test_register_failed_login_counts_and_locks_at_the_threshold(
    previous_failures: int, expected_count: int, expected_locked: bool
) -> None:
    user = _user(failed_login_count=previous_failures)

    user.register_failed_login()

    assert user.failed_login_count == expected_count
    assert user.is_locked() is expected_locked


def test_register_successful_login_clears_the_counter() -> None:
    user = _user(failed_login_count=LOCK_THRESHOLD - 1)

    user.register_successful_login()

    assert user.failed_login_count == 0
    assert user.is_locked() is False


def test_is_locked_reports_the_stored_flag() -> None:
    assert _user(user_locked=True).is_locked() is True
    assert _user(user_locked=False).is_locked() is False
