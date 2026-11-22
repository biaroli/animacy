"""Fake speech-to-text service: POST /v1/audio/transcriptions returns {"text": ...}.

Modes per request (consumed in order, the last repeats): a string (the transcript), "hang", "500".
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
from typing import Any

from tests.fakes.base import FakeServer, Record


class FakeSTT(FakeServer):
    def __init__(self, text: str = "你好"):
        self._modes: list[Any] = [text]
        super().__init__()

    def script(self, *modes: Any) -> None:
        with self._lock:
            self._modes = list(modes) or [""]

    def _next(self) -> Any:
        with self._lock:
            return self._modes.pop(0) if len(self._modes) > 1 else self._modes[0]

    def handle(self, h: BaseHTTPRequestHandler, record: Record) -> None:
        mode = self._next()
        record.behaviour = str(mode)
        if mode == "hang":
            self.hold(h, record)
            return
        if mode == "500":
            self.send_json(h, {"error": {"message": "fake stt failure"}}, 500)
            return
        self.send_json(h, {"text": str(mode)})
