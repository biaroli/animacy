"""Fake text-to-speech service: POST /v1/audio/speech returns a short PCM16 WAV.

Modes per request (consumed in order, the last repeats): "ok", "hang", "500", ("slow", seconds).
"""
from __future__ import annotations

import io
import math
import struct
import wave
from http.server import BaseHTTPRequestHandler
from typing import Any

from tests.fakes.base import FakeServer, Record


def make_wav(seconds: float = 0.5, rate: int = 22050, tone: float = 220.0) -> bytes:
    frames = int(seconds * rate)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        samples = (int(8000 * math.sin(2 * math.pi * tone * i / rate)) for i in range(frames))
        out.writeframes(b"".join(struct.pack("<h", s) for s in samples))
    return buffer.getvalue()


class FakeTTS(FakeServer):
    def __init__(self, seconds: float = 0.5):
        self.seconds = seconds
        self._modes: list[Any] = ["ok"]
        super().__init__()

    def script(self, *modes: Any) -> None:
        with self._lock:
            self._modes = list(modes) or ["ok"]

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
            self.send_json(h, {"error": {"message": "fake tts failure"}}, 500)
            return
        if isinstance(mode, tuple) and mode[0] == "slow":
            self.pause(h, record, float(mode[1]))
        self.send_bytes(h, make_wav(self.seconds), "audio/wav")
