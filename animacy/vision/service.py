"""Turn-scoped screenshots for models that accept image content."""
from __future__ import annotations

import asyncio
import base64
import logging

from animacy.core.log import say
from animacy.engine.actions import phrase_in
from animacy.vision.window import capture_window

log = logging.getLogger("animacy.vision")


class Vision:
    def __init__(self, settings, capture=capture_window):
        self.settings = settings
        self.capture = capture
        self._capture: asyncio.Task | None = None

    async def observe(self, text: str, window_title: str, requested: bool = False) -> str | None:
        mode = self.settings["vision_mode"]
        if mode == "off" or (mode == "on_request" and not requested and
                             not any(phrase_in(text, str(phrase)) for phrase in self.settings["vision_phrases"])):
            return None
        title = self.settings["vision_window_title"].strip() or window_title
        if not title or (self._capture is not None and not self._capture.done()):
            return None
        self._capture = asyncio.create_task(asyncio.to_thread(self.capture, title, self.settings["vision_max_size"]))
        try:
            image = await asyncio.wait_for(asyncio.shield(self._capture), 0.55)
        except (OSError, ValueError, asyncio.TimeoutError) as error:
            log.debug("%s", say(f"游戏画面抓取失败（{type(error).__name__}）",
                                f"Game capture unavailable ({type(error).__name__})"))
            return None
        return "data:image/png;base64," + base64.b64encode(image).decode("ascii") if image else None
