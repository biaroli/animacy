"""Copy a player's own character tables, conversation summaries and voice settings from an earlier setup into
an Animacy data folder. The source folders are only read."""
from __future__ import annotations

import hashlib
import json
import re
from configparser import ConfigParser, Error as ConfigError
from dataclasses import asdict, dataclass
from pathlib import Path

from animacy.core.files import atomic_write_bytes, safe_name
from animacy.core.settings import Settings
from animacy.engine.memory import character_folder
from animacy.games import config as _game_config
from animacy.games.character_db import read_csv, read_text
from animacy.games.profiles import GameProfile, get_profile
from animacy.voice import capture_config as _capture_config, config as _voice_config

_FOLDER_REF = re.compile(r"^(.*?)\s+-\s+(?:0[xX])?([a-fA-F0-9]{3,8})$")
_SUMMARY = re.compile(r"_summary_(\d+)\.txt$", re.IGNORECASE)


@dataclass
class ImportCounts:
    overrides: int = 0
    tables: int = 0
    summary_files: int = 0
    memories: int = 0
    voice_mappings: int | None = None

    def as_dict(self) -> dict[str, int]:
        return {key: value for key, value in asdict(self).items() if value is not None}


def _game_directories(source: Path, profile: GameProfile) -> list[Path]:
    folder = profile.import_folder
    mod = source / profile.extender / "Plugins" / "MantellaSoftware"
    return list(dict.fromkeys(path.resolve() for path in (
        source / "data" / folder, source / folder, mod / "data" / folder, source,
    ) if path.is_dir()))


def _write(destination: Path, data: bytes, target: Path, dry_run: bool) -> bool:
    if not target.resolve().is_relative_to(destination):
        raise ValueError(f"Import target is outside destination: {target}")
    if target.is_file() and target.read_bytes() == data:
        return False
    if not dry_run:
        atomic_write_bytes(target, data)
    return True


def _summary_entries(path: Path, part: int) -> list[dict]:
    text, _ = read_text(path)
    paragraphs = [line.strip() for line in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if line.strip()]
    entries = []
    for index, paragraph in enumerate(dict.fromkeys(paragraphs)):
        digest = hashlib.sha256(paragraph.encode("utf-8")).hexdigest()[:24]
        entries.append({"text": paragraph, "header": "", "kind": "mantella_import",
                        "conversation_id": f"imported-{digest}", "created_at": path.stat().st_mtime,
                        "part": part, "index": index})
    return entries


def _elevenlabs_settings(path: Path, settings: Settings) -> tuple[dict, int]:
    """Translate Custom API voice settings and reference the credentials in the original INI."""
    path = path.expanduser().resolve(strict=True)
    ini = ConfigParser(interpolation=None, strict=False)
    try:
        with path.open(encoding="utf-8-sig") as source:
            ini.read_file(source)
    except (ConfigError, UnicodeError) as error:
        raise ValueError("The voice configuration is not a valid UTF-8 INI file") from error

    def get(section: str, suffix: str, default: str = "") -> str:
        return ini.get(section, f"custom_{section.lower()}_{suffix}", fallback=default).strip()

    if get("TTS", "provider").casefold() != "elevenlabs":
        raise ValueError("--voice-config expects an ElevenLabs Custom API TTS configuration")
    try:
        voice_map = json.loads(get("TTS", "voice_map") or "{}")
    except ValueError as error:
        raise ValueError("custom_tts_voice_map is not valid JSON") from error
    if not isinstance(voice_map, dict):
        raise ValueError("custom_tts_voice_map must be a JSON object")

    imported_keys = {name.casefold() for name in voice_map}
    merged = {k: v for k, v in settings["tts_voice_map"].items() if k.casefold() not in imported_keys}
    merged.update(voice_map)
    model = get("TTS", "model")
    changes = {"tts_service": "elevenlabs", "tts_url": get("TTS", "url"),
               "tts_model": "" if model.casefold() == "auto" else model, "tts_voice_map": merged}
    if get("TTS", "api_key"):
        changes["tts_api_key"] = f"ini:{path}#TTS.custom_tts_api_key"
    if get("STT", "provider").casefold() == "elevenlabs":
        changes.update(stt_service="elevenlabs", stt_url=get("STT", "url"), stt_model=get("STT", "model"))
        if get("STT", "api_key"):
            changes["stt_api_key"] = f"ini:{path}#STT.custom_stt_api_key"
    if ini.getboolean("STT", "ptt_enabled", fallback=False):
        changes.update(input_mode="ptt", ptt_hotkey=ini.get("STT", "ptt_hotkey", fallback="V").strip() or "V")
    return changes, len(voice_map)


def import_setup(sources: list[Path], destination: Path, game: str = "skyrim", *,
                    world: str | None = None, dry_run: bool = False,
                    register_csv: list[Path] | None = None, voice_config: Path | None = None) -> ImportCounts:
    profile = get_profile(game, destination)
    if not profile.import_folder:
        raise ValueError(f"{game!r} has no importable data layout")
    destination = destination.resolve()
    sources = [path.expanduser().resolve(strict=True) for path in sources]
    if any(not path.is_dir() for path in sources):
        raise ValueError("Each --from path must be a directory")
    if any(destination.is_relative_to(path) for path in sources):
        raise ValueError("Use an Animacy data directory outside the source folders")
    if not (destination / "settings.json").resolve().is_relative_to(destination):
        raise ValueError("settings.json points outside the destination")
    settings = Settings(destination / "settings.json")
    counts = ImportCounts()
    changes = {}
    if voice_config is not None:
        changes, counts.voice_mappings = _elevenlabs_settings(voice_config, settings)
    tables = list(settings["character_csv_paths"])
    manual_tables = [path.expanduser().resolve(strict=True) for path in register_csv or []]
    for table in manual_tables:
        read_csv(table)
        if str(table) not in tables:
            tables.append(str(table))
            counts.tables += 1

    for order, source in enumerate(sources):
        for directory in _game_directories(source, profile):
            scope = hashlib.sha256(str(directory).encode("utf-8")).hexdigest()[:8]
            for table in sorted(directory.glob("*_characters.csv")):
                read_csv(table)
                target = destination / "imports" / game / f"{order:03d}-{scope}-{safe_name(table.stem)}.csv"
                counts.tables += _write(destination, table.read_bytes(), target, dry_run)
                if str(target) not in tables:
                    tables.append(str(target))
            for path in sorted((directory / "character_overrides").glob("*")):
                ext = path.suffix.lower()
                if not path.is_file() or ext not in (".json", ".csv"):
                    continue
                target = (destination / "characters" / game /
                          f"imported-{order:03d}-{safe_name(path.stem)}-{scope}{ext}")
                counts.overrides += _write(destination, path.read_bytes(), target, dry_run)
            base = directory / "conversations"
            for save in sorted(base.iterdir()) if base.is_dir() else []:
                if not save.is_dir() or (world is not None and save.name != world):
                    continue
                for npc in sorted(path for path in save.iterdir() if path.is_dir()):
                    match = _FOLDER_REF.fullmatch(npc.name)
                    name, ident = (match[1], match[2].upper()) if match else (npc.name, "")
                    if ident and len(ident) < 8:
                        ident = ident.zfill(6)
                    folder = (destination / "worlds" / safe_name(save.name) / "characters" /
                              character_folder(name, ident) / "imported")
                    for path in sorted(npc.glob("*_summary_*.txt")):
                        suffix = _SUMMARY.search(path.name)
                        if suffix is None:
                            continue
                        entries = _summary_entries(path, int(suffix[1]))
                        if not entries:
                            continue
                        target = folder / f"{scope}-{safe_name(path.stem)}.jsonl"
                        data = "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries)
                        if _write(destination, data.encode("utf-8"), target, dry_run):
                            counts.summary_files += 1
                            counts.memories += len(entries)
    if tables != settings["character_csv_paths"]:
        changes["character_csv_paths"] = tables
    if changes and not dry_run:
        settings.update(changes)
    return counts
