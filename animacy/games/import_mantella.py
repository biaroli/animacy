"""Bring user-owned Mantella character tables and summaries into an Animacy data directory."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from animacy.core.files import atomic_write_bytes, safe_name
from animacy.core.settings import Settings
from animacy.engine.memory import character_folder
from animacy.games import config as _game_config
from animacy.games.character_db import read_csv, read_text
from animacy.games.profiles import GameProfile, get_profile

_FOLDER_REF = re.compile(r"^(.*?)\s+-\s+(?:0[xX])?([a-fA-F0-9]{3,8})$")
_SUMMARY = re.compile(r"_summary_(\d+)\.txt$", re.IGNORECASE)


@dataclass
class ImportCounts:
    overrides: int = 0
    tables: int = 0
    summary_files: int = 0
    memories: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def _game_directories(source: Path, profile: GameProfile) -> list[Path]:
    folder = profile.mantella_folder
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
                        "conversation_id": f"mantella-{digest}", "created_at": path.stat().st_mtime,
                        "part": part, "index": index})
    return entries


def import_mantella(sources: list[Path], destination: Path, game: str = "skyrim", *,
                    world: str | None = None, dry_run: bool = False,
                    register_csv: list[Path] | None = None) -> ImportCounts:
    profile = get_profile(game, destination)
    if not profile.mantella_folder:
        raise ValueError(f"{game!r} has no Mantella data layout")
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
                          f"mantella-{order:03d}-{safe_name(path.stem)}-{scope}{ext}")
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
    if not dry_run and tables != settings["character_csv_paths"]:
        settings.update({"character_csv_paths": tables})
    return counts
