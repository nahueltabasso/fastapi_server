"""main.py: what create_app wires up and what the lifespan refuses to start.

Catálogo: U-29 a U-31.

These tests change settings, so each one clears the `get_settings` cache on the
way in and on the way out; `monkeypatch` restores the environment itself.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from fastapi_base.core.config import get_settings
from fastapi_base.core.logging import RequestIdMiddleware
from fastapi_base.main import create_app, lifespan

PRODUCTION = "production"


def _paths(app: FastAPI) -> set[str]:
    """Every route the app serves.

    Read from the OpenAPI schema: this FastAPI version keeps included routers
    as opaque `_IncludedRouter` objects in `app.routes`, so the flat list there
    only holds the docs endpoints.
    """
    return set(app.openapi()["paths"])


@pytest.fixture
def settings_override(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Let a test change APP_* variables and see them in get_settings()."""

    def apply(**values: str) -> None:
        for key, value in values.items():
            monkeypatch.setenv(f"APP_{key.upper()}", value)
        get_settings.cache_clear()

    get_settings.cache_clear()
    yield apply
    get_settings.cache_clear()


# --------------------------------------------------------------------------- #
# U-29
# --------------------------------------------------------------------------- #
def test_production_hides_the_interactive_documentation(
    settings_override: Any,
) -> None:
    """U-29."""
    settings_override(env=PRODUCTION)

    app = create_app()

    assert app.docs_url is None
    assert app.openapi_url is None


def test_outside_production_the_documentation_is_served() -> None:
    """U-29: the test environment is not production."""
    app = create_app()

    assert app.docs_url == "/docs"
    assert app.openapi_url == "/openapi.json"
    assert app.redoc_url is None


# --------------------------------------------------------------------------- #
# U-30
# --------------------------------------------------------------------------- #
async def test_production_without_redis_refuses_to_start(
    settings_override: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """U-30."""
    settings_override(env=PRODUCTION, redis_url="")
    database = MagicMock()
    monkeypatch.setattr("fastapi_base.main.Database", database)

    with pytest.raises(RuntimeError, match="APP_REDIS_URL is required in production"):
        async with lifespan(FastAPI()):  # pragma: no branch
            pass

    database.assert_not_called()


# --------------------------------------------------------------------------- #
# U-31
# --------------------------------------------------------------------------- #
def test_the_health_endpoint_is_registered() -> None:
    """U-31."""
    assert "/health" in _paths(create_app())


@pytest.mark.parametrize("module", ["auth", "users", "todo"])
def test_every_module_router_is_included(module: str) -> None:
    """U-31: catches a router that stops being included in api/v1.py."""
    prefix = f"{get_settings().api_prefix}/{module}"

    assert any(path.startswith(prefix) for path in _paths(create_app()))


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/auth/register",
        "/api/v1/auth/verify-email",
        "/api/v1/auth/login",
        "/api/v1/auth/google-login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/auth/logout-all",
        "/api/v1/auth/password/forgot-password",
        "/api/v1/auth/password/reset-password",
        "/api/v1/auth/password/change-password",
        "/api/v1/users/me",
        "/api/v1/users/search",
        "/api/v1/todo",
        "/api/v1/todo/{item_id}",
        "/api/v1/todo/soft/{item_id}",
        "/api/v1/todo/filter/{state}",
    ],
)
def test_the_documented_routes_exist(path: str) -> None:
    """U-31."""
    assert path in _paths(create_app())


def test_the_request_id_and_cors_middleware_are_installed() -> None:
    """U-31."""
    installed = {
        getattr(middleware.cls, "__name__", "")
        for middleware in create_app().user_middleware
    }

    assert RequestIdMiddleware.__name__ in installed
    assert CORSMiddleware.__name__ in installed
