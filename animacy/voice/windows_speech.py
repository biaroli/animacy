"""Use installed Windows desktop voices and dictation engines without an API."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
from functools import lru_cache
from pathlib import Path

from animacy.voice.http import VoiceError


@lru_cache(maxsize=1)
def _script() -> str:
    script = Path(__file__).with_suffix(".ps1").read_text(encoding="utf-8")
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


async def _run(request: dict, timeout: float) -> bytes:
    if os.name != "nt":
        raise VoiceError("Windows speech requires Windows")
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    powershell = system / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        task = await asyncio.create_subprocess_exec(
            str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", _script(),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError as error:
        raise VoiceError("Cannot start Windows speech") from error
    try:
        output, _ = await asyncio.wait_for(task.communicate(json.dumps(request).encode("ascii")), timeout)
        if task.returncode:
            raise VoiceError("The requested Windows voice or recognition language is unavailable")
        return output
    except asyncio.TimeoutError as error:
        raise VoiceError("Windows speech timed out", retryable=True) from error
    finally:
        if task.returncode is None:
            try:
                task.kill()
            except ProcessLookupError:
                pass
            await task.wait()


async def synthesize(text: str, voice: str, language: str, rate: int, speed: float, timeout: float) -> bytes:
    return await _run({"operation": "speak", "text": text, "voice": voice, "language": language,
                       "sample_rate": rate, "speed": speed}, timeout)


async def recognize(wav: bytes, language: str, timeout: float) -> str:
    raw = await _run({"operation": "recognize", "wav": base64.b64encode(wav).decode("ascii"),
                      "language": language}, timeout)
    return raw.decode("utf-8", errors="replace").strip()
