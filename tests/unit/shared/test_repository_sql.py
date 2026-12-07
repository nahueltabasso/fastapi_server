"""shared/repository.py: the SQL the generic repository builds.

Catálogo: U-36 a U-38.

Each statement is compiled with the PostgreSQL dialect and inspected as text,
so no connection is involved.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.modules.todo.repository import TodoRepository
from fastapi_base.modules.todo.schemas import TodoFilterDTO, TodoState
from fastapi_base.modules.users.repository import UserRepository
from fastapi_base.modules.users.schemas import UserFilterDTO

SOFT_DELETE_CLAUSE = "todos.deleted IS false"
# sqlalchemy does not annotate the dialect constructors.
PG_DIALECT = postgresql.dialect()  # type: ignore[no-untyped-call]


def _repository() -> TodoRepository:
    """A repository that can build statements but must never execute them."""
    return TodoRepository(session=cast(AsyncSession, None))


def _sql(stmt: Select[Any]) -> str:
    return str(stmt.compile(dialect=PG_DIALECT)).replace("\n", " ")


# --------------------------------------------------------------------------- #
# U-36
# --------------------------------------------------------------------------- #
def test_every_read_excludes_soft_deleted_rows() -> None:
    """U-36."""
    assert SOFT_DELETE_CLAUSE in _sql(_repository().base_query())


def test_the_soft_delete_filter_is_on_the_users_repository_too() -> None:
    """U-36: it comes from BaseRepository, so every module inherits it."""
    repository = UserRepository(session=cast(AsyncSession, None))

    assert "auth_users.deleted IS false" in _sql(repository.base_query())


# --------------------------------------------------------------------------- #
# U-37
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("-created_at", "todos.created_at DESC, todos.id"),
        ("created_at", "todos.created_at ASC, todos.id"),
        ("title", "todos.title ASC, todos.id"),
        ("-title", "todos.title DESC, todos.id"),
        ("-id", "todos.id DESC, todos.id"),
    ],
)
def test_sorting_orders_by_the_column_and_breaks_ties_on_the_id(
    sort: str, expected: str
) -> None:
    """U-37: the id keeps paging stable when the sort column repeats."""
    repository = _repository()

    sql = _sql(repository.apply_sort(repository.base_query(), sort))

    assert sql.split("ORDER BY")[1].strip() == expected


@pytest.mark.parametrize("sort", ["no_existe", "-no_existe", "", "deleted; DROP"])
def test_sorting_by_an_unknown_column_is_refused(sort: str) -> None:
    """U-37: the only thing standing between a query param and the ORDER BY."""
    repository = _repository()

    with pytest.raises(BusinessLogicError) as error:
        repository.apply_sort(repository.base_query(), sort)

    assert error.value.error_code == ErrorCode.COLUMN_NOT_FOUND


# --------------------------------------------------------------------------- #
# U-38
# --------------------------------------------------------------------------- #
def test_a_state_filter_narrows_the_query() -> None:
    """U-38."""
    repository = _repository()

    sql = _sql(
        repository.apply_filter(
            cast("Select[tuple[Any]]", repository.base_query()),
            TodoFilterDTO(state=TodoState.PENDING),
        )
    )

    assert "todos.state = " in sql


def test_no_state_filter_leaves_the_query_alone() -> None:
    """U-38."""
    repository = _repository()
    base = repository.base_query()

    filtered = repository.apply_filter(
        cast("Select[tuple[Any]]", base), TodoFilterDTO(state=None)
    )

    assert _sql(filtered) == _sql(base)


def test_the_base_filter_adds_nothing_by_itself() -> None:
    """U-38: BaseRepository.apply_filter is a no-op hook."""
    repository = UserRepository(session=cast(AsyncSession, None))
    base = repository.base_query()

    filtered = repository.apply_filter(base, UserFilterDTO())

    assert _sql(filtered) == _sql(base)
