"""shared/transaction.py: commit depth, SAVEPOINTs and conflict translation.

Catálogo: U-39 a U-44.

The session is a hand-written double: `begin_nested()` has to be a plain method
returning an async context manager, which is what SQLAlchemy does and what an
AsyncMock does not.
"""

from __future__ import annotations

from typing import cast

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.shared.transaction import TransactionalService
from tests.support.doubles import FakeSession


def _service() -> tuple[TransactionalService, FakeSession]:
    session = FakeSession()
    return TransactionalService(cast(AsyncSession, session)), session


def _integrity_error() -> IntegrityError:
    return IntegrityError("INSERT ...", {}, Exception("duplicate key"))


# --------------------------------------------------------------------------- #
# U-39
# --------------------------------------------------------------------------- #
async def test_the_outermost_block_commits_once_on_exit() -> None:
    """U-39."""
    service, session = _service()

    async with service.transaction():
        pass

    assert (session.commits, session.rollbacks) == (1, 0)
    assert session.info["tx_depth"] == 0


async def test_the_outermost_block_opens_no_savepoint() -> None:
    """U-39: depth 0 is the real transaction, not a nested one."""
    service, session = _service()

    async with service.transaction():
        pass

    assert session.savepoints == 0


# --------------------------------------------------------------------------- #
# U-40
# --------------------------------------------------------------------------- #
async def test_a_nested_block_opens_a_savepoint_and_only_the_outer_commits() -> None:
    """U-40: one service calling another must not commit half the work."""
    service, session = _service()

    async with service.transaction(), service.transaction():
        pass

    assert session.savepoints == 1
    assert session.commits == 1


async def test_depth_is_tracked_while_nesting() -> None:
    """U-40."""
    service, session = _service()
    depths = []

    async with service.transaction():
        depths.append(session.info["tx_depth"])
        async with service.transaction():
            depths.append(session.info["tx_depth"])
        depths.append(session.info["tx_depth"])

    assert depths == [1, 2, 1]


# --------------------------------------------------------------------------- #
# U-41
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "error",
    [_integrity_error(), StaleDataError("row vanished")],
    ids=["integrity", "stale"],
)
async def test_a_database_conflict_becomes_a_db_error(error: Exception) -> None:
    """U-41."""
    service, session = _service()

    with pytest.raises(BusinessLogicError) as raised:
        async with service.transaction():
            raise error

    assert raised.value.error_code == ErrorCode.DB_ERROR
    assert raised.value.__cause__ is error
    assert session.rollbacks == 1


async def test_a_conflict_raised_by_the_commit_itself_is_translated() -> None:
    """U-41: a constraint can fire on flush, after the block's body ran."""
    service, session = _service()
    failing = _integrity_error()

    async def explode() -> None:
        raise failing

    session.commit = explode  # type: ignore[method-assign]

    with pytest.raises(BusinessLogicError) as raised:
        async with service.transaction():
            pass

    assert raised.value.error_code == ErrorCode.DB_ERROR


# --------------------------------------------------------------------------- #
# U-42
# --------------------------------------------------------------------------- #
async def test_a_conflict_inside_a_nested_block_is_undone_by_the_savepoint() -> None:
    """U-42: the inner block must not roll the whole session back."""
    service, session = _service()

    async with service.transaction():
        with pytest.raises(BusinessLogicError) as raised:
            async with service.transaction():
                raise _integrity_error()
        assert session.rollbacks == 0, "the inner block rolled back the session"
        assert session.savepoint_rollbacks == 1

    assert raised.value.error_code == ErrorCode.DB_ERROR


# --------------------------------------------------------------------------- #
# U-43
# --------------------------------------------------------------------------- #
async def test_any_other_error_rolls_back_and_keeps_its_identity() -> None:
    """U-43: only database conflicts are translated."""
    service, session = _service()
    original = ValueError("business rule")

    with pytest.raises(ValueError) as raised:
        async with service.transaction():
            raise original

    assert raised.value is original
    assert (session.commits, session.rollbacks) == (0, 1)


async def test_a_business_error_is_not_swallowed_or_rewrapped() -> None:
    """U-43: a service raising NOT_FOUND must still answer 404."""
    service, _ = _service()
    original = BusinessLogicError(message="gone", error_code=ErrorCode.NOT_FOUND)

    with pytest.raises(BusinessLogicError) as raised:
        async with service.transaction():
            raise original

    assert raised.value is original


# --------------------------------------------------------------------------- #
# U-44
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "error",
    [_integrity_error(), ValueError("boom")],
    ids=["conflict", "other"],
)
async def test_the_depth_counter_is_restored_after_a_failure(error: Exception) -> None:
    """U-44: a leaked depth would make the next request skip its commit."""
    service, session = _service()

    with pytest.raises(Exception):  # noqa: B017 - either error type is fine here
        async with service.transaction():
            raise error

    assert session.info["tx_depth"] == 0


async def test_the_depth_counter_is_restored_after_a_nested_failure() -> None:
    """U-44."""
    service, session = _service()

    async with service.transaction():
        with pytest.raises(BusinessLogicError):
            async with service.transaction():
                raise _integrity_error()
        assert session.info["tx_depth"] == 1

    assert session.info["tx_depth"] == 0
