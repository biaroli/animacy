"""Small asyncio helpers: deadlines, cancelling, and background tasks that cannot fail silently."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Iterable, TypeVar

T = TypeVar("T")
log = logging.getLogger("animacy.tasks")


async def run_with_deadline(awaitable: Awaitable[T], seconds: float | None) -> T:
    """`await awaitable`, raising asyncio.TimeoutError after `seconds` (None or <= 0: no limit)."""
    if seconds is None or seconds <= 0:
        return await awaitable
    return await asyncio.wait_for(awaitable, timeout=seconds)


async def cancel_and_wait(tasks: Iterable[asyncio.Future]) -> None:
    """Cancel every unfinished task and wait until each has really stopped."""
    running = [t for t in tasks if t is not None and not t.done()]
    for task in running:
        task.cancel()
    if running:
        await asyncio.gather(*running, return_exceptions=True)


class Supervisor:
    """Starts background tasks, logs their crashes, and stops them all on close()."""

    def __init__(self, name: str = "animacy"):
        self.name = name
        self._tasks: set[asyncio.Task] = set()

    def start(self, coro: Awaitable[Any], name: str) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)

        def done(t: asyncio.Task) -> None:
            self._tasks.discard(t)
            if t.cancelled():
                return
            error = t.exception()
            if error is not None:
                log.error("background task %s/%s stopped with an error: %r", self.name, name, error,
                          exc_info=(type(error), error, error.__traceback__))

        task.add_done_callback(done)
        return task

    @property
    def running(self) -> int:
        return sum(1 for t in self._tasks if not t.done())

    async def close(self) -> None:
        await cancel_and_wait(list(self._tasks))
        self._tasks.clear()
