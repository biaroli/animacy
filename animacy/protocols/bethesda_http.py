"""The HTTP route the Skyrim and Fallout 4 game scripts call on port 4999, translated into engine calls.

The scripts end a conversation whenever a reply has the type "error", so a request that fails in the middle
of a conversation is answered with a reply that keeps it going (the game polls again or asks the player),
and a player request for a conversation this server no longer has rebuilds it from the participants and
context the request carries.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from aiohttp import web

from animacy.core.log import say
from animacy.core.secrets import redact
from animacy.engine.characters import Roster
from animacy.engine.context import Context, parse_location_event
from animacy.engine.conversation import Conversation
from animacy.engine.pipeline import ActionItem, End, KeepAlive, Line, PlayerTurn
from animacy.engine.sessions import DEFAULT_SESSION, SessionError, SessionManager
from animacy.engine.tts import SilentTTS
from animacy.games.character_db import CharacterDB
from animacy.games.voice_drop import VoiceDrop
from animacy.protocols import bethesda_keys as k
from animacy.protocols.payloads import actors, context_values, flag, list_value, number, object_value
from animacy.voice.playback import LocalPlayback
from animacy.voice.ptt import PushToTalk

log = logging.getLogger("animacy.game")
Transcribe = Callable[[Conversation], Awaitable[str]]
Observe = Callable[[Conversation, str], Awaitable[str | None]]
PTTFactory = Callable[[Conversation], PushToTalk]
PTT_HANDOFF_SECONDS = 5.0
_ACTOR_FIELDS = {
    "name": "actor_name", "base_id": "actor_baseid", "ref_id": "actor_refid", "gender": "actor_gender",
    "race": "actor_race", "is_player": "actor_is_player", "voice_type": "actor_voicetype",
    "relationship_rank": "actor_relationshiprank", "in_combat": "actor_is_in_combat",
    "is_enemy": "actor_is_enemy", "equipment": "equipment", "custom_values": "actor_custom_values",
}
_CONTEXT_FIELDS = {
    "location": "location", "hour": "time", "game_days": "gamedays", "nearby": "nearby_actors",
    "custom": "custom_context_values", "flags": "config_settings", "events": "ingame_events",
}


@dataclass
class ReplyFiller:
    conversation_id: str
    generation: int
    due: float
    task: asyncio.Task | None = None


def _reply(kind: str, data: dict | None = None) -> dict:
    return {k.REPLY: kind} if data is None else {k.REPLY: kind, kind: data}


def error_reply(message: str) -> dict:
    return {k.REPLY: "error", k.MESSAGE: redact(message)}


def _lookup(payload: dict, fields: dict[str, str]) -> dict:
    return {key: payload[k.PREFIX + wire] for key, wire in fields.items() if k.PREFIX + wire in payload}


def _actor_rows(value: Any) -> list[dict]:
    """Actor rows in Animacy's field names. Rows that are not objects become empty rows, which the actor parser
    then skips, so one damaged row never costs the whole request."""
    rows = []
    for raw in value if isinstance(value, list) else []:
        row = _lookup(raw if isinstance(raw, dict) else {}, _ACTOR_FIELDS)
        for key in ("ref_id", "base_id"):
            raw_id = row.get(key)
            if isinstance(raw_id, str) and re.fullmatch(r"[+-]?\d+", raw_id):
                row[key] = int(raw_id)
        custom = row.get("custom_values")
        custom = custom if isinstance(custom, dict) else {}
        row["custom_values"] = {**custom, **_lookup(custom, {
            "description": "pc_description", "pc_voicemodel": "pc_voicemodel", "pc_voiceplayerinput": "pc_voiceplayerinput",
        })}
        rows.append(row)
    return rows


def _context(raw: Any, db: CharacterDB, language: str) -> dict:
    raw = object_value(raw, k.CONTEXT)
    data = _lookup(raw, _CONTEXT_FIELDS)
    weather = raw.get(k.PREFIX + "weather")
    for key in ("weather_id", "weather_classification"):
        if k.PREFIX + key in raw:
            data[key] = raw[k.PREFIX + key]
        if isinstance(weather, dict) and k.PREFIX + key in weather:
            data[key] = weather[k.PREFIX + key]
    if isinstance(weather, str):
        data["weather"] = weather
    if data.get("events"):
        data["events"] = [
            {"text": event, "key": "location", "context_only": True}
            if isinstance(event, str) and parse_location_event(event) else event
            for event in list_value(data["events"], "in-game events")
        ]
    return context_values(data, db, language)


def _lenient_context(raw: Any, db: CharacterDB, language: str) -> dict:
    """The context of a game request. A field that cannot be read is left out; the rest still applies."""
    try:
        return _context(raw, db, language)
    except (ValueError, TypeError, OverflowError) as error:
        if not isinstance(raw, dict):
            log.warning(say("游戏发来的环境信息不是对象，这次不更新环境", "Game context is not an object; skipped"))
            return {}
        out: dict = {}
        skipped = []
        for key, value in raw.items():
            try:
                out.update(_context({key: value}, db, language))
            except (ValueError, TypeError, OverflowError):
                skipped.append(str(key))
        log.warning(say(f"游戏发来的环境信息里有读不了的字段，已跳过：{'、'.join(skipped) or error}",
                        f"Skipped unreadable game context fields: {', '.join(skipped) or error}"))
        return out


def _response_for_failure(kind: Any) -> dict:
    """What to answer when a request could not be handled. The game ends the conversation on an 'error' reply,
    so mid-conversation requests get a reply that keeps it going: the game polls again or asks the player."""
    if kind == k.CONTINUE:
        return _reply(k.NPC_TALK)
    if kind in (k.INPUT, k.TRANSCRIPTION_REPLY):
        return _reply(k.PLAYER_TALK)
    if kind == k.END:
        return _reply(k.END)
    return error_reply(say("处理游戏请求失败，请查看 Animacy 日志", "Game request failed. See the Animacy log."))


class BethesdaClient:
    def __init__(self, sessions: SessionManager, db: CharacterDB, voice: VoiceDrop, *,
                 transcribe: Transcribe | None = None, observe: Observe | None = None,
                 playback: LocalPlayback | None = None, ptt_factory: PTTFactory | None = None):
        self.sessions = sessions
        self.db = db
        self.voice = voice
        self.settings = sessions.deps.settings
        self.transcribe = transcribe
        self.observe = observe
        self.playback = playback if db.profile.family == "skyrim" else None
        self.ptt_factory = ptt_factory
        self._ptt: PushToTalk | None = None
        self._roundtrip: asyncio.TimerHandle | None = None
        self._playing_until = 0.0
        self._lifecycle = asyncio.Lock()
        self._poll = asyncio.Lock()
        self._capture = asyncio.Lock()
        self._filler: ReplyFiller | None = None
        self._filler_tasks: set[asyncio.Task] = set()
        self._world: str | None = None
        self._failures = 0

    def _actors(self, value: Any, language: str) -> tuple[list, int]:
        """Characters of a request and how many rows had to be skipped."""
        dropped: list[str] = []
        characters = actors(_actor_rows(value), self.db, language, dropped=dropped)
        if dropped:
            log.warning(say(f"游戏发来的人物里有 {len(dropped)} 个读不了（{dropped[0]}），跳过它们，其余照常",
                            f"Skipped {len(dropped)} unreadable actor entries from the game ({dropped[0]})"))
        return characters, len(dropped)

    def _attach(self, conversation: Conversation) -> None:
        if self.playback is None:
            return
        conversation.on_pcm = lambda gen, index, pcm, rate: self.playback.samples(
            conversation, gen, index, pcm, rate, allow_start=not self._ptt_blocks_output())
        conversation.on_cancel = lambda: self.playback.abort(conversation.id)
        conversation.on_end(lambda _: self.playback.abort(conversation.id)
                            if conversation.end_reason in ("game_ended", "replaced", "shutdown", "ai_paused")
                            else None)

    def _world_for_rebuild(self) -> str:
        if self._world:
            return self._world
        latest = getattr(self.sessions.deps.memory, "latest_world", None)
        return (latest() if callable(latest) else None) or "default"

    def _clear_filler(self) -> None:
        filler, self._filler = self._filler, None
        if filler is not None and filler.task is not None and not filler.task.done():
            filler.task.cancel()

    async def close(self) -> None:
        await self._stop_ptt()
        self._clear_filler()
        await asyncio.gather(*self._filler_tasks, return_exceptions=True)

    async def _stop_ptt(self) -> None:
        self._finish_handoff()
        monitor, self._ptt = self._ptt, None
        if monitor is not None:
            await monitor.close()

    def _finish_handoff(self) -> None:
        pending = self._roundtrip
        self._roundtrip = None
        if pending is not None:
            pending.cancel()
            if self._ptt is not None:
                self._ptt.resume_after_handoff()

    async def _sync_ptt(self, conversation: Conversation) -> None:
        wanted = (conversation.input_mode == "ptt" and self.settings["stt_service"] != "none"
                  and self.ptt_factory is not None and self.settings["ai_enabled"])
        if self._ptt is not None and (not wanted or self._ptt.conversation is not conversation):
            await self._stop_ptt()
        if wanted and self._ptt is None:
            self._ptt = self.ptt_factory(conversation)

    def _ptt_blocks_output(self) -> bool:
        return self._roundtrip is not None or (self._ptt is not None and self._ptt.active)

    async def _ptt_reply(self, conversation: Conversation, wait: float, *, await_press: bool = False) -> dict | None:
        monitor = self._ptt
        if monitor is None:
            return None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        while not conversation.ended:
            remaining = deadline - loop.time()
            if self._roundtrip is None:
                batch = monitor.take()
                if batch:
                    transcript = "\n".join(piece.text for piece in batch)
                    self._roundtrip = loop.call_later(PTT_HANDOFF_SECONDS, self._finish_handoff)
                    conversation.voice_recognized(batch[-1].released, max(piece.recognized for piece in batch), len(batch))
                    return {k.REPLY: k.TRANSCRIPTION_REPLY, k.TRANSCRIPT: transcript}
            blocked = self._ptt_blocks_output()
            pacing = self._playing_until - loop.time()
            playback_done = (self.playback.delivered_line_done(conversation.id)
                             if self.playback is not None and not await_press else None)
            if not await_press and not blocked and pacing <= 0 and playback_done is None:
                return None
            if await_press and not blocked and loop.time() - monitor.last_release < 0.4:
                return _reply(k.PLAYER_TALK)
            if monitor.task.done():
                return _reply(k.PLAYER_TALK) if await_press else None
            if remaining <= 0:
                return _reply(k.PLAYER_TALK if await_press and not blocked else k.NPC_TALK)
            # The Papyrus client refreshes context after receiving mantella_tts. Hold the
            # next line during that round trip, and while the current line is playing.
            if not await_press and not blocked and pacing > 0:
                remaining = min(remaining, pacing)
            await monitor.wait(remaining, playback_done)
        return _reply(k.END)

    async def _make_filler(self, conversation: Conversation, generation: int) -> Line | None:
        speaker = conversation.roster.default_speaker()
        if speaker is None:
            return None
        text = "嗯？" if conversation.language == "zh" else "Hm?"
        try:
            clip = await asyncio.wait_for(conversation.deps.tts.synthesize(text, speaker, conversation.language), 2.5)
            return None if clip.silent else Line(speaker, text, clip, generation, -1)
        except (RuntimeError, ValueError, OSError, asyncio.TimeoutError):
            return None

    def _wait(self, conversation: Conversation) -> float:
        wait = self.settings["poll_keepalive_seconds"]
        filler = self._filler
        if filler is None:
            return wait
        if filler.conversation_id != conversation.id or (filler.generation, 0) != conversation.waiting_line:
            self._clear_filler()
            return wait
        until = filler.due - asyncio.get_running_loop().time()
        if until > 0:
            return min(wait, until)
        if filler.task is None:
            filler.task = asyncio.create_task(self._make_filler(conversation, filler.generation))
            self._filler_tasks.add(filler.task)
            filler.task.add_done_callback(self._filler_tasks.discard)
        return min(wait, 0.15)

    def _take_filler(self, conversation: Conversation, item: Any) -> Line | None:
        filler = self._filler
        if filler is None or filler.conversation_id != conversation.id:
            return None
        if isinstance(item, (Line, PlayerTurn, End)):
            self._clear_filler()
        if (isinstance(item, KeepAlive) and filler.task is not None and filler.task.done()
                and (filler.generation, 0) == conversation.waiting_line):
            self._filler = None
            if not filler.task.cancelled() and (self.playback is None or not self.playback.playing):
                return filler.task.result()
        return None

    def register(self, app: web.Application) -> None:
        app.router.add_post(r"/{route:(?i:mantella)}/", self.http)
        app.router.add_post(r"/{route:(?i:mantella)}", self.http)

    async def http(self, request: web.Request) -> web.Response:
        try:
            payload = await request.json()
        except (ValueError, UnicodeError, web.HTTPRequestEntityTooLarge):
            return web.json_response(error_reply(say("请求必须是 JSON 对象", "Expected a JSON object")))
        return web.json_response(await self.handle(payload))

    async def handle(self, payload: Any) -> dict:
        kind = payload.get(k.REQUEST) if isinstance(payload, dict) else None
        try:
            data = object_value(payload, "request")
            if self.settings["show_http_debug"]:
                log.debug("%s", redact(json.dumps(data, ensure_ascii=False)))
            if kind == k.INIT:
                result = _reply(k.INITIALIZED)
            elif kind == k.START:
                result = await self._start(data)
            elif kind == k.CONTINUE:
                result = await self._continue(data)
            elif kind in (k.INPUT, k.TRANSCRIPTION_REPLY):
                result = await self._input(data)
            elif kind == k.END:
                result = await self._end(data)
            else:
                result = error_reply(say("未知的游戏请求类型", "Unknown game request type"))
            self._failures = 0
        except SessionError as error:
            log.warning("%s", error.message())
            result = _reply(k.END) if kind in (k.CONTINUE, k.INPUT, k.TRANSCRIPTION_REPLY) else \
                error_reply(error.message())
        except Exception as error:
            if isinstance(error, (ValueError, TypeError, OverflowError)):
                log.warning(say(f"游戏请求有读不了的内容（{redact(str(error))}），这次跳过，对话继续",
                                f"Unreadable game request ({redact(str(error))}); skipped, the conversation goes on"))
            else:
                log.exception("game request failed")
            result = await self._after_failure(kind)
        if self.settings["show_http_debug"]:
            log.debug("%s", redact(json.dumps(result, ensure_ascii=False)))
        return result

    async def _after_failure(self, kind: Any) -> dict:
        """Keep the conversation going after a failed request. The game asks again at once, so a failure that
        repeats is slowed down, and after five in a row the conversation ends instead of looping."""
        self._failures += 1
        if self._failures >= 5 and kind in (k.CONTINUE, k.INPUT, k.TRANSCRIPTION_REPLY):
            log.error(say("游戏请求连续 5 次处理失败，结束这段对话并保存记忆",
                          "Five game requests in a row failed; ending the conversation and saving memories"))
            self._failures = 0
            try:
                await self.sessions.end(reason="failed")
            except Exception:
                log.exception("ending the conversation after failures failed")
            return _reply(k.END)
        await asyncio.sleep(min(2.0, 0.25 * self._failures))
        return _response_for_failure(kind)

    def _input_mode(self, data: dict) -> str | None:
        mode = k.INPUT_MODES.get(data.get(k.INPUT_TYPE))
        if mode == "mic" and self.settings["input_mode"] == "ptt":
            return "ptt"
        return mode

    async def _start(self, data: dict) -> dict:
        if not self.settings["ai_enabled"]:
            return error_reply(say("AI 服务已暂停", "AI services are paused"))
        language = self.settings["language"]
        context = Context(language=language)
        context.update(**_lenient_context(data.get(k.CONTEXT, {}), self.db, language))
        characters, _ = self._actors(data.get(k.ACTORS, []), language)
        roster = Roster(characters, nicknames=self.settings["character_nicknames"])
        if not roster.npcs:
            raise SessionError("no_npc", "对话里没有 NPC", "the conversation has no NPC")
        mode = self._input_mode(data) or self.settings["input_mode"]
        world = str(data.get(k.WORLD) or "default")
        async with self._lifecycle:
            self._clear_filler()
            await self._stop_ptt()
            self._playing_until = 0.0
            conversation = await self.sessions.start(roster, context, world_id=world, input_mode=mode,
                                                     auto_start=False)
            self._world = world
            self._attach(conversation)
            await conversation.start()
            await self._sync_ptt(conversation)
        return {k.REPLY: k.STARTED, k.NARRATOR: self.settings["narration_mode"] == "narrator"}

    async def _rebuild(self, data: dict) -> Conversation | None:
        """The game is in a conversation the server no longer has (the server restarted, or the conversation was
        ended on this side). A player request carries the participants and the context, so the conversation is
        started again from them without a greeting and the player's words are answered."""
        if not self.settings["ai_enabled"] or k.ACTORS not in data:
            return None
        language = self.settings["language"]
        characters, _ = self._actors(data[k.ACTORS], language)
        roster = Roster(characters, nicknames=self.settings["character_nicknames"])
        if not roster.npcs or not roster.contains_player:
            return None
        context = Context(language=language)
        context.update(**_lenient_context(data.get(k.CONTEXT, {}), self.db, language))
        async with self._lifecycle:
            if self.sessions.find() is not None:
                return self.sessions.find()
            conversation = await self.sessions.start(
                roster, context, world_id=self._world_for_rebuild(),
                input_mode=self._input_mode(data) or self.settings["input_mode"], auto_start=False)
            self._attach(conversation)
            await conversation.start(greet=False)
            await self._sync_ptt(conversation)
        log.warning(say("服务这边没有这段对话（多半是刚重启过），按游戏发来的人物和环境接着聊",
                        "The server had no conversation for this request (probably restarted); continuing with "
                        "the participants and context the game sent"))
        return conversation

    def _update(self, conversation: Conversation, data: dict) -> None:
        change = _lenient_context(data.get(k.CONTEXT, {}), self.db, conversation.language)
        game_days = change.get("game_days")
        last = conversation.context.game_days
        if last is not None and game_days is not None and game_days + 0.00001 < last:
            return
        updated = None
        if k.ACTORS in data:
            updated, dropped = self._actors(data[k.ACTORS], conversation.language)
            conversation.set_characters(updated, remove_missing=dropped == 0)
        mode = self._input_mode(data)
        if mode:
            conversation.input_mode = mode
        conversation.update_context(participants_updated=updated is not None, **change)

    async def _continue(self, data: dict) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings["poll_keepalive_seconds"]
        repeat = self.sessions.sessions.get(DEFAULT_SESSION)
        async with self._poll:
            if repeat is not None and self.sessions.sessions.get(DEFAULT_SESSION) is not repeat:
                return _reply(k.END)
            if repeat is not None and repeat.ended:
                return _reply(k.END)
            conversation = self.sessions.find()
            if conversation is None:
                log.warning(say("游戏在等一段服务这边没有的对话，让游戏把它结束", "The game polled a conversation the "
                                "server does not have; asking the game to end it"))
                return _reply(k.END)
            topic = int(number(data.get(k.TOPIC)) or 1)
            extra = data.get(k.EXTRA_ACTIONS) or []
            extra = extra if isinstance(extra, list) else []
            self._update(conversation, data)
            await self._sync_ptt(conversation)
            if not conversation.roster.npcs:
                await conversation.end(reason="no_npc")
                return _reply(k.END)
            if "mantella_reload_conversation" in extra:
                conversation.compactor.scene_changed()
            if self._ptt is not None:
                voice = await self._ptt_reply(conversation, deadline - loop.time())
                if voice is not None:
                    return voice
            if self.playback is not None:
                self.playback.poll(conversation)
            try:
                wait = min(self._wait(conversation), max(0.0, deadline - loop.time()))
                item = await conversation.next_item(wait, blocked=self._ptt_blocks_output)
            finally:
                if self.playback is not None:
                    self.playback.unpoll(conversation)
            if isinstance(item, KeepAlive) and self._ptt is not None and self._ptt_blocks_output():
                voice = await self._ptt_reply(conversation, deadline - loop.time())
                if voice is not None:
                    return voice
            filler = self._take_filler(conversation, item)
            if filler is not None:
                reply = await self._line(filler, topic)
                self._playing_until = asyncio.get_running_loop().time() + filler.duration
                return reply
            if isinstance(item, Line):
                if self.playback is not None:
                    item = await self.playback.for_game(conversation, item)
                reply = await self._line(item, topic)
                self._playing_until = asyncio.get_running_loop().time() + item.duration
                return reply
            if isinstance(item, ActionItem):
                action = {k.ACTIONS: item.actions, k.REQUIRES_RESPONSE: item.requires_response}
                if item.speaker is not None:
                    action[k.SPEAKER] = item.speaker.name
                return _reply(k.NPC_ACTION, action)
            if isinstance(item, End):
                return _reply(k.END)
            return _reply(k.PLAYER_TALK if isinstance(item, PlayerTurn) else k.NPC_TALK)

    async def _line(self, line: Line, topic: int) -> dict:
        voice = await self.voice.write(line, topic)
        return _reply(k.NPC_TALK, {
            k.SPEAKER: line.speaker.name, k.TEXT: self.db.profile.cut_text(line.text), k.IS_NARRATION: line.is_narration,
            k.VOICE_FILE: voice, k.DURATION: line.duration, k.ACTIONS: line.actions, k.TOPIC: topic,
        })

    async def _input(self, data: dict) -> dict:
        conversation = self.sessions.find()
        if conversation is None:
            conversation = await self._rebuild(data)
            if conversation is None:
                return _reply(k.END)
        else:
            self._update(conversation, data)
        await self._sync_ptt(conversation)
        topic = int(number(data.get(k.TOPIC)) or 1)
        text = data.get(k.INPUT) or ""
        if not isinstance(text, str):
            raise ValueError("player input must be text")
        text = text.strip()
        if not text:
            if self._ptt is not None:
                if self._roundtrip is not None or self._capture.locked():
                    return _reply(k.NPC_TALK)
                async with self._capture:
                    reply = await self._ptt_reply(conversation, self.settings["vad_no_speech_timeout"] or 60,
                                                  await_press=True)
                return reply or _reply(k.PLAYER_TALK)
            if conversation.voice_input and self.transcribe is not None and not self._capture.locked():
                async with self._capture:
                    text = (await self.transcribe(conversation)).strip()
                if conversation.ended:
                    return _reply(k.END)
                if text:
                    return {k.REPLY: k.TRANSCRIPTION_REPLY, k.TRANSCRIPT: text}
            return _reply(k.PLAYER_TALK)
        image = await self.observe(conversation, text) if self.observe is not None else None
        self._clear_filler()
        if image is not None:
            await conversation.player_input(text, image_url=image)
        else:
            await conversation.player_input(text)
        self._finish_handoff()
        if (conversation.voice_input and self.settings["reply_filler_seconds"] > 0
                and self.settings["tts_service"] != "none" and not conversation.is_goodbye(text)):
            due = asyncio.get_running_loop().time() + self.settings["reply_filler_seconds"]
            self._filler = ReplyFiller(conversation.id, conversation.waiting_line[0], due)
        player = conversation.roster.player
        if player is not None and flag(player.custom_values.get("pc_voiceplayerinput")):
            try:
                clip = await asyncio.wait_for(conversation.deps.tts.synthesize(text, player, conversation.language),
                                              self.settings["tts_timeout"])
            except (RuntimeError, ValueError, OSError, asyncio.TimeoutError) as error:
                log.warning("Player speech synthesis failed (%s)", type(error).__name__)
                clip = await SilentTTS(self.db.profile.sample_rate).synthesize(text, player, conversation.language)
            async with self._poll:
                return await self._line(Line(player, text, clip, 0, 0), topic)
        return _reply(k.NPC_TALK)

    async def _end(self, data: dict) -> dict:
        async with self._lifecycle:
            self._clear_filler()
            await self._stop_ptt()
            # The game timestamp is an in-world day count, not a Unix timestamp.
            await self.sessions.end(game_days=number(data.get(k.TIMESTAMP)), reason="game_ended")
        return _reply(k.END)
