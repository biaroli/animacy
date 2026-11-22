"""Fallout 4 VR's single-file request/reply transport."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from animacy.core.files import atomic_write_json
from animacy.core.log import say
from animacy.protocols import mantella_keys as k
from animacy.protocols.mantella_compat import MantellaCompat, error_reply

log = logging.getLogger("animacy.mantella")
FILENAME = "_mantella_communication.txt"
MAX_REQUEST_SIZE = 4 * 1024 * 1024


def _lower_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {key.casefold(): _lower_keys(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_lower_keys(child) for child in value]
    return value


class FileBridge:
    def __init__(self, folder: Path, game: MantellaCompat, interval: float = 0.03):
        self.path = folder / FILENAME
        self.game = game
        self.interval = interval

    def _read(self) -> str:
        with self.path.open(encoding="utf-8-sig") as file:
            return file.read(MAX_REQUEST_SIZE + 1)

    def _publish(self, original: str, reply: dict) -> bool:
        if self._read() != original:
            return False
        atomic_write_json(self.path, reply)
        return True

    async def run(self) -> None:
        pending: tuple[str, dict] | None = None
        while True:
            try:
                source = await asyncio.to_thread(self._read)
                if pending is not None and pending[0] == source:
                    await asyncio.to_thread(self._publish, *pending)
                    pending = None
                elif source and len(source) <= MAX_REQUEST_SIZE:
                    pending = None
                    payload = _lower_keys(json.loads(source))
                    if isinstance(payload, dict) and k.ROUTE in payload:
                        route = str(payload[k.ROUTE]).strip("/").casefold()
                        reply = await self.game.handle(payload) if route == "mantella" else error_reply(
                            say("未知的游戏请求路径", "Unknown game request route"))
                        pending = (source, reply)
                        await asyncio.to_thread(self._publish, *pending)
                        pending = None
            except (FileNotFoundError, PermissionError, UnicodeError, json.JSONDecodeError):
                pass  # The game can still be writing the request.
            except OSError as error:
                log.debug("Fallout 4 VR exchange file unavailable: %s", error)
            await asyncio.sleep(self.interval)
