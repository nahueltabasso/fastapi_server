"""core/security/passwords.py: hashing, Unicode normalisation and the policy.
Catálogo: U-01 a U-06.
"""

from __future__ import annotations

import pytest

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.core.security.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    check_password_policy,
    hash_password,
    verify_password,
)

PASSWORD = "Str0ng-Passw0rd!"
EMAIL = "beatriz@example.org"

# Same text, different Unicode forms: composed U+00F1 vs. "n" + combining tilde.
# A macOS keyboard and a Linux one can produce either for the same keystrokes.
COMPOSED = "Contraseña-2026!"
DECOMPOSED = "Contraseña-2026!"


async def test_a_hashed_password_verifies_against_itself() -> None:
    digest = await hash_password(PASSWORD)

    valid, rehashed = await verify_password(PASSWORD, digest)

    assert valid is True
    assert rehashed is None, "the Argon2 parameters did not change, no rehash is due"


async def test_verify_rejects_a_different_password() -> None:
    digest = await hash_password(PASSWORD)

    valid, _ = await verify_password("An0ther-Passw0rd!", digest)

    assert valid is False


async def test_hashing_is_salted_so_the_same_password_hashes_differently() -> None:
    assert await hash_password(PASSWORD) != await hash_password(PASSWORD)


async def test_verify_rejects_an_account_that_has_no_password() -> None:
    """Google-only accounts keep password NULL and must never authenticate."""
    valid, _ = await verify_password(PASSWORD, None)

    assert valid is False


async def test_the_two_unicode_forms_are_the_same_password() -> None:
    assert COMPOSED != DECOMPOSED, "the fixture must compare two distinct strings"
    digest = await hash_password(DECOMPOSED)

    valid, _ = await verify_password(COMPOSED, digest)

    assert valid is True


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("Sh0rt!", "shorter than the minimum"),
        ("x" * (MIN_PASSWORD_LENGTH - 1), "one character below the minimum"),
        ("x" * (MAX_PASSWORD_LENGTH + 1), "one character above the maximum"),
        ("beatriz-is-my-passw0rd", "contains the e-mail local part"),
        ("prefix-BEATRIZ-suffix", "contains the local part, case-insensitively"),
    ],
)
def test_the_policy_rejects(password: str, reason: str) -> None:
    with pytest.raises(BusinessLogicError) as error:
        check_password_policy(password=password, email=EMAIL)

    assert error.value.error_code == ErrorCode.PASSWORD_POLICY_VIOLATION, reason


@pytest.mark.parametrize(
    ("password", "email", "reason"),
    [
        ("x" * MIN_PASSWORD_LENGTH, EMAIL, "exactly the minimum length"),
        ("x" * MAX_PASSWORD_LENGTH, EMAIL, "exactly the maximum length"),
        (PASSWORD, EMAIL, "unrelated to the e-mail"),
        ("ana-is-here-2026", "ana@example.org", "local part under 4 characters"),
        (PASSWORD, "beatriz", "an address with no @ still resolves a local part"),
    ],
)
def test_the_policy_accepts(password: str, email: str, reason: str) -> None:
    check_password_policy(password=password, email=email)


def test_the_length_is_measured_after_normalisation() -> None:
    """8 combining pairs are 16 code points raw, 8 after NFKC: still too short."""
    decomposed = "ñ" * 7

    with pytest.raises(BusinessLogicError):
        check_password_policy(password=decomposed, email=EMAIL)
