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
            log.info("%s", say(f"没有取得游戏画面（{type(error).__name__}），本轮使用场景信息。",
                               f"Game capture failed ({type(error).__name__}). Using scene data for this turn."))
            return None
        if not image:
            log.info("%s", say("没有取得游戏画面，请检查游戏窗口是否已最小化或标题是否匹配。",
                               "No game image. Check the window title and whether the game is minimized."))
            return None
        log.info("%s", say("本轮已取得游戏窗口截图。", "Captured the game window for this turn."))
        return "data:image/png;base64," + base64.b64encode(image).decode("ascii")
