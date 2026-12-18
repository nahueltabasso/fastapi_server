"""shared/service.py: the generic CRUD service, with the repository mocked.

Catálogo: U-45 a U-48.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.modules.todo.models import Todo
from fastapi_base.modules.todo.schemas import (
    TodoCreateDTO,
    TodoFilterDTO,
    TodoReadDTO,
    TodoState,
    TodoUpdateDTO,
)
from fastapi_base.shared.repository import BaseRepository
from fastapi_base.shared.service import BaseService
from tests.support.doubles import FakeSession, make_todo

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
MISSING_ID = 5


class TodoCrudService(
    BaseService[Todo, TodoCreateDTO, TodoUpdateDTO, TodoReadDTO, TodoFilterDTO]
):
    """The smallest concrete BaseService, so the generic code is the subject."""

    read_schema = TodoReadDTO
    entity_name = "Todo"


def _service() -> tuple[TodoCrudService, AsyncMock, FakeSession]:
    repository = AsyncMock(spec=BaseRepository)
    # `model` is a bare annotation on BaseRepository, so `spec` does not carry
    # it; build_entity() needs the real class to instantiate.
    repository.model = Todo
    session = FakeSession()
    service = TodoCrudService(
        session=cast(AsyncSession, session),
        repository=cast(BaseRepository[Todo, TodoFilterDTO], repository),
    )
    return service, repository, session


# --------------------------------------------------------------------------- #
# U-45
# --------------------------------------------------------------------------- #
async def test_reading_a_missing_resource_is_a_not_found_naming_the_entity() -> None:
    """U-45."""
    service, repository, _ = _service()
    repository.get_by_id.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await service.get_by_id(MISSING_ID)

    assert error.value.error_code == ErrorCode.NOT_FOUND
    assert error.value.message == f"Todo with ID {MISSING_ID} not found"


async def test_reading_an_existing_resource_returns_the_read_schema() -> None:
    """U-45."""
    service, repository, _ = _service()
    repository.get_by_id.return_value = make_todo(title="buy milk")

    result = await service.get_by_id(1)

    assert isinstance(result, TodoReadDTO)
    assert result.title == "buy milk"


# --------------------------------------------------------------------------- #
# U-46
# --------------------------------------------------------------------------- #
async def test_a_partial_update_only_touches_the_fields_that_were_sent() -> None:
    """U-46: exclude_unset is what keeps PATCH from blanking the rest."""
    service, repository, _ = _service()
    entity = make_todo(title="old", state=TodoState.IN_PROGRESS)
    repository.get_by_id.return_value = entity
    repository.save.return_value = entity

    result = await service.update(1, TodoUpdateDTO(title="new"))

    assert entity.title == "new"
    assert entity.state == TodoState.IN_PROGRESS
    assert result.state == TodoState.IN_PROGRESS


async def test_an_update_commits_through_the_transaction() -> None:
    """U-46."""
    service, repository, session = _service()
    entity = make_todo()
    repository.get_by_id.return_value = entity
    repository.save.return_value = entity

    await service.update(1, TodoUpdateDTO(title="new"))

    assert session.commits == 1


async def test_updating_a_missing_resource_is_a_not_found() -> None:
    """U-46."""
    service, repository, session = _service()
    repository.get_by_id.return_value = None

    with pytest.raises(BusinessLogicError):
        await service.update(MISSING_ID, TodoUpdateDTO(title="new"))

    repository.save.assert_not_awaited()
    assert session.rollbacks == 1


# --------------------------------------------------------------------------- #
# U-47
# --------------------------------------------------------------------------- #
async def test_a_search_reports_the_repository_total_and_the_requested_page() -> None:
    """U-47: `total` counts the matches, not the rows on this page."""
    service, repository, _ = _service()
    repository.get_page.return_value = (
        [make_todo(entity_id=1), make_todo(entity_id=2)],
        7,
    )

    page = await service.search(TodoFilterDTO(limit=2, offset=4))

    assert page.total == 7
    assert page.limit == 2
    assert page.offset == 4
    assert [item.id for item in page.items] == [1, 2]


async def test_an_empty_search_still_answers_with_a_page() -> None:
    """U-47."""
    service, repository, _ = _service()
    repository.get_page.return_value = ([], 0)

    page = await service.search(TodoFilterDTO())

    assert page.items == []
    assert page.total == 0


# --------------------------------------------------------------------------- #
# U-48
# --------------------------------------------------------------------------- #
async def test_a_soft_delete_goes_through_the_repository_inside_a_transaction() -> None:
    """U-48."""
    service, repository, session = _service()
    entity = make_todo()
    repository.get_by_id.return_value = entity

    await service.soft_delete(1)

    repository.soft_delete.assert_awaited_once_with(entity)
    repository.delete.assert_not_awaited()
    assert session.commits == 1


async def test_soft_deleting_a_missing_resource_is_a_not_found() -> None:
    """U-48."""
    service, repository, _ = _service()
    repository.get_by_id.return_value = None

    with pytest.raises(BusinessLogicError) as error:
        await service.soft_delete(MISSING_ID)

    assert error.value.error_code == ErrorCode.NOT_FOUND
    repository.soft_delete.assert_not_awaited()


async def test_a_hard_delete_removes_the_row_instead() -> None:
    """U-48: the counterpart build_base_router only exposes on request."""
    service, repository, session = _service()
    entity = make_todo()
    repository.get_by_id.return_value = entity

    await service.delete(1)

    repository.delete.assert_awaited_once_with(entity)
    repository.soft_delete.assert_not_awaited()
    assert session.commits == 1


async def test_create_builds_the_entity_from_the_dto() -> None:
    """U-48: build_entity is the hook a module overrides."""
    service, repository, session = _service()
    repository.save.return_value = make_todo(title="from dto")

    result = await service.create(
        TodoCreateDTO(title="from dto", state=TodoState.PENDING)
    )

    saved = repository.save.await_args.args[0]
    assert isinstance(saved, Todo)
    assert saved.title == "from dto"
    assert result.title == "from dto"
    assert session.commits == 1


async def test_create_takes_no_owner_from_the_dto() -> None:
    """U-48: build_entity copies the DTO and nothing else.

    The owner is stamped by OwnedRepository.save, so the entity BaseService
    hands over still has none. This is the half of the IDOR fix that lives
    here: the generic service has no way to set an owner from the request.
    """
    service, repository, _ = _service()
    repository.save.return_value = make_todo()

    await service.create(TodoCreateDTO(title="from dto", state=TodoState.PENDING))

    assert repository.save.await_args.args[0].owner_id is None
