"""Hand-written doubles for collaborators that a unit test must not reach."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi_base.modules.auth.google import GoogleIdentity
from fastapi_base.modules.todo.models import Todo


class FakeSession:
    """Stands in for AsyncSession in TransactionalService's bookkeeping.

    Counts the calls `transaction()` makes instead of talking to a database.
    `begin_nested` has to be a plain method returning an async context manager,
    which is exactly what SQLAlchemy does and what AsyncMock does not.
    """

    def __init__(self) -> None:
        self.info: dict[str, Any] = {}
        self.commits = 0
        self.rollbacks = 0
        self.savepoints = 0
        self.savepoint_rollbacks = 0
        self.added: list[Any] = []
        self.refreshed: list[Any] = []
        self.flushes = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def flush(self) -> None:
        self.flushes += 1

    def add(self, entity: Any) -> None:
        self.added.append(entity)

    async def refresh(self, entity: Any) -> None:
        self.refreshed.append(entity)

    def begin_nested(self) -> Any:
        @asynccontextmanager
        async def savepoint() -> AsyncIterator[None]:
            self.savepoints += 1
            try:
                yield
            except BaseException:
                self.savepoint_rollbacks += 1
                raise

        return savepoint()


@dataclass(slots=True)
class SentEmail:
    to: str
    subject: str
    body: str


@dataclass(slots=True)
class FakeEmailSender:
    """EmailSender that records messages instead of talking to SMTP."""

    messages: list[SentEmail] = field(default_factory=list)

    async def send(self, to: str, subject: str, body: str) -> None:
        self.messages.append(SentEmail(to=to, subject=subject, body=body))

    @property
    def last(self) -> SentEmail:
        if not self.messages:
            raise AssertionError("no e-mail was sent")
        return self.messages[-1]


def google_identity(
    *,
    subject: str = "google-subject-1",
    email: str = "user@gmail.com",
    email_verified: bool = True,
    hosted_domain: str | None = None,
    name: str | None = "Google User",
) -> GoogleIdentity:
    return GoogleIdentity(
        subject=subject,
        email=email,
        email_verified=email_verified,
        hosted_domain=hosted_domain,
        name=name,
    )


ENTITY_NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def make_todo(
    *,
    entity_id: int = 1,
    title: str = "write the tests",
    state: str = "PENDING",
    owner_id: int = 7,
) -> Todo:
    """A Todo shaped like a row that came back from the database."""
    return Todo(
        id=entity_id,
        title=title,
        state=state,
        owner_id=owner_id,
        created_at=ENTITY_NOW,
        updated_at=ENTITY_NOW,
        created_user=str(owner_id),
        updated_user=None,
        deleted=False,
    )
