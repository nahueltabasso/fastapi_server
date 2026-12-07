"""Factories for the integration tests.

Users are built straight through the repository: the states the cases need
(unverified, inactive, locked, admin) are not all reachable through the API,
and `assign_role` has no endpoint at all.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.security.passwords import hash_password
from fastapi_base.modules.auth.schemas import ClientType
from fastapi_base.modules.users.models import Role, User, UserRole

API = "/api/v1"
AUTH = f"{API}/auth"
DEFAULT_PASSWORD = "Str0ng-Passw0rd!"
EMAIL_DOMAIN = "fastapi-base-qa.dev"
"""Not a reserved TLD: pydantic's EmailStr rejects .test / .example / .invalid."""
CSRF_HEADER = {"x-requested-with": "fetch"}
TOKEN_IN_LINK = re.compile(r"#token=(\S+)")


def auth_headers(token: str) -> dict[str, str]:
    """The Authorization header for an access token."""
    return {"Authorization": f"Bearer {token}"}


def token_from(body: str) -> str:
    """The action token carried by the link in an e-mail body."""
    match = TOKEN_IN_LINK.search(body)
    if match is None:
        raise AssertionError(f"no #token= link in the e-mail body: {body}")
    return match.group(1)


@dataclass(frozen=True, slots=True)
class UserAccount:
    """A user a test can log in as."""

    id: int
    username: str
    email: str
    password: str


@dataclass(frozen=True, slots=True)
class LoginResult:
    """What /auth/login handed back, whichever client type was used."""

    response: Response
    access_token: str
    refresh_token: str | None

    @property
    def headers(self) -> dict[str, str]:
        return auth_headers(self.access_token)


class UserFactory:
    """Builds users in the database and logs them in over HTTP."""

    def __init__(
        self,
        session: AsyncSession,
        client: AsyncClient,
        default_hash: str,
        unique: Callable[[str], str],
    ) -> None:
        self._session = session
        self._client = client
        self._default_hash = default_hash
        self._unique = unique

    async def make_user(
        self,
        name: str = "user",
        *,
        verified: bool = True,
        active: bool = True,
        locked: bool = False,
        failed_logins: int = 0,
        password: str | None = DEFAULT_PASSWORD,
        roles: tuple[str, ...] = (Role.USER,),
        email: str | None = None,
    ) -> UserAccount:
        """Insert a user already in the requested state.

        `password=None` builds a Google-only account, which is what the
        column holds when nobody ever set a local password.
        """
        slug = self._unique(name)
        address = email or f"{slug}@{EMAIL_DOMAIN}"
        stored_hash = await self._hash(password)

        user = User(
            username=slug,
            email=address,
            password=stored_hash,
            email_verified_at=datetime.now(UTC) if verified else None,
            is_active=active,
            user_locked=locked,
            failed_login_count=failed_logins,
        )
        self._session.add(user)
        await self._session.flush()
        for role_name in roles:
            await self.grant(user.id, role_name)
        await self._session.flush()
        return UserAccount(
            id=user.id,
            username=slug,
            email=address,
            password=password or DEFAULT_PASSWORD,
        )

    async def make_admin(self, name: str = "admin") -> UserAccount:
        """A verified, active user holding both roles."""
        return await self.make_user(name, roles=(Role.USER, Role.ADMIN))

    async def grant(self, user_id: int, role_name: str) -> None:
        """Assign a role directly: the API exposes no endpoint that grants one."""
        role = await self._session.scalar(
            select(Role).where(Role.role == role_name, ~Role.deleted)
        )
        assert role is not None, f"role {role_name!r} is not seeded"
        self._session.add(UserRole(user_id=user_id, role_id=role.id))

    async def login(
        self,
        user: UserAccount,
        *,
        password: str | None = None,
        client_type: ClientType = "mobile",
    ) -> LoginResult:
        """Log in over HTTP and keep both tokens.

        Defaults to `mobile` so the refresh token comes back in the body; a
        `web` login stores a cookie on the shared client, which would leak
        into the next user's requests. Web cases opt in explicitly.
        """
        response = await self._client.post(
            f"{AUTH}/login",
            json={
                "email": user.email,
                "password": password or user.password,
                "client_type": client_type,
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        return LoginResult(
            response=response,
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token"),
        )

    async def headers_for(self, user: UserAccount) -> dict[str, str]:
        """Shorthand for the common "log in and use the token" step."""
        return (await self.login(user)).headers

    async def reload(self, user_id: int) -> User:
        """Re-read a user row, for assertions about what a request changed."""
        self._session.expire_all()
        user = await self._session.get(User, user_id)
        assert user is not None
        return user

    async def _hash(self, password: str | None) -> str | None:
        if password is None:
            return None
        if password == DEFAULT_PASSWORD:
            return self._default_hash  # hashed once per session; argon2 is slow
        return await hash_password(password)
