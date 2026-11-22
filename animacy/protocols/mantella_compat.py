"""Translate the installed Mantella game client's requests into engine operations."""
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
from animacy.protocols import mantella_keys as k
from animacy.protocols.payloads import actors, context_values, flag, list_value, number, object_value
from animacy.voice.playback import LocalPlayback
from animacy.voice.ptt import PushToTalk

log = logging.getLogger("animacy.mantella")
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
    rows = []
    for raw in list_value(value, k.ACTORS):
        row = _lookup(object_value(raw, "actor"), _ACTOR_FIELDS)
        for key in ("ref_id", "base_id"):
            raw_id = row.get(key)
            if isinstance(raw_id, str) and re.fullmatch(r"[+-]?\d+", raw_id):
                row[key] = int(raw_id)
        custom = object_value(row.get("custom_values") or {}, "actor custom values")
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


class MantellaCompat:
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
        try:
            data = object_value(payload, "request")
            kind = data.get(k.REQUEST)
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
        except SessionError as error:
            result = error_reply(error.message())
        except (ValueError, TypeError, OverflowError) as error:
            log.warning("Invalid Mantella request: %s", redact(str(error)))
            result = error_reply(say("游戏请求字段无效", "Invalid game request fields"))
        except Exception:
            log.exception("Mantella request failed")
            result = error_reply(say("处理游戏请求失败，请查看 Animacy 日志", "Game request failed. See the Animacy log."))
        if self.settings["show_http_debug"]:
            log.debug("%s", redact(json.dumps(result, ensure_ascii=False)))
        return result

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
        context.update(**_context(data.get(k.CONTEXT, {}), self.db, language))
        roster = Roster(actors(_actor_rows(data.get(k.ACTORS, [])), self.db, language),
                        nicknames=self.settings["character_nicknames"])
        if not roster.npcs:
            raise SessionError("no_npc", "对话里没有 NPC", "the conversation has no NPC")
        mode = self._input_mode(data) or self.settings["input_mode"]
        async with self._lifecycle:
            self._clear_filler()
            await self._stop_ptt()
            self._playing_until = 0.0
            conversation = await self.sessions.start(roster, context, world_id=str(data.get(k.WORLD) or "default"),
                                                     input_mode=mode, auto_start=False)
            if self.playback is not None:
                conversation.on_pcm = lambda gen, index, pcm, rate: self.playback.samples(
                    conversation, gen, index, pcm, rate, allow_start=not self._ptt_blocks_output())
                conversation.on_cancel = lambda: self.playback.abort(conversation.id)
                conversation.on_end(lambda _: self.playback.abort(conversation.id)
                                    if conversation.end_reason in ("game_ended", "replaced", "shutdown", "ai_paused")
                                    else None)
            await conversation.start()
            await self._sync_ptt(conversation)
        return {k.REPLY: k.STARTED, k.NARRATOR: self.settings["narration_mode"] == "narrator"}

    def _update(self, conversation: Conversation, data: dict) -> None:
        change = _context(data.get(k.CONTEXT, {}), self.db, conversation.language)
        game_days = change.get("game_days")
        last = conversation.context.game_days
        if last is not None and game_days is not None and game_days + 0.00001 < last:
            return
        updated = (actors(_actor_rows(data[k.ACTORS]), self.db, conversation.language) if k.ACTORS in data else None)
        mode = self._input_mode(data)
        if updated is not None:
            conversation.set_characters(updated)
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
            conversation = self.sessions.get()
            topic = int(number(data.get(k.TOPIC)) or 1)
            extra = list_value(data.get(k.EXTRA_ACTIONS) or [], k.EXTRA_ACTIONS)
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
        conversation = self.sessions.get()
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
