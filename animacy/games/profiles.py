"""Game profiles: everything that differs between games, read from JSON so a new game needs only a JSON file.

Bundled profiles live in animacy/data/games/<id>.json. A data folder may add or change profiles with
<data_dir>/games/*.json: a file whose id names a bundled profile changes only the keys it lists, a file with
"extends": "<id>" starts from that profile, and any other file is a new game. Dict-valued keys (world,
weather_texts, topic_files, race_names) are merged one level deep, so {"world": {"zh": "..."}} keeps the English
text.

Facts reproduced for compatibility with the installed Skyrim / Fallout 4 game side:
- Skyrim voice files are <topic name>.wav plus .lip in Data\\Sound\\Voice\\Mantella.esp\\MantellaVoice00, topic
  names MantellaDi_MantellaDialogu_00001D8B_1 and MantellaDi_MantellaDialogu_0018B644_1; subtitles longer than 500
  characters are cut.
- Fallout 4 uses 00001ED2_1 and 0005E7AC_1 and plays .fuz files; a subtitle must stay under 448 UTF-8 bytes.
"""
from __future__ import annotations

import copy
import functools
import json
import logging
import re
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from animacy.core.log import say
from animacy.engine.characters import form_id, race_name

log = logging.getLogger("animacy.games")

BUNDLED_DIR = Path(__file__).resolve().parents[1] / "data" / "games"
UNITS = ("chars", "bytes")
DELIVERIES = ("file_drop", "return_audio")
_MERGED_DICTS = ("world", "weather_texts", "topic_files", "race_names")
_ELLIPSIS = "..."
_SENTENCE_END = set("。！？!?.…")
_CLOSERS = set("\"'”’」』）)]】")
_SOFT_BREAK = set("，,、；;：: \t\n")


@dataclass
class GameProfile:
    id: str
    name: str
    family: str
    extender: str = ""
    text_limit: int = 0                      # 0: no limit
    text_limit_unit: str = "chars"           # "bytes": a buffer of text_limit bytes including the closing zero
    voice_delivery: str = "return_audio"     # "file_drop": voice files go into the game's mod folder
    voice_folder: str = "MantellaVoice00"
    topic_files: dict[str, str] = field(default_factory=dict)
    sample_rate: int = 22050
    weather_texts: dict[str, list[str]] = field(default_factory=dict)
    world: dict[str, str] = field(default_factory=dict)
    default_player_voice: str = ""
    window_title: str = ""
    actions: str = ""
    file_bridge: bool = False
    lip: bool = False
    fuz: bool = False
    name_zh: str = ""
    vr: bool = False
    voice_folder_column: str = ""            # character table column naming the NPC's voice folder
    import_folder: str = ""                # game folder name inside an importable data folder ("Skyrim", "Fallout4")
    race_names: dict[str, dict[str, str]] = field(default_factory=dict)
    weather_by_id: dict[str, dict[str, str]] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    # ---- text ----

    def _size(self, text: str) -> int:
        return len(text.encode("utf-8")) if self.text_limit_unit == "bytes" else len(text)

    def max_text_size(self) -> int:
        """Largest subtitle the game takes, in the profile's unit (0: no limit)."""
        if self.text_limit <= 0:
            return 0
        return self.text_limit - 1 if self.text_limit_unit == "bytes" else self.text_limit

    def cut_text(self, text: str) -> str:
        """`text` shortened to what the game can show. Cuts at a character boundary, after a sentence end or at a
        comma when one is near the end, and marks a cut in mid-sentence with '...'."""
        text = str(text or "")
        limit = self.max_text_size()
        if self.text_limit <= 0 or self._size(text) <= limit:
            return text
        if limit <= len(_ELLIPSIS):
            return text.encode("utf-8")[:limit].decode("utf-8", errors="ignore") if self.text_limit_unit == "bytes" \
                else text[:limit]
        budget = max(0, limit - self._size(_ELLIPSIS))
        if self.text_limit_unit == "bytes":
            prefix = text.encode("utf-8")[:budget].decode("utf-8", errors="ignore")
        else:
            prefix = text[:budget]
        near = int(len(prefix) * 0.75)
        for i in range(len(prefix) - 1, near - 1, -1):
            if prefix[i] in _SENTENCE_END:
                end = i + 1
                while end < len(prefix) and prefix[end] in _CLOSERS:
                    end += 1
                if self._size(text[:end]) <= limit:
                    return text[:end].rstrip()
                break
        for i in range(len(prefix) - 1, near - 1, -1):
            if prefix[i] in _SOFT_BREAK:
                head = prefix[:i].rstrip("".join(_SOFT_BREAK))
                if head:
                    return head + _ELLIPSIS
                break
        return prefix.rstrip() + _ELLIPSIS

    # ---- voice files ----

    def topic_file(self, topic: Any) -> str:
        """Voice file name (without extension) for the dialogue line the game asked for (1 or 2; others: 1)."""
        key = str(topic).strip()
        try:
            key = str(int(float(key)))
        except (TypeError, ValueError, OverflowError):
            pass
        return self.topic_files.get(key) or self.topic_files.get("1", "")

    @property
    def writes_files(self) -> bool:
        return self.voice_delivery == "file_drop" and bool(self.topic_files)

    # ---- descriptions ----

    def weather_text(self, classification: Any, language: str, weather_id: Any = "") -> str:
        """Weather as words: the imported description of this weather id if there is one, otherwise the text for
        its class (0 fair, 1 cloudy, 2 rain, 3 snow). Unknown class: empty."""
        if weather_id not in (None, "") and self.weather_by_id:
            entry = self.weather_by_id.get(_weather_key(weather_id))
            if entry:
                text = entry.get(language) or entry.get("") or entry.get("en") or next(iter(entry.values()), "")
                if text:
                    return text
        try:
            index = int(float(str(classification).strip()))
        except (TypeError, ValueError, OverflowError):
            return ""
        texts = self.weather_texts.get(language) or self.weather_texts.get("en") or []
        return texts[index] if 0 <= index < len(texts) else ""

    def world_text(self, language: str) -> str:
        return self.world.get(language) or self.world.get("en", "")

    def display_name(self, language: str) -> str:
        return self.name_zh if language == "zh" and self.name_zh else self.name

    def race_label(self, race: str, language: str) -> str:
        """'[Race <NordRace (00013746)>]' -> '诺德人' (zh) or 'Nord' (en); races the profile does not list stay as
        the game named them."""
        short = race_name(race)
        entry = self.race_names.get(short.replace(" ", "").lower())
        if entry:
            return entry.get(language) or entry.get("en") or short
        return short

    def with_weather_csv(self, path: str | Path) -> GameProfile:
        """A copy that also describes weather by id from a CSV (columns id and description, or description_zh /
        description_en). A missing or broken file leaves the copy without the table."""
        table = load_weather_csv(path)
        return replace(self, weather_by_id=table)

    def as_dict(self) -> dict[str, Any]:
        data = {f.name: copy.deepcopy(getattr(self, f.name)) for f in fields(self) if f.name not in
                ("extra", "weather_by_id")}
        data.update(copy.deepcopy(self.extra))
        return data


def _weather_key(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return form_id(value)
    text = str(value).strip()
    if re.fullmatch(r"-\d+", text):
        return form_id(int(text))
    if text.lower().startswith("0x"):
        text = text[2:]
    if re.fullmatch(r"[0-9A-Fa-f]{1,8}", text):
        return text.upper().zfill(8)
    if re.fullmatch(r"\d+", text):
        return form_id(int(text))
    return text.upper()


def load_weather_csv(path: str | Path) -> dict[str, dict[str, str]]:
    """{weather id (8 hex digits): {language or "": description}} from a CSV file; {} when it cannot be read."""
    from animacy.games.character_db import read_csv

    try:
        header, rows, _ = read_csv(path)
    except (OSError, ValueError) as error:
        log.warning(say(f"天气描述表 {path} 读不了（{error}），只按天气类别描述",
                        f"Weather table {path} cannot be read ({error}); describing weather by class only"))
        return {}
    if "id" not in header:
        log.warning(say(f"天气描述表 {path} 缺少 id 列，没有用上", f"Weather table {path} has no id column; not used"))
        return {}
    table: dict[str, dict[str, str]] = {}
    for row in rows:
        ident = row.get("id", "").strip()
        if not ident:
            continue
        entry = {}
        if row.get("description", "").strip():
            entry[""] = row["description"].strip()
        for key, value in row.items():
            if key.startswith("description_") and str(value).strip():
                entry[key[len("description_"):]] = str(value).strip()
        if entry:
            table[_weather_key(ident)] = entry
    return table


# ---- loading ----

def _read_folder(folder: Path) -> list[tuple[Path, dict[str, Any]]]:
    out = []
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.json"), key=lambda p: p.name.lower()):
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            log.warning(say(f"游戏配置 {path} 读不了（{error}），跳过", f"Game profile {path} cannot be read "
                            f"({error}); skipped"))
            continue
        if not isinstance(raw, dict) or not re.fullmatch(r"[a-z0-9_-]{1,64}", str(raw.get("id") or "").strip().lower()):
            log.warning(say(f"游戏配置 {path} 不是带 id 的 JSON 对象，跳过",
                            f"Game profile {path} is not a JSON object with an id; skipped"))
            continue
        raw = dict(raw)
        raw["id"] = str(raw["id"]).strip().lower()
        out.append((path, raw))
    return out


def _merge(base: dict[str, Any], top: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in top.items():
        if key in _MERGED_DICTS and isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **copy.deepcopy(value)}
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _resolve(raws: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Follow "extends" chains (cycles and unknown bases are reported and cut)."""
    resolved: dict[str, dict[str, Any]] = {}

    def resolve(ident: str, seen: tuple[str, ...]) -> dict[str, Any]:
        if ident in resolved:
            return resolved[ident]
        raw = raws[ident]
        base_id = str(raw.get("extends") or "").strip().lower()
        data = dict(raw)
        if base_id:
            if base_id in seen or base_id not in raws:
                log.warning(say(f"游戏配置 {ident} 的 extends {base_id} 找不到或绕成了圈，忽略",
                                f"Game profile {ident}: extends {base_id} is unknown or circular; ignored"))
            else:
                data = _merge(resolve(base_id, seen + (ident,)), raw)
        data.pop("extends", None)
        data["id"] = ident
        resolved[ident] = data
        return data

    for ident in raws:
        resolve(ident, ())
    return resolved


_FIELD_NAMES = {f.name for f in fields(GameProfile)} - {"extra", "weather_by_id"}


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _profile(raw: dict[str, Any]) -> GameProfile:
    values: dict[str, Any] = {}
    extra: dict[str, Any] = {}
    for key, value in raw.items():
        (values if key in _FIELD_NAMES else extra)[key] = value
    ident = str(values.get("id"))
    values["name"] = str(values.get("name") or ident)
    values["family"] = str(values.get("family") or ident).strip().lower()
    for key in ("extender", "voice_folder", "default_player_voice", "window_title", "actions", "name_zh",
                "voice_folder_column", "import_folder"):
        if key in values:
            values[key] = str(values[key] or "")
    try:
        values["text_limit"] = max(0, int(values.get("text_limit") or 0))
        values["sample_rate"] = int(values.get("sample_rate") or 22050)
    except (TypeError, ValueError):
        raise ValueError(f"profile {ident}: text_limit and sample_rate must be numbers")
    unit = str(values.get("text_limit_unit") or "chars")
    if unit not in UNITS:
        raise ValueError(f"profile {ident}: text_limit_unit must be one of {UNITS}")
    values["text_limit_unit"] = unit
    delivery = str(values.get("voice_delivery") or "return_audio")
    if delivery not in DELIVERIES:
        raise ValueError(f"profile {ident}: voice_delivery must be one of {DELIVERIES}")
    values["voice_delivery"] = delivery
    for key in ("file_bridge", "lip", "fuz", "vr"):
        if key in values:
            values[key] = _as_bool(values[key])
    values["topic_files"] = {str(k): str(v) for k, v in dict(values.get("topic_files") or {}).items() if v}
    values["world"] = {str(k): str(v) for k, v in dict(values.get("world") or {}).items()}
    values["weather_texts"] = {str(k): [str(t) for t in (v or [])]
                               for k, v in dict(values.get("weather_texts") or {}).items()}
    values["race_names"] = {str(k).replace(" ", "").lower(): {str(lk): str(lv) for lk, lv in dict(v).items()}
                            for k, v in dict(values.get("race_names") or {}).items() if isinstance(v, dict)}
    return GameProfile(**values, extra=extra)


@functools.lru_cache(maxsize=1)
def _bundled_raws() -> tuple[tuple[str, str], ...]:
    """(id, JSON text) of the bundled profiles; cached as text so callers never share mutable state."""
    return tuple((raw["id"], json.dumps(raw, ensure_ascii=False)) for _, raw in _read_folder(BUNDLED_DIR))


def load_profiles(data_dir: str | Path | None = None) -> dict[str, GameProfile]:
    """Every profile: the bundled ones plus <data_dir>/games/*.json."""
    raws: dict[str, dict[str, Any]] = {ident: json.loads(text) for ident, text in _bundled_raws()}
    if data_dir is not None:
        for path, raw in _read_folder(Path(data_dir) / "games"):
            ident = raw["id"]
            if ident in raws and not raw.get("extends"):
                raws[ident] = _merge(raws[ident], raw)
            else:
                raws[ident] = raw
            log.info(say(f"游戏配置：用上了 {path.name}（{ident}）", f"Game profiles: using {path.name} ({ident})"))
    profiles: dict[str, GameProfile] = {}
    for ident, raw in _resolve(raws).items():
        try:
            profiles[ident] = _profile(raw)
        except ValueError as error:
            log.warning(say(f"游戏配置 {ident} 有错（{error}），跳过", f"Game profile {ident} is invalid ({error}); "
                            "skipped"))
    return profiles


_warned: set[str] = set()


def get_profile(ident: str, data_dir: str | Path | None = None) -> GameProfile:
    """The profile with this id; an unknown id gives the generic profile and one warning."""
    profiles = load_profiles(data_dir)
    key = str(ident or "").strip().lower()
    if key in profiles:
        return profiles[key]
    if key not in _warned:
        _warned.add(key)
        log.warning(say(f"没有叫 {ident!r} 的游戏配置，改用通用配置", f"No game profile called {ident!r}; using the "
                        "generic profile"))
    if "generic" in profiles:
        return profiles["generic"]
    return GameProfile(id="generic", name="Other game", family="generic")
