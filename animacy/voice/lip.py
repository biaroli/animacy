"""Run FaceFXWrapper for one completed line within a deadline."""
from __future__ import annotations

import asyncio
import logging
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from animacy.core.log import say
from animacy.games.profiles import GameProfile

log = logging.getLogger("animacy.voice")


class LipSync:
    def __init__(self, settings):
        self.settings = settings
        self._reported: set[tuple[str, bool]] = set()

    def _tool(self) -> Path | None:
        path = self.settings["lip_facefx_path"].strip()
        if path:
            tool = Path(path).expanduser().resolve()
            return tool / "FaceFXWrapper.exe" if tool.is_dir() else tool
        voice_path = self.settings["game_mod_voice_path"].strip()
        if voice_path:
            return Path(voice_path).expanduser().resolve().parent / "Processing" / "FaceFXWrapper.exe"
        return None

    async def create(self, profile: GameProfile, wav: bytes, text: str) -> bytes | None:
        if not profile.lip or not self.settings["lip_enabled"]:
            return None
        tool = self._tool()
        if tool is None or not tool.is_file() or not tool.with_name("FonixData.cdf").is_file():
            key = (str(tool), False)
            if key not in self._reported:
                self._reported.add(key)
                log.warning(say("找不到 FaceFXWrapper.exe 或 FonixData.cdf", "FaceFXWrapper.exe or FonixData.cdf is missing"))
            return None
        family = {"skyrim": "Skyrim", "fallout4": "Fallout4"}.get(profile.family)
        if family is None:
            return None
        with TemporaryDirectory(prefix="animacy-lip-") as folder:
            work = Path(folder)
            source, resampled, lip = work / "line.wav", work / "resampled.wav", work / "line.lip"
            await asyncio.to_thread(source.write_bytes, wav)
            process = None
            try:
                process = await asyncio.create_subprocess_exec(
                    str(tool), family, "USEnglish", "FonixData.cdf", str(source), str(resampled), str(lip),
                    text.replace("\x00", ""), cwd=tool.parent, stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                await asyncio.wait_for(process.wait(), self.settings["lip_timeout"])
                if process.returncode == 0 and lip.is_file():
                    return await asyncio.to_thread(lip.read_bytes)
            except (asyncio.TimeoutError, OSError) as error:
                log.debug("Lipsync failed (%s)", type(error).__name__)
            finally:
                if process is not None and process.returncode is None:
                    process.kill()
                    await process.wait()
        return None
