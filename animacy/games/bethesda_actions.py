"""Action identifiers and argument keys understood by the Mantella game-side scripts (Skyrim / Fallout 4).

These are interoperability facts read from Scripts/Source/MantellaConstants.psc and the
MantellaAdvancedAction_*.psc handlers (each reads its arguments from a dictionary with these keys). An action sent
with an "arguments" dictionary goes to MantellaConversation_Advanced_Action_<identifier>; without one it goes to
MantellaConversation_Action_<identifier> and acts on the speaker.
"""
from __future__ import annotations

SYSTEM_ACTIONS = ("mantella_reload_conversation", "mantella_end_conversation", "mantella_remove_character")

# identifier -> {argument key: Papyrus getter type}; None means the game handles only the legacy form (no arguments)
GAME_ACTIONS: dict[str, dict[str, str] | None] = {
    "mantella_npc_offended": {"source": "stringarray", "target": "string"},
    "mantella_npc_forgiven": {"source": "stringarray"},
    "mantella_npc_follow": {"source": "stringarray"},
    "mantella_npc_unfollow": {"source": "stringarray"},
    "mantella_npc_inventory": {"source": "string"},
    "mantella_npc_barter": {"source": "string"},
    "mantella_npc_brawl": {"source": "stringarray"},
    "mantella_npc_moveto": {"source": "stringarray", "target": "string"},
    "mantella_npc_travelto": {"source": "stringarray", "location": "string", "leave_now": "bool"},
    "mantella_npc_leadto": {"source": "string", "target": "string", "location": "string"},
    "mantella_npc_canceltravel": None,
    "mantella_npc_teleport": {"source": "stringarray", "target": "string"},
    "mantella_npc_wait": {"source": "stringarray"},
    "mantella_npc_loot": {"source": "stringarray"},
    "mantella_npc_collectingredients": {"source": "stringarray"},
    "mantella_npc_castspell": {"source": "string", "target": "string", "spellName": "string"},
    "mantella_npc_givedirections": {"location": "string"},
    "mantella_npc_addtoconversation": {"source": "stringarray"},
    "mantella_npc_shareconversation": {"debug_message": "string", "recipient_succeeded": "bool"},
    "mantella_npc_reportcrime": {"crime_gold": "int"},
    "mantella_npc_absolvecrime": {"crime_gold": "int"},
    "mantella_npc_emote": {"source": "stringarray", "emote_name_id": "int"},
    "mantella_npc_flee": {"source": "stringarray", "target": "string"},
}

ALL_IDENTIFIERS = set(GAME_ACTIONS) | set(SYSTEM_ACTIONS)

# Skyrim.esm idle forms usable by the emote action (form ids are game facts; names and labels are Animacy's own)
SKYRIM_EMOTES: dict[str, tuple[int, str, str]] = {
    "wave": (0x0003EA32, "挥手", "wave"),
    "laugh": (0x00075C5F, "大笑", "laugh"),
    "applaud": (0x000D8730, "鼓掌", "applaud"),
    "bow": (0x000D8734, "鞠躬", "bow"),
    "point": (0x000B8F1F, "指向远处", "point into the distance"),
    "come_this_way": (0x000F6CCF, "招手示意跟上", "beckon to follow"),
    "cross_arms": (0x000FF7F4, "抱起双臂", "cross arms"),
    "look_far": (0x00075C62, "眺望远处", "look into the distance"),
    "get_attention": (0x0006FF15, "招呼对方注意", "call for attention"),
    "surrender": (0x00105D47, "举手投降", "surrender"),
    "pray": (0x0006F300, "祈祷", "pray"),
    "stand_to_attention": (0x000B240B, "立正", "stand to attention"),
    "wipe_brow": (0x000977EC, "擦汗", "wipe the brow"),
    "warm_hands": (0x0002E52A, "搓手取暖", "warm the hands"),
    "dance": (0x000F7C8A, "跳舞", "dance"),
}
