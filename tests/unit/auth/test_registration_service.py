"""modules/auth/service.py — RegistrationService.

Catálogo: U-81 a U-87.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import SecretStr

from fastapi_base.core.config import get_settings
from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.core.security.passwords import verify_password
from fastapi_base.modules.auth.models import TokenPurpose
from fastapi_base.modules.auth.schemas import ActionTokenDTO, RegisterDTO
from fastapi_base.modules.auth.service import RegistrationService
from fastapi_base.modules.users.models import User, UserRole
from tests.unit.auth.conftest import (
    EMAIL,
    PASSWORD,
    RAW_TOKEN,
    ROLE_ID,
    USER_ID,
    AuthDoubles,
    make_role,
    make_user,
)


def _service(doubles: AuthDoubles) -> RegistrationService:
    return RegistrationService(
        session=doubles.db,
        user_repository=doubles.users,
        role_repository=doubles.roles,
        user_role_repository=doubles.user_roles,
        action_token_repository=doubles.action_tokens,
        mailer=doubles.mailer,
        deferred=doubles.deferred,
    )


def _register(
    *, password: str = PASSWORD, confirm: str | None = None, email: str = EMAIL
) -> RegisterDTO:
    return RegisterDTO(
        username="beatriz",
        email=email,
        password=SecretStr(password),
        confirm_password=SecretStr(confirm if confirm is not None else password),
    )


# --------------------------------------------------------------------------- #
# U-81 a U-82
# --------------------------------------------------------------------------- #
async def test_the_password_policy_is_checked_before_the_confirmation(
    doubles: AuthDoubles,
) -> None:
    """U-81: both are wrong, and the policy is the error the caller sees."""
    weak = "beatriz-1234"  # contains the e-mail local part

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).register_user(
            _register(password=weak, confirm="Different-Passw0rd!")
        )

    assert error.value.error_code == ErrorCode.PASSWORD_POLICY_VIOLATION


async def test_a_mismatched_confirmation_is_refused(doubles: AuthDoubles) -> None:
    """U-82."""
    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).register_user(_register(confirm="Different-Passw0rd!"))

    assert error.value.error_code == ErrorCode.PASSWORD_NOT_MATCH


async def test_nothing_is_written_when_the_input_is_refused(
    doubles: AuthDoubles,
) -> None:
    """U-82: the checks run before the transaction opens."""
    with pytest.raises(BusinessLogicError):
        await _service(doubles).register_user(_register(confirm="Other-Passw0rd!"))

    doubles.users.find_by_email.assert_not_awaited()
    doubles.users.save.assert_not_awaited()
    doubles.action_tokens.issue.assert_not_awaited()
    doubles.deferred.add.assert_not_called()


# --------------------------------------------------------------------------- #
# U-83
# --------------------------------------------------------------------------- #
async def test_registering_a_known_address_is_refused_and_writes_nothing(
    doubles: AuthDoubles,
) -> None:
    """U-83: be89f38 chose an explicit conflict over an identical answer."""
    doubles.users.find_by_email.return_value = make_user()

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).register_user(_register())

    assert error.value.error_code == ErrorCode.EMAIL_ALREADY_EXISTS
    doubles.users.find_by_username.assert_not_awaited()
    doubles.users.save.assert_not_awaited()
    doubles.action_tokens.issue.assert_not_awaited()
    doubles.deferred.add.assert_not_called()


async def test_registering_a_known_username_is_refused_and_writes_nothing(
    doubles: AuthDoubles,
) -> None:
    """U-83."""
    doubles.users.find_by_username.return_value = make_user()

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).register_user(_register())

    assert error.value.error_code == ErrorCode.USERNAME_ALREADY_EXISTS
    doubles.users.save.assert_not_awaited()
    doubles.action_tokens.issue.assert_not_awaited()
    doubles.deferred.add.assert_not_called()


def test_the_registration_email_is_stored_lowercase() -> None:
    """U-83: the unique index is case-sensitive, so case must not tell users apart."""
    assert _register(email="Beatriz@Example.ORG").email == "beatriz@example.org"


# --------------------------------------------------------------------------- #
# U-84
# --------------------------------------------------------------------------- #
async def test_a_new_registration_stores_the_password_hashed(
    doubles: AuthDoubles,
) -> None:
    """U-84."""
    doubles.users.find_by_email.return_value = None
    doubles.roles.find_by_role.return_value = make_role()

    await _service(doubles).register_user(_register())

    saved: User = doubles.users.save.await_args.args[0]
    assert saved.email == EMAIL
    assert saved.password != PASSWORD
    assert saved.password is not None
    assert saved.password.startswith("$argon2id$")
    valid, _ = await verify_password(PASSWORD, saved.password)
    assert valid is True


async def test_a_new_registration_assigns_the_default_role(
    doubles: AuthDoubles,
) -> None:
    """U-84."""
    doubles.users.find_by_email.return_value = None
    doubles.users.save.side_effect = lambda entity: make_user(user_id=USER_ID)
    doubles.roles.find_by_role.return_value = make_role(role_id=ROLE_ID)

    await _service(doubles).register_user(_register())

    assignment: UserRole = doubles.user_roles.save.await_args.args[0]
    assert assignment.user_id == USER_ID
    assert assignment.role_id == ROLE_ID


async def test_a_new_registration_issues_a_verification_token_with_its_ttl(
    doubles: AuthDoubles,
) -> None:
    """U-84."""
    doubles.users.find_by_email.return_value = None
    doubles.users.save.side_effect = lambda entity: make_user(user_id=USER_ID)
    doubles.roles.find_by_role.return_value = make_role()

    await _service(doubles).register_user(_register())

    doubles.action_tokens.issue.assert_awaited_once_with(
        user_id=USER_ID,
        purpose=TokenPurpose.VERIFY_EMAIL,
        ttl=timedelta(hours=get_settings().email_verification_ttl_hours),
    )


async def test_the_verification_email_is_deferred_until_after_the_commit(
    doubles: AuthDoubles,
) -> None:
    """U-84: a rolled-back registration must not mail anybody."""
    doubles.users.find_by_email.return_value = None
    doubles.users.save.side_effect = lambda entity: make_user(user_id=USER_ID)
    doubles.roles.find_by_role.return_value = make_role()

    await _service(doubles).register_user(_register())

    doubles.deferred.add.assert_called_once_with(
        doubles.mailer.send_verification_email, EMAIL, RAW_TOKEN
    )
    assert doubles.session.commits == 1


# --------------------------------------------------------------------------- #
# U-85
# --------------------------------------------------------------------------- #
async def test_registration_fails_when_the_default_role_is_missing(
    doubles: AuthDoubles,
) -> None:
    """U-85: an unseeded database must not produce a user without a role."""
    doubles.users.find_by_email.return_value = None
    doubles.roles.find_by_role.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).register_user(_register())

    assert error.value.error_code == ErrorCode.NOT_FOUND
    assert doubles.session.rollbacks == 1
    assert doubles.session.commits == 0
    doubles.deferred.add.assert_not_called()


# --------------------------------------------------------------------------- #
# U-86
# --------------------------------------------------------------------------- #
async def test_verifying_with_an_unusable_token_is_refused(
    doubles: AuthDoubles,
) -> None:
    """U-86: consume() returns None when the token is unknown, used or expired."""
    doubles.action_tokens.consume.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).verify_email(ActionTokenDTO(token=SecretStr("t" * 32)))

    assert error.value.error_code == ErrorCode.INVALID_TOKEN


async def test_verifying_activates_the_account(doubles: AuthDoubles) -> None:
    """U-86."""
    user = make_user(verified=False, active=False)
    doubles.action_tokens.consume.return_value = type(
        "Consumed", (), {"user_id": USER_ID}
    )()
    doubles.users.get_by_id.return_value = user

    await _service(doubles).verify_email(ActionTokenDTO(token=SecretStr("t" * 32)))

    assert user.is_active is True
    assert user.email_verified_at is not None
    assert doubles.session.commits == 1


# --------------------------------------------------------------------------- #
# U-87
# --------------------------------------------------------------------------- #
async def test_resending_to_an_unknown_address_is_a_not_found(
    doubles: AuthDoubles,
) -> None:
    """U-87: the defect X-04 is about this answer leaking who is registered."""
    doubles.users.find_by_email.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).resend_verification_email(email=EMAIL)

    assert error.value.error_code == ErrorCode.NOT_FOUND
    doubles.deferred.add.assert_not_called()


async def test_resending_to_a_verified_account_is_refused_and_sends_nothing(
    doubles: AuthDoubles,
) -> None:
    """U-87."""
    doubles.users.find_by_email.return_value = make_user(verified=True)

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).resend_verification_email(email=EMAIL)

    assert error.value.error_code == ErrorCode.EMAIL_ALREADY_VERIFIED

    doubles.action_tokens.issue.assert_not_awaited()
    doubles.deferred.add.assert_not_called()


async def test_resending_to_an_unverified_account_issues_a_fresh_token(
    doubles: AuthDoubles,
) -> None:
    """U-87."""
    doubles.users.find_by_email.return_value = make_user(verified=False)

    await _service(doubles).resend_verification_email(email=EMAIL)

    doubles.action_tokens.issue.assert_awaited_once()
    doubles.deferred.add.assert_called_once_with(
        doubles.mailer.send_verification_email, EMAIL, RAW_TOKEN
    )
