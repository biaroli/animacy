"""Build Animacy.esp, the small light plugin the game client works with.

It adds three dialogue choices and a power and a spell named Converse. The plugin carries no scripts: Animacy.dll
watches for the choices and the spell in the game and does the rest.

    python build_plugin.py --language zh --out ../data/zh/Animacy.esp
"""
from __future__ import annotations

import argparse
from pathlib import Path

if __package__:
    from .plugin_file import (condition, f32, group, i32, record, sub, u8, u16, u32, zstring)
else:
    from plugin_file import (condition, f32, group, i32, record, sub, u8, u16, u32, zstring)

LIGHT = 0x00000200
SELF = 0x01000000  # one master (Skyrim.esm), so this file's own records use index 01

# Form ids inside Animacy.esp. Animacy.dll looks these up by the same numbers; keep them stable.
ACTIVE_GLOBAL = SELF | 0x800
PARTICIPANT_FACTION = SELF | 0x801
DIALOGUE_QUEST = SELF | 0x802
EFFECT = SELF | 0x803
POWER = SELF | 0x804
SPELL = SELF | 0x805
TOPICS = {  # name: (branch, topic, info)
    "start": (SELF | 0x810, SELF | 0x811, SELF | 0x812),
    "join": (SELF | 0x813, SELF | 0x814, SELF | 0x815),
    "leave": (SELF | 0x816, SELF | 0x817, SELF | 0x818),
}
NEXT_OBJECT = 0x820

# Skyrim.esm facts
OF_COURSE = 0x000DBA22      # shared reply "Of course.", voiced for every voice type
EITHER_HAND = 0x00013F44
VOICE_SLOT = 0x00025BEE
GET_IN_FACTION = 71
GET_GLOBAL_VALUE = 74

TEXT = {
    "zh": {
        "start": "我想和你聊聊。",
        "join": "一起聊聊吧。",
        "leave": "先聊到这儿。",
        "power": "交谈",
        "spell": "交谈术",
        "effect": "交谈",
        "describe": "和目标说话。对已经在谈话里的人施放，让他离开谈话。",
        "faction": "Animacy 谈话中",
    },
    "en": {
        "start": "I'd like to talk with you.",
        "join": "Join our conversation.",
        "leave": "Let's talk later.",
        "power": "Converse",
        "spell": "Converse Spell",
        "effect": "Converse",
        "describe": "Talk with the target. Cast it on someone already in the conversation to let them leave.",
        "faction": "Animacy conversation",
    },
}


def header(record_count: int, language: str) -> bytes:
    description = "Animacy: 和 NPC 自由交谈" if language == "zh" else "Animacy: free conversation with NPCs"
    return record("TES4", 0, [
        sub("HEDR", f32(1.7) + u32(record_count) + u32(NEXT_OBJECT)),
        sub("CNAM", zstring("Animacy")),
        sub("SNAM", zstring(description)),
        sub("MAST", zstring("Skyrim.esm")),
        sub("DATA", bytes(8)),
    ], flags=LIGHT)


def active_global() -> bytes:
    return record("GLOB", ACTIVE_GLOBAL, [sub("EDID", zstring("AnimacyConversationActive")),
                                          sub("FNAM", b"s"), sub("FLTV", f32(0.0))])


def participant_faction(text: dict) -> bytes:
    return record("FACT", PARTICIPANT_FACTION, [sub("EDID", zstring("AnimacyParticipantFaction")),
                                                sub("FULL", zstring(text["faction"])), sub("DATA", u32(0))])


def dialogue_quest() -> bytes:
    # flags 0x0011: start game enabled, allow repeated stages; priority 0; type 6 (miscellaneous)
    dnam = u16(0x0011) + u8(0) + u8(0xFF) + u32(0) + u32(6)
    return record("QUST", DIALOGUE_QUEST, [sub("EDID", zstring("AnimacyDialogue")), sub("DNAM", dnam),
                                           sub("NEXT", b""), sub("ANAM", u32(0))])


def effect(text: dict) -> bytes:
    import struct
    flags = 0x00000200 | 0x00000400 | 0x00000800 | 0x00008000 | 0x04000000  # no duration/magnitude/area, hidden, painless
    data = struct.pack(
        "<IfIiiHHIfIIIIffffIiIIIIiIIIfIfIIIIIIIff",
        flags, 0.0, 0, -1, -1, 0, 0, 0, 0.0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0,
        1, -1, 0, 0,          # archetype Script, no actor value, no projectile or explosion
        1, 3, -1,             # fire and forget, delivered to the actor under the crosshair
        0, 0, 0, 0.0, 0, 1.0, 0, 0, 0, 0, 0, 0,
        1, 0.0, 0.0)          # normal casting sound level
    return record("MGEF", EFFECT, [sub("EDID", zstring("AnimacyConverseEffect")), sub("FULL", zstring(text["effect"])),
                                   sub("DATA", data), sub("SNDD", b""), sub("DNAM", zstring(text["describe"]))])


def spell(form_id: int, editor_id: str, name: str, spell_type: int, slot: int) -> bytes:
    spit = u32(0) + u32(0x1) + u32(spell_type) + f32(0.0) + u32(1) + u32(3) + f32(0.0) + f32(0.0) + u32(0)
    return record("SPEL", form_id, [
        sub("EDID", zstring(editor_id)), sub("OBND", bytes(12)), sub("FULL", zstring(name)),
        sub("ETYP", u32(slot)), sub("DESC", zstring("")), sub("SPIT", spit),
        sub("EFID", u32(EFFECT)), sub("EFIT", f32(0.0) + u32(0) + u32(0)),
    ])


def choice_conditions(name: str) -> list[bytes]:
    active = condition(GET_GLOBAL_VALUE, 1.0 if name != "start" else 0.0, ACTIVE_GLOBAL)
    if name == "start":
        return [active]
    in_talk = condition(GET_IN_FACTION, 1.0 if name == "leave" else 0.0, PARTICIPANT_FACTION)
    return [active, in_talk]


def branch(name: str) -> bytes:
    branch_id, topic_id, _ = TOPICS[name]
    return record("DLBR", branch_id, [
        sub("EDID", zstring(f"AnimacyBranch{name.title()}")), sub("QNAM", u32(DIALOGUE_QUEST)),
        sub("TNAM", u32(0)), sub("DNAM", u32(1)), sub("SNAM", u32(topic_id)),  # top-level player branch
    ])


def topic(name: str, text: dict) -> bytes:
    branch_id, topic_id, info_id = TOPICS[name]
    dial = record("DIAL", topic_id, [
        sub("EDID", zstring(f"AnimacyTopic{name.title()}")), sub("FULL", zstring(text[name])),
        sub("PNAM", f32(50.0)), sub("BNAM", u32(branch_id)), sub("QNAM", u32(DIALOGUE_QUEST)),
        sub("DATA", u8(0) + u8(0) + u16(0)), sub("SNAM", b"CUST"), sub("TIFC", u32(1)),
    ])
    # Goodbye (0x0001) closes the menu after the reply; force subtitle (0x0200). The reply is the shared,
    # already voiced "Of course." from Skyrim.esm, so every NPC answers in their own voice and language.
    info = record("INFO", info_id, [
        sub("ENAM", u16(0x0201) + u16(0)), sub("PNAM", u32(0)), sub("CNAM", u8(0)), sub("DNAM", u32(OF_COURSE)),
        *choice_conditions(name),
    ])
    return dial + group(topic_id, 7, info)


def build(language: str) -> bytes:
    text = TEXT[language]
    names = ("start", "join", "leave")
    groups = [
        group(b"GLOB", 0, active_global()),
        group(b"FACT", 0, participant_faction(text)),
        group(b"MGEF", 0, effect(text)),
        group(b"SPEL", 0, spell(POWER, "AnimacyConversePower", text["power"], 3, VOICE_SLOT)
              + spell(SPELL, "AnimacyConverseSpell", text["spell"], 0, EITHER_HAND)),
        group(b"DIAL", 0, b"".join(topic(name, text) for name in names)),
        group(b"QUST", 0, dialogue_quest()),
        group(b"DLBR", 0, b"".join(branch(name) for name in names)),
    ]
    count = 1 + 1 + 1 + 2 + 3 * 2 + 1 + 3 + len(groups) + 3  # records plus top groups plus topic groups
    return header(count, language) + b"".join(groups)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--language", choices=sorted(TEXT), default="zh")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(build(args.language))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
