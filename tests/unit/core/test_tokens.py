"""core/security/tokens.py: access tokens and opaque refresh/action tokens.
Catálogo: U-07 a U-13.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
import time_machine
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from fastapi_base.core.config import get_settings
from fastapi_base.core.security.tokens import (
    ALGORITHM,
    create_access_token,
    decode_access_token,
    hash_opaque_token,
    new_opaque_token,
)

USER_ID = 42
SESSION_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
LEEWAY_SECONDS = 10

SHA256_HEX_LENGTH = 64
"""RefreshToken.token_hash and ActionToken.token_hash are String(64)."""


def _other_private_key() -> str:
    """A valid Ed25519 key the application does not know about."""
    return (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


def _encode(overrides: dict[str, Any], *, key: str | None = None) -> str:
    """Sign a currently valid set of claims, with ``overrides`` applied.

    An override whose value is ``None`` removes the claim altogether, which is
    how the "required claim is missing" cases are built.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": str(USER_ID),
        "sid": str(SESSION_ID),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_ttl_minutes),
        "jti": uuid.uuid4().hex,
        "token_use": "access",
    }
    for name, value in overrides.items():
        if value is None:
            claims.pop(name, None)
        else:
            claims[name] = value
    return jwt.encode(
        claims,
        key or settings.jwt_private_key.get_secret_value(),
        algorithm=ALGORITHM,
    )


# --------------------------------------------------------------------------- #
# Access tokens
# --------------------------------------------------------------------------- #
def test_an_access_token_carries_the_claims_the_api_relies_on() -> None:
    settings = get_settings()

    token, expires_in = create_access_token(USER_ID, SESSION_ID)
    claims = decode_access_token(token)

    assert claims["sub"] == str(USER_ID)
    assert claims["sid"] == str(SESSION_ID)
    assert claims["iss"] == settings.jwt_issuer
    assert claims["aud"] == settings.jwt_audience
    assert claims["token_use"] == "access"
    assert expires_in == settings.access_token_ttl_minutes * 60


def test_the_key_id_travels_in_the_header_for_rotation() -> None:
    token, _ = create_access_token(USER_ID, SESSION_ID)

    assert jwt.get_unverified_header(token)["kid"] == get_settings().jwt_key_id


def test_the_expiry_is_the_configured_ttl_from_now() -> None:
    ttl = timedelta(minutes=get_settings().access_token_ttl_minutes)

    with time_machine.travel(NOW, tick=False):
        token, _ = create_access_token(USER_ID, SESSION_ID)
        claims = decode_access_token(token)

    assert claims["exp"] == int((NOW + ttl).timestamp())


def test_two_tokens_for_the_same_session_have_different_jti() -> None:
    first, _ = create_access_token(USER_ID, SESSION_ID)
    second, _ = create_access_token(USER_ID, SESSION_ID)

    assert decode_access_token(first)["jti"] != decode_access_token(second)["jti"]


def test_an_expired_token_is_rejected() -> None:
    ttl_minutes = get_settings().access_token_ttl_minutes

    with time_machine.travel(NOW, tick=False) as traveller:
        token, _ = create_access_token(USER_ID, SESSION_ID)
        traveller.shift(timedelta(minutes=ttl_minutes, seconds=LEEWAY_SECONDS + 1))

        with pytest.raises(jwt.ExpiredSignatureError):
            decode_access_token(token)


def test_a_token_just_past_its_expiry_is_still_accepted_inside_the_leeway() -> None:
    ttl_minutes = get_settings().access_token_ttl_minutes

    with time_machine.travel(NOW, tick=False) as traveller:
        token, _ = create_access_token(USER_ID, SESSION_ID)
        traveller.shift(timedelta(minutes=ttl_minutes, seconds=LEEWAY_SECONDS - 1))

        assert decode_access_token(token)["sub"] == str(USER_ID)


@pytest.mark.parametrize(
    ("overrides", "expected_error"),
    [
        ({"aud": "another-api"}, jwt.InvalidAudienceError),
        ({"iss": "another-issuer"}, jwt.InvalidIssuerError),
        ({"token_use": "refresh"}, jwt.InvalidTokenError),
        ({"sid": None}, jwt.MissingRequiredClaimError),
        ({"sub": None}, jwt.MissingRequiredClaimError),
        ({"exp": None}, jwt.MissingRequiredClaimError),
        ({"iat": None}, jwt.MissingRequiredClaimError),
        ({"aud": None}, jwt.MissingRequiredClaimError),
        ({"iss": None}, jwt.MissingRequiredClaimError),
    ],
)
def test_a_tampered_token_is_rejected(
    overrides: dict[str, Any], expected_error: type[Exception]
) -> None:
    with pytest.raises(expected_error):
        decode_access_token(_encode(overrides))


def test_a_token_signed_with_another_key_is_rejected() -> None:
    token = _encode({}, key=_other_private_key())

    with pytest.raises(jwt.InvalidSignatureError):
        decode_access_token(token)


# --------------------------------------------------------------------------- #
# Opaque tokens
# --------------------------------------------------------------------------- #
def test_new_opaque_token_returns_the_hash_of_its_own_raw_value() -> None:
    raw, digest = new_opaque_token()

    assert digest == hash_opaque_token(raw)
    assert digest != raw, "the stored value must not be the one handed to the client"


def test_hash_opaque_token_is_deterministic() -> None:
    raw, _ = new_opaque_token()

    assert hash_opaque_token(raw) == hash_opaque_token(raw)


def test_the_hash_fits_the_token_hash_column() -> None:
    _, digest = new_opaque_token()

    assert len(digest) == SHA256_HEX_LENGTH


def test_opaque_tokens_do_not_repeat() -> None:
    # Generating the sample is plumbing; the assertion is the uniqueness.
    sample = [new_opaque_token() for _ in range(256)]

    assert len({raw for raw, _ in sample}) == len(sample)
    assert len({digest for _, digest in sample}) == len(sample)


def test_different_raw_tokens_hash_differently() -> None:
    assert hash_opaque_token("token-a") != hash_opaque_token("token-b")
