"""Characters in a conversation and the roster that holds them."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

_EDITOR_ID = re.compile(r"<\s*([^\s(<>]+)")
_CJK = re.compile(r"[\u3400-\u9fff]")
_SPLIT = re.compile(r"[\s·・\"“”‘’'()（）]+")
_TRAILING_NUMBER = re.compile(r"^(.*\S)\s+(\d+)$")


def editor_id(text: str | None) -> str:
    """'[VoiceType <FemaleEvenToned (00013ADD)>]' -> 'FemaleEvenToned'; plain text stays as it is."""
    text = str(text or "").strip()
    match = _EDITOR_ID.search(text)
    return match.group(1) if match else text


def race_name(text: str | None) -> str:
    """'[Race <NordRace (00013746)>]' -> 'Nord'; 'NordRaceVampire' -> 'Nord'; other ids stay as they are."""
    ident = editor_id(text)
    short = re.sub(r"race(vampire)?$", "", ident, flags=re.IGNORECASE)
    return short or ident


def form_id(value: Any) -> str:
    """Form id as 8 upper-case hex digits. Accepts signed 32-bit ints (as the game sends them), ints, and hex text."""
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return f"{int(value) & 0xFFFFFFFF:08X}"
    text = str(value).strip()
    if text.lower().startswith("0x"):
        return text[2:].upper().zfill(8) if re.fullmatch(r"0[xX][0-9A-Fa-f]{1,8}", text) else ""
    if re.fullmatch(r"-?\d+", text) and not re.fullmatch(r"[0-9A-Fa-f]{8}", text):
        return f"{int(text) & 0xFFFFFFFF:08X}"
    if re.fullmatch(r"[0-9A-Fa-f]{1,8}", text):
        return text.upper().zfill(8)
    return text.upper()


@dataclass
class Character:
    name: str
    ref_id: str = ""
    base_id: str = ""
    is_player: bool = False
    gender: int = 0
    race: str = ""
    voice_type: str = ""
    relationship_rank: int = 0
    in_combat: bool = False
    is_enemy: bool = False
    equipment: dict[str, Any] = field(default_factory=dict)
    custom_values: dict[str, Any] = field(default_factory=dict)
    bio: str = ""
    is_generic: bool = False
    voice: str = ""
    language: str = ""
    tags: list[str] = field(default_factory=list)
    overrides: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return self.ref_id or f"name:{self.name}"

    @property
    def base_name(self) -> str:
        """The name without the number the game appends to tell same-named actors apart ('Guard 2' -> 'Guard')."""
        match = _TRAILING_NUMBER.match(self.name)
        return match.group(1) if match else self.name


def name_variants(name: str, nicknames: Iterable[str] = ()) -> list[str]:
    """Ways a name may appear: in full, without spaces or dots, its parts, nicknames, and for long Chinese
    transliterations the name without its last character (speech recognition often gets that one wrong)."""
    name = str(name or "").strip()
    if not name:
        return []
    variants = {name, name.replace(" ", ""), name.replace("·", ""), name.replace("・", "")}
    match = _TRAILING_NUMBER.match(name)
    if match:
        variants.add(match.group(1))
    parts = [p for p in _SPLIT.split(name) if p]
    if len(parts) > 1:
        variants.update(p for p in parts if not p.isdigit() and (len(p) >= 2 or not _CJK.match(p)))
    variants.update(n.strip() for n in nicknames if n and n.strip())
    result: list[str] = []
    for v in sorted(variants, key=len, reverse=True):
        v = v.strip()
        if not v or v in result:
            continue
        result.append(v)
        if re.fullmatch(r"[\u3400-\u9fff]{3,}", v) and v[:-1] not in result:
            result.append(v[:-1])
    return result


def mentions(text: str, variant: str) -> bool:
    if re.fullmatch(r"[A-Za-z][A-Za-z' -]*", variant):
        return re.search(rf"\b{re.escape(variant.lower())}\b", text.lower()) is not None
    return variant.lower() in text.lower()


class Roster:
    """The characters in one conversation, in the order they joined."""

    def __init__(self, characters: Iterable[Character] = (), nicknames: dict[str, list[str]] | None = None):
        self._characters: list[Character] = []
        self.nicknames = {str(k): [str(n) for n in (v or [])] for k, v in (nicknames or {}).items()}
        self.last_speaker: Character | None = None
        self.add_or_update(list(characters))

    def __iter__(self):
        return iter(list(self._characters))

    def __len__(self) -> int:
        return len(self._characters)

    @property
    def characters(self) -> list[Character]:
        return list(self._characters)

    @property
    def npcs(self) -> list[Character]:
        return [c for c in self._characters if not c.is_player]

    @property
    def player(self) -> Character | None:
        return next((c for c in self._characters if c.is_player), None)

    @property
    def contains_player(self) -> bool:
        return self.player is not None

    @property
    def multiple_npcs(self) -> bool:
        return len(self.npcs) >= 2

    @property
    def last_added(self) -> Character | None:
        npcs = self.npcs
        return npcs[-1] if npcs else None

    def default_speaker(self) -> Character | None:
        if self.last_speaker is not None and self.last_speaker in self._characters:
            return self.last_speaker
        npcs = self.npcs
        return npcs[0] if npcs else None

    def get(self, key: str) -> Character | None:
        return next((c for c in self._characters if c.key == key or c.ref_id == key), None)

    def add_or_update(self, characters: list[Character]) -> tuple[list[Character], list[Character]]:
        """Add new characters and replace known ones (same ref id, or same name without ids).
        Returns (added, updated)."""
        added, updated = [], []
        for character in characters:
            index = next((i for i, c in enumerate(self._characters) if c.key == character.key), None)
            if index is None:
                self._characters.append(character)
                added.append(character)
            else:
                if self.last_speaker is self._characters[index]:
                    self.last_speaker = character
                self._characters[index] = character
                updated.append(character)
        return added, updated

    def remove(self, character: Character | str) -> Character | None:
        key = character.key if isinstance(character, Character) else character
        found = self.get(key) or self.find(key if isinstance(key, str) else "")
        if found is not None:
            self._characters.remove(found)
            if self.last_speaker is found:
                self.last_speaker = None
        return found

    def keep_only(self, keys: set[str]) -> list[Character]:
        """Remove everyone whose key is not in `keys`; returns who was removed."""
        gone = [c for c in self._characters if c.key not in keys]
        for character in gone:
            self.remove(character)
        return gone

    def variants_for(self, character: Character) -> list[str]:
        nicknames = list(self.nicknames.get(character.name, [])) + list(self.nicknames.get(character.base_name, []))
        return name_variants(character.name, nicknames)

    def speaker_variants(self) -> list[tuple[str, Character]]:
        """(variant, character) for every way a speaker may be written, longest first. Exact names win over parts."""
        pairs: list[tuple[str, Character]] = []
        taken: set[str] = set()
        for character in self._characters:
            for variant in (character.name,):
                if variant.lower() not in taken:
                    taken.add(variant.lower())
                    pairs.append((variant, character))
        for character in self._characters:
            for variant in self.variants_for(character):
                if variant.lower() not in taken:
                    taken.add(variant.lower())
                    pairs.append((variant, character))
        return sorted(pairs, key=lambda p: len(p[0]), reverse=True)

    def find(self, name: str) -> Character | None:
        name = str(name or "").strip()
        if not name:
            return None
        for character in self._characters:
            if character.name == name:
                return character
        lowered = name.lower()
        for variant, character in self.speaker_variants():
            if variant.lower() == lowered:
                return character
        return None

    def named_in(self, text: str, character: Character) -> bool:
        """True if `text` names this character (full name, part of it, or a nickname)."""
        if not text or not text.strip():
            return False
        return any(mentions(text, v) for v in self.variants_for(character))

    def names(self, include_player: bool = True) -> list[str]:
        return [c.name for c in self._characters if include_player or not c.is_player]
