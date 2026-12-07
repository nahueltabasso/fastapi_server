"""Root test configuration: environment, markers and shared helpers.

The environment is loaded here, at import time, because several `fastapi_base`
modules call `get_settings()` while they are being imported
(`modules/auth/cookies.py` and `api/v1.py` do) and `get_settings` is
`lru_cache`d: whatever configuration is visible on the first import is frozen
for the rest of the process.
"""

from __future__ import annotations

from tests.support.env import load_test_env

# Must run before the first `fastapi_base` import anywhere in the process.
load_test_env()

import itertools  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402

import pytest  # noqa: E402

UNIT_DIR = "unit"
INTEGRATION_DIR = "integration"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test by the directory it lives in.

    pyproject documents `unit` as "applied automatically under tests/unit";
    this is what applies it.
    """
    for item in items:
        parts = item.path.parts
        if UNIT_DIR in parts:
            item.add_marker(pytest.mark.unit)
        if INTEGRATION_DIR in parts:
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def unique() -> Iterator[Callable[[str], str]]:
    """A factory of process-unique, readable slugs.

    Used for usernames and e-mail local parts, which carry unique indexes.
    """
    counter = itertools.count(1)

    def make(prefix: str) -> str:
        return f"{prefix}-{next(counter):04d}"

    yield make
