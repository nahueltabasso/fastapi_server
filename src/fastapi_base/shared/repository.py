from collections.abc import Sequence
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.database.base import BaseEntity, OwnedEntity
from fastapi_base.shared.schemas import BaseFilterDTO


class BaseRepository[ModelT: BaseEntity, FilterT: BaseFilterDTO]:
    """Basic repository with common CRUD operations."""

    model: type[ModelT]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Init subclass for the repository."""
        super().__init_subclass__(**kwargs)
        model = cls.__dict__.get("model")
        if (
            isinstance(model, type)
            and issubclass(model, OwnedEntity)
            and not issubclass(cls, OwnedRepository)
        ):
            raise TypeError(
                f"{cls.__name__}: {model.__name__} is an OwnedEntity, but the repository is not an OwnedRepository"
            )

    def base_query(self) -> Select[ModelT]:
        """Starting point for every read: excludes soft-deleted rows."""
        return self.scope(select(self.model).where(self.model.deleted.is_(False)))

    def scope(self, stmt: Select[Any]) -> Select[Any]:
        """Row-level restrictions for the query to every read. None by default"""
        return stmt

    async def find_all(self) -> Sequence[ModelT]:
        """Get all entities that are not soft-deleted."""
        return (await self.session.scalars(self.base_query())).all()

    async def get_by_id(self, entity_id: int) -> ModelT | None:
        """Get an entity by its ID."""
        entity: ModelT | None = await self.session.scalar(
            self.base_query().where(self.model.id == entity_id)
        )
        return entity

    async def get_page(self, filters: FilterT) -> tuple[Sequence[ModelT], int]:
        """Get a page of entities with limit and offset."""
        stmt = self.apply_filter(self.base_query(), filters)
        total = await self.session.scalar(
            select(func.count()).select_from(stmt.subquery())
        )
        stmt = (
            self.apply_sort(stmt, filters.sort)
            .limit(filters.limit)
            .offset(filters.offset)
        )
        items = (await self.session.scalars(stmt)).all()
        return items, total or 0

    def apply_filter(self, stmt: Select[Any], filter: FilterT) -> Select[Any]:
        """Apply filtering to a query based on the provided filter DTO."""
        return stmt

    def apply_sort(self, stmt: Select[Any], sort: str) -> Select[Any]:
        """Apply sorting to a query based on the provided sort string."""
        field = sort.removeprefix("-")
        column = self.model.__table__.c.get(field)
        if column is None:
            raise BusinessLogicError("Column not found", ErrorCode.COLUMN_NOT_FOUND)
        order = column.desc() if sort.startswith("-") else column.asc()
        return stmt.order_by(order, self.model.id)

    async def save(self, entity: ModelT) -> ModelT:
        """Save an entity to the database."""
        self.session.add(entity)
        await self.session.flush()  # Execute INSERT and detect constraints violations
        await self.session.refresh(entity)
        return entity

    async def delete(self, entity: ModelT) -> None:
        """Delete an entity from the database."""
        await self.session.delete(entity)
        await self.session.flush()

    async def soft_delete(self, entity: ModelT) -> None:
        """Soft delete an entity by setting its deleted flag to True."""
        entity.deleted = True
        await self.session.flush()


class OwnedRepository[ModelT: OwnedEntity, FilterT: BaseFilterDTO](
    BaseRepository[ModelT, FilterT]
):
    """Repository for entities that belongs to one user."""

    def __init__(self, session: AsyncSession, *, owner_id: int) -> None:
        super().__init__(session)
        self.owner_id = owner_id

    def scope(self, stmt: Select[Any]) -> Select[Any]:
        """Row-level restrictions for the query to every read based on the owner."""
        return stmt.where(self.model.owner_id == self.owner_id)

    async def save(self, entity: ModelT) -> ModelT:
        """Save an entity to the database with owner_id set."""
        entity.owner_id = self.owner_id
        return await super().save(entity)
