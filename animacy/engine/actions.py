"""NPC actions: what the model may ask the game to do, and the checks before anything reaches the game.

Three ways an action comes about:
- fast command: the player's line contains a frequent command ("传送过来", "跟上", "在这等", "停手"...). The action
  goes to the game at once, before the model answers, and the model is told it already happened. In the user's
  In earlier playtest logs these took 3 to 20 s and about a third of teleport requests were never carried out.
- tool call: the model calls a tool (OpenAI tool calling). Tool definitions do not change between turns, so
  providers that cache the prompt prefix keep hitting the cache.
- keyword: endpoints without tool support write "跟随：" at the start of a line.

Every action from the model goes through the intent guard:
- turns where the player said nothing (group chat, greetings) carry no actions except gestures;
- actions marked needs_player_request (stop following, wait, travel, teleport...) need words of the player that
  ask for them, unless the user allowed the NPC to start them;
- one intent gives one action: follow / stop following / wait for the same NPC collapse to the one the player asked
  for (the 05:49 log: "看家" produced both unfollow and wait);
- an action the fast path already sent is not sent twice; names are resolved through names, parts and nicknames;
  unknown names are dropped.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from animacy.core.log import say
from animacy.core.settings import Setting, register
from animacy.engine.characters import Character, mentions, name_variants
from animacy.engine.parser import ActionKeyword
from animacy.engine.pipeline import ActionItem
from animacy.games.bethesda_actions import GAME_ACTIONS, SKYRIM_EMOTES
from animacy.llm.client import ToolCall

log = logging.getLogger("animacy.actions")
CATALOGUE = Path(__file__).resolve().parents[1] / "data" / "actions" / "bethesda.json"
_NEGATION = re.compile(r"(?:(?:别|不|不用|不要|没|甭|莫)(?:再|急着|马上|跟着|跟)?\s*|"
                       r"(?:don't|don’t|do not|never|no need to)\s+(?:ever\s+)?)$", re.IGNORECASE)
_QUOTED = re.compile(r"""“[^”]*(?:”|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|"[^"]*(?:"|$)|(?<!\w)'[^']+'(?!\w)""")
_POLITE_PREFIX = re.compile(r"^(?:如果(?:你)?方便(?:的话)?|if you (?:don't|don’t|do not) mind)\s*[,，]\s*", re.I)
_MENTION_ONLY = re.compile(r"如果|假如|假设|要是|为什么|为何|(?:他说|她说|我刚才说过)|"
                           r"\b(?:what if|if (?:i|you|we)|why (?:did|do|are|would)|(?:he|she|they) said)\b", re.I)
_ALL_WORDS = re.compile(r"你们|你俩|你们俩|大家|都|一起|全体|everyone|all of you|you two|both of you|guys", re.I)
_WAIT_RETURN_PREFIX = re.compile(r"等我[ \t]*(?:[，,][ \t]*)?$")

register(
    Setting("actions_mode", "choice", "auto", "actions", "动作调用方式", "How actions are called",
            "auto：用工具调用，服务不支持时自动改用动作词；tools：只用工具调用；keywords：只用动作词（例如「跟随：」）；"
            "off：不做动作。",
            "auto: tool calling, switching to keywords when the service rejects tools; tools: tool calling only; "
            "keywords: line prefixes such as \"Follow:\" only; off: no actions.",
            choices=("auto", "tools", "keywords", "off")),
    Setting("actions_fast_commands", "bool", True, "actions", "常用指令立刻执行", "Run common commands at once",
            "你说「传送过来」「跟上」「在这等」「停手」这类话时，不等模型回答，动作马上发给游戏，NPC 再开口说话。",
            "When you say things like \"teleport to me\", \"follow me\", \"wait here\" or \"stop fighting\", the "
            "action goes to the game at once, before the NPC answers."),
    Setting("actions_enabled", "json", {}, "actions", "单个动作开关", "Per-action switches",
            "JSON 对象：{\"动作标识\": true 或 false}，覆盖动作表里的默认开关。",
            "JSON object {\"action identifier\": true or false} overriding the catalogue defaults.", advanced=True),
    Setting("actions_npc_may_start", "list", [], "actions", "NPC 可以自己发起的动作", "Actions NPCs may start",
            "这些动作平时要你开口要求才会做（例如不再跟随、原地等待、传送）。列在这里的，NPC 可以自己决定。",
            "Actions that normally need you to ask for them (stop following, wait, teleport...). Listed ones may "
            "be started by the NPC.", advanced=True),
    Setting("actions_repeat_turns", "int", 2, "actions", "同一动作隔几轮才能再做", "Turns before an action repeats",
            "NPC 在这么多轮之内对同一个人重复同一个动作（你没再要求）时不执行。",
            "When an NPC repeats the same action on the same people within this many turns without you asking "
            "again, it is not carried out.", minimum=0, maximum=20, advanced=True),
)


@dataclass
class ActionDef:
    identifier: str
    tool_name: str
    label_zh: str
    label_en: str
    description: str
    parameters: dict[str, dict]
    games: list[str]
    modes: list[str]
    keywords: dict[str, list[str]] = field(default_factory=dict)
    request_patterns: dict[str, list[str]] = field(default_factory=dict)
    fast: dict[str, list[str]] = field(default_factory=dict)
    done_zh: str = ""
    done_en: str = ""
    group: str = ""
    needs_player_request: bool = False
    requires_response: bool = False
    allow_repeat: bool = False
    allow_without_player: bool = False
    legacy: bool = False
    handled_by: str = "game"
    transform: str = ""
    enabled: bool = True

    @classmethod
    def from_json(cls, raw: dict) -> "ActionDef":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def patterns(self, language: str | None = None) -> list[str]:
        out = []
        for source in (self.request_patterns, self.fast):
            for lang, items in source.items():
                if language is None or lang == language:
                    out.extend(items)
        return out


def load_catalogue(path: Path = CATALOGUE) -> list[ActionDef]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [ActionDef.from_json(a) for a in data["actions"]]


def phrase_spans(text: str, phrase: str) -> list[tuple[int, int]]:
    """Where `phrase` occurs in `text` without a negation right before it ("别跟上" does not ask to follow)."""
    lowered, needle = text.lower(), phrase.lower()
    if not needle:
        return []
    if re.fullmatch(r"[a-z][a-z' ]*", needle):
        found = [(m.start(), m.end()) for m in re.finditer(rf"\b{re.escape(needle)}\b", lowered)]
    elif needle == "等我回来":
        found = [(m.start(), m.end()) for m in re.finditer(r"等我[ \t]*(?:[，,][ \t]*)?回来", lowered)]
    else:
        found = [(m.start(), m.end()) for m in re.finditer(re.escape(needle), lowered)]
    if needle == "回来":
        found = [(s, e) for s, e in found if not _WAIT_RETURN_PREFIX.search(lowered[:s])]
    return [(s, e) for s, e in found if not _NEGATION.search(lowered[max(0, s - 32):s])]


def phrase_in(text: str, phrase: str) -> bool:
    return bool(phrase_spans(text, phrase))


def command_clauses(text: str) -> list[str]:
    """Keep direct requests, including polite questions. Examples and reported speech stay in dialogue."""
    unquoted = _QUOTED.sub(" ", text)
    parts = (_POLITE_PREFIX.sub("", part.strip()) for part in re.split(r"[。！？!?；;\n]|\.(?=\s|$)", unquoted))
    return [part for part in parts if part and not _MENTION_ONLY.search(part)]


def action_sources(payload: dict) -> set[str]:
    names = payload.get("arguments", {}).get("source") or []
    return {names} if isinstance(names, str) else set(names)


def longest_matches(text: str, candidates: list[tuple[Any, list[str]]]) -> list[Any]:
    """Items whose phrases occur in `text`, where a phrase inside a longer matched phrase does not count
    ("传送过来" asks to teleport, not also to walk over because it contains "过来")."""
    spans = []
    for item, phrases in candidates:
        for phrase in phrases:
            for start, end in phrase_spans(text, phrase):
                spans.append((end - start, start, end, item))
    spans.sort(key=lambda s: (-s[0], s[1]))
    taken: list[tuple[int, int]] = []
    found: list[Any] = []
    for _, start, end, item in spans:
        if any(start < e and s < end for s, e in taken):
            continue
        taken.append((start, end))
        if item not in found:
            found.append(item)
    return found


@dataclass
class TurnActions:
    """What happened with actions in one turn, for the guard and for the status page."""
    gen: int
    sent: list[dict] = field(default_factory=list)
    fast: list[dict] = field(default_factory=list)   # sent before the model answered (already in the game)
    dropped: list[tuple[str, str]] = field(default_factory=list)


class ActionEngine:
    def __init__(self, settings: Any, game: str = "skyrim", catalogue: list[ActionDef] | None = None):
        self.settings = settings
        self.game = game
        self.catalogue = catalogue if catalogue is not None else load_catalogue()
        self.by_id = {a.identifier: a for a in self.catalogue}
        self.by_tool = {a.tool_name: a for a in self.catalogue}
        self.keyword_endpoints: set[str] = set()   # endpoints that rejected tools (auto mode)
        self.turns: dict[str, TurnActions] = {}    # conversation id -> current turn
        self.history: dict[str, list[TurnActions]] = {}  # conversation id -> earlier turns, newest last

    # ---- which actions are offered ----

    def mode(self, endpoint: str = "") -> str:
        mode = self.settings["actions_mode"]
        if mode == "auto":
            return "keywords" if endpoint in self.keyword_endpoints else "tools"
        return mode

    def available(self, conv: Any) -> list[ActionDef]:
        overrides = self.settings["actions_enabled"] or {}
        kind = conv.kind
        allowed = getattr(conv, "client_actions", None)
        out = []
        for action in self.catalogue:
            if not overrides.get(action.identifier, action.enabled):
                continue
            if self.game not in action.games or kind not in action.modes:
                continue
            if allowed is not None and action.handled_by == "game" and not {action.tool_name, action.identifier} & allowed:
                continue
            out.append(action)
        return sorted(out, key=lambda a: a.tool_name)

    def _endpoint(self) -> str:
        return str(self.settings["llm_api_url"]).rstrip("/").lower()

    def tools(self, conv: Any) -> list[dict] | None:
        if self.mode(self._endpoint()) != "tools":
            return None
        tools = [self._tool(a) for a in self.available(conv)]
        return tools or None

    def keywords(self, conv: Any) -> dict[str, str] | None:
        if self.mode(self._endpoint()) not in ("keywords",):
            return None
        return self.keyword_map(conv)

    def keyword_map(self, conv: Any) -> dict[str, str]:
        out = {}
        for action in self.available(conv):
            for words in action.keywords.values():
                for word in words:
                    out[word] = action.identifier
        return out

    def blocked_terms(self, conv: Any) -> list[str]:
        terms = []
        for action in self.catalogue:
            terms += [action.tool_name, action.identifier]
        return terms

    def action_names(self, conv: Any) -> dict[str, str]:
        """Every way the model may name an available action in text (tool name, identifier, labels, keywords),
        for tool calls written as text. Empty when actions are off."""
        if self.mode(self._endpoint()) == "off":
            return {}
        out: dict[str, str] = {}
        for action in self.available(conv):
            names = [action.tool_name, action.identifier, action.label_zh, action.label_en]
            names += [w for words in action.keywords.values() for w in words]
            for name in names:
                if name and len(name.strip()) >= 2:
                    out[name.strip().lower()] = action.identifier
        return out

    def prompt_text(self, conv: Any) -> str:
        """The actions section of the system prompt. It names no one, so it stays the same across conversations
        and providers can cache it."""
        zh = conv.language == "zh"
        mode = self.mode(self._endpoint())
        if mode == "off" or not self.available(conv):
            return ""
        if mode == "tools":
            if zh:
                return ("# 动作\n"
                        "- 角色需要做动作时，调用对应的工具，同一次回答里照常说话。\n"
                        "- 只在玩家开口要求、或者局面明显需要时调用。玩家没说话的轮次不调用。\n"
                        "- <game> 里写着已经照做的动作已经完成，不要再调用一次。")
            return ("# Actions\n"
                    "- When a character should act, call the matching tool and still speak in the same reply.\n"
                    "- Call one only when the player asks for it or the situation clearly needs it, never on a turn "
                    "where the player said nothing.\n"
                    "- Actions that <game> lists as done are finished. Do not call them again.")
        return self.keyword_instructions(conv)

    def keyword_instructions(self, conv: Any) -> str:
        zh = conv.language == "zh"
        lines = []
        example = ""
        for action in self.available(conv):
            words = action.keywords.get("zh" if zh else "en") or []
            if words:
                example = example or words[0]
                label = action.label_zh if zh else action.label_en
                lines.append(f"- {words[0]}：{label}" if zh else f"- {words[0]}: {label}")
        if not lines:
            return ""
        if zh:
            return ("# 动作\n角色需要做动作时，在那句台词开头写动作词和冒号，多人对话时写在名字后面。例如：\n"
                    f"{example}：好，走吧。\n只在玩家开口要求、或者局面明显需要时使用。可用的动作词：\n" + "\n".join(lines))
        return ("# Actions\nWhen a character should act, start that line with the action word and a colon, after the "
                f"speaker's name in group talk. For example:\n{example}: Fine, let's go.\nUse one only when the player "
                "asks for it or the situation clearly needs it. Action words:\n" + "\n".join(lines))

    def _tool(self, action: ActionDef) -> dict:
        props: dict[str, dict] = {}
        required = []
        for name, spec in action.parameters.items():
            kind = spec.get("type")
            if kind == "names":
                schema = {"type": "array", "items": {"type": "string"},
                          "description": "In-game names of the characters who do this"}
            elif kind == "name":
                schema = {"type": "string", "description": "In-game name" + (
                    "; the player's name for the player" if spec.get("default") == "player" else "")}
            elif kind == "text":
                schema = {"type": "string"}
            elif kind == "bool":
                schema = {"type": "boolean"}
            elif kind == "int":
                schema = {"type": "integer", "minimum": 0}
            elif kind == "emote":
                schema = {"type": "string", "enum": sorted(SKYRIM_EMOTES)}
            else:
                schema = {"type": "string"}
            props[name] = schema
            if spec.get("required") and "default" not in spec:
                required.append(name)
        parameters: dict[str, Any] = {"type": "object", "properties": props}
        if required:
            parameters["required"] = required
        return {"type": "function", "function": {"name": action.tool_name, "description": action.description,
                                                 "parameters": parameters}}

    # ---- the guard ----

    def _turn(self, conv: Any, gen: int) -> TurnActions:
        turn = self.turns.get(conv.id)
        if turn is None or turn.gen != gen:
            if turn is not None and turn.sent:
                past = self.history.setdefault(conv.id, [])
                past.append(turn)
                del past[:-10]
            turn = TurnActions(gen)
            self.turns[conv.id] = turn
        return turn

    def _done_recently(self, conv: Any, payload: dict, gen: int) -> bool:
        window = self.settings["actions_repeat_turns"]
        if window <= 0:
            return False
        sources = action_sources(payload)
        for past in self.history.get(conv.id, []):
            if gen - past.gen > window:
                continue
            for sent in past.sent:
                if sent["identifier"] != payload["identifier"]:
                    continue
                before = action_sources(sent)
                if not sources or not before or sources & before:
                    return True
        return False

    def requested(self, action: ActionDef, text: str) -> bool:
        return any(phrase_in(clause, p) for clause in command_clauses(text) for p in action.patterns())

    def _drop(self, turn: TurnActions, action: ActionDef, reason_zh: str, reason_en: str) -> None:
        turn.dropped.append((action.identifier, reason_en))
        log.info(say(f"动作：没有执行「{action.label_zh}」，{reason_zh}", f"Action: not doing \"{action.label_en}\", "
                     f"{reason_en}"))

    def _targets_from_text(self, conv: Any, command: str, previous: str) -> list[Character]:
        npcs = conv.roster.npcs
        named = [c for c in npcs if conv.roster.named_in(command, c)]
        if named:
            return named
        if len(npcs) == 1 or _ALL_WORDS.search(command):
            return npcs
        if previous:
            address = [c for c in npcs if conv.roster.named_in(previous, c)]
            if address:
                return address
            if _ALL_WORDS.search(previous):
                return npcs
        speaker = conv.roster.default_speaker()
        return [speaker] if speaker is not None else npcs[:1]

    def _forced(self, conv: Any, text: str) -> ActionDef | None:
        """A player line that is nothing but an action word ("跟随", "Follow") forces that action."""
        plain = re.sub(r"[\s，。！？、,.!?;；:：~～…]+", "", text or "").lower()
        if not plain:
            return None
        for action in self.available(conv):
            if action.handled_by == "server":
                continue
            words = [w for items in action.keywords.values() for w in items]
            if any(plain == re.sub(r"\s+", "", w).lower() for w in words):
                return action
        return None

    def immediate(self, conv: Any, gen: int) -> list[ActionItem]:
        """Fast commands found in the player's line, sent before the model answers. The model learns about them
        from a note added to the player's message."""
        if not self.settings["actions_fast_commands"] or self.mode(self._endpoint()) == "off":
            return []
        text = conv.turn_player_text()
        if not text:
            return []
        turn = self._turn(conv, gen)
        candidates = [(a, [p for items in a.fast.values() for p in items]) for a in self.available(conv)]
        found: list[tuple[ActionDef, list[Character]]] = []
        previous = ""
        clauses = []
        aliases = tuple(v.casefold() for v, npc in conv.roster.speaker_variants() if not npc.is_player)
        for sentence in command_clauses(text):
            current = ""
            for phrase in re.split(r"(?<=[，,])", sentence):
                # A newly addressed character starts a second order; keep lists of recipients together.
                if (current and phrase.lstrip().casefold().startswith(aliases)
                        and longest_matches(current, candidates)):
                    clauses.append(current)
                    current = ""
                current += phrase
            clauses.append(current)
        for clause in clauses:
            forced = self._forced(conv, clause)
            matched = [forced] if forced else longest_matches(clause, candidates)
            groups_taken: set[str] = set()
            for action in matched:
                if action.group and action.group in groups_taken:
                    continue
                targets = self._targets_from_text(conv, clause, previous)
                if not targets:
                    continue
                # "Piper wait. Nick follow." has two recipients. A correction for Piper replaces only her order.
                names = {npc.name for npc in targets}
                for prior, recipients in found:
                    if prior == action or (action.group and prior.group == action.group):
                        recipients[:] = [npc for npc in recipients if npc.name not in names]
                found.append((action, list(targets)))
                groups_taken.add(action.group)
            previous = clause
        items = []
        notes = []
        player = conv._player_name()
        for action, targets in found:
            if not targets:
                continue
            arguments = self._fill_arguments(conv, action, {"source": [c.name for c in targets]}, targets[0])
            if arguments is None:
                continue
            payload = self._payload(action, arguments)
            if getattr(conv, "action_already_dispatched", lambda _: False)(payload):
                continue
            turn.sent.append(payload)
            turn.fast.append(payload)
            items.append(ActionItem([payload], gen, action.requires_response, targets[0]))
            names = "、".join(c.name for c in targets) if conv.language == "zh" else ", ".join(c.name for c in targets)
            done = (action.done_zh or action.label_zh) if conv.language == "zh" else (action.done_en or action.label_en)
            notes.append(f"{names}已经照做：{done.format(player=player)}" if conv.language == "zh" else
                         f"{names} already {done.format(player=player)}")
            log.info(say(f"动作：听到指令，马上让{names}{done.format(player=player)}",
                         f"Action: command heard, {names} {done.format(player=player)} right away"))
        if notes and conv.history and conv.history[-1].role == "user":
            last = conv.history[-1]
            last.meta.setdefault("notes", []).extend(notes)
            last.text = conv._compose(last.meta.get("said", []), last.meta["notes"])
        return items

    def check(self, conv: Any, gen: int, action: ActionDef, arguments: dict, speaker: Character | None) -> dict | None:
        """The payload for the game, or None when the guard drops it."""
        turn = self._turn(conv, gen)
        text = conv.turn_player_text()
        if not text and not action.allow_without_player:
            self._drop(turn, action, "这一轮玩家没说话", "the player said nothing this turn")
            return None
        allowed_alone = action.identifier in (self.settings["actions_npc_may_start"] or [])
        if text and any(p.casefold() in text.casefold() for p in action.patterns()) and not self.requested(action, text):
            self._drop(turn, action, "指令被否定或仅被提及", "the command was negated or only mentioned")
            return None
        if action.needs_player_request and not allowed_alone and not self.requested(action, text):
            self._drop(turn, action, "玩家没有要求", "the player did not ask for it")
            return None
        filled = self._fill_arguments(conv, action, arguments, speaker)
        if filled is None:
            self._drop(turn, action, "对象不在场", "the named character is not here")
            return None
        payload = self._payload(action, filled)
        if getattr(conv, "action_already_dispatched", lambda _: False)(payload) and not action.allow_repeat:
            self._drop(turn, action, "同一段输入的指令已发给游戏", "this input already sent the command to the game")
            return None
        if not action.allow_repeat and not self.requested(action, text) and self._done_recently(conv, payload, gen):
            self._drop(turn, action, "刚做过，玩家没再要求", "done a moment ago and not asked for again")
            return None
        sources = action_sources(payload)
        for sent in turn.sent:
            sent_action = self.by_id.get(sent["identifier"])
            sent_sources = action_sources(sent)
            same_target = not sources or not sent_sources or sources & sent_sources
            if sent["identifier"] == action.identifier and same_target and not action.allow_repeat:
                self._drop(turn, action, "这一轮已经做过", "already done this turn")
                return None
            wait_and_walk = {action.identifier, sent["identifier"]} == {"mantella_npc_wait", "mantella_npc_moveto"}
            group_conflict = (action.group and sent_action is not None and sent_action.group == action.group
                              and sent_action.identifier != action.identifier)
            if same_target and sent_action is not None and (group_conflict or (
                    wait_and_walk and not (self.requested(action, text) and self.requested(sent_action, text)))):
                already_in_game = any(sent is f for f in turn.fast)
                if not already_in_game and self.requested(action, text) and not self.requested(sent_action, text):
                    turn.sent.remove(sent)  # the player asked for this one; the earlier one was a guess
                    break
                self._drop(turn, action, f"和「{sent_action.label_zh}」冲突", f"it conflicts with "
                           f"\"{sent_action.label_en}\"")
                return None
        turn.sent.append(payload)
        if action.transform == "share" and filled.get("recipient"):
            self._share_memory(conv, filled)
        return payload

    @staticmethod
    def _share_memory(conv: Any, filled: dict) -> None:
        memory = getattr(conv.deps, "memory", None)
        share = getattr(memory, "share_latest", None)
        source = conv.roster.find(str(filled.get("source") or "")) or conv.roster.default_speaker()
        if share is None or source is None:
            return
        task = asyncio.ensure_future(share(conv.world_id, source, str(filled["recipient"])))
        task.add_done_callback(lambda t: (not t.cancelled() and t.exception() is not None
                                          and log.warning("sharing a memory failed: %r", t.exception())))

    # ---- arguments ----

    def _resolve(self, conv: Any, name: str, scope: str) -> str | None:
        name = str(name or "").strip()
        if not name:
            return None
        player = conv.roster.player
        if name.lower() in ("player", "the player", "玩家", "you", "你", "龙裔", "dovahkiin") and player is not None:
            return player.name
        in_conv = conv.roster.find(name)
        nearby = [n.name for n in conv.context.nearby]

        def nearby_match() -> str | None:
            for candidate in nearby:
                if candidate == name or name in name_variants(candidate) or candidate in name_variants(name):
                    return candidate
            return None

        if scope in ("conversation", "conversation_npcs"):
            if in_conv is not None and (scope == "conversation" or not in_conv.is_player):
                return in_conv.name
            return None
        if scope == "nearby_only":
            return nearby_match()
        if scope == "named_nearby":
            found = nearby_match()
            said = conv.turn_player_text()
            if found is None or not any(mentions(said, v) for v in name_variants(found)):
                return None
            return found
        if in_conv is not None:
            return in_conv.name
        return nearby_match()

    def _fill_arguments(self, conv: Any, action: ActionDef, arguments: dict, speaker: Character | None) -> dict | None:
        out: dict[str, Any] = {}
        speaker = speaker or conv.roster.default_speaker()
        for key, spec in action.parameters.items():
            kind, scope = spec.get("type"), spec.get("scope", "nearby")
            value = arguments.get(key)
            if kind == "names":
                raw = value if isinstance(value, list) else ([value] if value else [])
                names = [n for n in (self._resolve(conv, v, scope) for v in raw) if n]
                names = list(dict.fromkeys(names))
                if not names and scope == "named_nearby":
                    return None
                if not names and speaker is not None and not raw:
                    names = [speaker.name]
                if not names:
                    return None
                out[key] = names
            elif kind == "name":
                if isinstance(value, (list, tuple)):
                    value = next((v for v in value if v not in (None, "")), None)
                if value in (None, "") and spec.get("default") == "player" and conv.roster.player is not None:
                    out[key] = conv.roster.player.name
                    continue
                if value in (None, "") and key == "source" and speaker is not None:
                    out[key] = speaker.name
                    continue
                resolved = self._resolve(conv, str(value or ""), scope)
                if resolved is None:
                    return None
                out[key] = resolved
            elif kind == "bool":
                out[key] = bool(value) if value is not None else bool(spec.get("default", False))
            elif kind == "int":
                try:
                    out[key] = max(0, int(value))
                except (TypeError, ValueError):
                    return None
            elif kind == "emote":
                emote = SKYRIM_EMOTES.get(str(value or "").strip().lower())
                if emote is None:
                    return None
                out["emote_name_id"] = emote[0]
            else:
                if value in (None, "") and spec.get("required"):
                    return None
                if value not in (None, ""):
                    out[key] = str(value).strip()
        return out

    def _payload(self, action: ActionDef, arguments: dict) -> dict:
        if action.legacy or GAME_ACTIONS.get(action.identifier, {}) is None:
            return {"identifier": action.identifier}
        keys = GAME_ACTIONS.get(action.identifier) or {}
        sent: dict[str, Any] = {}
        for key, value in arguments.items():
            kind = keys.get(key)
            if kind == "stringarray":
                sent[key] = value if isinstance(value, list) else [value]
            elif kind == "string":
                sent[key] = value[0] if isinstance(value, list) else value
            elif kind is not None:
                sent[key] = value
        if action.transform == "share":
            recipient = arguments.get("recipient", "")
            source = arguments.get("source", "")
            ok = bool(recipient)
            sent = {"debug_message": (f"{source}会把这次的话转告给{recipient}。" if ok else "没找到要转告的人。"),
                    "recipient_succeeded": ok}
        return {"identifier": action.identifier, "arguments": sent}

    # ---- entry points used by the conversation ----

    def on_keyword(self, conv: Any, keyword: ActionKeyword) -> list[dict]:
        action = self.by_id.get(keyword.identifier)
        if action is None:
            return []
        if action.handled_by == "server":
            conv.request_end()
            return []
        payload = self.check(conv, conv._gen, action, dict(keyword.arguments or {}), keyword.speaker)
        return [payload] if payload else []

    async def on_tool_calls(self, conv: Any, calls: list[ToolCall], gen: int) -> list[Any]:
        payloads = []
        for call in calls:
            action = self.by_tool.get(call.name) or self.by_id.get(call.name)
            if action is None:
                log.info(say(f"动作：模型调用了不存在的工具 {call.name}", f"Action: unknown tool {call.name}"))
                continue
            if action.handled_by == "server":
                conv.request_end()
                continue
            payload = self.check(conv, gen, action, call.parsed_arguments(), None)
            if payload:
                payloads.append(payload)
        sent = self._turn(conv, gen).sent
        payloads = [p for p in payloads if any(p is s for s in sent)]  # a later call may have replaced a guess
        if not payloads:
            return []
        needs = any(self.by_id[p["identifier"]].requires_response for p in payloads if p["identifier"] in self.by_id)
        return [ActionItem(payloads, gen, needs)]

    def tools_rejected(self, endpoint: str) -> None:
        if self.settings["actions_mode"] == "auto":
            self.keyword_endpoints.add(endpoint.rstrip("/").lower())
            log.warning(say("动作：这个服务不接受工具调用，改用动作词", "Actions: the service rejects tool calls; "
                            "using action words instead"))
