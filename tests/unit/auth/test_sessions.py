"""modules/auth/sessions.py: issuing, rotating and revoking refresh families.

Catálogo: U-71 a U-80.

The repository is an AsyncMock, so these tests are about the rules — which
token is accepted, what gets written on it — not about SQL.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import time_machine

from fastapi_base.core.config import get_settings
from fastapi_base.core.context import RequestContext
from fastapi_base.core.security.tokens import decode_access_token, hash_opaque_token
from fastapi_base.modules.auth.models import RefreshToken
from fastapi_base.modules.auth.repository import RefreshTokenRepository
from fastapi_base.modules.auth.schemas import ClientType
from fastapi_base.modules.auth.sessions import REUSE_GRACE, SessionService

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
USER_ID = 42
FAMILY_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")
CONTEXT = RequestContext(
    ip="203.0.113.7", user_agent="Mozilla/5.0", request_id="trace-42"
)


def _service() -> tuple[SessionService, AsyncMock]:
    repository = AsyncMock(spec=RefreshTokenRepository)
    return SessionService(refresh_token_repository=repository), repository


def _stored(
    *,
    used_at: datetime | None = None,
    revoked_at: datetime | None = None,
    expires_at: datetime | None = None,
    family_expires_at: datetime | None = None,
    client_type: str = "web",
) -> RefreshToken:
    """A RefreshToken row as rotate() would read it back."""
    return RefreshToken(
        user_id=USER_ID,
        family_id=FAMILY_ID,
        token_hash="irrelevant",
        expires_at=expires_at or NOW + timedelta(days=7),
        family_expires_at=family_expires_at or NOW + timedelta(days=30),
        used_at=used_at,
        revoked_at=revoked_at,
        client_type=client_type,
        user_agent=None,
        ip=None,
    )


def _saved(repository: AsyncMock) -> RefreshToken:
    saved: RefreshToken = repository.save.await_args.args[0]
    return saved


# --------------------------------------------------------------------------- #
# U-71
# --------------------------------------------------------------------------- #
async def test_starting_a_session_writes_the_configured_lifetimes() -> None:
    """U-71."""
    service, repository = _service()
    settings = get_settings()

    with time_machine.travel(NOW, tick=False):
        await service.start(USER_ID, "web", CONTEXT)

    stored = _saved(repository)
    assert stored.user_id == USER_ID
    assert stored.expires_at == NOW + timedelta(days=settings.refresh_token_ttl_days)
    assert stored.family_expires_at == NOW + timedelta(days=settings.session_max_days)


async def test_only_the_hash_of_the_refresh_token_is_stored() -> None:
    """U-71: a database dump must not hand out live sessions."""
    service, repository = _service()

    pair = await service.start(USER_ID, "web", CONTEXT)

    stored = _saved(repository)
    assert stored.token_hash != pair.refresh_token
    assert stored.token_hash == hash_opaque_token(pair.refresh_token)


async def test_the_session_records_where_the_request_came_from() -> None:
    """U-71."""
    service, repository = _service()

    await service.start(USER_ID, "mobile", CONTEXT)

    stored = _saved(repository)
    assert stored.ip == CONTEXT.ip
    assert stored.user_agent == CONTEXT.user_agent
    assert stored.client_type == "mobile"


async def test_the_access_token_is_bound_to_the_new_family() -> None:
    """U-71: `sid` is the family, which is how a logout kills the access token."""
    service, repository = _service()

    pair = await service.start(USER_ID, "web", CONTEXT)

    claims = decode_access_token(pair.access_token)
    assert claims["sub"] == str(USER_ID)
    assert claims["sid"] == str(_saved(repository).family_id)


async def test_two_logins_open_two_families() -> None:
    """U-71: logging out of one device must not touch the other."""
    service, repository = _service()

    await service.start(USER_ID, "web", CONTEXT)
    first = _saved(repository).family_id
    await service.start(USER_ID, "web", CONTEXT)
    second = _saved(repository).family_id

    assert first != second


# --------------------------------------------------------------------------- #
# U-72
# --------------------------------------------------------------------------- #
async def test_a_token_never_outlives_its_family() -> None:
    """U-72: near the 30-day deadline the 7-day TTL is capped."""
    service, repository = _service()
    deadline = NOW + timedelta(days=2)

    with time_machine.travel(NOW, tick=False):
        await service._issue(USER_ID, FAMILY_ID, deadline, "web", CONTEXT, NOW)

    assert _saved(repository).expires_at == deadline


# --------------------------------------------------------------------------- #
# U-73 a U-78
# --------------------------------------------------------------------------- #
async def test_an_unknown_token_rotates_into_nothing() -> None:
    """U-73."""
    service, repository = _service()
    repository.find_by_token.return_value = None

    assert await service.rotate("unknown", CONTEXT) == (None, None)
    repository.revoke_family.assert_not_awaited()


async def test_a_revoked_token_is_refused_without_revoking_again() -> None:
    """U-74."""
    service, repository = _service()
    repository.find_by_token.return_value = _stored(revoked_at=NOW)

    assert await service.rotate("revoked", CONTEXT) == (None, None)
    repository.revoke_family.assert_not_awaited()


@pytest.mark.parametrize(
    "stored",
    [
        _stored(expires_at=NOW - timedelta(seconds=1)),
        _stored(family_expires_at=NOW - timedelta(seconds=1)),
    ],
    ids=["token-expired", "family-expired"],
)
async def test_an_expired_token_rotates_into_nothing(
    stored: RefreshToken,
) -> None:
    """U-75."""
    service, repository = _service()
    repository.find_by_token.return_value = stored

    with time_machine.travel(NOW, tick=False):
        assert await service.rotate("stale", CONTEXT) == (None, None)

    repository.save.assert_not_awaited()


@pytest.mark.parametrize("client_type", ["web", "mobile"])
async def test_a_valid_rotation_stays_in_the_family_and_keeps_the_client_type(
    client_type: ClientType,
) -> None:
    """U-76."""
    service, repository = _service()
    repository.find_by_token.return_value = _stored(client_type=client_type)

    with time_machine.travel(NOW, tick=False):
        pair, reused_by = await service.rotate("valid", CONTEXT)
        # Decoded inside the travel: the token was minted at NOW and would
        # read as long expired against the real clock.
        session_id = decode_access_token(pair.access_token)["sid"] if pair else None

    assert reused_by is None
    assert pair is not None
    assert pair.client_type == client_type
    assert _saved(repository).family_id == FAMILY_ID
    assert session_id == str(FAMILY_ID)


async def test_a_rotated_token_is_marked_as_used() -> None:
    """U-76: that mark is what makes a later replay detectable."""
    service, repository = _service()
    stored = _stored()
    repository.find_by_token.return_value = stored

    with time_machine.travel(NOW, tick=False):
        await service.rotate("valid", CONTEXT)

    assert stored.used_at == NOW


async def test_a_replay_inside_the_grace_window_is_refused_but_forgiven() -> None:
    """U-77: a client that retried must not lose the session."""
    service, repository = _service()
    repository.find_by_token.return_value = _stored(used_at=NOW - timedelta(seconds=5))

    with time_machine.travel(NOW, tick=False):
        assert await service.rotate("replayed", CONTEXT) == (None, None)

    repository.revoke_family.assert_not_awaited()


async def test_a_replay_at_the_edge_of_the_grace_window_is_still_forgiven() -> None:
    """U-77: the comparison is inclusive."""
    service, repository = _service()
    repository.find_by_token.return_value = _stored(used_at=NOW - REUSE_GRACE)

    with time_machine.travel(NOW, tick=False):
        assert await service.rotate("replayed", CONTEXT) == (None, None)

    repository.revoke_family.assert_not_awaited()


async def test_a_replay_after_the_grace_window_burns_the_whole_family() -> None:
    """U-78: a stolen token is assumed, so every device is signed out."""
    service, repository = _service()
    repository.find_by_token.return_value = _stored(
        used_at=NOW - REUSE_GRACE - timedelta(seconds=1)
    )

    with time_machine.travel(NOW, tick=False):
        pair, reused_by = await service.rotate("stolen", CONTEXT)

    assert pair is None
    assert reused_by == USER_ID
    repository.revoke_family.assert_awaited_once_with(FAMILY_ID)


# --------------------------------------------------------------------------- #
# U-79 a U-80
# --------------------------------------------------------------------------- #
async def test_ending_an_unknown_session_does_nothing() -> None:
    """U-79: logging out with a bogus token must not report anything."""
    service, repository = _service()
    repository.find_by_token.return_value = None

    assert await service.end("unknown") is None
    repository.revoke_family.assert_not_awaited()


async def test_ending_a_session_revokes_its_family() -> None:
    """U-79: the whole family, so the rotated tokens die too."""
    service, repository = _service()
    repository.find_by_token.return_value = _stored()

    assert await service.end("valid") == USER_ID
    repository.revoke_family.assert_awaited_once_with(FAMILY_ID)


async def test_ending_every_session_revokes_them_all() -> None:
    """U-80."""
    service, repository = _service()

    with time_machine.travel(NOW, tick=False):
        await service.end_all(USER_ID)

    repository.revoke_all.assert_awaited_once_with(USER_ID, NOW, keep=None)


async def test_ending_every_session_can_spare_one_family() -> None:
    """U-80: `keep` is what a "sign out my other devices" action would use."""
    service, repository = _service()

    with time_machine.travel(NOW, tick=False):
        await service.end_all(USER_ID, keep=FAMILY_ID)

    repository.revoke_all.assert_awaited_once_with(USER_ID, NOW, keep=FAMILY_ID)
