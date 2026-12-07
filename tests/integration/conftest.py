"""Engine, app with its lifespan, HTTP client, fakes and factories.

Isolation
---------
Every test runs inside an outer transaction that is rolled back afterwards.
`get_session` is overridden to hand out one AsyncSession joined to that
transaction with `join_transaction_mode="create_savepoint"`, so the real
`commit()` inside TransactionalService releases a SAVEPOINT instead of writing,
and the rollback at the end wipes the test clean. Nothing is truncated, which
is what keeps the suite fast.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable

import pytest
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from fastapi_base.core.config import get_settings
from fastapi_base.core.context import current_user
from fastapi_base.core.rate_limit import InMemoryRateLimiter
from fastapi_base.core.security.passwords import hash_password
from fastapi_base.database.session import get_session
from fastapi_base.main import create_app
from fastapi_base.modules.auth.dependencies import get_email_sender
from fastapi_base.modules.auth.google import get_google_verifier
from tests.support.env import REPO_ROOT
from tests.support.factories import DEFAULT_PASSWORD, UserFactory
from tests.support.fakes import FakeEmailSender, FakeGoogleVerifier, NoOpRateLimiter

BASE_URL = "https://test"
"""https, so httpx keeps the Secure refresh cookie the app sets when env != local."""

BOOM_PATH = "/_test/boom"
"""Harness-only route: nothing in the app raises an unhandled error on purpose."""

INTERNAL_DETAIL = "connection string s3cret"


# --------------------------------------------------------------------------- #
# Database
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
async def engine() -> AsyncIterator[AsyncEngine]:
    """One engine for the whole run, on the loop every test shares."""
    built = create_async_engine(str(get_settings().database_url))
    try:
        yield built
    finally:
        await built.dispose()


@pytest.fixture(scope="session", autouse=True)
async def migrated_database() -> None:
    """Bring the test database to head once per session.

    Running the real migrations is also how they get exercised. Alembic's
    env.py calls `asyncio.run`, so it has to run off the test's event loop.
    """
    config = Config(str(REPO_ROOT / "alembic.ini"))
    await asyncio.to_thread(command.upgrade, config, "head")


# --------------------------------------------------------------------------- #
# Application
# --------------------------------------------------------------------------- #
async def _test_session_dependency(request: Request) -> AsyncIterator[AsyncSession]:
    """Replacement for `get_session`: the test's savepoint-joined session."""
    session: AsyncSession = request.app.state.test_session
    yield session


@pytest.fixture(scope="session")
async def app(migrated_database: None) -> AsyncIterator[FastAPI]:
    """The real application, with its outbound collaborators replaced.

    The lifespan runs, so `seed_roles` creates the two roles once (committed,
    outside every test transaction) and the rate limiter gets built.
    """
    application = create_app()
    application.state.test_session = None
    application.dependency_overrides[get_session] = _test_session_dependency
    application.dependency_overrides[get_email_sender] = lambda: (
        application.state.test_emails
    )
    application.dependency_overrides[get_google_verifier] = lambda: (
        application.state.test_google
    )

    @application.get(BOOM_PATH)
    async def boom() -> None:
        raise RuntimeError(INTERNAL_DETAIL)

    async with LifespanManager(application):
        yield application


@pytest.fixture(autouse=True)
async def _isolated_request_state(
    app: FastAPI, engine: AsyncEngine
) -> AsyncIterator[None]:
    """A clean transaction, fresh fakes, no rate limiting and no audit user."""
    app.state.test_emails = FakeEmailSender()
    app.state.test_google = FakeGoogleVerifier()
    app.state.rate_limiter = NoOpRateLimiter()
    # current_user is a ContextVar that load_principal sets and nobody resets;
    # ASGITransport runs the app in this context, so it would otherwise leak.
    audit_token = current_user.set(None)

    async with engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            autoflush=False,
            join_transaction_mode="create_savepoint",
        )
        app.state.test_session = session
        try:
            yield
        finally:
            current_user.reset(audit_token)
            app.state.test_session = None
            await session.close()
            if transaction.is_active:
                await transaction.rollback()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url=BASE_URL
    ) as http_client:
        yield http_client


@pytest.fixture
async def lenient_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Client that reads the 500 body instead of re-raising the exception.

    Starlette re-raises after the handler has answered, so only the test that
    inspects the 500 payload uses this.
    """
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url=BASE_URL,
    ) as http_client:
        yield http_client


# --------------------------------------------------------------------------- #
# Doubles the tests drive
# --------------------------------------------------------------------------- #
@pytest.fixture
def db_session(app: FastAPI) -> AsyncSession:
    """The session the app is using for this test, for direct assertions."""
    session: AsyncSession = app.state.test_session
    return session


@pytest.fixture
def emails(app: FastAPI) -> FakeEmailSender:
    return app.state.test_emails


@pytest.fixture
def google(app: FastAPI) -> FakeGoogleVerifier:
    return app.state.test_google


@pytest.fixture
def rate_limited(app: FastAPI) -> InMemoryRateLimiter:
    """Swap the no-op limiter for the real in-memory one, for this test only."""
    limiter = InMemoryRateLimiter()
    app.state.rate_limiter = limiter
    return limiter


# --------------------------------------------------------------------------- #
# Factories
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
async def default_password_hash() -> str:
    """Argon2 costs ~50 ms a call; the shared password is hashed once."""
    return await hash_password(DEFAULT_PASSWORD)


@pytest.fixture
def users(
    db_session: AsyncSession,
    client: AsyncClient,
    default_password_hash: str,
    unique: Callable[[str], str],
) -> UserFactory:
    return UserFactory(
        session=db_session,
        client=client,
        default_hash=default_password_hash,
        unique=unique,
    )
