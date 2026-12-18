"""modules/todo/service.py: the only module-specific rules on top of BaseService.

Catálogo: U-118 a U-120.

The service no longer knows who the caller is. Since the IDOR fix the owner
travels in TodoRepository (built from the principal in `dependencies.py`), so
what these tests pin down is that the module adds nothing that could reopen the
hole: no owner in the input DTO, no owner argument handed to a read.
"""

from __future__ import annotations

from typing import cast
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.modules.todo.models import Todo
from fastapi_base.modules.todo.repository import TodoRepository
from fastapi_base.modules.todo.schemas import TodoCreateDTO, TodoState, TodoUpdateDTO
from fastapi_base.modules.todo.service import TodoService
from tests.support.doubles import FakeSession, make_todo

OWNER_ID = 7
OTHER_ID = 8


def _service() -> tuple[TodoService, AsyncMock, FakeSession]:
    repository = AsyncMock(spec=TodoRepository)
    # `model` is a bare annotation on BaseRepository, so `spec` does not carry
    # it; build_entity() needs the real class to instantiate.
    repository.model = Todo
    session = FakeSession()
    service = TodoService(
        repository=cast(TodoRepository, repository),
        session=cast(AsyncSession, session),
    )
    return service, repository, session


# --------------------------------------------------------------------------- #
# U-118: the request body cannot name an owner
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field", ["owner_id", "user_id"])
def test_filing_a_todo_under_another_user_is_refused(field: str) -> None:
    """U-118: the defect X-03, now closed one layer earlier.

    It used to be a service check comparing the body against the principal.
    The owner left the DTO altogether, and `extra="forbid"` on BaseInputDTO
    turns the attempt into a 422 before any service code runs.

    `model_validate` on a raw dict is what FastAPI does with the request body,
    which is the layer the attempt has to die at.
    """
    body = {"title": "not mine", "state": TodoState.PENDING, field: OTHER_ID}

    with pytest.raises(ValidationError) as error:
        TodoCreateDTO.model_validate(body)

    assert error.value.error_count() == 1
    assert error.value.errors()[0]["type"] == "extra_forbidden"


def test_an_update_cannot_hand_the_todo_to_another_user_either() -> None:
    """U-118: PATCH is the other way in, and it is shut the same way."""
    with pytest.raises(ValidationError):
        TodoUpdateDTO.model_validate({"title": "still mine", "owner_id": OTHER_ID})


def test_the_create_dto_carries_only_what_the_client_owns() -> None:
    """U-118: the regression guard. Adding an id back here reopens X-03."""
    assert set(TodoCreateDTO.model_fields) == {"title", "state"}


# --------------------------------------------------------------------------- #
# U-119
# --------------------------------------------------------------------------- #
async def test_creating_a_todo_stores_what_the_dto_carried() -> None:
    """U-119."""
    service, repository, session = _service()
    repository.save.return_value = make_todo(
        title="buy milk", state=TodoState.IN_PROGRESS, owner_id=OWNER_ID
    )

    result = await service.create(
        TodoCreateDTO(title="buy milk", state=TodoState.IN_PROGRESS)
    )

    saved: Todo = repository.save.await_args.args[0]
    assert saved.title == "buy milk"
    assert saved.state == TodoState.IN_PROGRESS
    assert result.title == "buy milk"
    assert result.owner_id == OWNER_ID
    assert session.commits == 1


async def test_creating_a_todo_leaves_the_owner_to_the_repository() -> None:
    """U-119: the service hands over an entity with no owner on purpose.

    OwnedRepository.save stamps it; see U-36c in test_repository_sql.
    """
    service, repository, _ = _service()
    repository.save.return_value = make_todo()

    await service.create(TodoCreateDTO(title="buy milk"))

    assert repository.save.await_args.args[0].owner_id is None


async def test_creating_a_todo_defaults_to_pending() -> None:
    """U-119."""
    service, repository, _ = _service()
    repository.save.return_value = make_todo(state=TodoState.PENDING)

    await service.create(TodoCreateDTO(title="later"))

    assert repository.save.await_args.args[0].state == TodoState.PENDING


# --------------------------------------------------------------------------- #
# U-120
# --------------------------------------------------------------------------- #
async def test_listing_by_state_is_scoped_to_the_caller() -> None:
    """U-120: the scope moved into the repository, so the state is all it passes.

    An owner argument reappearing here would mean the caller gets a say in it
    again, which is how X-03 happened.
    """
    service, repository, _ = _service()
    repository.get_by_state.return_value = [make_todo(title="mine", owner_id=OWNER_ID)]

    result = await service.get_todos_by_state(TodoState.PENDING)

    repository.get_by_state.assert_awaited_once_with(TodoState.PENDING)
    assert [item.title for item in result] == ["mine"]
    assert [item.owner_id for item in result] == [OWNER_ID]


async def test_listing_by_state_may_come_back_empty() -> None:
    """U-120."""
    service, repository, _ = _service()
    repository.get_by_state.return_value = []

    assert await service.get_todos_by_state(TodoState.COMPLETED) == []
