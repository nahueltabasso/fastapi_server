"""Doubles shared by the auth service tests.

Every collaborator that would touch the database, SMTP or Google is an
AsyncMock; the subject under test is the branch the service takes and what it
writes on the entities.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.context import RequestContext
from fastapi_base.core.deferred import DeferredTasks
from fastapi_base.modules.auth.mailer import AuthMailer
from fastapi_base.modules.auth.repository import (
    ActionTokenRepository,
    RefreshTokenRepository,
)
from fastapi_base.modules.auth.schemas import ClientType
from fastapi_base.modules.auth.sessions import SessionService, TokenPair
from fastapi_base.modules.users.models import Role, User, UserIdentity
from fastapi_base.modules.users.repository import (
    RoleRepository,
    UserIdentityRepository,
    UserRepository,
    UserRoleRepository,
)
from tests.support.doubles import FakeSession

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
USER_ID = 42
ROLE_ID = 1
ADMIN_ROLE_ID = 2
PASSWORD = "Str0ng-Passw0rd!"
EMAIL = "beatriz@example.org"
RAW_TOKEN = "raw-action-token-value"
REQUEST_CONTEXT = RequestContext(
    ip="203.0.113.7", user_agent="Mozilla/5.0", request_id="trace-42"
)


def make_user(
    *,
    user_id: int = USER_ID,
    email: str = EMAIL,
    username: str = "beatriz",
    password: str | None = "argon2-hash",
    verified: bool = True,
    active: bool = True,
    locked: bool = False,
    failed_logins: int = 0,
) -> User:
    """A User shaped like a row the repository just returned."""
    return User(
        id=user_id,
        username=username,
        email=email,
        password=password,
        email_verified_at=NOW if verified else None,
        is_active=active,
        user_locked=locked,
        failed_login_count=failed_logins,
        last_loging_at=None,
        deleted=False,
    )


def make_role(*, role_id: int = ROLE_ID, role: str = Role.USER) -> Role:
    return Role(id=role_id, role=role, deleted=False)


def make_identity(
    *, user_id: int = USER_ID, subject: str = "google-sub"
) -> UserIdentity:
    return UserIdentity(
        id=1,
        user_id=user_id,
        provider="google",
        subject=subject,
        email=EMAIL,
        deleted=False,
    )


def make_pair(*, client_type: ClientType = "web") -> TokenPair:
    return TokenPair(
        access_token="access.token.value",
        expires_in=900,
        refresh_token="refresh-token-value",
        refresh_expires_at=NOW,
        client_type=client_type,
    )


@dataclass(slots=True)
class AuthDoubles:
    """Everything the auth services are constructed with."""

    session: FakeSession
    users: AsyncMock
    roles: AsyncMock
    user_roles: AsyncMock
    identities: AsyncMock
    action_tokens: AsyncMock
    refresh_tokens: AsyncMock
    sessions: AsyncMock
    mailer: AsyncMock
    deferred: MagicMock
    google: AsyncMock

    @property
    def db(self) -> AsyncSession:
        return cast(AsyncSession, self.session)


@pytest.fixture
def doubles() -> AuthDoubles:
    # "nothing found" is the default for every lookup: a test that needs a row
    # back says so, and one that forgets fails instead of seeing a truthy Mock.
    users = AsyncMock(spec=UserRepository)
    users.save.side_effect = lambda entity: entity
    users.get_by_id.return_value = None
    users.find_by_email.return_value = None
    users.find_by_username.return_value = None
    users.get_permissions.return_value = frozenset()
    user_roles = AsyncMock(spec=UserRoleRepository)
    user_roles.save.side_effect = lambda entity: entity
    identities = AsyncMock(spec=UserIdentityRepository)
    identities.save.side_effect = lambda entity: entity
    action_tokens = AsyncMock(spec=ActionTokenRepository)
    action_tokens.issue.return_value = RAW_TOKEN
    action_tokens.consume.return_value = None
    identities.get.return_value = None
    roles = AsyncMock(spec=RoleRepository)
    roles.find_by_role.return_value = None
    user_roles.get_assigment.return_value = None
    return AuthDoubles(
        session=FakeSession(),
        users=users,
        roles=roles,
        user_roles=user_roles,
        identities=identities,
        action_tokens=action_tokens,
        refresh_tokens=AsyncMock(spec=RefreshTokenRepository),
        sessions=AsyncMock(spec=SessionService),
        mailer=AsyncMock(spec=AuthMailer),
        deferred=MagicMock(spec=DeferredTasks),
        google=AsyncMock(),
    )
