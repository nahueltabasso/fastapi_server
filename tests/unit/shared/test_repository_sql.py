"""shared/repository.py: the SQL the generic repository builds, and its guards.

Catálogo: U-36 a U-38, más U-36b y U-36c (nuevos, por el fix del IDOR).

Most statements are compiled with the PostgreSQL dialect and inspected as text,
so no connection is involved. The two tests that call `save()` drive a
FakeSession, which records the calls instead of talking to a database.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.modules.todo.models import Todo
from fastapi_base.modules.todo.repository import TodoRepository
from fastapi_base.modules.todo.schemas import TodoFilterDTO, TodoState
from fastapi_base.modules.users.repository import UserRepository
from fastapi_base.modules.users.schemas import UserFilterDTO
from fastapi_base.shared.repository import BaseRepository
from tests.support.doubles import FakeSession, make_todo

OWNER_ID = 7
OTHER_ID = 8
SOFT_DELETE_CLAUSE = "todos.deleted IS false"
OWNER_CLAUSE = "todos.owner_id = "
OWNER_PARAM = "owner_id_1"
# sqlalchemy does not annotate the dialect constructors.
PG_DIALECT = postgresql.dialect()  # type: ignore[no-untyped-call]


def _repository(*, owner_id: int = OWNER_ID) -> TodoRepository:
    """A repository that can build statements but must never execute them."""
    return TodoRepository(session=cast(AsyncSession, None), owner_id=owner_id)


def _saving_repository(
    *, owner_id: int = OWNER_ID
) -> tuple[TodoRepository, FakeSession]:
    """A repository whose session records calls, for the write path."""
    session = FakeSession()
    return TodoRepository(
        session=cast(AsyncSession, session), owner_id=owner_id
    ), session


def _sql(stmt: Select[Any]) -> str:
    return str(stmt.compile(dialect=PG_DIALECT)).replace("\n", " ")


def _params(stmt: Select[Any]) -> dict[str, Any]:
    return dict(stmt.compile(dialect=PG_DIALECT).params)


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
# U-36b: the owner scope (the read half of the IDOR fix)
# --------------------------------------------------------------------------- #
def test_every_read_of_an_owned_entity_is_scoped_to_the_owner() -> None:
    """U-36b: OwnedRepository.scope is what closes the IDOR.

    It hangs off base_query(), so no read can be written that forgets it.
    """
    assert OWNER_CLAUSE in _sql(_repository().base_query())


def test_the_scope_carries_the_owner_the_repository_was_built_with() -> None:
    """U-36b: the owner comes from the constructor, never from a query param."""
    assert _params(_repository(owner_id=OTHER_ID).base_query())[OWNER_PARAM] == OTHER_ID


def test_reading_by_id_narrows_the_scope_instead_of_replacing_it() -> None:
    """U-36b: this is the exact shape get_by_id builds.

    An id from the URL is an extra AND on top of the owner clause: asking for
    somebody else's id returns nothing instead of their row.
    """
    sql = _sql(_repository().base_query().where(Todo.id == 1))

    assert OWNER_CLAUSE in sql
    assert SOFT_DELETE_CLAUSE in sql


def test_a_filtered_page_is_still_scoped_to_the_owner() -> None:
    """U-36b: apply_filter adds to base_query, so the scope survives it."""
    repository = _repository()

    sql = _sql(
        repository.apply_filter(
            cast("Select[tuple[Any]]", repository.base_query()),
            TodoFilterDTO(state=TodoState.PENDING),
        )
    )

    assert OWNER_CLAUSE in sql


def test_a_plain_repository_adds_no_owner_clause() -> None:
    """U-36b: BaseRepository.scope is a no-op; only owned entities get scoped."""
    repository = UserRepository(session=cast(AsyncSession, None))

    assert "owner_id" not in _sql(repository.base_query())


# --------------------------------------------------------------------------- #
# U-36c: the owner is stamped on write, and cannot be declared away
# --------------------------------------------------------------------------- #
async def test_saving_stamps_the_owner_the_repository_was_built_with() -> None:
    """U-36c: the write half of the fix.

    The entity BaseService builds carries no owner; the repository puts it
    there, so a request body can never decide it.
    """
    repository, session = _saving_repository()
    # Exactly what BaseService.build_entity hands over: the DTO's fields, no owner.
    entity = Todo(title="fresh", state=TodoState.PENDING)

    saved = await repository.save(entity)

    assert saved.owner_id == OWNER_ID
    assert session.added == [entity]
    assert session.flushes == 1


async def test_saving_overwrites_an_owner_that_came_from_elsewhere() -> None:
    """U-36c: even a pre-set owner loses to the caller's own id."""
    repository, _ = _saving_repository(owner_id=OWNER_ID)

    saved = await repository.save(make_todo(owner_id=OTHER_ID))

    assert saved.owner_id == OWNER_ID


def test_an_owned_entity_cannot_be_given_a_plain_repository() -> None:
    """U-36c: __init_subclass__ refuses the mistake at import time.

    Declaring a BaseRepository over an OwnedEntity would silently drop both
    halves of the fix, so the class never gets built.
    """
    with pytest.raises(TypeError, match="is an OwnedEntity"):

        class LeakyTodoRepository(BaseRepository[Todo, TodoFilterDTO]):
            model = Todo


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
