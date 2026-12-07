"""core/context.py: what the request context carries into the session rows.

Catálogo: U-23.
"""

from __future__ import annotations

import structlog

from fastapi_base.core.context import RequestContext
from tests.support.asgi import build_request

MAX_USER_AGENT = 255


def test_the_context_takes_ip_user_agent_and_request_id_from_the_request() -> None:
    """U-23."""
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id="trace-42")
    request = build_request(
        headers=[(b"user-agent", b"Mozilla/5.0")], client=("203.0.113.7", 54321)
    )

    context = RequestContext.from_request(request)

    assert context.ip == "203.0.113.7"
    assert context.user_agent == "Mozilla/5.0"
    assert context.request_id == "trace-42"
    structlog.contextvars.clear_contextvars()


def test_a_long_user_agent_is_truncated_to_the_column_width() -> None:
    """U-23: RefreshToken.user_agent is String(255)."""
    request = build_request(headers=[(b"user-agent", b"U" * 300)])

    context = RequestContext.from_request(request)

    assert context.user_agent is not None
    assert len(context.user_agent) == MAX_USER_AGENT


def test_a_request_without_a_client_has_no_ip() -> None:
    """U-23."""
    request = build_request(client=None)

    assert RequestContext.from_request(request).ip is None


def test_a_request_without_a_user_agent_header_gets_an_empty_string() -> None:
    """U-23."""
    request = build_request(headers=[])

    assert RequestContext.from_request(request).user_agent == ""


def test_the_request_id_is_none_outside_the_middleware() -> None:
    """U-23: nothing bound the log context, so there is no id to carry."""
    structlog.contextvars.clear_contextvars()

    assert RequestContext.from_request(build_request()).request_id is None


def test_the_context_is_immutable() -> None:
    """U-23."""
    context = RequestContext.from_request(build_request())

    try:
        context.ip = "10.0.0.1"  # type: ignore[misc]
    except AttributeError:
        return
    raise AssertionError("RequestContext must be frozen")
