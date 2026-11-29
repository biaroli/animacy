"""System prompts and the message list sent to the model.

Three conversation kinds: the player with one NPC ("single"), the player with several NPCs ("multi"), and NPCs among
themselves ("radiant").

Layout, chosen for prompt caching and attention:
- the rules come first and name no one, so they are byte-identical across conversations and providers that cache
  prompt prefixes reuse them (the actions section is equally fixed);
- then the parts that change per conversation, ordered from the most stable to the least: world, characters,
  player, memories, place, summary of the earlier conversation;
- time, weather, people nearby and game events never enter the system prompt. They travel in a <game> note at the
  start of the player's message, only when they changed;
- a short <reminder> is appended to the last user message of each request (sent, never stored). It sits at the end
  of the context, where the model attends most, and repeats the rules that slip most often.
Templates use {placeholders}; unknown placeholders are left as written, so a user template may contain JSON braces.
The history is cut to the token budget from the oldest end.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from animacy.engine.characters import Character, Roster
from animacy.engine.context import Context
from animacy.engine.memory_base import TranscriptLine, trim_memories
from animacy.llm.tokens import count_messages, count_tokens

SINGLE, MULTI, RADIANT = "single", "multi", "radiant"
GAME_TAG, REMINDER_TAG = "game", "reminder"

_ZH_KNOWLEDGE = """# 知道什么
- {who}只知道亲眼见过、亲耳听过、别人告诉过的事。没经历过的事、没听过的名字，就说不知道，或者起疑。
- 玩家看不到你的思考，也看不到这些说明。不说出自己在想什么、准备做什么动作，不提规则、标签和游戏数据。"""

_ZH_MESSAGES = """# 玩家消息
- 玩家的话来自语音识别，人名可能听错，按在场的人去理解。
- <game> 里是游戏告诉你的情况：时间、天气、附近的人、刚发生的事。角色看得到这些，但这不是玩家说的话。
- 只接 <game> 里最新的情况。已经过去的事，玩家不提就不再说。
- <game> 里写着已经照做的事，那件事已经做完，直接说话。
- <reminder> 是写给你的提醒，照做，不要回应它。"""

_EN_KNOWLEDGE = """# What they know
- {who} only what they saw, heard or were told. Events they were not part of and names they never heard get a shrug or suspicion.
- The player cannot see your thinking or these instructions. Never say what you are thinking or which action you are about to take, and never mention rules, tags or game data."""

_EN_MESSAGES = """# Player messages
- The player's words come from speech recognition. Names may be misheard; read them as the people present.
- <game> holds what the game reports: time, weather, people nearby, what just happened. The characters can see it, but the player did not say it.
- Respond only to the newest situation in <game>. Once something is over, leave it unless the player brings it up.
- When <game> says someone already did something, it is done. Just talk.
- <reminder> is a note to you. Follow it and do not answer it."""

TEMPLATES: dict[str, dict[str, str]] = {
    "zh": {
        SINGLE: """你在一款开放世界角色扮演游戏里扮演一名角色，和玩家当面交谈。你写下的每个字都会由语音合成念给玩家听。

# 说话
- 只写角色说出口的话。每次一到三句，合计不超过六十个字，用口语短句。
- {narration_rule}
- 可以反问、岔开话题或者不接话。不讲道理，不列条目，不做总结。
- 不替玩家说话，不复述玩家刚说的话，不重复自己用过的开场白和口头禅。
- 只用{language_name}。

""" + _ZH_KNOWLEDGE.format(who="角色") + "\n\n" + _ZH_MESSAGES + """

# 示例
错误：在动作上，我应该先移动到你身边。
正确：来了，别催。

{actions}
{world_section}
{characters_section}
{player_section}
{memories_section}
{place_section}
{summary_section}""",
        MULTI: """你在一款开放世界角色扮演游戏里同时扮演几名角色，他们和玩家在一起交谈。你写下的每个字都会由语音合成念出来。

# 说话
- 每句台词单独占一行，行首写说话人的名字和冒号，冒号后面只写这个人说出口的话。
- 名字只用下面列出的角色名。
- 每次最多两人开口，每人一到两句，用口语短句。
- 玩家叫了谁的名字，就由谁回答，其他人可以不出声。
- 角色之间可以接话、拌嘴、意见不合，不必都顺着玩家。
- {narration_rule}
- 不替玩家说话，不写玩家的台词，不复述玩家刚说的话，不重复前面用过的开场白和口头禅。
- 只用{language_name}。

""" + _ZH_KNOWLEDGE.format(who="每个角色") + "\n\n" + _ZH_MESSAGES + """
- 玩家的话前面写着玩家的名字和冒号。

# 示例
错误：在动作上，我应该先传送过去。
正确：来了，别催。

{actions}
{world_section}
{characters_section}
{player_section}
{memories_section}
{place_section}
{summary_section}""",
        RADIANT: """你在一款开放世界角色扮演游戏里同时扮演几名角色。玩家不在场，他们碰到一起聊起天来。你写下的每个字都会由语音合成念出来。

# 说话
- 每句台词单独占一行，行首写说话人的名字和冒号，冒号后面只写这个人说出口的话。
- 名字只用下面列出的角色名。
- 聊他们自己关心的事，每人一到两句，用口语短句，不用得出结论。
- {narration_rule}
- 只用{language_name}。

# 知道什么
- 每个角色只知道亲眼见过、亲耳听过、别人告诉过的事。
- <game> 里是游戏告诉你的情况，不是谁说的话。<reminder> 是写给你的提醒，照做，不要回应它。

{actions}
{world_section}
{characters_section}
{memories_section}
{place_section}
{summary_section}""",
    },
    "en": {
        SINGLE: """You voice one character in an open-world role-playing game, talking face to face with the player. Every word you write is read aloud to the player by speech synthesis.

# Speaking
- Write only what the character says out loud: one to three short spoken sentences, at most 40 words in total.
- {narration_rule}
- The character may answer with a question, change the subject or let a remark pass. No lectures, no lists, no summaries.
- Never speak for the player, never repeat what the player just said, never reuse earlier openings or catchphrases.
- Answer only in {language_name}.

""" + _EN_KNOWLEDGE.format(who="The character knows") + "\n\n" + _EN_MESSAGES + """

# Example
Wrong: As for the action, I should move to your side first.
Right: Coming, coming.

{actions}
{world_section}
{characters_section}
{player_section}
{memories_section}
{place_section}
{summary_section}""",
        MULTI: """You voice several characters in an open-world role-playing game. They are talking with the player together. Every word you write is read aloud by speech synthesis.

# Speaking
- Put each line on its own row. Start it with the speaker's name and a colon; after the colon write only what that character says out loud.
- Use only the character names listed below.
- At most two characters speak per reply, one or two short spoken sentences each.
- Whoever the player addresses by name answers; the others may stay quiet.
- The characters may answer each other, tease and disagree instead of all agreeing with the player.
- {narration_rule}
- Never speak for the player, never write the player's lines, never repeat what the player just said, never reuse earlier openings or catchphrases.
- Answer only in {language_name}.

""" + _EN_KNOWLEDGE.format(who="Each character knows") + "\n\n" + _EN_MESSAGES + """
- The player's words start with the player's name and a colon.

# Example
Wrong: As for the action, I should teleport first.
Right: Coming, coming.

{actions}
{world_section}
{characters_section}
{player_section}
{memories_section}
{place_section}
{summary_section}""",
        RADIANT: """You voice several characters in an open-world role-playing game. The player is not there; the characters have run into each other and are chatting. Every word you write is read aloud by speech synthesis.

# Speaking
- Put each line on its own row. Start it with the speaker's name and a colon; after the colon write only what that character says out loud.
- Use only the character names listed below.
- They talk about their own concerns, one or two short spoken sentences each, with no need to reach a conclusion.
- {narration_rule}
- Answer only in {language_name}.

# What they know
- Each character knows only what they saw, heard or were told.
- <game> holds what the game reports; nobody said it. <reminder> is a note to you. Follow it and do not answer it.

{actions}
{world_section}
{characters_section}
{memories_section}
{place_section}
{summary_section}""",
    },
}

REMINDERS = {
    "zh": {
        SINGLE: "{npc_name}回一到三句口语，只写说出口的话，不重复上一轮。",
        MULTI: "最多两人开口，每人一两句口语{addressed}，行首写名字，不重复上一轮。",
        "banter": "玩家没说话。最多两人开口，每人一句，不做动作，不重复上一轮。",
        RADIANT: "接着聊，每人一两句，行首写名字。",
        "addressed": "，由{names}回答",
    },
    "en": {
        SINGLE: "{npc_name} replies with one to three spoken sentences, only words said aloud, nothing repeated from "
                "the last reply.",
        MULTI: "At most two speakers, one or two spoken sentences each{addressed}, name first, nothing repeated from "
               "the last reply.",
        "banter": "The player says nothing. At most two speakers, one sentence each, no actions, nothing repeated.",
        RADIANT: "Go on talking, one or two sentences each, name first.",
        "addressed": "; {names} answers",
    },
}

NARRATION_RULES = {
    "zh": {"skip": "不写动作、神态和心理，不用星号、括号、表情符号和 Markdown。",
           "narrator": "需要写动作时放在星号里，例如 *点了点头*，会交给旁白念。不用表情符号和 Markdown。",
           "speak": "不写动作、神态和心理，不用表情符号和 Markdown。"},
    "en": {"skip": "No actions, expressions or thoughts; no asterisks, brackets, emoji or Markdown.",
           "narrator": "Put actions between asterisks, for example *nods*; the narrator reads them. No emoji or Markdown.",
           "speak": "No actions, expressions or thoughts; no emoji or Markdown."},
}

HEADINGS = {
    "zh": {"world": "# 世界", "characters": "# 你扮演的角色", "player": "# 玩家", "memories": "# 记忆",
           "place": "# 地点", "summary": "# 这次对话早先的内容"},
    "en": {"world": "# World", "characters": "# Your characters", "player": "# The player",
           "memories": "# Memories", "place": "# Place", "summary": "# Earlier in this conversation"},
}

LANGUAGE_NAMES = {"zh": {"zh": "中文", "en": "英文"}, "en": {"zh": "Chinese", "en": "English"}}

_RELATIONSHIP = {
    "zh": {4: "{npc}把{player}当作最亲近的人。", 3: "{npc}和{player}是盟友。", 2: "{npc}很信任{player}。",
           1: "{npc}和{player}是朋友。", 0: "{npc}认识{player}。", -1: "{npc}看{player}不顺眼。",
           -2: "{npc}讨厌{player}。", -3: "{npc}把{player}当成敌人。", -4: "{npc}恨透了{player}。"},
    "en": {4: "{npc} holds {player} dearer than anyone.", 3: "{npc} and {player} are allies.",
           2: "{npc} trusts {player}.", 1: "{npc} and {player} are friends.", 0: "{npc} knows {player}.",
           -1: "{npc} dislikes {player}.", -2: "{npc} detests {player}.", -3: "{npc} sees {player} as an enemy.",
           -4: "{npc} hates {player} bitterly."},
}
_STRANGERS = {"zh": "{npc}和{player}素不相识。", "en": "{npc} has never met {player}."}

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def fill(template: str, values: dict[str, Any]) -> str:
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def tidy(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def section(language: str, key: str, body: str) -> str:
    body = (body or "").strip()
    return f"{HEADINGS.get(language, HEADINGS['en'])[key]}\n{body}\n" if body else ""


def relationship_text(npc: Character, player: Character | None, language: str, has_memories: bool) -> str:
    if player is None:
        return ""
    rank = max(-4, min(4, int(npc.relationship_rank or 0)))
    table = _RELATIONSHIP.get(language, _RELATIONSHIP["en"])
    template = table[rank] if (rank != 0 or has_memories) else _STRANGERS.get(language, _STRANGERS["en"])
    text = template.format(npc=npc.name, player=player.name)
    if npc.is_enemy:
        text += f"{npc.name}正在和{player.name}交战。" if language == "zh" else f" {npc.name} is fighting {player.name}."
    return text


_SLOTS_WORN = ("body", "head", "hands", "feet", "amulet")
_SLOTS_HELD = ("righthand", "lefthand")


def equipment_text(character: Character, language: str) -> str:
    eq = {str(k).lower().replace("_", ""): v for k, v in (character.equipment or {}).items()}
    worn = [str(eq[s]) for s in _SLOTS_WORN if eq.get(s)]
    held = [str(eq[s]) for s in _SLOTS_HELD if eq.get(s)]
    spells = [str(s) for s in (eq.get("spells") or []) if s][:8]
    parts = []
    if language == "zh":
        if worn:
            parts.append("身上穿戴着" + "、".join(worn))
        if held:
            parts.append("手里拿着" + "、".join(held))
        if spells:
            parts.append("会的法术有" + "、".join(spells))
        return "；".join(parts) + ("。" if parts else "")
    if worn:
        parts.append("wearing " + ", ".join(worn))
    if held:
        parts.append("holding " + ", ".join(held))
    if spells:
        parts.append("knows the spells " + ", ".join(spells))
    description = "; ".join(parts)
    return description[:1].upper() + description[1:] + "." if description else ""


def bio_lines(character: Character, language: str) -> list[str]:
    lines = []
    if character.bio:
        lines.append(character.bio.strip())
    gear = equipment_text(character, language)
    if gear:
        lines.append(gear)
    return lines


def characters_text(npcs: list[Character], kind: str, language: str) -> str:
    zh = language == "zh"
    if not npcs:
        return ""
    if kind == SINGLE:
        lines = [f"你是{npcs[0].name}。" if zh else f"You are {npcs[0].name}."] + bio_lines(npcs[0], language)
        return "\n".join(lines)
    names = ("、".join(n.name for n in npcs[:-1]) + "和" + npcs[-1].name) if zh else \
        (", ".join(n.name for n in npcs[:-1]) + " and " + npcs[-1].name)
    blocks = [f"你扮演{names}。" if zh else f"You play {names}."]
    for npc in npcs:
        body = bio_lines(npc, language)
        blocks.append(f"## {npc.name}" + ("\n" + "\n".join(body) if body else ""))
    return "\n\n".join(blocks)


def memories_text(memories: list[tuple[str, list[str], bool]], language: str) -> str:
    zh = language == "zh"
    blocks = []
    for name, entries, older_left_out in memories:
        if not entries:
            continue
        head = f"## {name}记得的事" if zh else f"## What {name} remembers"
        body = list(entries)
        if older_left_out:
            body.insert(0, "更早的记忆没有放进来。" if zh else "Older memories are left out.")
        blocks.append(head + "\n" + "\n".join(body))
    if not blocks:
        return ""
    lead = ("以下是已经发生过的事。和眼下有关就用上，无关就不必提。" if zh else
            "These things already happened. Use them when they bear on the moment; otherwise leave them be.")
    return lead + "\n\n" + "\n\n".join(blocks)


def game_note(notes: list[str]) -> str:
    notes = [n.strip() for n in notes if n and n.strip()]
    return f"<{GAME_TAG}>\n" + "\n".join(notes) + f"\n</{GAME_TAG}>" if notes else ""


def user_message(notes: list[str], said: list[str], speaker_label: str = "") -> str:
    """The player's message as the model sees it: the <game> note, then what the player said."""
    parts = []
    note = game_note(notes)
    if note:
        parts.append(note)
    body = "\n".join(s for s in said if s)
    if body:
        parts.append(f"{speaker_label}{body}" if speaker_label else body)
    return "\n".join(parts)


@dataclass
class HistoryMessage:
    role: str                       # "user", "assistant" or "tool"
    text: str = ""
    lines: list[TranscriptLine] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)   # tool_calls, tool_call_id, ... (sent to the model)
    system_made: bool = False       # greetings, banter placeholders: not part of what the player said
    meta: dict[str, Any] = field(default_factory=dict)    # kept locally, never sent

    def content(self, multi: bool) -> str:
        if self.role != "assistant" or not self.lines:
            return self.text
        if multi:
            return "\n".join(f"{line.speaker}：{line.text}" for line in self.lines if line.text)
        return "".join(line.text for line in self.lines)

    def as_message(self, multi: bool) -> dict[str, Any]:
        message: dict[str, Any] = {"role": self.role, "content": self.content(multi)}
        message.update(self.extra)
        return message


class PromptBuilder:
    def __init__(self, settings: Any, count: Callable[[str], int] = count_tokens):
        self.settings = settings
        self.count = count

    def kind_for(self, roster: Roster) -> str:
        if not roster.contains_player:
            return RADIANT
        return MULTI if roster.multiple_npcs else SINGLE

    def template(self, kind: str, language: str) -> str:
        custom = self.settings[f"prompt_{kind}"].strip()
        return custom or TEMPLATES.get(language, TEMPLATES["en"])[kind]

    def build_system(self, roster: Roster, context: Context, *, world_id: str = "", world: str = "",
                     memories: list[tuple[str, list[str]]] | None = None, actions_text: str = "",
                     summary: str = "") -> str:
        language = self.settings["language"]
        zh = language == "zh"
        kind = self.kind_for(roster)
        npcs = roster.npcs
        player = roster.player
        trimmed = trim_memories(memories or [], self.settings["memory_prompt_tokens"], self.count)
        remembered = {name for name, entries, _ in trimmed if entries}
        sep = "、" if zh else ", "
        relations = [relationship_text(n, player, language, n.name in remembered) for n in npcs]
        relationship = ("" if zh else " ").join(r for r in relations if r)
        description = ""
        player_lines = []
        if player is not None:
            desc = str(player.custom_values.get("description") or "").strip()
            if desc:
                description = (f"关于{player.name}：{desc}" if zh else f"About {player.name}: {desc}")
            player_lines.append(f"玩家叫{player.name}。" if zh else f"The player is {player.name}.")
            if relationship:
                player_lines.append(relationship)
            if description:
                player_lines.append(description)
            gear = equipment_text(player, language)
            if gear:
                player_lines.append(player.name + gear if zh else f"{player.name}: {gear}")
        world_text = (world or self.settings["world_description"] or "").strip()
        place = context.location.strip()
        values = {
            "npc_name": npcs[0].name if npcs else "",
            "player_name": player.name if player else ("玩家" if zh else "the player"),
            "names": sep.join(roster.names()),
            "npc_names": sep.join(n.name for n in npcs),
            "example_name": npcs[0].name if npcs else "",
            "world": world_text,
            "world_id": world_id,
            "bios": "\n\n".join(characters_text([n], SINGLE, language) for n in npcs),
            "memories": memories_text(trimmed, language),
            "relationship": relationship,
            "player_description": description,
            "context": context.describe(),
            "place": context.describe_place(),
            "summary": summary,
            "language_name": LANGUAGE_NAMES.get(language, LANGUAGE_NAMES["en"]).get(language, language),
            "narration_rule": NARRATION_RULES.get(language, NARRATION_RULES["en"])[self.settings["narration_mode"]],
            "actions": actions_text,
            "world_section": section(language, "world", world_text),
            "characters_section": section(language, "characters", characters_text(npcs, kind, language)),
            "player_section": section(language, "player", "\n".join(player_lines)),
            "memories_section": section(language, "memories", memories_text(trimmed, language)),
            "place_section": section(language, "place", place),
            "summary_section": section(language, "summary", summary),
        }
        return tidy(fill(self.template(kind, language), values))

    def reminder(self, roster: Roster, *, banter: bool = False, addressed: list[str] | None = None) -> str:
        language = self.settings["language"]
        table = REMINDERS.get(language, REMINDERS["en"])
        kind = self.kind_for(roster)
        npcs = roster.npcs
        sep = "、" if language == "zh" else ", "
        extra = table["addressed"].format(names=sep.join(addressed)) if addressed else ""
        template = table["banter"] if banter and kind == MULTI else table[kind]
        text = template.format(npc_name=npcs[0].name if npcs else "", addressed=extra)
        return f"<{REMINDER_TAG}>{text}</{REMINDER_TAG}>"

    def fit(self, system: str, history: list[HistoryMessage], multi: bool, budget: int,
            extra_user: list[dict] | None = None, tail: str = "") -> tuple[list[dict], int]:
        """Messages for one request: the system prompt and the newest history that fits in `budget` tokens, with
        `tail` appended to the last user message (sent, never stored). Returns (messages, number of history
        messages left out from the oldest end)."""
        head = [{"role": "system", "content": system}]
        used = count_messages(head) + (self.count(tail) if tail else 0)
        kept: list[dict] = []
        for message in reversed(history):
            item = message.as_message(multi)
            cost = count_messages([item])
            if kept and used + cost > budget:
                break
            kept.append(item)
            used += cost
        kept.reverse()
        dropped = len(history) - len(kept)
        while kept and kept[0]["role"] != "user" and len(kept) > 1:
            kept.pop(0)
            dropped += 1
        messages = head + kept + list(extra_user or [])
        if tail:
            if messages[-1]["role"] == "user" and isinstance(messages[-1].get("content"), str):
                last = dict(messages[-1])
                last["content"] = (last["content"] + "\n" + tail) if last["content"] else tail
                messages[-1] = last
            else:
                messages.append({"role": "user", "content": tail})
        return messages, dropped

    def history_tokens(self, history: list[HistoryMessage], multi: bool) -> int:
        return count_messages([m.as_message(multi) for m in history])
