"""One conversation: who is in it, what was said, whose turn it is.

States: STARTING -> NPC_TURN <-> PLAYER_TURN -> ENDED. The game (or any client) drives it with
  start(), player_input(text), next_item(timeout), npcs_continue(), player_activity(speaking), end()
next_item() returns Line, ActionItem, PlayerTurn, End or KeepAlive (nothing ready within `timeout`).

Behaviour worth knowing:
- Player input that arrives while the NPC is still preparing its first line joins the pending input and the reply is
  started again with both texts, so a second push-to-talk press never replaces the first.
- Only lines handed to the game enter the history, so the model's memory of the conversation matches what was heard.
- When no model answers (give-up) or an answer stops mid-way, the turn returns to the player with an error flag.
- The system prompt stays the same from turn to turn; time, weather and people nearby travel in a short note with
  the player's message only when they changed. Providers that cache prompt prefixes reuse the whole system prompt.
- When the history outgrows the token budget, the oldest part is summarised in the background instead of asking the
  game to reload the conversation.
"""
from __future__ import annotations

import asyncio
import enum
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from animacy.core.clock import SYSTEM_CLOCK, Clock
from animacy.core.log import say
from animacy.engine import config as _config  # noqa: F401  (registers the engine settings)
from animacy.engine.characters import Character, Roster
from animacy.engine.compaction import Compactor
from animacy.engine.context import Context
from animacy.engine.memory_base import ConversationRecord, MemoryProvider, NullMemory, TranscriptLine
from animacy.engine.names import NameFixer
from animacy.engine.parser import ResponseParser, normalize
from animacy.engine.pipeline import (CLOSED, ActionItem, End, KeepAlive, Line, PlayerTurn, ScriptedRun, TurnDone,
                                     TurnRun, TurnTimings)
from animacy.engine.prompts import MULTI, RADIANT, SINGLE, HistoryMessage, PromptBuilder, user_message
from animacy.engine.tts import TTS, SilentTTS
from animacy.llm.errors import short_error

log = logging.getLogger("animacy.engine")

ANSWER_RESERVE_TOKENS = 1000
_PUNCT = re.compile(r"[\s，。！？、,.!?;；:：~～…\"'“”‘’（）()]+")


class State(enum.Enum):
    STARTING = "starting"
    NPC_TURN = "npc_turn"
    PLAYER_TURN = "player_turn"
    ENDED = "ended"


@dataclass
class EngineDeps:
    settings: Any
    chain: Any
    tts: TTS = field(default_factory=SilentTTS)
    memory: MemoryProvider = field(default_factory=NullMemory)
    clock: Clock = SYSTEM_CLOCK
    actions: Any = None   # an object with prompt_text(conv), tools(conv), on_keyword(conv, kw), on_tool_calls(conv, calls)
    world: str = ""       # default world description from the game profile


TEXTS = {
    "zh": {
        "greet_single": "{player}走过来，看着你。", "greet_multi": "{player}走过来，看着你们。",
        "radiant_start": "你们碰上了，聊起天来。", "radiant_next": "接着聊。",
        "banter": "{player}没说话，在听你们聊。", "interrupted": "{player}打断了你们。",
        "discarded": "{names}不在这场对话里，只有{npcs}能说话。", "goodbye": "保重。",
        "fighting": "{names}正在战斗。", "fight_over": "战斗结束了。",
        "merged": "{player}连着说了{n}句，一起回答，以最后一句为主。",
        "retry": "上一次没有写出能说出口的话。这次直接写角色说出口的话。",
    },
    "en": {
        "greet_single": "{player} walks up to you.", "greet_multi": "{player} walks up to you all.",
        "radiant_start": "You run into each other and start talking.", "radiant_next": "Go on talking.",
        "banter": "{player} says nothing and listens to you talk.", "interrupted": "{player} cuts in.",
        "discarded": "{names} is not in this conversation. Only {npcs} can speak.", "goodbye": "Safe travels.",
        "fighting": "{names} in combat.", "fight_over": "The fight is over.",
        "merged": "{player} said {n} things in a row. Answer them together, mainly the last one.",
        "retry": "The last attempt had nothing that could be said aloud. Write only what the characters say.",
    },
}


class Conversation:
    def __init__(self, deps: EngineDeps, roster: Roster, context: Context, *, world_id: str = "",
                 conversation_id: str | None = None, input_mode: str = "text", playback_ack: bool = False):
        self.deps = deps
        self.settings = deps.settings
        self.roster = roster
        self.context = context
        self.world_id = world_id
        self.id = conversation_id or uuid.uuid4().hex[:12]
        self.input_mode = input_mode
        # Action names (tool names or identifiers) the game client can carry out; None offers the whole catalogue.
        self.client_actions: set[str] | None = None
        self._state = State.STARTING
        self._state_changed = asyncio.Event()
        self.history: list[HistoryMessage] = []
        self.transcript: list[TranscriptLine] = []
        self.timings: list[TurnTimings] = []
        self.summary = ""
        self.started_at = time.time()
        self.last_touch = deps.clock.now()
        self.last_error: str | None = None
        self.end_reason = ""
        self.player_speaking = False
        self._player_activity_changed = asyncio.Event()
        self._player_released_at = 0.0
        self._lock = asyncio.Lock()
        self._gen = 0
        self._run: TurnRun | ScriptedRun | None = None
        self._handed_out = 0
        self.playback_ack = playback_ack
        self._playing: Line | None = None
        self._last_ack: tuple[str, float | None] | None = None
        self._last_interrupt: tuple[str, float | None] | None = None
        self.paused = False
        self.on_text = None
        self.on_pcm = None
        self.on_cancel = None
        self._playback_changed = asyncio.Event()
        self._pending_inputs: list[str] = []
        self._pending_image: str | None = None
        self._turn_image: str | None = None
        self._voice_input_timing: tuple[float, float, int] | None = None
        self._turn_voice_timing: tuple[float, float, int] | None = None
        self._notes: list[str] = []
        self._last_now = ""
        self._banter_rounds = 0
        self._radiant_rounds = 0
        self._banter_task: asyncio.Task | None = None
        self._save_task: asyncio.Task | None = None
        self._scene_task: asyncio.Task | None = None
        self._record: ConversationRecord | None = None
        self._last_line_end = 0.0
        self._end_requested = False
        self._retried = False
        self._scene_note_due = False
        self._turn_scene = context.location_changes
        self._fighting: set[str] = set()
        self._builder = PromptBuilder(self.settings)
        self.compactor = Compactor(self)
        self._memories = deps.memory.memories_for(world_id, roster.npcs)
        self._memory_version = self._memory_store_version()
        self._on_end: list[Callable[[ConversationRecord], None]] = []

    def _memory_store_version(self) -> int:
        version = getattr(self.deps.memory, "version", None)
        return version(self.world_id) if callable(version) else 0

    def _refresh_memories(self) -> None:
        """A memory written after this conversation started (the previous talk's summary) joins at the next turn."""
        version = self._memory_store_version()
        if version != self._memory_version:
            self._memory_version = version
            self._memories = self.deps.memory.memories_for(self.world_id, self.roster.npcs)

    # ---- properties ----

    @property
    def state(self) -> State:
        return self._state

    @state.setter
    def state(self, state: State) -> None:
        if state is not self._state:
            self._state = state
            self._state_changed.set()
            self._state_changed = asyncio.Event()

    async def wait_state_change(self, state: State) -> None:
        if self.state is state:
            await self._state_changed.wait()

    @property
    def pending_playback(self) -> Line | None:
        return self._playing

    @property
    def waiting_line(self) -> tuple[int, int]:
        return self._gen, self._handed_out

    @property
    def builder(self) -> PromptBuilder:
        return self._builder

    @property
    def language(self) -> str:
        return self.settings["language"]

    @property
    def kind(self) -> str:
        return self._builder.kind_for(self.roster)

    @property
    def multi(self) -> bool:
        return self.kind != SINGLE

    @property
    def voice_input(self) -> bool:
        return self.input_mode in ("mic", "ptt")

    @property
    def ended(self) -> bool:
        return self.state is State.ENDED

    def text(self, key: str, **values: Any) -> str:
        return TEXTS.get(self.language, TEXTS["en"])[key].format(**values)

    def touch(self) -> None:
        self.last_touch = self.deps.clock.now()

    def heartbeat(self, paused: bool) -> None:
        self.touch()
        if self.paused != paused:
            self.paused = paused
            if paused:
                self._cancel_banter()
            elif self.state is State.PLAYER_TURN:
                self._maybe_start_banter()

    def on_end(self, callback: Callable[[ConversationRecord], None]) -> None:
        self._on_end.append(callback)

    def status(self) -> dict[str, Any]:
        active = getattr(self._run, "timings", None)
        stage = active.stage if active is not None else self.state.value
        if self._scene_task is not None and not self._scene_task.done():
            stage = "refreshing_scene"
        if self.player_speaking:
            stage = "voice_input"
        return {"id": self.id, "state": self.state.value, "kind": self.kind,
                "participants": [c.name for c in self.roster], "last_error": self.last_error,
                "player": self.roster.player.name if self.roster.player is not None else None,
                "paused": self.paused, "stage": stage,
                "current_turn": active.as_dict() if active is not None else None,
                "turns": [t.as_dict() for t in self.timings[-5:]]}

    # ---- changes from the game ----

    def update_context(self, *, participants_updated: bool = False, **values: Any) -> None:
        scene = self.context.location_changes
        self.context.update(**values)
        if self.context.location_changes != scene and not participants_updated:
            for character in self.roster.npcs:
                character.in_combat = False
        if (self.context.location_changes != self._turn_scene and self.state is State.NPC_TURN
                and self._run is not None and not self.ended):
            if self._scene_task is None or self._scene_task.done():
                self._scene_task = asyncio.ensure_future(self._scene_changed_mid_reply())

    async def _scene_changed_mid_reply(self) -> None:
        """The place changed while a reply was being prepared. A reply nobody has heard yet starts again with the
        new scene; one already being heard stops after the current line, so nothing written for the old place is
        said in the new one."""
        async with self._lock:
            if self.ended or self.state is not State.NPC_TURN or self._run is None:
                return
            if self.context.location_changes == self._turn_scene:
                return
            self._turn_image = None
            self._last_now = ""
            if self._handed_out == 0 and self.history and self.history[-1].role == "user":
                await self._cancel_run()
                last = self.history[-1]
                last.meta["notes"] = self._turn_notes()
                last.text = self._compose(last.meta.get("said", []), last.meta["notes"])
                log.info(say("对话：回答还没念出来就换了地点，按新地点重新回答",
                             "Conversation: the place changed before the reply was heard; answering for the new place"))
                self._begin_turn(voice_timing=self._turn_voice_timing)
                if self._scene_note_due:
                    self._scene_note_due = False
                    self.compactor.scene_changed()
                return
            await self._cancel_run()
            self.state = State.PLAYER_TURN
            log.info(say("对话：换了地点，后面为旧地点写的话不念了", "Conversation: the place changed; the rest of the "
                         "reply, written for the old place, is dropped"))

    def set_characters(self, characters: list[Character],
                       remove_missing: bool = True) -> tuple[list[Character], list[Character]]:
        """Replace the participants with `characters` (the game always sends the full list). With
        remove_missing=False, or when the list holds no NPC at all, nobody is removed: an incomplete list from the
        game must not empty the conversation. Returns (added, removed)."""
        removed: list[Character] = []
        if remove_missing and any(not c.is_player for c in characters):
            removed = self.roster.keep_only({c.key for c in characters})
        added, _ = self.roster.add_or_update(characters)
        if added or removed:
            self._memories = self.deps.memory.memories_for(self.world_id, self.roster.npcs)
        return added, removed

    # ---- player ----

    def _player_name(self) -> str:
        player = self.roster.player
        return player.name if player else ("玩家" if self.language == "zh" else "the player")

    def _merged_prefix(self) -> str:
        return self.text("merged", player=self._player_name(), n=0).split("0")[0]

    def is_goodbye(self, text: str) -> bool:
        plain = _PUNCT.sub("", text or "").lower()
        if not plain:
            return False
        for keyword in self.settings["end_keywords"]:
            word = _PUNCT.sub("", keyword).lower()
            if word and (plain == word or (word in plain and len(plain) <= len(word) + 4)):
                return True
        return False

    async def start(self, greet: bool = True) -> None:
        """Begin the conversation. greet=False waits for the player (used when a conversation is rebuilt from a
        player request after the server lost it)."""
        async with self._lock:
            if self.state is not State.STARTING:
                return
            player = self._player_name()
            if self.kind == RADIANT:
                self._add_user("", system_note=self.text("radiant_start"))
                self._begin_turn()
            elif greet and self.settings["automatic_greeting"]:
                key = "greet_multi" if self.multi else "greet_single"
                self._add_user("", system_note=self.text(key, player=player))
                self._begin_turn()
            else:
                self.state = State.PLAYER_TURN

    async def player_input(self, text: str, *, image_url: str | None = None) -> None:
        text = (text or "").strip()
        self.touch()
        if not text:
            return
        text, changes = NameFixer(self.settings["stt_name_fixes"]).fix(text)
        if changes:
            log.info(say(f"语音识别：改正了听错的名字（{'，'.join(changes)}）",
                         f"Speech recognition: fixed misheard names ({', '.join(changes)})"))
        async with self._lock:
            if self.ended:
                return
            self._clear_playback()
            voice_timing, self._voice_input_timing = self._voice_input_timing, None
            self._cancel_banter()
            self._banter_rounds = 0
            self.last_error = None
            if self.is_goodbye(text):
                await self._cancel_run()
                self._add_user(text)
                self._record_player(text)
                await self._goodbye()
                return
            if self.state is State.NPC_TURN and self._run is not None:
                if self._handed_out == 0 and self.history and self.history[-1].role == "user":
                    # nothing heard yet: answer both inputs together
                    await self._cancel_run()
                    last = self.history[-1]
                    said = list(last.meta.get("said", [])) + [text]
                    last.meta["said"] = said
                    last.system_made = False
                    if self.context.location_changes != self._turn_scene:
                        self._last_now = ""
                        notes = self._turn_notes()
                    else:
                        notes = [n for n in last.meta.get("notes", []) if not n.startswith(self._merged_prefix())]
                    if len(said) > 1:
                        notes.append(self.text("merged", player=self._player_name(), n=len(said)))
                    last.meta["notes"] = notes
                    last.text = self._compose(said, notes)
                    self._record_player(text)
                    log.info(say(f"对话：上一句还没回，又说了一句，两句一起回答（共 {len(said)} 句）",
                                 f"Conversation: new input before the reply started; answering {len(said)} inputs "
                                 f"together"))
                    self._begin_turn(image_url=image_url or self._turn_image, voice_timing=voice_timing)
                    return
                if self.settings["interrupt_mode"] == "finish_turn":
                    self._pending_inputs.append(text)
                    self._pending_image = image_url or self._pending_image
                    self._record_player(text)
                    return
                await self._cancel_run()
                self._notes.append(self.text("interrupted", player=self._player_name()))
            self._add_user(text)
            self._record_player(text)
            self._begin_turn(image_url=image_url, voice_timing=voice_timing)

    def voice_recognized(self, released: float, recognized: float, segments: int) -> None:
        self._voice_input_timing = (released, recognized, segments)

    def player_activity(self, speaking: bool) -> None:
        """The player started or stopped talking (push-to-talk held, voice detected). Pauses the group-chat timer."""
        if self.player_speaking != speaking:
            self.player_speaking = speaking
            if not speaking:
                self._player_released_at = asyncio.get_running_loop().time()
            self._player_activity_changed.set()
            self._player_activity_changed = asyncio.Event()
        self.touch()

    async def npcs_continue(self) -> bool:
        """The player stayed silent in a group conversation: the NPCs go on. False when not allowed now."""
        async with self._lock:
            if (self.state is not State.PLAYER_TURN or self.paused or self.player_speaking
                    or not self.roster.multiple_npcs or not self.roster.contains_player
                    or self._banter_rounds >= self.settings["group_max_rounds"]):
                return False
            self._banter_rounds += 1
            log.info(say(f"多人对话：玩家没说话，NPC 们接着聊（第 {self._banter_rounds}/{self.settings['group_max_rounds']} 次）",
                         f"Group chat: the player is silent, the NPCs go on ({self._banter_rounds}/"
                         f"{self.settings['group_max_rounds']})"))
            self._add_user("", system_note=self.text("banter", player=self._player_name()), banter=True)
            self._begin_turn()
            return True

    # ---- output ----

    def wake_output(self) -> None:
        if self._run is not None:
            self._run.output.wake()

    def _clear_playback(self) -> None:
        self._playing = None
        self._playback_changed.set()

    async def acknowledge_line(self, line_id: str, played_ms: float | None = None) -> bool:
        """Commit a line after playback, or estimate the heard prefix of an interrupted line."""
        async with self._lock:
            line = self._playing
            if line is None or line.playback_id != line_id:
                return self._last_ack == (line_id, played_ms)
            self._commit_playback(line, played_ms)
            self._clear_playback()
            self.touch()
            return True

    def _commit_playback(self, line: Line, played_ms: float | None) -> None:
        if played_ms is None or played_ms >= line.duration * 1000:
            self._record_line(line)
        elif played_ms > 0 and line.duration > 0:
            count = int(len(line.text) * played_ms / (1000 * line.duration))
            if count:
                self._record_line(replace(line, text=line.text[:count].rstrip() + "…"))
        self._last_ack = (line.playback_id, played_ms)

    async def interrupt(self, line_id: str | None = None, played_ms: float | None = None) -> bool:
        async with self._lock:
            if line_id is not None and self._last_interrupt == (line_id, played_ms):
                return True
            if self.ended:
                return line_id is None or self._last_ack == (line_id, played_ms)
            if line_id is not None and not line_id.startswith(f"{self._gen}:"):
                return False
            if line_id is not None and self._last_ack != (line_id, played_ms):
                line = self._playing
                if line is None or line.playback_id != line_id:
                    line = self._run.streamed_line(line_id) if isinstance(self._run, TurnRun) and played_ms is not None else None
                if line is None:
                    return False
                self._commit_playback(line, played_ms)
            if line_id is not None:
                self._last_interrupt = (line_id, played_ms)
            self._clear_playback()
            await self._cancel_run()
            self._cancel_banter()
            self.state = State.PLAYER_TURN
            self.touch()
            return True

    async def respond_to_events(self) -> bool:
        async with self._lock:
            if self.state is not State.PLAYER_TURN or not self.roster.npcs:
                return False
            self._cancel_banter()
            self._add_user("")
            self._begin_turn()
            return True

    async def next_item(self, timeout: float | None = 20.0, *, blocked: Callable[[], bool] | None = None) -> Any:
        self.touch()
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + timeout
        while True:
            if self.state is State.ENDED:
                return End(self.end_reason)
            if blocked is not None and blocked():
                return KeepAlive()
            if self.state is State.PLAYER_TURN:
                return PlayerTurn(self.last_error)
            if self._scene_task is not None and not self._scene_task.done():
                await asyncio.wait((self._scene_task,))
                continue
            if self._playing is not None:
                self._playback_changed.clear()
                try:
                    remaining = None if deadline is None else max(0.0, deadline - loop.time())
                    await asyncio.wait_for(self._playback_changed.wait(), remaining)
                except asyncio.TimeoutError:
                    return KeepAlive()
                continue
            run = self._run
            if run is None:
                async with self._lock:  # a reply may be restarting right now
                    pass
                if self._run is None:
                    return KeepAlive()
                continue
            remaining = None if deadline is None else max(0.0, deadline - loop.time())
            item = await run.next(remaining, blocked)
            if item is CLOSED:
                async with self._lock:
                    pass
                if deadline is not None and loop.time() >= deadline:
                    return KeepAlive()
                continue
            if item is None:
                return KeepAlive()
            async with self._lock:
                if run is not self._run or getattr(item, "gen", run.gen) != self._gen:
                    continue  # from a turn that was replaced meanwhile
                if (self.context.location_changes != self._turn_scene and self._scene_task is not None
                        and not self._scene_task.done()):
                    continue
                if blocked is not None and blocked():
                    run.output.push_front(item)
                    return KeepAlive()
                result = await self._deliver(item)
            if result is not None:
                return result

    async def _deliver(self, item: Any) -> Any | None:
        if isinstance(item, Line):
            timings = getattr(self._run, "timings", None)
            if timings is not None and timings.first_delivery is None:
                timings.first_delivery = asyncio.get_running_loop().time()
            self._handed_out += 1
            self._remember_dispatched_actions(item.actions)
            if self.playback_ack:
                self._playing = item
            else:
                self._record_line(item)
            self._last_line_end = asyncio.get_running_loop().time() + item.duration
            if item.ends_conversation:
                self._run = ScriptedRun(self._gen, [TurnDone("goodbye", self._gen)])
            return item
        if isinstance(item, ActionItem):
            self._remember_dispatched_actions(item.actions)
            timings = getattr(self._run, "timings", None)
            if timings is not None and timings.first_action is None:
                timings.first_action = asyncio.get_running_loop().time()
            return item
        if isinstance(item, TurnDone):
            return await self._after_turn(item)
        return None

    def _remember_dispatched_actions(self, actions: list[dict]) -> None:
        if not actions:
            return
        user = next((message for message in reversed(self.history) if message.role == "user"), None)
        if user is not None:
            sent = user.meta.setdefault("dispatched_actions", set())
            sent.update(json.dumps(payload, sort_keys=True, ensure_ascii=False) for payload in actions)

    def action_already_dispatched(self, payload: dict) -> bool:
        user = next((message for message in reversed(self.history) if message.role == "user"), None)
        return bool(user and json.dumps(payload, sort_keys=True, ensure_ascii=False)
                    in user.meta.get("dispatched_actions", ()))

    async def _after_turn(self, done: TurnDone) -> Any | None:
        run = self._run
        if run is not None and getattr(run, "timings", None) is not None:
            self.timings.append(run.timings)
            self._log_timings(run.timings)
        parser = getattr(run, "parser", None)
        if parser is not None and parser.discarded_names:
            names = "、".join(dict.fromkeys(parser.discarded_names))
            npcs = "、".join(c.name for c in self.roster.npcs)
            self._notes.append(self.text("discarded", names=names, npcs=npcs))
        self._run = None
        if done.outcome == "goodbye":
            await self._end_locked(reason="goodbye")
            return End("goodbye")
        if done.outcome in ("gave_up", "failed") and self._handed_out == 0:
            self.last_error = done.outcome
            self.state = State.PLAYER_TURN
            if done.outcome == "failed" and done.error is not None:
                log.warning(say(f"对话：这一句没有回答（{short_error(done.error)}），轮到玩家",
                                f"Conversation: no reply this time ({short_error(done.error)}); the player's turn"))
            return PlayerTurn(done.outcome)
        if done.outcome == "stalled":
            self.last_error = None
        if (done.outcome == "ok" and self._handed_out == 0 and parser is not None and not parser.emitted
                and not getattr(run, "action_count", 0) and not self._end_requested and not self._retried
                and not self.is_banter_turn() and self.kind != RADIANT):
            self._retried = True
            reasons = "、".join(dict.fromkeys(r for r, _ in parser.dropped)) or say("空回答", "empty")
            log.warning(say(f"对话：回答里没有能说出口的话（{reasons}），再问一次",
                            f"Conversation: the reply had nothing to say aloud ({reasons}); asking once more"))
            self._begin_turn(retry=True)
            return None
        if self._end_requested:
            self._end_requested = False
            await self._end_locked(reason="npc_ended")
            return End("npc_ended")
        if self._pending_inputs:
            said, self._pending_inputs = self._pending_inputs, []
            image, self._pending_image = self._pending_image, None
            self._add_user_lines(said)
            self._begin_turn(image_url=image)
            return None
        if self.kind == RADIANT:
            self._radiant_rounds += 1
            if self._radiant_rounds >= self.settings["radiant_max_rounds"]:
                await self._end_locked(reason="radiant_done")
                return End("radiant_done")
            self._add_user("", system_note=self.text("radiant_next"))
            self._begin_turn()
            return None
        self.state = State.PLAYER_TURN
        self._maybe_start_banter()
        return PlayerTurn()

    # ---- turns ----

    def _compose(self, said: list[str], notes: list[str]) -> str:
        label = ""
        if said and self.multi and self.roster.contains_player:
            label = f"{self._player_name()}：" if self.language == "zh" else f"{self._player_name()}: "
        return user_message(notes, said, label)

    def _combat_notes(self) -> list[str]:
        fighting = {c.name for c in self.roster.npcs if c.in_combat}
        notes = []
        if fighting - self._fighting:
            sep = "、" if self.language == "zh" else ", "
            names = sep.join(n for n in (c.name for c in self.roster.npcs) if n in fighting)
            notes.append(self.text("fighting", names=names if self.language == "zh" else
                                   names + (" are" if len(fighting) > 1 else " is")))
        elif self._fighting and not fighting:
            notes.append(self.text("fight_over"))
        self._fighting = fighting
        return notes

    def _turn_notes(self) -> list[str]:
        notes = list(self._notes)
        self._notes = []
        now = self.context.describe_now()
        if now and now != self._last_now:
            notes.insert(0, now)
            self._last_now = now
        events, scene_note = self.context.take_events(self.settings["max_events_per_turn"], self._player_name(),
                                                      party={c.name for c in self.roster},
                                                      max_age=self.settings["events_max_age_seconds"])
        if scene_note:
            notes.append(scene_note)
            self._scene_note_due = True
        notes.extend(self._combat_notes())
        notes.extend(events)
        return notes

    def _add_user(self, text: str, system_note: str = "", banter: bool = False) -> None:
        """Add the player's message (or a stand-in for greetings and group chat) with the notes due this turn.
        meta['said'] holds only what the player really said, so a later input can replace a stand-in."""
        notes = self._turn_notes()
        said = [text] if text else []
        if system_note:
            notes.append(system_note)
        self.history.append(HistoryMessage("user", self._compose(said, notes), system_made=not text,
                                           meta={"said": said, "notes": notes, "banter": banter,
                                                 "transcript_end": len(self.transcript)}))
        self._after_user_added()

    def _add_user_lines(self, said: list[str]) -> None:
        notes = self._turn_notes()
        self.history.append(HistoryMessage("user", self._compose(said, notes),
                                           meta={"said": said, "notes": notes, "transcript_end": len(self.transcript)}))
        self._after_user_added()

    def _after_user_added(self) -> None:
        if self._scene_note_due:
            self._scene_note_due = False
            self.compactor.scene_changed()

    def _stamp(self) -> None:
        if self.history:
            self.history[-1].meta["transcript_end"] = len(self.transcript)

    def _record_player(self, text: str) -> None:
        player = self.roster.player
        self.transcript.append(TranscriptLine(player.name if player else "", text, is_player=True))
        self._stamp()

    def _record_line(self, line: Line) -> None:
        self.transcript.append(TranscriptLine(line.speaker.name, line.text, is_narration=line.is_narration))
        if line.is_narration:
            self._stamp()
            return
        last = self.history[-1] if self.history else None
        if last is None or last.role != "assistant" or last.meta.get("gen") != line.gen:
            last = HistoryMessage("assistant", meta={"gen": line.gen})
            self.history.append(last)
        last.lines.append(TranscriptLine(line.speaker.name, line.text))
        self._stamp()

    def _system_prompt(self) -> str:
        self._refresh_memories()
        actions_text = ""
        if self.deps.actions is not None:
            actions_text = self.deps.actions.prompt_text(self)
        return self._builder.build_system(self.roster, self.context, world_id=self.world_id, world=self.deps.world,
                                          memories=self._memories, actions_text=actions_text, summary=self.summary)

    def turn_player_text(self) -> str:
        """What the player really said for the reply being prepared ("" for greetings and group chat)."""
        last = self.history[-1] if self.history else None
        if last is None or last.role != "user":
            return ""
        return "\n".join(last.meta.get("said", []))

    def is_banter_turn(self) -> bool:
        last = self.history[-1] if self.history else None
        return bool(last is not None and last.role == "user" and last.meta.get("banter"))

    def addressed_npcs(self, text: str) -> list[str]:
        """NPCs the player calls by name in `text` (only meaningful with several NPCs)."""
        if not text or not self.roster.multiple_npcs:
            return []
        return [c.name for c in self.roster.npcs if self.roster.named_in(text, c)]

    def recent_line_keys(self, count: int = 30) -> set[str]:
        lines = [l for l in self.transcript if not l.is_player][-count:]
        return {normalize(l.text) for l in lines}

    def _begin_turn(self, retry: bool = False, image_url: str | None = None,
                    voice_timing: tuple[float, float, int] | None = None) -> None:
        if not retry:
            self._turn_image = image_url
            self._turn_voice_timing = voice_timing
        self._gen += 1
        self._handed_out = 0
        self._retried = retry
        self._turn_scene = self.context.location_changes
        self.state = State.NPC_TURN
        budget = max(1000, self.settings["llm_context_tokens"] - ANSWER_RESERVE_TOKENS)
        said = self.turn_player_text()
        addressed = self.addressed_npcs(said)
        actions = self.deps.actions
        fast_items = actions.immediate(self, self._gen) if actions is not None and not retry else []
        tail = self._builder.reminder(self.roster, banter=self.is_banter_turn(), addressed=addressed)
        if retry:
            tail = tail.replace("</reminder>", self.text("retry") + "</reminder>")
        messages, dropped = self._builder.fit(self._system_prompt(), self.history, self.multi, budget, tail=tail)
        if self._turn_image and messages and messages[-1]["role"] == "user":
            messages[-1]["content"] = [
                {"type": "text", "text": messages[-1]["content"]},
                {"type": "image_url", "image_url": {"url": self._turn_image}},
            ]
        if dropped:
            log.warning(say(f"对话：提示词超出上限，这次请求没带最早的 {dropped} 条消息（摘要还没写好）",
                            f"Conversation: over the token budget; this request leaves out the oldest {dropped} "
                            "messages (the summary is not ready yet)"))
        in_conversation = {c.name for c in self.roster}
        parser = ResponseParser(
            self.roster, narration_mode=self.settings["narration_mode"],
            min_chars=self.settings["min_sentence_chars"], max_chars=self.settings["max_sentence_chars"],
            max_sentences=self.settings["max_sentences_per_response"],
            refusal_phrases=self.settings["refusal_phrases"],
            action_keywords=actions.keywords(self) if actions is not None else None,
            action_names=actions.action_names(self) if actions is not None else None,
            other_names=[n.name for n in self.context.nearby if n.name not in in_conversation],
            first_clause_chars=self.settings["first_clause_chars"],
            multi_npc=self.multi, recent_lines=self.recent_line_keys(),
            blocked_terms=actions.blocked_terms(self) if actions is not None else None)
        tools = actions.tools(self) if actions is not None else None
        on_keyword = (lambda kw: actions.on_keyword(self, kw)) if actions is not None else None
        on_finish = None
        on_rejected = None
        if actions is not None:
            gen = self._gen

            async def on_finish(calls):  # noqa: E306
                return await actions.on_tool_calls(self, calls, gen)

            def on_rejected():  # noqa: E306
                actions.tools_rejected(str(self.settings["llm_api_url"]))
                return actions.keyword_map(self), actions.keyword_instructions(self)
        self._run = TurnRun(self._gen, self.deps.chain, messages, parser, self.deps.tts, self.language, tools=tools,
                            tts_parallel=self.settings["tts_parallel"], tts_timeout=self.settings["tts_timeout"],
                            tts_retries=self.settings["tts_retries"], on_keyword=on_keyword, on_finish=on_finish,
                            on_tools_rejected=on_rejected, on_text=self.on_text, on_pcm=self.on_pcm,
                            first_line_grace=self.settings["first_line_grace_ms"] / 1000).start()
        if self._turn_voice_timing is not None:
            timings = self._run.timings
            timings.voice_released, timings.voice_recognized, timings.voice_segments = self._turn_voice_timing
        for item in fast_items:
            self._run.output.push(item)
        self.compactor.check(self._run.timings.prompt_tokens, budget)

    def request_end(self) -> None:
        """The model decided the conversation is over (end_conversation action): end after this reply."""
        self._end_requested = True

    async def _cancel_run(self) -> None:
        run, self._run = self._run, None
        if run is not None and self.on_cancel is not None:
            self.on_cancel()
        if run is not None:
            await run.cancel()
            if getattr(run, "timings", None) is not None and run.timings.finished is None:
                run.timings.outcome = "cancelled"

    async def _goodbye(self) -> None:
        npc = self.roster.default_speaker() or self.roster.last_added
        if npc is None:
            await self._end_locked(reason="goodbye")
            return
        text = self.settings["goodbye_line"].strip() or self.text("goodbye")
        try:
            clip = await asyncio.wait_for(self.deps.tts.synthesize(text, npc, self.language),
                                          self.settings["tts_timeout"])
        except Exception:
            clip = await SilentTTS().synthesize(text, npc, self.language)
        self._gen += 1
        self._handed_out = 0
        self.state = State.NPC_TURN
        self._run = ScriptedRun(self._gen, [Line(npc, text, clip, self._gen, 0, ends_conversation=True)])

    # ---- group chat timer ----

    def _maybe_start_banter(self) -> None:
        seconds = self.settings["group_silence_seconds"]
        if (seconds <= 0 or self.paused or not self.voice_input or not self.roster.multiple_npcs or not self.roster.contains_player
                or self._banter_rounds >= self.settings["group_max_rounds"]):
            return
        self._banter_task = asyncio.ensure_future(self._banter_after(seconds))

    async def _banter_after(self, seconds: float) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        while True:
            changed = self._player_activity_changed
            if self.player_speaking:
                await changed.wait()
                continue
            silence_since = max(started, self._last_line_end, self._player_released_at)
            remaining = silence_since + seconds - loop.time()
            if remaining <= 0:
                break
            try:
                await asyncio.wait_for(changed.wait(), remaining)
            except asyncio.TimeoutError:
                continue
        self._banter_task = None
        await self.npcs_continue()

    def _cancel_banter(self) -> None:
        task, self._banter_task = self._banter_task, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    # ---- end ----

    async def end(self, game_days: float | None = None, reason: str = "") -> ConversationRecord:
        async with self._lock:
            return await self._end_locked(game_days, reason)

    async def _end_locked(self, game_days: float | None = None, reason: str = "") -> ConversationRecord:
        if self._record is not None:
            return self._record
        self.state = State.ENDED
        self.end_reason = reason or "ended"
        self._clear_playback()
        self._cancel_banter()
        await self._cancel_run()
        self.compactor.cancel()
        if self._scene_task is not None and not self._scene_task.done() and \
                self._scene_task is not asyncio.current_task():
            self._scene_task.cancel()
        if game_days is not None:
            self.context.game_days = float(game_days)
        self._record = ConversationRecord(self.id, self.world_id, self.roster.characters, list(self.transcript),
                                          started_at=self.started_at, ended_at=time.time(),
                                          game_days=self.context.game_days, hour=self.context.hour,
                                          location=self.context.location, language=self.language,
                                          summary=self.summary, summary_covers=self.compactor.covers_transcript)
        log.info(say(f"对话结束（{self.end_reason}），{len(self.transcript)} 句", f"Conversation ended "
                     f"({self.end_reason}), {len(self.transcript)} lines"))
        self._save_task = asyncio.ensure_future(self._save(self._record))
        for callback in self._on_end:
            try:
                callback(self._record)
            except Exception:
                log.exception("end callback failed")
        return self._record

    async def _save(self, record: ConversationRecord) -> None:
        try:
            await self.deps.memory.save(record)
        except Exception as error:
            log.error(say(f"记忆没能保存：{short_error(error)}", f"memory could not be saved: {short_error(error)}"))

    async def wait_saved(self, timeout: float | None = None) -> bool:
        task = self._save_task
        if task is None:
            return True
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def cancel_save(self) -> None:
        task = self._save_task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _log_timings(self, t: TurnTimings) -> None:
        d = t.as_dict()
        log.info(say(f"本轮：{d['model'] or '-'}，开口 {d['first_output_s']} 秒，第一句文字 {d['first_line_s']} 秒，"
                     f"第一句语音 {d['first_audio_s']} 秒，{d['lines']} 句，提示词约 {d['prompt_tokens']} token",
                     f"Turn: {d['model'] or '-'}, first output {d['first_output_s']} s, first line "
                     f"{d['first_line_s']} s, first audio {d['first_audio_s']} s, {d['lines']} lines, "
                     f"about {d['prompt_tokens']} prompt tokens"))
