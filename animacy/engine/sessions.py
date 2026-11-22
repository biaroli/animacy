"""Running conversations, keyed by session id. The Skyrim / Fallout 4 game route uses the session 'default'; the
native API can run several at once.

Starting a session that is already running ends the old conversation first (its memory is saved). A watchdog ends
conversations whose lines the game stopped collecting (crash, lost replies) after `idle_end_seconds`; a conversation
waiting for the player is never ended by it.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from animacy.core.log import say
from animacy.engine.characters import Roster
from animacy.engine.context import Context
from animacy.engine.conversation import Conversation, EngineDeps, State
from animacy.engine.memory_base import ConversationRecord
from animacy.llm.errors import short_error

log = logging.getLogger("animacy.engine")
DEFAULT_SESSION = "default"
SAVE_WAIT_SECONDS = 0.5  # long enough for the transcript; the summary lands later and is picked up at the next turn


class SessionError(Exception):
    """A request about a session that cannot be served. Carries a short message in both languages."""

    def __init__(self, code: str, zh: str, en: str):
        self.code, self.zh, self.en = code, zh, en
        super().__init__(en)

    def message(self) -> str:
        return say(self.zh, self.en)


class SessionManager:
    def __init__(self, deps: EngineDeps):
        self.deps = deps
        self.sessions: dict[str, Conversation] = {}
        self._previous: list[Conversation] = []
        self._watchdog: asyncio.Task | None = None

    def get(self, session_id: str = DEFAULT_SESSION) -> Conversation:
        conversation = self.sessions.get(session_id)
        if conversation is None or conversation.ended:
            raise SessionError("no_conversation", "现在没有进行中的对话", "there is no conversation running")
        return conversation

    def find(self, session_id: str = DEFAULT_SESSION) -> Conversation | None:
        conversation = self.sessions.get(session_id)
        return conversation if conversation is not None and not conversation.ended else None

    async def start(self, roster: Roster, context: Context, *, session_id: str = DEFAULT_SESSION,
                    world_id: str = "", input_mode: str = "text", conversation_id: str | None = None,
                    auto_start: bool = True, deps: EngineDeps | None = None,
                    playback_ack: bool = False) -> Conversation:
        if not roster.npcs:
            raise SessionError("no_npc", "对话里没有 NPC", "the conversation has no NPC")
        deps = deps or self.deps
        old = self.sessions.get(session_id)
        if old is not None and not old.ended:
            log.info(say("开始新对话前先结束上一个", "ending the previous conversation before starting a new one"))
            await old.end(reason="replaced")
        await self._wait_previous_saves(world_id)
        try:
            conversation = Conversation(deps, roster, context, world_id=world_id, conversation_id=conversation_id,
                                        input_mode=input_mode, playback_ack=playback_ack)
        except Exception as error:
            log.exception("could not create the conversation")
            raise SessionError("start_failed", f"对话没能开始：{short_error(error)}",
                               f"the conversation could not start: {short_error(error)}") from error
        self.sessions[session_id] = conversation
        self._previous.append(conversation)
        retry = getattr(deps.memory, "retry_pending_soon", None)
        if retry is not None:
            retry(world_id)  # conversations whose memory could not be written last time
        if auto_start:
            await conversation.start()
        return conversation

    async def end(self, session_id: str = DEFAULT_SESSION, game_days: float | None = None,
                  reason: str = "") -> ConversationRecord | None:
        conversation = self.sessions.get(session_id)
        if conversation is None:
            return None
        return await conversation.end(game_days, reason or "ended")

    async def _wait_previous_saves(self, world_id: str) -> None:
        """Memories of a conversation that just ended should be on disk before the next one loads them."""
        pending = [c for c in self._previous if c.ended and c.world_id == world_id]
        if not pending:
            return
        saved = await asyncio.gather(*(c.wait_saved(SAVE_WAIT_SECONDS) for c in pending))
        done = {c for c, finished in zip(pending, saved) if finished}
        self._previous = [c for c in self._previous if c not in done]
        if not all(saved):
            log.warning(say("上一段对话的记忆还在保存，先开始新对话", "the previous memory is still being saved; "
                            "starting anyway"))

    async def check_idle(self) -> list[str]:
        """End conversations whose lines the game stopped collecting for idle_end_seconds. A conversation waiting
        for the player is left alone: the game sends nothing until the player types or speaks, which can take
        any length of time. Returns the ended session ids."""
        limit = self.deps.settings["idle_end_seconds"]
        if limit <= 0:
            return []
        now = self.deps.clock.now()
        ended = []
        for session_id, conversation in list(self.sessions.items()):
            if conversation.ended or conversation.state is State.PLAYER_TURN:
                continue
            if now - conversation.last_touch > limit:
                log.warning(say(f"NPC 有话要说，游戏却 {limit:g} 秒没来取，结束对话并保存记忆",
                                f"the game has not collected the NPC's lines for {limit:g} s; ending the "
                                f"conversation and saving memories"))
                await conversation.end(reason="idle")
                ended.append(session_id)
        return ended

    def start_watchdog(self, interval: float = 10.0) -> None:
        async def loop() -> None:
            while True:
                await asyncio.sleep(interval)
                try:
                    await self.check_idle()
                except Exception:
                    log.exception("idle check failed")

        if self._watchdog is None or self._watchdog.done():
            self._watchdog = asyncio.ensure_future(loop())

    def status(self) -> list[dict[str, Any]]:
        return [dict(c.status(), session=sid) for sid, c in self.sessions.items() if not c.ended]

    async def close(self) -> None:
        if self._watchdog is not None:
            self._watchdog.cancel()
            await asyncio.gather(self._watchdog, return_exceptions=True)
        for conversation in list(self.sessions.values()):
            if not conversation.ended:
                await conversation.end(reason="shutdown")
        pending = list(self._previous)
        await asyncio.gather(*(conversation.wait_saved(SAVE_WAIT_SECONDS) for conversation in pending))
        await asyncio.gather(*(conversation.cancel_save() for conversation in pending))
