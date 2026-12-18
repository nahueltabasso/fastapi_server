from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, MetaData, false, func
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(column_0_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class BaseEntity(Base):
    """Base entity with common fields for all tables."""

    __abstract__ = True

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True, sort_order=-100
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=100
    )
    created_user: Mapped[str] = mapped_column(server_default="system", sort_order=100)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        sort_order=100,
    )
    updated_user: Mapped[str | None] = mapped_column(
        server_default=None, sort_order=100
    )
    deleted: Mapped[bool] = mapped_column(
        default=False, server_default=false(), sort_order=100
    )


class OwnedEntity(BaseEntity):
    """Entity that belongs to one user."""

    __abstract__ = True

    @declared_attr
    def owner_id(cls) -> Mapped[int]:
        return mapped_column(
            BigInteger, ForeignKey("auth_users.id", ondelete="CASCADE"), index=True
        )
