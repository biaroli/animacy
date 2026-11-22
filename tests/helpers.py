from __future__ import annotations

import asyncio
from typing import Any, Awaitable


def run(coro: Awaitable[Any], timeout: float = 60.0) -> Any:
    """Run one coroutine on a fresh event loop with an overall time limit."""
    async def bounded() -> Any:
        return await asyncio.wait_for(coro, timeout)
    return asyncio.run(bounded())
