"""modules/auth/google.py: who Google vouches for, and token verification.

Catálogo: U-57 a U-60.

U-58 to U-60 sign a real RS256 token in the test and patch the JWKS lookup, so
nothing is fetched from Google.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from fastapi_base.modules.auth.google import (
    GOOGLE_ISSUERS,
    GoogleIdentity,
    GoogleTokenVerifier,
)
from tests.support.doubles import google_identity

CLIENT_ID = "test-google-client-id"
SUBJECT = "117452390123456789012"
EMAIL = "user@gmail.com"


# --------------------------------------------------------------------------- #
# U-57
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("email", "email_verified", "hosted_domain", "expected", "case"),
    [
        ("user@gmail.com", True, None, True, "gmail: Google owns the mailbox"),
        (
            "user@tecso.coop",
            True,
            "tecso.coop",
            True,
            "Workspace: hd proves Google runs the domain",
        ),
        (
            "user@tecso.coop",
            True,
            None,
            False,
            "own domain without hd: anyone could have signed up with it",
        ),
        ("user@gmail.com", False, None, False, "unverified gmail proves nothing"),
        (
            "user@tecso.coop",
            False,
            "tecso.coop",
            False,
            "hd does not rescue an unverified address",
        ),
    ],
)
def test_is_authorative(
    email: str,
    email_verified: bool,
    hosted_domain: str | None,
    expected: bool,
    case: str,
) -> None:
    """U-57."""
    identity = google_identity(
        email=email, email_verified=email_verified, hosted_domain=hosted_domain
    )

    assert identity.is_authorative is expected, case


def test_an_address_merely_containing_gmail_is_not_authorative() -> None:
    """U-57: "@gmail.com" is matched as a suffix, not anywhere in the address."""
    identity = google_identity(email="gmail.com.attacker@tecso.coop")

    assert identity.is_authorative is False


def test_the_identity_is_immutable() -> None:
    """U-57."""
    identity = google_identity()

    with pytest.raises(AttributeError):
        identity.email = "someone@else.com"  # type: ignore[misc]


# --------------------------------------------------------------------------- #
# U-58 a U-60
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def verifier(
    signing_key: rsa.RSAPrivateKey, monkeypatch: pytest.MonkeyPatch
) -> GoogleTokenVerifier:
    """A verifier whose JWKS lookup returns the test's own public key."""
    built = GoogleTokenVerifier(client_ids=[CLIENT_ID])
    public_pem = (
        signing_key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )

    class StubKey:
        key = public_pem

    monkeypatch.setattr(
        built._jwks, "get_signing_key_from_jwt", lambda token: StubKey()
    )
    return built


def _id_token(signing_key: rsa.RSAPrivateKey, **overrides: Any) -> str:
    """A Google id_token, with overrides applied; a None value drops the claim."""
    now = datetime.now(UTC)
    private_pem = signing_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": SUBJECT,
        "email": EMAIL,
        "email_verified": True,
        "iat": now,
        "exp": now + timedelta(hours=1),
        "jti": uuid.uuid4().hex,
    }
    for name, value in overrides.items():
        if value is None:
            claims.pop(name, None)
        else:
            claims[name] = value
    return jwt.encode(claims, private_pem, algorithm="RS256")


async def test_a_valid_token_becomes_a_google_identity(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey
) -> None:
    """U-58."""
    identity = await verifier.verify(
        id_token=_id_token(signing_key, hd="tecso.coop", name="Ada")
    )

    assert isinstance(identity, GoogleIdentity)
    assert identity.subject == SUBJECT
    assert identity.email == EMAIL
    assert identity.email_verified is True
    assert identity.hosted_domain == "tecso.coop"
    assert identity.name == "Ada"


async def test_the_optional_claims_default_to_none(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey
) -> None:
    """U-58: a personal gmail account carries neither hd nor name."""
    identity = await verifier.verify(id_token=_id_token(signing_key))

    assert identity.hosted_domain is None
    assert identity.name is None


async def test_the_email_is_stripped(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey
) -> None:
    """U-58: it is matched against auth_users.email, which has no padding."""
    identity = await verifier.verify(
        id_token=_id_token(signing_key, email=f"  {EMAIL}  ")
    )

    assert identity.email == EMAIL


async def test_an_unverified_address_is_reported_not_hidden(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey
) -> None:
    """U-58: verify() parses; refusing it is LoginService's job."""
    identity = await verifier.verify(
        id_token=_id_token(signing_key, email_verified=False)
    )

    assert identity.email_verified is False


async def test_a_token_minted_for_another_client_is_rejected(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey
) -> None:
    """U-59: without this check any Google app's token would be accepted."""
    with pytest.raises(jwt.InvalidAudienceError):
        await verifier.verify(id_token=_id_token(signing_key, aud="another-client-id"))


async def test_a_token_from_another_issuer_is_rejected(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey
) -> None:
    """U-60."""
    with pytest.raises(jwt.InvalidIssuerError):
        await verifier.verify(id_token=_id_token(signing_key, iss="https://evil.test"))


@pytest.mark.parametrize("issuer", sorted(GOOGLE_ISSUERS))
async def test_both_google_issuer_spellings_are_accepted(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey, issuer: str
) -> None:
    """U-60: Google uses the bare host and the https form interchangeably."""
    identity = await verifier.verify(id_token=_id_token(signing_key, iss=issuer))

    assert identity.subject == SUBJECT


@pytest.mark.parametrize("claim", ["exp", "iat", "sub", "email"])
async def test_a_token_missing_a_required_claim_is_rejected(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey, claim: str
) -> None:
    """U-58."""
    with pytest.raises(jwt.MissingRequiredClaimError):
        await verifier.verify(id_token=_id_token(signing_key, **{claim: None}))


async def test_an_expired_token_is_rejected(
    verifier: GoogleTokenVerifier, signing_key: rsa.RSAPrivateKey
) -> None:
    """U-58."""
    expired = datetime.now(UTC) - timedelta(minutes=5)

    with pytest.raises(jwt.ExpiredSignatureError):
        await verifier.verify(id_token=_id_token(signing_key, exp=expired))
