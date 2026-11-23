"""Validation and conversion at the boundary between clients and the engine."""
from __future__ import annotations

import math
from typing import Any

from animacy.engine.characters import Character, editor_id, form_id
from animacy.engine.context import NearbyActor
from animacy.games.character_db import CharacterDB


def object_value(value: Any, field: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def list_value(value: Any, field: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")
    return value


def number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Expected a finite number")
    return result


def flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "on", "1")
    return bool(value)


def _audible(row: dict, hearing_distance: float | None) -> bool:
    distance = number(row.get("distance"))
    return not (
        row.get("can_speak") is not None and not flag(row["can_speak"])
        or flag(row.get("is_animal")) or flag(row.get("is_mannequin"))
        or row.get("same_cell") is not None and not flag(row["same_cell"])
        or row.get("same_floor") is not None and not flag(row["same_floor"])
        or hearing_distance is not None and distance is not None and distance > hearing_distance
    )


def actors(value: Any, db: CharacterDB, language: str, *, dropped: list[str] | None = None) -> list[Character]:
    """Characters from actor rows. With a `dropped` list, a row that cannot be used (no name, wrong types) is
    skipped and its reason appended there; without one the first bad row raises ValueError."""
    characters = []
    for row in list_value(value, "actors"):
        try:
            character = _actor(row, db, language)
        except (ValueError, TypeError, OverflowError) as error:
            if dropped is None:
                raise
            dropped.append(str(error))
            continue
        if character is not None:
            characters.append(character)
    return characters


def _actor(row: Any, db: CharacterDB, language: str) -> Character | None:
    row = object_value(row, "actor")
    name = str(row.get("name") or "").strip()
    if not name:
        raise ValueError("Each actor must have a name")
    player = flag(row.get("is_player"))
    if not player and not _audible(row, number(db.profile.extra.get("hearing_distance"))):
        return None
    custom = object_value(row.get("custom_values") or {}, "actor custom_values").copy()
    character = Character(
        name=name, ref_id=form_id(row.get("ref_id")), base_id=form_id(row.get("base_id")), is_player=player,
        gender=int(number(row.get("gender")) or 0), race=str(row.get("race") or ""),
        voice_type=editor_id(row.get("voice_type")), relationship_rank=int(number(row.get("relationship_rank")) or 0),
        in_combat=flag(row.get("in_combat")), is_enemy=flag(row.get("is_enemy")),
        equipment=object_value(row.get("equipment") or {}, "actor equipment"), custom_values=custom,
        bio=str(row.get("bio") or ""), voice=str(row.get("voice") or custom.get("pc_voicemodel") or ""),
        language=str(row.get("language") or ""),
        tags=[str(v) for v in list_value(row.get("tags") or [], "actor tags")],
        overrides=object_value(row.get("overrides") or {}, "actor overrides"),
    )
    return db.enrich(character, language)


def context_values(value: Any, db: CharacterDB, language: str) -> dict:
    data = object_value(value, "context")
    out = {key: str(data[key] or "") for key in ("location", "weather", "scene_id") if key in data}
    for key in ("hour", "game_days"):
        if key in data:
            parsed = number(data[key])
            out[key] = int(parsed) if parsed is not None and key == "hour" else parsed
    if "weather_classification" in data or "weather_id" in data:
        out["weather"] = db.profile.weather_text(data.get("weather_classification"), language, data.get("weather_id"))
    for key in ("custom", "flags"):
        if key in data:
            out[key] = object_value(data[key] or {}, key)
    if "nearby" in data:
        out["nearby"] = []
        for entry in list_value(data["nearby"] or [], "nearby"):
            if isinstance(entry, str):
                out["nearby"].append(NearbyActor(entry))
            elif isinstance(entry, dict) and entry.get("name") and _audible(
                    entry, number(db.profile.extra.get("hearing_distance"))):
                out["nearby"].append(NearbyActor(str(entry["name"]), number(entry.get("distance"))))
    if "events" in data:
        out["events"] = events(data["events"])
    return out


def events(value: Any) -> list[str | dict]:
    validated: list[str | dict] = []
    for item in list_value(value or [], "events"):
        if isinstance(item, str):
            validated.append(item)
        else:
            event = object_value(item, "event")
            if not isinstance(event.get("text"), str):
                raise ValueError("An event must have a text field")
            validated.append({"text": event["text"], "key": str(event.get("key") or ""),
                              "context_only": flag(event.get("context_only"))})
    return validated
