"""google-login with the fake verifier.

Catálogo: I-52 a I-57.
"""

from __future__ import annotations

import jwt
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.modules.auth.google import GoogleIdentity
from fastapi_base.modules.users.models import Role, User, UserIdentity, UserRole
from tests.support.factories import DEFAULT_PASSWORD, UserFactory, auth_headers
from tests.support.fakes import FakeGoogleVerifier

AUTH = "/api/v1/auth"
ME = "/api/v1/users/me"
GOOGLE = "google"
NEW_EMAIL = "x@gmail.com"
SUBJECT = "117452390123456789012"


def _identity(
    email: str = NEW_EMAIL,
    *,
    subject: str = SUBJECT,
    email_verified: bool = True,
    hosted_domain: str | None = None,
) -> GoogleIdentity:
    return GoogleIdentity(
        subject=subject,
        email=email,
        email_verified=email_verified,
        hosted_domain=hosted_domain,
        name="Google User",
    )


async def _sign_in(client: AsyncClient, id_token: str) -> Response:
    return await client.post(
        f"{AUTH}/google-login", json={"id_token": id_token, "client_type": "mobile"}
    )


async def _links(session: AsyncSession, email: str) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(UserIdentity)
            .where(UserIdentity.email == email, UserIdentity.provider == GOOGLE)
        )
    ) or 0


# --------------------------------------------------------------------------- #
# I-52 a I-54
# --------------------------------------------------------------------------- #
async def test_a_new_google_user_is_created_and_signed_in(
    client: AsyncClient, google: FakeGoogleVerifier, db_session: AsyncSession
) -> None:
    """I-52."""
    token = google.register(_identity())

    response = await _sign_in(client, token)

    assert response.status_code == 200
    user = await db_session.scalar(select(User).where(User.email == NEW_EMAIL))
    assert user is not None
    assert user.username == "x-googleuser"
    assert user.is_active is True
    assert user.email_verified_at is not None


async def test_a_new_google_user_gets_the_default_role(
    client: AsyncClient, google: FakeGoogleVerifier, db_session: AsyncSession
) -> None:
    """I-52: the ec595bf fix — role_id must be the id, not the Role object."""
    token = google.register(_identity())
    await _sign_in(client, token)

    user = await db_session.scalar(select(User).where(User.email == NEW_EMAIL))
    assert user is not None
    role = await db_session.scalar(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
    )
    assert role is not None
    assert role.role == Role.USER


async def test_a_google_only_account_reports_no_password(
    client: AsyncClient, google: FakeGoogleVerifier
) -> None:
    """I-52."""
    token = google.register(_identity())
    access = (await _sign_in(client, token)).json()["access_token"]

    response = await client.get(ME, headers=auth_headers(access))

    assert response.status_code == 200
    assert response.json()["email"] == NEW_EMAIL
    assert response.json()["has_password"] is False


async def test_the_identity_is_stored_on_the_first_sign_in(
    client: AsyncClient, google: FakeGoogleVerifier, db_session: AsyncSession
) -> None:
    """I-52."""
    token = google.register(_identity())

    await _sign_in(client, token)

    assert await _links(db_session, NEW_EMAIL) == 1


async def test_signing_in_again_reuses_the_account_and_the_link(
    client: AsyncClient, google: FakeGoogleVerifier, db_session: AsyncSession
) -> None:
    """I-53."""
    token = google.register(_identity())
    await _sign_in(client, token)

    second = await _sign_in(client, token)

    assert second.status_code == 200
    assert (
        await db_session.scalar(
            select(func.count()).select_from(User).where(User.email == NEW_EMAIL)
        )
    ) == 1
    assert await _links(db_session, NEW_EMAIL) == 1


async def test_an_authoritative_address_links_to_an_existing_local_account(
    users: UserFactory,
    client: AsyncClient,
    google: FakeGoogleVerifier,
    db_session: AsyncSession,
) -> None:
    """I-54: a verified gmail address is owned by Google, so linking is safe."""
    user = await users.make_user("localuser", email="linked@gmail.com")
    token = google.register(_identity("linked@gmail.com"))

    response = await _sign_in(client, token)

    assert response.status_code == 200
    assert await _links(db_session, user.email) == 1


async def test_the_local_password_keeps_working_after_linking(
    users: UserFactory, client: AsyncClient, google: FakeGoogleVerifier
) -> None:
    """I-54."""
    user = await users.make_user("keepslocal", email="keeps@gmail.com")
    await _sign_in(client, google.register(_identity("keeps@gmail.com")))

    response = await client.post(
        f"{AUTH}/login", json={"email": user.email, "password": DEFAULT_PASSWORD}
    )

    assert response.status_code == 200


# --------------------------------------------------------------------------- #
# I-55 a I-57: refusals
# --------------------------------------------------------------------------- #
async def test_a_non_authoritative_address_cannot_claim_a_local_account(
    users: UserFactory,
    client: AsyncClient,
    google: FakeGoogleVerifier,
    db_session: AsyncSession,
) -> None:
    """I-55: no hd and not gmail, so Google does not own that mailbox."""
    user = await users.make_user("owndomain", email="person@tecso.coop")
    token = google.register(_identity("person@tecso.coop", hosted_domain=None))

    response = await _sign_in(client, token)

    assert response.status_code == 401
    assert response.json()["message"] == "Sign in with your password"
    assert await _links(db_session, user.email) == 0


async def test_an_id_token_the_verifier_rejects_is_refused(
    client: AsyncClient, google: FakeGoogleVerifier
) -> None:
    """I-56."""
    token = google.reject(jwt.InvalidSignatureError("bad signature"))

    response = await _sign_in(client, token)

    assert response.status_code == 401
    assert response.json()["message"] == "Invalid Google token"


async def test_an_unverified_google_address_is_refused(
    client: AsyncClient, google: FakeGoogleVerifier, db_session: AsyncSession
) -> None:
    """I-56."""
    token = google.register(_identity(email_verified=False))

    response = await _sign_in(client, token)

    assert response.status_code == 403
    assert response.json()["error_code"] == "EMAIL_NOT_VERIFIED"
    assert await _links(db_session, NEW_EMAIL) == 0


async def test_a_short_id_token_never_reaches_the_verifier(
    client: AsyncClient,
) -> None:
    """I-56: GoogleLoginDTO requires at least 100 characters."""
    response = await _sign_in(client, "g" * 99)

    assert response.status_code == 422


async def test_a_google_only_account_cannot_log_in_with_a_password(
    client: AsyncClient, google: FakeGoogleVerifier
) -> None:
    """I-57: the password column is null, and null must never authenticate."""
    await _sign_in(client, google.register(_identity()))

    response = await client.post(
        f"{AUTH}/login", json={"email": NEW_EMAIL, "password": DEFAULT_PASSWORD}
    )

    assert response.status_code == 401
    assert response.json()["error_code"] == "INVALID_CREDENTIALS"
