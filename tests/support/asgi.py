"""Builders for the Starlette objects a unit test needs without a server."""

from __future__ import annotations

from typing import Any

from starlette.requests import Request
from starlette.types import Scope

DEFAULT_SERVER = ("testserver", 443)


def http_scope(
    *,
    method: str = "GET",
    path: str = "/api/v1/resource",
    headers: list[tuple[bytes, bytes]] | None = None,
    client: tuple[str, int] | None = ("203.0.113.7", 54321),
    app: Any = None,
) -> Scope:
    """A minimal but complete HTTP scope."""
    scope: Scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": headers or [],
        "server": DEFAULT_SERVER,
        "client": client,
    }
    if app is not None:
        scope["app"] = app
    return scope


def build_request(**kwargs: Any) -> Request:
    """A Request a handler or dependency can be called with directly."""
    return Request(http_scope(**kwargs))


def cookie_header(**cookies: str) -> tuple[bytes, bytes]:
    """Encode cookies the way a browser would send them."""
    value = "; ".join(f"{name}={value}" for name, value in cookies.items())
    return (b"cookie", value.encode())
