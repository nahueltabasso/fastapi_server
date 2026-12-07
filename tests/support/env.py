"""Test environment bootstrap and safety guard.

:func:`load_test_env` must run before any ``fastapi_base`` module is imported.
Nothing here may import ``fastapi_base``.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env.test"
ENV_EXAMPLE_FILE = REPO_ROOT / ".env.test.example"

DATABASE_URL_VAR = "APP_DATABASE_URL"
ENV_VAR = "APP_ENV"
REQUIRED_ENV = "test"
REQUIRED_DB_SUFFIX = "_test"


def load_test_env() -> None:
    """Load ``.env.test`` over the environment and refuse any other target.

    ``override=True``: ``Settings`` also reads the developer's ``.env``, so a
    variable that only lives there (``APP_REDIS_URL``, for one) would otherwise
    point the suite at real infrastructure.
    """
    if not ENV_FILE.exists():
        raise pytest.UsageError(
            f"{ENV_FILE.name} was not found. Create it from the template:\n"
            f"    cp {ENV_EXAMPLE_FILE.name} {ENV_FILE.name}"
        )
    load_dotenv(ENV_FILE, override=True)
    assert_test_environment()


def database_name(url: str) -> str:
    """Return the database name of a SQLAlchemy URL."""
    return urlsplit(url).path.lstrip("/")


def assert_test_environment() -> None:
    """Abort unless APP_ENV is ``test`` and the database ends in ``_test``.

    The integration suite truncates tables, so pointing it at a development or
    production database would destroy data. This is the last line of defence.
    """
    env = os.environ.get(ENV_VAR)
    if env != REQUIRED_ENV:
        raise pytest.UsageError(
            f"Refusing to run with {ENV_VAR}={env!r}: the suite only runs with "
            f"{ENV_VAR}={REQUIRED_ENV!r}. Fix {ENV_FILE.name}."
        )

    url = os.environ.get(DATABASE_URL_VAR, "")
    name = database_name(url)
    if not name.endswith(REQUIRED_DB_SUFFIX):
        raise pytest.UsageError(
            f"Refusing to run against database {name!r}: the suite truncates "
            f"tables and only accepts a database whose name ends in "
            f"{REQUIRED_DB_SUFFIX!r}. Fix {DATABASE_URL_VAR} in {ENV_FILE.name}."
        )
