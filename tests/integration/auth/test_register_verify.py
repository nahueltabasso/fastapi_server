"""register, verify-email and verify-email/resend over HTTP.

Catálogo: I-08 a I-19.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
import time_machine
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.config import get_settings
from fastapi_base.core.security.tokens import hash_opaque_token
from fastapi_base.modules.auth.models import ActionToken, TokenPurpose
from fastapi_base.modules.users.models import Role, User, UserRole
from tests.support.factories import (
    DEFAULT_PASSWORD,
    EMAIL_DOMAIN,
    UserFactory,
)
from tests.support.fakes import FakeEmailSender

AUTH = "/api/v1/auth"
NEW_EMAIL = f"newcomer@{EMAIL_DOMAIN}"
MIN_TOKEN_LENGTH = 20


def _payload(
    *,
    username: str = "newcomer",
    email: str = NEW_EMAIL,
    password: str = DEFAULT_PASSWORD,
    confirm: str | None = None,
) -> dict[str, str]:
    return {
        "username": username,
        "email": email,
        "password": password,
        "confirm_password": confirm if confirm is not None else password,
    }


# --------------------------------------------------------------------------- #
# I-08 a I-13: register
# --------------------------------------------------------------------------- #
async def test_a_valid_registration_is_accepted(client: AsyncClient) -> None:
    """I-08."""
    response = await client.post(f"{AUTH}/register", json=_payload())

    assert response.status_code == 201
    assert response.json() == {"message": "User registered successfully"}


async def test_a_new_user_starts_inactive_and_unverified(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-08: only the e-mail link may activate the account."""
    await client.post(f"{AUTH}/register", json=_payload())

    user = await db_session.scalar(select(User).where(User.email == NEW_EMAIL))
    assert user is not None
    assert user.is_active is False
    assert user.email_verified_at is None


async def test_the_password_is_stored_hashed(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-08."""
    await client.post(f"{AUTH}/register", json=_payload())

    user = await db_session.scalar(select(User).where(User.email == NEW_EMAIL))
    assert user is not None
    assert user.password is not None
    assert user.password.startswith("$argon2id$")
    assert DEFAULT_PASSWORD not in user.password


async def test_a_new_user_gets_the_default_role(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """I-08."""
    await client.post(f"{AUTH}/register", json=_payload())

    user = await db_session.scalar(select(User).where(User.email == NEW_EMAIL))
    assert user is not None
    role = await db_session.scalar(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
    )
    assert role is not None
    assert role.role == Role.USER


async def test_the_verification_email_carries_a_token_stored_as_its_hash(
    client: AsyncClient, db_session: AsyncSession, emails: FakeEmailSender
) -> None:
    """I-08: a database dump must not hand out usable verification links."""
    await client.post(f"{AUTH}/register", json=_payload())

    message = emails.last_to(NEW_EMAIL)
    assert message.subject == "Confirm your account"
    stored = await db_session.scalar(
        select(ActionToken).where(
            ActionToken.purpose == TokenPurpose.VERIFY_EMAIL,
            ActionToken.used_at.is_(None),
        )
    )
    assert stored is not None
    assert stored.token_hash == hash_opaque_token(message.token)
    assert stored.token_hash != message.token


@pytest.mark.parametrize("email", [NEW_EMAIL, NEW_EMAIL.upper()], ids=["same", "upper"])
async def test_registering_a_known_address_conflicts_and_changes_nothing(
    client: AsyncClient, db_session: AsyncSession, emails: FakeEmailSender, email: str
) -> None:
    """I-09: an explicit conflict since be89f38; case does not make it new."""
    await client.post(f"{AUTH}/register", json=_payload())
    emails.clear()

    second = await client.post(
        f"{AUTH}/register", json=_payload(username="someone-else", email=email)
    )

    assert second.status_code == 409
    assert second.json()["error_code"] == "EMAIL_ALREADY_EXISTS"
    assert emails.messages == []
    assert (
        await db_session.scalar(
            select(func.count()).select_from(User).where(User.email == NEW_EMAIL)
        )
    ) == 1


async def test_a_mismatched_confirmation_is_refused(client: AsyncClient) -> None:
    """I-10."""
    response = await client.post(
        f"{AUTH}/register", json=_payload(confirm="An0ther-Passw0rd!")
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == "PASSWORD_NOT_MATCH"


async def test_a_password_containing_the_email_local_part_is_refused(
    client: AsyncClient,
) -> None:
    """I-11: the policy runs in the service, so this is a 400, not a 422."""
    weak = "newcomer-is-my-key"

    response = await client.post(
        f"{AUTH}/register", json=_payload(password=weak, confirm=weak)
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == "PASSWORD_POLICY_VIOLATION"


async def test_a_password_shorter_than_the_schema_allows_never_reaches_the_service(
    client: AsyncClient,
) -> None:
    """I-11: min_length=8 on the DTO cuts it first."""
    short = "Sh0rt!1"

    response = await client.post(
        f"{AUTH}/register", json=_payload(password=short, confirm=short)
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    ("body", "case"),
    [
        ({**_payload(), "email": "not-an-email"}, "malformed address"),
        ({**_payload(), "is_admin": True}, "extra field"),
        ({k: v for k, v in _payload().items() if k != "email"}, "missing field"),
        ({**_payload(), "username": "u" * 51}, "username over the limit"),
    ],
)
async def test_a_malformed_registration_is_refused(
    client: AsyncClient, body: dict[str, object], case: str
) -> None:
    """I-12."""
    response = await client.post(f"{AUTH}/register", json=body)

    assert response.status_code == 422, case


async def test_a_duplicate_username_conflicts(
    users: UserFactory, client: AsyncClient
) -> None:
    """I-13: checked by the service, before the unique index would fire."""
    taken = await users.make_user("taken")

    response = await client.post(
        f"{AUTH}/register",
        json=_payload(username=taken.username, email=NEW_EMAIL),
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "USERNAME_ALREADY_EXISTS"


# --------------------------------------------------------------------------- #
# I-14 a I-17: verify-email
# --------------------------------------------------------------------------- #
async def test_verifying_activates_the_account(
    client: AsyncClient, db_session: AsyncSession, emails: FakeEmailSender
) -> None:
    """I-14."""
    await client.post(f"{AUTH}/register", json=_payload())

    response = await client.post(
        f"{AUTH}/verify-email", json={"token": emails.token_for(NEW_EMAIL)}
    )

    assert response.status_code == 204
    user = await db_session.scalar(select(User).where(User.email == NEW_EMAIL))
    assert user is not None
    assert user.is_active is True
    assert user.email_verified_at is not None


async def test_the_account_can_log_in_once_verified(
    client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-14."""
    await client.post(f"{AUTH}/register", json=_payload())
    await client.post(
        f"{AUTH}/verify-email", json={"token": emails.token_for(NEW_EMAIL)}
    )

    response = await client.post(
        f"{AUTH}/login", json={"email": NEW_EMAIL, "password": DEFAULT_PASSWORD}
    )

    assert response.status_code == 200
    assert response.json()["access_token"]


async def test_a_verification_token_works_only_once(
    client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-15."""
    await client.post(f"{AUTH}/register", json=_payload())
    token = emails.token_for(NEW_EMAIL)
    await client.post(f"{AUTH}/verify-email", json={"token": token})

    second = await client.post(f"{AUTH}/verify-email", json={"token": token})

    assert second.status_code == 401
    assert second.json()["error_code"] == "INVALID_TOKEN"


async def test_an_unknown_token_is_refused(client: AsyncClient) -> None:
    """I-16."""
    response = await client.post(
        f"{AUTH}/verify-email", json={"token": "z" * (MIN_TOKEN_LENGTH + 20)}
    )

    assert response.status_code == 401
    assert response.json()["error_code"] == "INVALID_TOKEN"


async def test_a_token_shorter_than_the_schema_allows_is_a_validation_error(
    client: AsyncClient,
) -> None:
    """I-16: min_length=20 on ActionTokenDTO."""
    response = await client.post(
        f"{AUTH}/verify-email", json={"token": "z" * (MIN_TOKEN_LENGTH - 1)}
    )

    assert response.status_code == 422


async def test_a_verification_token_expires_after_its_ttl(
    client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-17."""
    ttl_hours = get_settings().email_verification_ttl_hours
    await client.post(f"{AUTH}/register", json=_payload())
    token = emails.token_for(NEW_EMAIL)

    with time_machine.travel(timedelta(hours=ttl_hours, seconds=1), tick=False):
        response = await client.post(f"{AUTH}/verify-email", json={"token": token})

    assert response.status_code == 401
    assert response.json()["error_code"] == "INVALID_TOKEN"


async def test_a_verification_token_still_works_just_before_its_ttl(
    client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-17."""
    ttl_hours = get_settings().email_verification_ttl_hours
    await client.post(f"{AUTH}/register", json=_payload())
    token = emails.token_for(NEW_EMAIL)

    with time_machine.travel(timedelta(hours=ttl_hours, minutes=-1), tick=False):
        response = await client.post(f"{AUTH}/verify-email", json={"token": token})

    assert response.status_code == 204


# --------------------------------------------------------------------------- #
# I-18 a I-19: resend
# --------------------------------------------------------------------------- #
async def test_resending_mails_a_new_token(
    client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-18."""
    await client.post(f"{AUTH}/register", json=_payload())
    first_token = emails.token_for(NEW_EMAIL)

    response = await client.post(
        f"{AUTH}/verify-email/resend", params={"email": NEW_EMAIL}
    )

    assert response.status_code == 202
    assert emails.token_for(NEW_EMAIL) != first_token


async def test_the_previous_token_dies_when_a_new_one_is_sent(
    client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-18: issue() retires whatever was outstanding."""
    await client.post(f"{AUTH}/register", json=_payload())
    first_token = emails.token_for(NEW_EMAIL)
    await client.post(f"{AUTH}/verify-email/resend", params={"email": NEW_EMAIL})
    new_token = emails.token_for(NEW_EMAIL)

    stale = await client.post(f"{AUTH}/verify-email", json={"token": first_token})
    fresh = await client.post(f"{AUTH}/verify-email", json={"token": new_token})

    assert stale.status_code == 401
    assert fresh.status_code == 204


async def test_resending_to_a_verified_account_conflicts_and_sends_nothing(
    users: UserFactory, client: AsyncClient, emails: FakeEmailSender
) -> None:
    """I-19: for an unknown address this answers 404 instead; see X-04."""
    user = await users.make_user("verified")
    emails.clear()

    response = await client.post(
        f"{AUTH}/verify-email/resend", params={"email": user.email}
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "EMAIL_ALREADY_VERIFIED"
    assert emails.messages == []
