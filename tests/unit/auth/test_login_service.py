"""modules/auth/service.py — LoginService.

Catálogo: U-88 a U-101.

`verify_password` is patched: argon2 is deliberately slow and what matters here
is the branch each outcome takes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import jwt
import pytest
import time_machine
from pydantic import SecretStr

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.modules.auth.schemas import ClientType, GoogleLoginDTO, LoginDTO
from fastapi_base.modules.auth.service import GOOGLE, LoginService
from fastapi_base.modules.users.models import Role, User, UserIdentity, UserRole
from tests.support.doubles import google_identity
from tests.unit.auth.conftest import (
    EMAIL,
    PASSWORD,
    REQUEST_CONTEXT,
    ROLE_ID,
    USER_ID,
    AuthDoubles,
    make_identity,
    make_pair,
    make_role,
    make_user,
)

ID_TOKEN = "g" * 200
LOGIN_AT = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
GOOGLE_EMAIL = "newcomer@gmail.com"


@pytest.fixture
def verify(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Stand in for core.security.passwords.verify_password."""
    mock = AsyncMock(return_value=(True, None))
    monkeypatch.setattr("fastapi_base.modules.auth.service.verify_password", mock)
    return mock


def _service(doubles: AuthDoubles) -> LoginService:
    return LoginService(
        session=doubles.db,
        user_repository=doubles.users,
        role_repository=doubles.roles,
        user_identity_repository=doubles.identities,
        user_role_repository=doubles.user_roles,
        session_service=doubles.sessions,
        google=doubles.google,
    )


def _login(*, client_type: ClientType = "web") -> LoginDTO:
    return LoginDTO(email=EMAIL, password=SecretStr(PASSWORD), client_type=client_type)


# --------------------------------------------------------------------------- #
# U-88 a U-90
# --------------------------------------------------------------------------- #
async def test_an_unknown_address_is_invalid_credentials(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-88."""
    doubles.users.find_by_email.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert error.value.error_code == ErrorCode.INVALID_CREDENTIALS
    doubles.sessions.start.assert_not_awaited()


async def test_a_locked_account_is_refused_before_the_password_is_checked(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-89: the defect X-05 is about this answer naming the account."""
    doubles.users.find_by_email.return_value = make_user(locked=True)

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert error.value.error_code == ErrorCode.USER_LOCKED
    verify.assert_not_awaited()


async def test_an_unverified_account_is_refused(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-90."""
    doubles.users.find_by_email.return_value = make_user(verified=False)

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert error.value.error_code == ErrorCode.EMAIL_NOT_VERIFIED


# --------------------------------------------------------------------------- #
# U-91 a U-92
# --------------------------------------------------------------------------- #
async def test_a_wrong_password_counts_a_failure_and_commits_it(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-91: the counter has to survive the refusal, or the lock never trips."""
    user = make_user(failed_logins=1)
    doubles.users.find_by_email.return_value = user
    verify.return_value = (False, None)

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert error.value.error_code == ErrorCode.INVALID_CREDENTIALS
    assert user.failed_login_count == 2
    assert doubles.session.commits == 1
    doubles.sessions.start.assert_not_awaited()


async def test_an_inactive_account_with_the_right_password_is_still_refused(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-92: a deactivated user is treated as a failed attempt."""
    user = make_user(active=False)
    doubles.users.find_by_email.return_value = user
    verify.return_value = (True, None)

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert error.value.error_code == ErrorCode.INVALID_CREDENTIALS
    assert user.failed_login_count == 1
    doubles.sessions.start.assert_not_awaited()


# --------------------------------------------------------------------------- #
# U-93 a U-94
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("client_type", ["web", "mobile"])
async def test_a_correct_login_opens_a_session_for_that_client(
    doubles: AuthDoubles, verify: AsyncMock, client_type: ClientType
) -> None:
    """U-93."""
    user = make_user(failed_logins=3)
    doubles.users.find_by_email.return_value = user
    doubles.sessions.start.return_value = make_pair()

    pair = await _service(doubles).login(
        _login(client_type=client_type), REQUEST_CONTEXT
    )

    assert pair is doubles.sessions.start.return_value
    doubles.sessions.start.assert_awaited_once_with(
        user_id=USER_ID, client_type=client_type, request_context=REQUEST_CONTEXT
    )


async def test_a_correct_login_clears_the_failure_counter(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-93."""
    user = make_user(failed_logins=4)
    doubles.users.find_by_email.return_value = user
    doubles.sessions.start.return_value = make_pair()

    await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert user.failed_login_count == 0
    assert user.user_locked is False
    assert doubles.session.commits == 1


async def test_a_correct_login_records_when_it_happened(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-93."""
    user = make_user()
    doubles.users.find_by_email.return_value = user
    doubles.sessions.start.return_value = make_pair()

    with time_machine.travel(LOGIN_AT, tick=False):
        await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert user.last_loging_at == LOGIN_AT


async def test_a_password_hashed_with_older_parameters_is_upgraded(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-94: verify_and_update hands back a new hash to store."""
    user = make_user(password="old-hash")
    doubles.users.find_by_email.return_value = user
    doubles.sessions.start.return_value = make_pair()
    verify.return_value = (True, "rehashed-value")

    await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert user.password == "rehashed-value"


async def test_a_password_that_needs_no_rehash_is_left_alone(
    doubles: AuthDoubles, verify: AsyncMock
) -> None:
    """U-94."""
    user = make_user(password="current-hash")
    doubles.users.find_by_email.return_value = user
    doubles.sessions.start.return_value = make_pair()
    verify.return_value = (True, None)

    await _service(doubles).login(_login(), REQUEST_CONTEXT)

    assert user.password == "current-hash"


# --------------------------------------------------------------------------- #
# U-95
# --------------------------------------------------------------------------- #
async def test_a_refresh_the_session_service_rejects_is_unauthorized(
    doubles: AuthDoubles,
) -> None:
    """U-95."""
    doubles.sessions.rotate.return_value = (None, None)

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).refresh_token("raw", REQUEST_CONTEXT)

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Invalid session"


async def test_a_successful_refresh_returns_the_rotated_pair(
    doubles: AuthDoubles,
) -> None:
    """U-95."""
    pair = make_pair()
    doubles.sessions.rotate.return_value = (pair, None)

    assert await _service(doubles).refresh_token("raw", REQUEST_CONTEXT) is pair


# --------------------------------------------------------------------------- #
# U-96 a U-97
# --------------------------------------------------------------------------- #
async def test_a_google_token_the_verifier_rejects_is_unauthorized(
    doubles: AuthDoubles,
) -> None:
    """U-96."""
    doubles.google.verify.side_effect = jwt.InvalidSignatureError("bad")

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login_with_google(
            GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
        )

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Invalid Google token"


async def test_an_unverified_google_address_is_refused(doubles: AuthDoubles) -> None:
    """U-97."""
    doubles.google.verify.return_value = google_identity(email_verified=False)

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login_with_google(
            GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
        )

    assert error.value.error_code == ErrorCode.EMAIL_NOT_VERIFIED
    doubles.identities.save.assert_not_awaited()


# --------------------------------------------------------------------------- #
# U-98
# --------------------------------------------------------------------------- #
async def test_an_already_linked_identity_signs_the_same_user_in(
    doubles: AuthDoubles,
) -> None:
    """U-98."""
    doubles.google.verify.return_value = google_identity(subject="google-sub")
    doubles.identities.get.return_value = make_identity(subject="google-sub")
    doubles.users.get_by_id.return_value = make_user()
    doubles.sessions.start.return_value = make_pair()

    await _service(doubles).login_with_google(
        GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
    )

    doubles.identities.get.assert_awaited_once_with(GOOGLE, "google-sub")
    doubles.users.save.assert_not_awaited()
    doubles.identities.save.assert_not_awaited()
    doubles.sessions.start.assert_awaited_once()


# --------------------------------------------------------------------------- #
# U-99
# --------------------------------------------------------------------------- #
async def test_a_brand_new_google_user_is_created_verified_and_active(
    doubles: AuthDoubles,
) -> None:
    """U-99."""
    doubles.google.verify.return_value = google_identity(email=GOOGLE_EMAIL)
    doubles.users.save.side_effect = lambda entity: make_user(
        user_id=USER_ID, email=GOOGLE_EMAIL, username=entity.username
    )
    doubles.roles.find_by_role.return_value = make_role(role_id=ROLE_ID)
    doubles.sessions.start.return_value = make_pair()

    await _service(doubles).login_with_google(
        GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
    )

    created: User = doubles.users.save.await_args.args[0]
    assert created.username == "newcomer-googleuser"
    assert created.email == GOOGLE_EMAIL
    assert created.is_active is True
    assert created.email_verified_at is not None
    assert created.password is None


async def test_a_brand_new_google_user_gets_the_default_role_by_id(
    doubles: AuthDoubles,
) -> None:
    """U-99: the ec595bf fix — role_id must be the id, not the Role object."""
    doubles.google.verify.return_value = google_identity(email=GOOGLE_EMAIL)
    doubles.users.save.side_effect = lambda entity: make_user(email=GOOGLE_EMAIL)
    doubles.roles.find_by_role.return_value = make_role(role_id=ROLE_ID)
    doubles.sessions.start.return_value = make_pair()

    await _service(doubles).login_with_google(
        GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
    )

    doubles.roles.find_by_role.assert_awaited_once_with(Role.USER)
    assignment: UserRole = doubles.user_roles.save.await_args.args[0]
    assert assignment.role_id == ROLE_ID
    assert isinstance(assignment.role_id, int)


async def test_a_brand_new_google_user_is_linked_to_the_identity(
    doubles: AuthDoubles,
) -> None:
    """U-99."""
    doubles.google.verify.return_value = google_identity(
        email=GOOGLE_EMAIL, subject="sub-123"
    )
    doubles.users.save.side_effect = lambda entity: make_user(email=GOOGLE_EMAIL)
    doubles.roles.find_by_role.return_value = make_role()
    doubles.sessions.start.return_value = make_pair()

    await _service(doubles).login_with_google(
        GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
    )

    link: UserIdentity = doubles.identities.save.await_args.args[0]
    assert link.provider == GOOGLE
    assert link.subject == "sub-123"
    assert link.email == GOOGLE_EMAIL
    assert link.user_id == USER_ID


# --------------------------------------------------------------------------- #
# U-100 a U-101
# --------------------------------------------------------------------------- #
async def test_a_non_authoritative_address_cannot_claim_a_local_account(
    doubles: AuthDoubles,
) -> None:
    """U-100: without hd or gmail, Google does not own that mailbox."""
    doubles.google.verify.return_value = google_identity(
        email="beatriz@car.sa", hosted_domain=None
    )
    doubles.users.find_by_email.return_value = make_user(email="beatriz@car.sa")

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login_with_google(
            GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
        )

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Sign in with your password"
    doubles.identities.save.assert_not_awaited()
    assert doubles.session.rollbacks == 1


@pytest.mark.parametrize(
    ("email", "hosted_domain"),
    [("beatriz@gmail.com", None), ("beatriz@car.sa", "car.sa")],
    ids=["gmail", "workspace"],
)
async def test_an_authoritative_address_links_to_the_existing_account(
    doubles: AuthDoubles, email: str, hosted_domain: str | None
) -> None:
    """U-101."""
    doubles.google.verify.return_value = google_identity(
        email=email, hosted_domain=hosted_domain, subject="sub-9"
    )
    doubles.users.find_by_email.return_value = make_user(email=email)
    doubles.sessions.start.return_value = make_pair()

    pair = await _service(doubles).login_with_google(
        GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
    )

    assert pair is doubles.sessions.start.return_value
    doubles.users.save.assert_not_awaited()
    link: UserIdentity = doubles.identities.save.await_args.args[0]
    assert link.subject == "sub-9"


async def test_an_inactive_account_never_gets_a_session(doubles: AuthDoubles) -> None:
    """U-101: the defect X-07 is that the link is stored anyway."""
    doubles.google.verify.return_value = google_identity(email="beatriz@gmail.com")
    doubles.users.find_by_email.return_value = make_user(
        email="beatriz@gmail.com", active=False
    )

    with pytest.raises(BusinessLogicError) as error:
        await _service(doubles).login_with_google(
            GoogleLoginDTO(id_token=SecretStr(ID_TOKEN)), REQUEST_CONTEXT
        )

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    doubles.sessions.start.assert_not_awaited()


# --------------------------------------------------------------------------- #
# logout
# --------------------------------------------------------------------------- #
async def test_logout_ends_the_session_behind_the_token(doubles: AuthDoubles) -> None:
    """U-95: the counterpart of refresh, through the same service."""
    await _service(doubles).logout("raw-token")

    doubles.sessions.end.assert_awaited_once_with(raw_token="raw-token")
    assert doubles.session.commits == 1
