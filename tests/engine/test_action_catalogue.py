"""The action catalogue must match what the game-side scripts understand."""
from __future__ import annotations

import json
import re

from animacy.engine.actions import CATALOGUE, load_catalogue
from animacy.games.bethesda_actions import ALL_IDENTIFIERS, GAME_ACTIONS, SKYRIM_EMOTES

# catalogue parameter -> the argument key the game reads, where the two differ
_SENT_AS = {("mantella_npc_emote", "emote"): "emote_name_id"}
_TRANSFORMED = {"mantella_npc_shareconversation"}  # arguments rewritten by the service before sending


def test_the_file_is_valid_json_with_known_games():
    data = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    assert set(data["games"]) == {"skyrim", "skyrimvr", "fallout4", "fallout4vr"}
    assert len(data["actions"]) == len(load_catalogue())


def test_every_game_action_exists_in_the_game_scripts():
    for action in load_catalogue():
        if action.handled_by == "server":
            continue
        assert action.identifier in ALL_IDENTIFIERS, action.identifier


def test_parameter_names_match_the_papyrus_argument_keys():
    for action in load_catalogue():
        if action.handled_by == "server" or action.identifier in _TRANSFORMED:
            continue
        keys = GAME_ACTIONS.get(action.identifier)
        if keys is None:
            assert not action.parameters, action.identifier
            continue
        for name in action.parameters:
            assert _SENT_AS.get((action.identifier, name), name) in keys, (action.identifier, name)


def test_tool_names_are_unique_snake_case_and_descriptions_are_short():
    actions = load_catalogue()
    names = [a.tool_name for a in actions]
    assert len(names) == len(set(names))
    for action in actions:
        assert re.fullmatch(r"[a-z][a-z0-9_]{2,40}", action.tool_name), action.tool_name
        assert action.description and len(action.description) <= 160, action.identifier
        assert "\u2014" not in action.description and "\u2014" not in action.label_zh
        assert action.label_zh and action.label_en


def test_parameter_types_and_scopes_are_known():
    for action in load_catalogue():
        for name, spec in action.parameters.items():
            assert spec.get("type") in {"names", "name", "text", "bool", "int", "emote"}, (action.identifier, name)
            if spec["type"] in ("names", "name"):
                assert spec.get("scope", "nearby") in {"conversation", "conversation_npcs", "nearby",
                                                       "nearby_only", "named_nearby"}, (action.identifier, name)


def test_actions_that_need_a_request_can_be_requested():
    for action in load_catalogue():
        if action.needs_player_request:
            assert action.patterns("zh") and action.patterns("en"), action.identifier


def test_fast_actions_say_what_was_done_in_both_languages():
    for action in load_catalogue():
        if action.fast:
            assert action.done_zh and action.done_en, action.identifier
            assert set(action.fast) == {"zh", "en"}, action.identifier


def test_emotes_have_both_labels():
    for key, (form_id, zh, en) in SKYRIM_EMOTES.items():
        assert form_id > 0 and zh and en and re.fullmatch(r"[a-z_]+", key)
