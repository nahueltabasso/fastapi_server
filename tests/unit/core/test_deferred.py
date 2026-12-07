"""core/deferred.py: work handed to Starlette to run after the response.

Catálogo: U-25.
"""

from __future__ import annotations

from fastapi import BackgroundTasks

from fastapi_base.core.deferred import DeferredTasks


async def _send(to: str, token: str) -> None:  # pragma: no cover - never awaited
    raise AssertionError("the task must not run during the test")


def test_add_queues_the_callable_with_its_arguments() -> None:
    """U-25."""
    tasks = BackgroundTasks()

    DeferredTasks(tasks).add(_send, "user@example.org", token="abc")

    assert len(tasks.tasks) == 1
    queued = tasks.tasks[0]
    assert queued.func is _send
    assert queued.args == ("user@example.org",)
    assert queued.kwargs == {"token": "abc"}


def test_adding_twice_keeps_both_tasks_in_order() -> None:
    """U-25."""
    tasks = BackgroundTasks()
    deferred = DeferredTasks(tasks)

    deferred.add(_send, "first@example.org", token="a")
    deferred.add(_send, "second@example.org", token="b")

    assert [task.args for task in tasks.tasks] == [
        ("first@example.org",),
        ("second@example.org",),
    ]


def test_nothing_runs_until_starlette_runs_it() -> None:
    """U-25: add() only queues; a service may still roll its transaction back."""
    tasks = BackgroundTasks()

    DeferredTasks(tasks).add(_send, "user@example.org", token="abc")

    assert tasks.tasks[0].func is _send
