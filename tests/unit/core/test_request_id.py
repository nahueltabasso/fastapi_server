"""core/logging.py: the X-Request-ID the middleware accepts, rejects or invents.
Catálogo: U-24.
"""

from __future__ import annotations

import uuid

import pytest
import structlog
from starlette.types import Message, Receive, Scope, Send

from fastapi_base.core.logging import RequestIdMiddleware

Header = tuple[bytes, bytes]

MAX_LENGTH = 64


async def _downstream(scope: Scope, receive: Receive, send: Send) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


async def _request_id_for(headers: list[Header]) -> str:
    """Run one HTTP request through the middleware and read the header back."""
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "headers": headers}
    await RequestIdMiddleware(_downstream)(scope, receive, send)

    start = next(
        message for message in sent if message["type"] == "http.response.start"
    )
    return dict(start["headers"])[b"x-request-id"].decode()


@pytest.fixture(autouse=True)
def _clean_log_context() -> None:
    structlog.contextvars.clear_contextvars()


@pytest.mark.parametrize(
    ("request_id", "case"),
    [
        (b"abc-123", "letters, digits and a dash"),
        (b"a.b_c-d", "every allowed punctuation character"),
        (b"7", "a single character"),
        (b"A" * MAX_LENGTH, "exactly the maximum length"),
        (b"0194f3c2-5f7e-7a1b-9c3d-2f8e1a4b6c7d", "a UUID from the caller"),
    ],
)
async def test_a_valid_request_id_is_echoed_back(request_id: bytes, case: str) -> None:
    returned = await _request_id_for([(b"x-request-id", request_id)])

    assert returned == request_id.decode(), case


@pytest.mark.parametrize(
    ("request_id", "case"),
    [
        (b"A" * (MAX_LENGTH + 1), "one character over the maximum"),
        (b"", "empty value"),
        (b"has space", "space is not allowed"),
        (b"bad/slash", "slash is not allowed"),
        (b"semi;colon", "semicolon is not allowed"),
        (b"new\nline", "header smuggling attempt"),
        (b"caf\xe9", "non-ASCII byte"),
    ],
)
async def test_an_invalid_request_id_is_replaced_by_a_fresh_uuid4(
    request_id: bytes, case: str
) -> None:
    returned = await _request_id_for([(b"x-request-id", request_id)])

    assert returned != request_id.decode("latin-1"), case
    assert uuid.UUID(returned).version == 4


async def test_a_request_without_the_header_gets_a_fresh_uuid4() -> None:
    returned = await _request_id_for([])

    assert uuid.UUID(returned).version == 4


async def test_two_requests_without_the_header_get_different_ids() -> None:
    first = await _request_id_for([])
    second = await _request_id_for([])

    assert first != second


async def test_the_request_id_is_bound_to_the_log_context() -> None:
    await _request_id_for([(b"x-request-id", b"trace-42")])

    assert structlog.contextvars.get_contextvars()["request_id"] == "trace-42"


async def test_a_non_http_scope_is_passed_through_untouched() -> None:
    received: list[Scope] = []

    async def lifespan_app(scope: Scope, receive: Receive, send: Send) -> None:
        received.append(scope)

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(message: Message) -> None:  # pragma: no cover - never called
        raise AssertionError("the middleware must not send on a lifespan scope")

    scope: Scope = {"type": "lifespan"}
    await RequestIdMiddleware(lifespan_app)(scope, receive, send)

    assert received == [scope]
