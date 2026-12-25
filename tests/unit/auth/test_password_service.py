"""modules/auth/service.py — PasswordService.

Catálogo: U-102 a U-111.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from fastapi_base.core.config import get_settings
from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.core.security.passwords import verify_password
from fastapi_base.core.security.principal import Principal
from fastapi_base.modules.auth.models import TokenPurpose
from fastapi_base.modules.auth.schemas import ChangePasswordDTO, ResetPasswordDTO
from fastapi_base.modules.auth.service import PasswordService
from tests.unit.auth.conftest import (
    EMAIL,
    PASSWORD,
    RAW_TOKEN,
    USER_ID,
    AuthDoubles,
    make_user,
)

NEW_PASSWORD = "Rotated-Passw0rd!"
TOKEN = "t" * 32
SESSION_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")
PRINCIPAL = Principal(user_id=USER_ID, session_id=SESSION_ID, permissions=frozenset())


@pytest.fixture
def verify(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock(return_value=(True, None))
    monkeypatch.setattr("fastapi_base.modules.auth.service.verify_password", mock)
    return mock


def _service(doubles: AuthDoubles) -> PasswordService:
    return PasswordService(
        session=doubles.db,
        user_repository=doubles.users,
        action_token_repository=doubles.action_tokens,
        session_service=doubles.sessions,
        mailer=doubles.mailer,
        deferred=doubles.deferred,
    )


def _consumed() -> object:
    return type("ConsumedToken", (), {"user_id": USER_ID})()


def _reset(*, new: str = NEW_PASSWORD, confirm: str | None = None) -> ResetPasswordDTO:
    return ResetPasswordDTO(
        token=SecretStr(TOKEN),
        new_password=SecretStr(new),
        confirm_password=SecretStr(confirm if confirm is not None else new),
    )


def _change(
    *, old: str = PASSWORD, new: str = NEW_PASSWORD, confirm: str | None = None
) -> ChangePasswordDTO:
    return ChangePasswordDTO(
        old_password=SecretStr(old),
        new_password=SecretStr(new),
        confirm_password=SecretStr(confirm if confirm is not None else new),
    )


# --------------------------------------------------------------------------- #
# U-102 a U-104
# --------------------------------------------------------------------------- #
async def test_forgetting_a_password_for_an_unknown_address_is_a_not_found(
    doubles: AuthDoubles,
) -> None:
    """U-102: the defect X-04 is about this answer leaking who is registered."""
    doubles.users.find_by_email.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).forgot_password(email=EMAIL)

    assert error.value.error_code == ErrorCode.NOT_FOUND
    doubles.action_tokens.issue.assert_not_awaited()


@pytest.mark.parametrize(
    ("active", "verified"),
    [(False, True), (True, False), (False, False)],
    ids=["inactive", "unverified", "neither"],
)
async def test_an_account_that_cannot_sign_in_cannot_reset_either(
    doubles: AuthDoubles, active: bool, verified: bool
) -> None:
    """U-103."""
    doubles.users.find_by_email.return_value = make_user(
        active=active, verified=verified
    )

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).forgot_password(email=EMAIL)

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    doubles.deferred.add.assert_not_called()


async def test_forgetting_a_password_issues_a_short_lived_token(
    doubles: AuthDoubles,
) -> None:
    """U-104."""
    doubles.users.find_by_email.return_value = make_user()

    await _service(doubles).forgot_password(email=EMAIL)

    doubles.action_tokens.issue.assert_awaited_once_with(
        user_id=USER_ID,
        purpose=TokenPurpose.RESET_PASSWORD,
        ttl=timedelta(minutes=get_settings().password_reset_ttl_minutes),
    )
    doubles.deferred.add.assert_called_once_with(
        doubles.mailer.send_password_reset_email, EMAIL, RAW_TOKEN
    )


# --------------------------------------------------------------------------- #
# U-105 a U-106
# --------------------------------------------------------------------------- #
async def test_a_reset_with_a_mismatched_confirmation_never_spends_the_token(
    doubles: AuthDoubles,
) -> None:
    """U-105."""
    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).reset_password(_reset(confirm="Other-Passw0rd!"))

    assert error.value.error_code == ErrorCode.PASSWORD_NOT_MATCH
    doubles.action_tokens.consume.assert_not_awaited()


async def test_a_reset_with_an_unusable_token_is_refused(
    doubles: AuthDoubles,
) -> None:
    """U-106."""
    doubles.action_tokens.consume.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).reset_password(_reset())

    assert error.value.error_code == ErrorCode.INVALID_TOKEN
    doubles.sessions.end_all.assert_not_awaited()


# --------------------------------------------------------------------------- #
# U-107
# --------------------------------------------------------------------------- #
async def test_a_reset_stores_a_new_hash_and_unlocks_the_account(
    doubles: AuthDoubles,
) -> None:
    """U-107: a reset is also how a locked-out user gets back in."""
    user = make_user(password="old-hash", locked=True, failed_logins=5)
    doubles.action_tokens.consume.return_value = _consumed()
    doubles.users.get_by_id.return_value = user

    await _service(doubles).reset_password(_reset())

    assert user.password != "old-hash"
    assert user.failed_login_count == 0
    assert user.user_locked is False
    valid, _ = await verify_password(NEW_PASSWORD, user.password)
    assert valid is True


async def test_a_reset_signs_every_device_out_and_says_so(
    doubles: AuthDoubles,
) -> None:
    """U-107: whoever reset it may not be who held the old sessions."""
    doubles.action_tokens.consume.return_value = _consumed()
    doubles.users.get_by_id.return_value = make_user()

    await _service(doubles).reset_password(_reset())

    doubles.sessions.end_all.assert_awaited_once_with(user_id=USER_ID)
    doubles.deferred.add.assert_called_once_with(
        doubles.mailer.send_password_changed_email, EMAIL
    )
    assert doubles.session.commits == 1


# --------------------------------------------------------------------------- #
# U-108
# --------------------------------------------------------------------------- #
async def test_a_reset_to_a_password_the_policy_rejects_changes_nothing(
    doubles: AuthDoubles,
) -> None:
    """U-108: the rollback also puts the consumed token back."""
    user = make_user(password="old-hash")
    doubles.action_tokens.consume.return_value = _consumed()
    doubles.users.get_by_id.return_value = user
    weak = f"{EMAIL.split('@')[0]}-1234"

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).reset_password(_reset(new=weak))

    assert error.value.error_code == ErrorCode.PASSWORD_POLICY_VIOLATION
    assert user.password == "old-hash"
    doubles.sessions.end_all.assert_not_awaited()
    assert doubles.session.rollbacks == 1


# --------------------------------------------------------------------------- #
# U-109 a U-111
# --------------------------------------------------------------------------- #
async def test_changing_a_password_with_the_wrong_current_one_is_refused(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-109."""
    doubles.users.get_by_id.return_value = make_user()
    verify.return_value = (False, None)

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).change_password(_change(), PRINCIPAL)

    # Not UNAUTHORIZED: a 401 would make the client think the session expired.
    assert error.value.error_code == ErrorCode.INVALID_CURRENT_PASSWORD
    assert error.value.message == "Invalid current password"
    doubles.sessions.end_all.assert_not_awaited()


async def test_changing_a_password_for_a_vanished_user_is_refused(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-109."""
    doubles.users.get_by_id.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).change_password(_change(), PRINCIPAL)

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Invalid session"


async def test_a_mismatched_confirmation_is_refused_after_the_current_password(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-110."""
    doubles.users.get_by_id.return_value = make_user()

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).change_password(
            _change(confirm="Other-Passw0rd!"), PRINCIPAL
        )

    assert error.value.error_code == ErrorCode.PASSWORD_NOT_MATCH
    doubles.sessions.end_all.assert_not_awaited()


async def test_a_new_password_the_policy_rejects_is_refused(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-110."""
    doubles.users.get_by_id.return_value = make_user()
    weak = f"{EMAIL.split('@')[0]}-1234"

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).change_password(_change(new=weak), PRINCIPAL)

    assert error.value.error_code == ErrorCode.PASSWORD_POLICY_VIOLATION


async def test_a_password_change_rehashes_and_signs_every_device_out(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-111: end_all is called without `keep`, so the caller is logged out too."""
    user = make_user(password="old-hash")
    doubles.users.get_by_id.return_value = user

    await _service(doubles).change_password(_change(), PRINCIPAL)

    assert user.password != "old-hash"
    valid, _ = await verify_password(NEW_PASSWORD, user.password)
    assert valid is True
    doubles.sessions.end_all.assert_awaited_once_with(user_id=USER_ID)
    assert doubles.session.commits == 1


async def test_a_password_change_notifies_the_account(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-111."""
    doubles.users.get_by_id.return_value = make_user()

    await _service(doubles).change_password(_change(), PRINCIPAL)

    doubles.deferred.add.assert_called_once_with(
        doubles.mailer.send_password_changed_email, EMAIL
    )
