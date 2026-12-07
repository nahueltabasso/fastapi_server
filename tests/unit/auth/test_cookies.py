"""modules/auth/cookies.py: how the refresh token reaches each client.

Catálogo: U-61 a U-67.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import time_machine
from pydantic import SecretStr
from starlette.responses import Response

from fastapi_base.core.config import get_settings
from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.modules.auth.cookies import (
    CSRF_HEADER_VALUE,
    REFRESH_COOKIE_PATH,
    clear_refresh_cookie,
    deliver_tokens,
    read_refresh_token,
)
from fastapi_base.modules.auth.schemas import ClientType, RefreshDTO
from fastapi_base.modules.auth.sessions import TokenPair
from tests.support.asgi import build_request, cookie_header

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
ACCESS_TOKEN = "header.payload.signature"
REFRESH_TOKEN = "opaque-refresh-token-value"
BODY_TOKEN = "opaque-token-from-the-request-body"
COOKIE_NAME = get_settings().refresh_cookie_name


def _pair(
    *, client_type: ClientType = "web", lifetime: timedelta = timedelta(days=7)
) -> TokenPair:
    return TokenPair(
        access_token=ACCESS_TOKEN,
        expires_in=900,
        refresh_token=REFRESH_TOKEN,
        refresh_expires_at=NOW + lifetime,
        client_type=client_type,
    )


def _set_cookie(response: Response) -> str:
    return response.headers["set-cookie"]


# --------------------------------------------------------------------------- #
# U-61
# --------------------------------------------------------------------------- #
def test_a_mobile_client_gets_the_refresh_token_in_the_body() -> None:
    """U-61: there is no cookie jar on a native client."""
    response = Response()

    dto = deliver_tokens(pair=_pair(client_type="mobile"), response=response)

    assert dto.access_token == ACCESS_TOKEN
    assert dto.refresh_token == REFRESH_TOKEN
    assert dto.token_type == "Bearer"
    assert dto.expires_in == 900
    assert "set-cookie" not in response.headers


# --------------------------------------------------------------------------- #
# U-62
# --------------------------------------------------------------------------- #
def test_a_web_client_gets_the_refresh_token_only_as_a_cookie() -> None:
    """U-62: keeping it out of the body keeps it out of reach of scripts."""
    response = Response()

    dto = deliver_tokens(pair=_pair(client_type="web"), response=response)

    assert dto.refresh_token is None
    assert REFRESH_TOKEN not in dto.model_dump_json()
    assert f"{COOKIE_NAME}={REFRESH_TOKEN}" in _set_cookie(response)


@pytest.mark.parametrize(
    "attribute",
    ["HttpOnly", "Secure", "SameSite=strict", f"Path={REFRESH_COOKIE_PATH}"],
)
def test_the_cookie_carries_every_hardening_attribute(attribute: str) -> None:
    """U-62: env is `test`, so Secure is on."""
    response = Response()

    deliver_tokens(pair=_pair(client_type="web"), response=response)

    assert attribute in _set_cookie(response)


def test_the_cookie_expires_with_the_refresh_token() -> None:
    """U-62."""
    response = Response()

    with time_machine.travel(NOW, tick=False):
        deliver_tokens(
            pair=_pair(client_type="web", lifetime=timedelta(days=7)),
            response=response,
        )

    assert f"Max-Age={int(timedelta(days=7).total_seconds())}" in _set_cookie(response)


def test_clearing_the_cookie_targets_the_same_path() -> None:
    """U-62: a delete on another path would leave the token in the browser."""
    response = Response()

    clear_refresh_cookie(response)

    header = _set_cookie(response)
    assert COOKIE_NAME in header
    assert f"Path={REFRESH_COOKIE_PATH}" in header
    assert "Max-Age=0" in header


# --------------------------------------------------------------------------- #
# U-63 a U-67
# --------------------------------------------------------------------------- #
def test_a_cookie_with_the_csrf_header_is_accepted() -> None:
    """U-63."""
    request = build_request(
        headers=[
            cookie_header(**{COOKIE_NAME: REFRESH_TOKEN}),
            (b"x-requested-with", CSRF_HEADER_VALUE.encode()),
        ]
    )

    assert read_refresh_token(request, None) == REFRESH_TOKEN


@pytest.mark.parametrize(
    "headers",
    [
        [],
        [(b"x-requested-with", b"XMLHttpRequest")],
        [(b"x-requested-with", b"")],
    ],
    ids=["absent", "wrong-value", "empty"],
)
def test_a_cookie_without_the_csrf_header_is_refused(
    headers: list[tuple[bytes, bytes]],
) -> None:
    """U-64: the cookie alone would ride along on a cross-site request."""
    request = build_request(
        headers=[cookie_header(**{COOKIE_NAME: REFRESH_TOKEN}), *headers]
    )

    with pytest.raises(BusinessLogicError) as error:
        read_refresh_token(request, None)

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Missing CSRF header"


def test_without_a_cookie_the_body_is_used() -> None:
    """U-65: the mobile path, where no CSRF header is required."""
    request = build_request(headers=[])

    token = read_refresh_token(request, RefreshDTO(refresh_token=SecretStr(BODY_TOKEN)))

    assert token == BODY_TOKEN


def test_with_neither_a_cookie_nor_a_body_the_request_is_refused() -> None:
    """U-66."""
    request = build_request(headers=[])

    with pytest.raises(BusinessLogicError) as error:
        read_refresh_token(request, None)

    assert error.value.error_code == ErrorCode.UNAUTHORIZED
    assert error.value.message == "Missing refresh token"


def test_the_cookie_wins_over_a_body_that_disagrees() -> None:
    """U-67: a browser cannot be talked into using an attacker's token."""
    request = build_request(
        headers=[
            cookie_header(**{COOKIE_NAME: REFRESH_TOKEN}),
            (b"x-requested-with", CSRF_HEADER_VALUE.encode()),
        ]
    )

    token = read_refresh_token(request, RefreshDTO(refresh_token=SecretStr(BODY_TOKEN)))

    assert token == REFRESH_TOKEN
