"""modules/todo/service.py: the only module-specific rules on top of BaseService.

Catálogo: U-118 a U-120.
"""

from __future__ import annotations

import uuid
from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.exceptions import BusinessLogicError
from fastapi_base.core.security.principal import Principal
from fastapi_base.modules.todo.models import Todo
from fastapi_base.modules.todo.permissions import TodoPermission
from fastapi_base.modules.todo.repository import TodoRepository
from fastapi_base.modules.todo.schemas import TodoCreateDTO, TodoState
from fastapi_base.modules.todo.service import TodoService
from tests.support.doubles import FakeSession, make_todo

OWNER_ID = 7
OTHER_ID = 8
SESSION_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")


def _service(*, user_id: int = OWNER_ID) -> tuple[TodoService, AsyncMock, FakeSession]:
    repository = AsyncMock(spec=TodoRepository)
    repository.model = Todo
    session = FakeSession()
    principal = Principal(
        user_id=user_id,
        session_id=SESSION_ID,
        permissions=frozenset({TodoPermission.READ, TodoPermission.WRITE}),
    )
    service = TodoService(
        repository=repository,
        session=cast(AsyncSession, session),
        principal=principal,
    )
    return service, repository, session


# --------------------------------------------------------------------------- #
# U-118
# --------------------------------------------------------------------------- #
async def test_filing_a_todo_under_another_user_is_refused() -> None:
    """U-118: the defect X-03 is about which status this becomes."""
    service, repository, session = _service(user_id=OWNER_ID)

    with pytest.raises(BusinessLogicError) as error:
        await service.create(
            TodoCreateDTO(title="not mine", state=TodoState.PENDING, user_id=OTHER_ID)
        )

    assert error.value.message == "User ID does not match the principal's user ID"
    repository.save.assert_not_awaited()
    assert session.commits == 0


# --------------------------------------------------------------------------- #
# U-119
# --------------------------------------------------------------------------- #
async def test_creating_a_todo_stores_what_the_dto_carried() -> None:
    """U-119."""
    service, repository, session = _service()
    repository.save.return_value = make_todo(
        title="buy milk", state=TodoState.IN_PROGRESS
    )

    result = await service.create(
        TodoCreateDTO(title="buy milk", state=TodoState.IN_PROGRESS, user_id=OWNER_ID)
    )

    saved: Todo = repository.save.await_args.args[0]
    assert saved.title == "buy milk"
    assert saved.state == TodoState.IN_PROGRESS
    assert saved.user_id == OWNER_ID
    assert result.title == "buy milk"
    assert session.commits == 1


async def test_creating_a_todo_defaults_to_pending() -> None:
    """U-119."""
    service, repository, _ = _service()
    repository.save.return_value = make_todo(state=TodoState.PENDING)

    await service.create(TodoCreateDTO(title="later", user_id=OWNER_ID))

    assert repository.save.await_args.args[0].state == TodoState.PENDING


# --------------------------------------------------------------------------- #
# U-120
# --------------------------------------------------------------------------- #
async def test_listing_by_state_is_scoped_to_the_caller() -> None:
    """U-120: the only read in the module that does not trust the id alone."""
    service, repository, _ = _service(user_id=OWNER_ID)
    repository.get_by_state.return_value = [make_todo(title="mine")]

    result = await service.get_todos_by_state(TodoState.PENDING)

    repository.get_by_state.assert_awaited_once_with(TodoState.PENDING, OWNER_ID)
    assert [item.title for item in result] == ["mine"]


async def test_listing_by_state_may_come_back_empty() -> None:
    """U-120."""
    service, repository, _ = _service()
    repository.get_by_state.return_value = []

    assert await service.get_todos_by_state(TodoState.COMPLETED) == []
