"""Speech synthesis as the engine sees it, and SilentTTS: a silent clip as long as the line would take to say.

SilentTTS is the default until a real voice service is set up, and the fallback when synthesis of a line fails or
takes too long: the game still shows the subtitle for about the right time.
"""
from __future__ import annotations

import io
import re
import wave
from dataclasses import dataclass
from typing import Protocol

from animacy.engine.characters import Character

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


@dataclass
class AudioClip:
    wav: bytes
    sample_rate: int
    duration: float
    silent: bool = False
    lip: bytes | None = None


class TTS(Protocol):
    async def synthesize(self, text: str, speaker: Character, language: str) -> AudioClip:
        """Speech for `text` in the voice of `speaker`. Raises on failure."""


def speaking_seconds(text: str) -> float:
    """How long the line takes to say: about 4.5 CJK characters or 14 other characters per second, at least 1 s."""
    cjk = len(_CJK.findall(text))
    other = len(re.sub(r"\s+", "", text)) - cjk
    return max(1.0, cjk / 4.5 + other / 14.0)


def silent_wav(seconds: float, sample_rate: int = 22050) -> bytes:
    frames = max(1, int(seconds * sample_rate))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        out.writeframes(b"\x00\x00" * frames)
    return buffer.getvalue()


def wav_duration(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate() or 1)


class SilentTTS:
    def __init__(self, sample_rate: int = 22050):
        self.sample_rate = sample_rate

    async def synthesize(self, text: str, speaker: Character, language: str) -> AudioClip:
        seconds = speaking_seconds(text)
        return AudioClip(silent_wav(seconds, self.sample_rate), self.sample_rate, seconds, silent=True)
