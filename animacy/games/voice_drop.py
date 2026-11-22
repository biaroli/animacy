"""Deliver completed audio to a configured game voice folder."""
from __future__ import annotations

import asyncio
import logging
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from animacy.core.files import atomic_write_bytes, safe_name
from animacy.core.log import say
from animacy.engine.pipeline import Line
from animacy.games.profiles import GameProfile

log = logging.getLogger("animacy.games")


class VoiceDrop:
    def __init__(self, profile: GameProfile, settings: Any):
        self.profile = profile
        self.settings = settings
        self._warned_fuz = False

    async def write(self, line: Line, topic: int) -> str:
        folder = self.settings["game_mod_voice_path"].strip()
        if not folder or not self.profile.writes_files:
            return ""
        return await asyncio.to_thread(self._write, Path(folder).expanduser().resolve(), line, topic)

    def _write(self, root: Path, line: Line, topic: int) -> str:
        voice_folder = self.profile.voice_folder
        if self.settings["voice_per_character_folder"] and line.speaker.voice_type:
            voice_folder = line.speaker.voice_type
        topic_name = self.profile.topic_file(topic)
        destination = root / safe_name(voice_folder) / safe_name(topic_name)
        if not destination.resolve().is_relative_to(root):
            raise ValueError("The voice folder points outside the configured directory")

        wav = destination.with_suffix(".wav")
        lip = destination.with_suffix(".lip")
        fuz = destination.with_suffix(".fuz")
        targets = (wav, lip, fuz)
        if any(not target.resolve().is_relative_to(root) for target in targets):
            raise ValueError("A voice file points outside the configured directory")

        if self.profile.fuz:
            audio = self._build_fuz(line)
            if audio is not None:
                atomic_write_bytes(fuz, audio)
                return str(fuz)
        if self.profile.lip and line.clip.lip:
            atomic_write_bytes(lip, line.clip.lip)
        atomic_write_bytes(wav, line.clip.wav)
        return str(wav)

    def _build_fuz(self, line: Line) -> bytes | None:
        tools_folder = self.settings["fuz_tools_path"].strip()
        encoder_path = self.settings["xwma_encode_path"].strip()
        if not tools_folder:
            self._fuz_warning("configure fuz_tools_path")
            return None
        tools = Path(tools_folder).expanduser().resolve()
        encoder = Path(encoder_path).expanduser().resolve() if encoder_path else tools / "xWMAEncode.exe"
        if encoder.is_dir():
            encoder /= "xWMAEncode.exe"
        packer = tools / "Fuz_extractor.exe"
        if not encoder.is_file() or not packer.is_file():
            self._fuz_warning("xWMAEncode.exe or Fuz_extractor.exe is missing")
            return None
        try:
            with TemporaryDirectory(prefix="animacy-fuz-") as folder:
                work = Path(folder)
                wav, lip, xwm, fuz = (work / ("line." + ext) for ext in ("wav", "lip", "xwm", "fuz"))
                wav.write_bytes(line.clip.wav)
                lip.write_bytes(line.clip.lip or b"")
                for command in ([encoder, wav, xwm], [packer, "-c", fuz, lip, xwm]):
                    subprocess.run(command, cwd=work, check=True, timeout=6, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                data = fuz.read_bytes()
                if len(data) < 12 or not data.startswith(b"FUZE"):
                    raise ValueError("invalid FUZ output")
                return data
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self._fuz_warning(str(error))
            return None

    def _fuz_warning(self, error: str) -> None:
        if not self._warned_fuz:
            log.warning(say(f"辐射 4 的 FUZ 未生成，当前只写 WAV（{error}）",
                            f"Fallout 4 FUZ unavailable. Writing WAV instead ({error})."))
            self._warned_fuz = True
