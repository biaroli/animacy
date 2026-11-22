"""Character tables, local overrides and game actor enrichment."""
from __future__ import annotations

import csv
import io
import json
import logging
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from animacy.core.log import say
from animacy.engine.characters import Character, editor_id, race_name
from animacy.engine.prompts import fill
from animacy.games.profiles import GameProfile

log = logging.getLogger("animacy.games")
Row = dict[str, Any]


def read_text(path: str | Path) -> tuple[str, str]:
    data = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "gbk", "cp1252"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise UnicodeError(f"Cannot decode {path}")


def read_csv(path: str | Path) -> tuple[list[str], list[Row], str]:
    text, encoding = read_text(path)
    reader = csv.DictReader(io.StringIO(text, newline=""))
    columns = [_key(key) for key in (reader.fieldnames or [])]
    rows = [{_key(key): value.strip() for key, value in row.items() if key and value is not None}
            for row in reader]
    return columns, rows, encoding


def _key(key: str) -> str:
    return key.strip().casefold().replace(" ", "_")


def _name(value: Any) -> str:
    return str(value or "").strip().casefold()


def table_id(value: Any) -> str:
    """Character-table strings are hexadecimal, including strings made only of decimal digits."""
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value & 0xFFFFFFFF:08X}"
    text = str(value or "").strip().upper().removeprefix("0X")
    if re.fullmatch(r"[A-F0-9]{1,8}", text):
        return text.zfill(8)
    return ""


def _light(ident: str) -> bool:
    return len(ident) == 8 and ident.startswith("FE")


def _local_id(ident: str) -> str:
    return ident[-3:].zfill(6) if _light(ident) else ident[-6:]


def _partial_id_match(known: str, given: str) -> bool:
    if not (known and given):
        return False
    if _local_id(known) == _local_id(given):
        return True
    if _light(given):
        return False
    significant = known.lstrip("0")
    return bool(significant and len(significant) <= 5 and given.endswith(significant.zfill(3)))


def _race(value: Any) -> str:
    return _name(race_name(str(value or ""))).replace(" ", "")


def _load_rows(path: Path) -> list[Row]:
    if path.suffix.casefold() == ".csv":
        return read_csv(path)[1]
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = raw if isinstance(raw, list) else [raw]
    return [{_key(key): value for key, value in row.items()} for row in rows if isinstance(row, dict)]


def _identity(row: Row) -> tuple[str, str, str]:
    return _name(row.get("name")), table_id(row.get("base_id")), table_id(row.get("ref_id"))


class CharacterDB:
    def __init__(self, profile: GameProfile, settings: Any, data_dir: Path | None = None):
        self.profile = profile
        self.settings = settings
        self._names: dict[str, list[Row]] = defaultdict(list)
        self._forms: dict[str, list[Row]] = defaultdict(list)
        self._short_forms: dict[str, list[Row]] = defaultdict(list)
        self._load(data_dir)

    def reload(self, data_dir: Path | None) -> None:
        self._names.clear()
        self._forms.clear()
        self._short_forms.clear()
        self._load(data_dir)

    def search(self, name: str, limit: int = 30) -> list[Row]:
        query = _name(name)
        found = []
        keys = sorted(self._names, key=lambda key: (not key.startswith(query), key))
        for ident in keys:
            if query in ident:
                found.extend(row.copy() for row in self._names[ident])
                if len(found) >= limit:
                    break
        return found[:limit]

    def _load(self, data_dir: Path | None) -> None:
        paths = [Path(path).expanduser() for path in self.settings["character_csv_paths"]]
        rows: dict[tuple[str, str, str], Row] = {}
        by_name: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
        overrides = []
        if data_dir is not None:
            folder = data_dir / "characters" / self.profile.id
            if folder.is_dir():
                overrides = sorted((path for path in folder.iterdir() if path.suffix.lower() in (".csv", ".json")),
                                   key=lambda path: path.name.casefold())
        for path in paths + overrides:
            try:
                table = _load_rows(path)
            except (OSError, ValueError, csv.Error) as error:
                log.warning(say(f"角色表 {path} 读不了（{error}）", f"Character table {path} cannot be read ({error})"))
                continue
            for row in table:
                name, base, ref = _identity(row)
                if not (name or base or ref):
                    continue
                key = (name, base, ref)
                if key not in rows and name and path in overrides:
                    matches = [ident for ident in by_name[name] if (not base or ident[1] == base)
                               and (not ref or ident[2] == ref)]
                    if len(matches) == 1:
                        key = matches[0]
                explicit_fields = path in overrides and path.suffix.lower() == ".json"
                rows.setdefault(key, {}).update({k: v for k, v in row.items()
                                                 if v is not None and (v != "" or explicit_fields)})
                by_name[name].add(key)
        for row in rows.values():
            name, base, ref = _identity(row)
            if name:
                self._names[name].append(row)
            for ident in {base, ref} - {""}:
                self._forms[_local_id(ident)].append(row)
                if not _light(ident):
                    trimmed = ident.lstrip("0")
                    if 0 < len(trimmed) <= 5:
                        self._short_forms[trimmed.zfill(5)].append(row)

    def lookup(self, character: Character) -> Row | None:
        form = character.base_id
        ref = character.ref_id
        name = _name(character.base_name)
        race = _race(character.race)
        named = self._names.get(_name(character.name)) or self._names.get(name, [])
        candidates = {id(row): row for row in named}
        for ident in (form, ref):
            for row in self._forms.get(_local_id(ident), []):
                candidates[id(row)] = row
            if ident and not _light(ident):
                for size in (5, 4, 3):
                    for row in self._short_forms.get(ident[-size:].zfill(5), []):
                        candidates[id(row)] = row
        ranked = defaultdict(list)
        named_ids = {id(row) for row in named}
        for row in candidates.values():
            _, base, reference = _identity(row)
            if (_light(base) and base != form) or (_light(reference) and reference != ref):
                continue
            exact = bool((base and base == form) or (reference and reference == ref))
            partial = any(_partial_id_match(known, given) for known, given in ((base, form), (reference, ref)))
            same_race = bool(race and _race(row.get("race")) == race)
            has_name = id(row) in named_ids
            if has_name and exact:
                rank = 0 if same_race else 1
            elif has_name and partial:
                rank = 2 if same_race else 3
            elif has_name:
                rank = 4 if same_race else 5
            elif exact or partial:
                rank = 6 if exact else 7
            else:
                continue
            ranked[rank].append(row)
        return next((ranked[i][0].copy() for i in sorted(ranked) if len(ranked[i]) == 1), None)

    def enrich(self, character: Character, language: str) -> Character:
        if character.is_player:
            character.voice = character.voice or self.profile.default_player_voice
            return character
        row = self.lookup(character)
        if row is not None:
            character.overrides = {**row, **character.overrides}
            character.bio = character.bio or str(row.get("bio") or "")
            character.voice = character.voice or str(row.get("advanced_voice_model") or row.get("voice_model") or "")
            character.language = character.language or str(row.get("lang_override") or "")
            character.voice_type = character.voice_type or editor_id(row.get(self.profile.voice_folder_column))
            tags = row.get("tags_overwrite") or row.get("tags") or []
            if isinstance(tags, str):
                tags = [tag.strip() for tag in re.split(r"[,;]", tags) if tag.strip()]
            if isinstance(tags, list) and not character.tags:
                character.tags = [str(tag) for tag in tags]
        if not character.bio:
            zh = language == "zh"
            gender = (("女" if character.gender == 1 else "男") if zh else
                      ("female" if character.gender == 1 else "male"))
            race = self.profile.race_label(character.race, language) or ("居民" if zh else "resident")
            character.bio = fill(self.settings["generic_bio_zh" if zh else "generic_bio_en"],
                                 {"name": character.name, "gender": gender, "race": race})
            character.is_generic = row is None
        return character
