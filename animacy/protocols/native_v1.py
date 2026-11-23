"""The native HTTP and WebSocket protocol for game clients."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from aiohttp import WSMsgType, web

from animacy.core.log import say
from animacy.core.secrets import redact
from animacy.engine.actions import load_catalogue
from animacy.engine.characters import Roster
from animacy.engine.context import Context
from animacy.engine.conversation import Conversation, State
from animacy.engine.pipeline import ActionItem, End, KeepAlive, Line, PlayerTurn
from animacy.engine.sessions import SessionError
from animacy.games.character_db import CharacterDB
from animacy.protocols.payloads import actors, context_values, events, flag, number, object_value

if TYPE_CHECKING:
    from animacy.app import Services

MAX_AUDIO = 64 * 1024 * 1024
log = logging.getLogger("animacy.native")
MAX_INPUT_AUDIO = 8 * 1024 * 1024
MAX_SESSIONS = 32
MAX_HEARD = 8


@lru_cache(maxsize=1)
def _tool_names() -> dict[str, str]:
    return {action.identifier: action.tool_name for action in load_catalogue()}


def named_actions(actions: list | None) -> list:
    """Action payloads with the catalogue's short name added, so a native client can switch on "follow_player"
    instead of the identifier the older game scripts use."""
    names = _tool_names()
    out = []
    for action in actions or []:
        if isinstance(action, dict) and "name" not in action:
            ident = str(action.get("identifier", ""))
            action = {**action, "name": names.get(ident, ident)}
        out.append(action)
    return out


def client_action_names(value: Any) -> set[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("options.actions must be a list of action names")
    return {item.strip() for item in value if item.strip()}


@dataclass
class NativeSession:
    conversation: Conversation
    db: CharacterDB
    output: asyncio.Lock = field(default_factory=asyncio.Lock)
    input: asyncio.Lock = field(default_factory=asyncio.Lock)
    socket: web.WebSocketResponse | None = None
    events: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=256))
    inputs: OrderedDict[str, None] = field(default_factory=OrderedDict)
    listener: Any = None
    listener_task: asyncio.Task | None = None
    heard: list[str] = field(default_factory=list)  # recognized speech the client has not fetched yet
    voice_handoff: bool = False
    voice_input: VoiceInput | None = None

    def pause_playback(self) -> bool:
        return self.voice_handoff and self.listener is not None and self.listener.active

    def push(self, event: dict) -> bool:
        if self.socket is not None and not self.socket.closed:
            if self.events.full():
                # An HTTP client can still fetch the finalized line after an audio stream falls behind.
                asyncio.create_task(self.socket.close(code=1013, message=b"stream backlog"))
            else:
                self.events.put_nowait(event)
                return True
        return False


@dataclass(frozen=True)
class VoiceInput:
    id: str
    text: str
    released: float
    recognized: float
    segments: int


class APIError(ValueError):
    def __init__(self, code: str, zh: str, en: str, status: int = 400):
        self.code = code
        self.status = status
        super().__init__(say(zh, en))


def _error(code: str, message: str, status: int) -> web.Response:
    return web.json_response({"ok": False, "code": code, "error": redact(message)}, status=status)


@web.middleware
async def errors(request: web.Request, handler):
    if not request.path.startswith("/v1/"):
        return await handler(request)
    try:
        return await handler(request)
    except APIError as error:
        return _error(error.code, str(error), error.status)
    except SessionError as error:
        return _error(error.code, error.message(), 400)
    except (ValueError, TypeError, OverflowError) as error:
        message = say("请求字段无效", "Invalid request fields")
        return _error("bad_request", f"{message} ({error})", 400)


class NativeAPI:
    def __init__(self, services: Services):
        self.services = services
        self.sessions: dict[str, NativeSession] = {}
        self.clips: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
        self.clip_bytes = 0
        self._start = asyncio.Lock()

    def register(self, app: web.Application) -> None:
        app.router.add_post("/v1/sessions", self.start)
        root = "/v1/sessions/{session_id}"
        app.router.add_get(root, self.status)
        app.router.add_post(root + "/input", self.input)
        app.router.add_get(root + "/voice", self.voice_status)
        app.router.add_post(root + "/context", self.context)
        app.router.add_post(root + "/playback", self.playback)
        app.router.add_post(root + "/interrupt", self.interrupt)
        app.router.add_post(root + "/heartbeat", self.heartbeat)
        app.router.add_get(root + "/next", self.next)
        app.router.add_get(root + "/stream", self.stream)
        app.router.add_delete(root, self.delete)
        app.router.add_get("/v1/audio/{clip_id}.wav", self.audio)
        app.on_shutdown.append(self.shutdown)

    def _session(self, request: web.Request) -> NativeSession:
        session = self.sessions.get(request.match_info["session_id"])
        if session is None:
            raise APIError("not_found", "找不到这场对话", "Session not found", 404)
        return session

    def _prune(self, ident: str) -> None:
        self.services.sessions.sessions.pop(ident, None)
        self.sessions.pop(ident, None)
        for clip_id in [key for key, (session_id, _) in self.clips.items() if session_id == ident]:
            self.clip_bytes -= len(self.clips.pop(clip_id)[1])

    async def start(self, request: web.Request) -> web.Response:
        if not self.services.settings["ai_enabled"]:
            raise APIError("paused", "AI 服务已暂停", "AI services are paused", 503)
        payload = object_value(await request.json(), "request")
        language = self.services.settings["language"]
        game = str(payload.get("game") or self.services.profile.id).strip().lower()
        if game not in self.services.profiles:
            raise APIError("unknown_game", "未找到游戏配置", "Unknown game profile")
        db = self.services.character_db(game)
        roster = Roster(actors(payload.get("actors"), db, language),
                        nicknames=self.services.settings["character_nicknames"])
        context = Context(language=language)
        context.update(**context_values(payload.get("context", {}), db, language))
        options = object_value(payload.get("options", {}), "options")
        client_actions = client_action_names(options.get("actions"))
        async with self._start:
            for ident, previous in list(self.sessions.items()):
                if previous.conversation.ended and previous.socket is None and len(self.sessions) >= MAX_SESSIONS:
                    self._prune(ident)
            live = sum(not session.conversation.ended for session in self.sessions.values())
            if live >= MAX_SESSIONS:
                raise APIError("session_limit", "活跃对话太多", "Too many active sessions", 503)
            ident = uuid.uuid4().hex
            conversation = await self.services.sessions.start(
                roster, context, session_id=ident, world_id=str(payload.get("world_id") or game),
                conversation_id=ident, deps=self.services.deps(db.profile), auto_start=False,
                playback_ack=flag(options.get("playback_ack", True)),
            )
            session = self.sessions[ident] = NativeSession(conversation, db)
            conversation.client_actions = client_actions
            if flag(options.get("stream_preview")):
                conversation.on_text = lambda gen, index, sentence: session.push({
                    "type": "text_delta", "line_id": f"{gen}:{index}", "speaker": sentence.speaker.name,
                    "text": sentence.text,
                })
                conversation.on_pcm = lambda gen, index, pcm, rate: session.push({
                    "type": "audio_chunk", "line_id": f"{gen}:{index}", "format": "pcm_s16le", "sample_rate": rate,
                    "audio_base64": base64.b64encode(pcm).decode("ascii"),
                })
            await conversation.start()
            session.voice_handoff = flag(options.get("voice_handoff", False))
            listen_key = None
            if str(options.get("listen") or "").lower() == "ptt":
                for previous in list(self.sessions.values()):
                    if previous is not session and previous.listener is not None:
                        await self._stop_listening(previous)
                if self._listen(session):
                    listen_key = self.services.settings["ptt_hotkey"]
        reply = {"session_id": ident, "state": conversation.state.value}
        if listen_key:
            reply["listen_key"] = listen_key
        return web.json_response(reply, status=201)

    def _listen(self, session: NativeSession) -> bool:
        """Server-side push-to-talk for a native session: the server watches the key while the game window is in
        front, records the microphone, transcribes, and answers. The game client only shows and plays lines."""
        if self.services.settings["stt_service"] == "none":
            log.warning(say("原生对话要求按键说话，但没有设置语音识别服务", "A native session asked for push-to-talk, "
                            "but no speech recognition service is set"))
            return False
        conversation = session.conversation
        conversation.input_mode = "ptt"
        session.listener = self.services.push_to_talk(conversation, session.db.profile)
        session.listener_task = asyncio.create_task(self._feed_speech(session))
        conversation.on_end(lambda _: asyncio.ensure_future(self._stop_listening(session)))
        return True

    async def _feed_speech(self, session: NativeSession) -> None:
        monitor, conversation = session.listener, session.conversation
        while not conversation.ended and not monitor.task.done():
            await monitor.wait(1.0)
            batch = monitor.take()
            if not batch:
                continue
            text = "\n".join(piece.text for piece in batch)
            speech = VoiceInput(uuid.uuid4().hex, text, batch[-1].released,
                                max(piece.recognized for piece in batch), len(batch))
            if session.voice_handoff:
                session.voice_input = speech
                continue
            if not session.push({"type": "heard", "text": text}):
                session.heard.append(text)
                del session.heard[:-MAX_HEARD]
            try:
                await self._input(session, {"text": text}, speech=speech)
            except Exception:
                log.exception("native push-to-talk input failed")
            finally:
                monitor.resume_after_handoff()

    async def _stop_listening(self, session: NativeSession) -> None:
        task, session.listener_task = session.listener_task, None
        monitor, session.listener = session.listener, None
        session.voice_input = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if monitor is not None:
            await monitor.close()

    async def status(self, request: web.Request) -> web.Response:
        conversation = self._session(request).conversation
        return web.json_response(conversation.status())

    async def voice_status(self, request: web.Request) -> web.Response:
        session = self._session(request)
        pending = session.voice_input
        return web.json_response({"paused": session.pause_playback(),
                                  "input": {"id": pending.id, "text": pending.text} if pending else None})

    async def input(self, request: web.Request) -> web.Response:
        session = self._session(request)
        await self._input(session, object_value(await request.json(), "input"))
        return web.json_response({"ok": True}, status=202)

    async def _input(self, session: NativeSession, data: dict, *, speech: VoiceInput | None = None) -> None:
        conversation = session.conversation
        async with session.input:
            voice_id = data.get("voice_input_id")
            request_id = voice_id if voice_id is not None else data.get("request_id")
            if request_id is not None:
                if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
                    raise ValueError("request_id must contain 1 to 128 characters")
                if request_id in session.inputs:
                    return
            if conversation.ended:
                raise APIError("ended", "对话已结束", "Session has ended", 409)
            if voice_id is not None:
                speech = session.voice_input
                if speech is None or speech.id != voice_id:
                    raise APIError("stale_voice", "这段语音已处理", "Voice input is no longer pending", 409)
            text = speech.text if speech is not None else data.get("text")
            if text is None and "audio_wav_base64" in data:
                try:
                    encoded = data["audio_wav_base64"]
                    if not isinstance(encoded, str) or len(encoded) > MAX_INPUT_AUDIO * 4 // 3:
                        raise ValueError("Voice input is too large")
                    wav = base64.b64decode(encoded, validate=True)
                except binascii.Error as error:
                    raise ValueError("Expected base64 WAV audio") from error
                text = await self.services.transcribe(wav, conversation)
            if not isinstance(text, str) or not text.strip():
                raise APIError("empty_input", "请输入文字或语音", "Expected text or audio input")
            if data.get("playback") is not None:
                await self._ack(session, object_value(data["playback"], "playback"))
            image = await self.services.observe(conversation, text, session.db.profile)
            if speech is not None:
                conversation.voice_recognized(speech.released, speech.recognized, speech.segments)
            await conversation.player_input(text, image_url=image)
            if request_id is not None:
                session.inputs[request_id] = None
                if len(session.inputs) > 128:
                    session.inputs.popitem(last=False)
            if voice_id is not None:
                session.voice_input = None
                if session.listener is not None:
                    session.listener.resume_after_handoff()

    async def context(self, request: web.Request) -> web.Response:
        session = self._session(request)
        conversation = session.conversation
        payload = object_value(await request.json(), "request")
        update = dict(object_value(payload.get("context", payload), "context"))
        if "events" in payload:
            update["events"] = events(payload["events"])
        change = context_values(update, session.db, conversation.language)
        members = (actors(payload["actors"], session.db, conversation.language) if "actors" in payload else None)
        async with session.input:
            if conversation.ended:
                raise APIError("ended", "对话已结束", "Session has ended", 409)
            conversation.touch()
            if members is not None:
                conversation.set_characters(members)
            conversation.update_context(participants_updated=members is not None, **change)
            trigger = flag(payload.get("reply")) and any(
                isinstance(event, str) or not event["context_only"] for event in change.get("events", [])
            )
            if not conversation.roster.npcs:
                await conversation.end(reason="no_npc")
            elif trigger:
                await conversation.respond_to_events()
        return web.json_response({"ok": True})

    async def _ack(self, session: NativeSession, data: dict) -> None:
        line_id = data.get("line_id")
        ms = number(data.get("played_ms"))
        if not isinstance(line_id, str) or (ms is not None and ms < 0):
            raise ValueError("Expected line_id and optional nonnegative played_ms")
        if not await session.conversation.acknowledge_line(line_id, ms):
            raise APIError("stale_line", "这句台词已处理或已取消", "Line is no longer awaiting playback", 409)

    async def playback(self, request: web.Request) -> web.Response:
        session = self._session(request)
        payload = object_value(await request.json(), "playback")
        async with session.input:
            await self._ack(session, payload)
        return web.json_response({"ok": True})

    async def _interrupt(self, session: NativeSession, data: dict) -> None:
        async with session.input:
            line_id = data.get("line_id")
            played = number(data.get("played_ms"))
            if line_id is not None and not isinstance(line_id, str) or played is not None and played < 0:
                raise ValueError("Expected line_id and optional nonnegative played_ms")
            if not await session.conversation.interrupt(line_id, played):
                raise APIError("stale_line", "这句台词已处理或已取消", "Line is no longer awaiting playback", 409)

    async def interrupt(self, request: web.Request) -> web.Response:
        await self._interrupt(self._session(request), object_value(await request.json(), "interrupt"))
        return web.json_response({"ok": True})

    async def heartbeat(self, request: web.Request) -> web.Response:
        conversation = self._session(request).conversation
        data = object_value(await request.json(), "heartbeat")
        conversation.heartbeat(flag(data.get("paused")))
        return web.json_response({"ok": True, "state": conversation.state.value, "paused": conversation.paused})

    def _store_audio(self, session_id: str, clip: bytes) -> str | None:
        if not clip or len(clip) > MAX_AUDIO:
            return None
        while self.clip_bytes + len(clip) > MAX_AUDIO:
            _, (_, old) = self.clips.popitem(last=False)
            self.clip_bytes -= len(old)
        ident = uuid.uuid4().hex
        self.clips[ident] = (session_id, clip)
        self.clip_bytes += len(clip)
        return f"/v1/audio/{ident}.wav"

    def _line(self, session: NativeSession, item: Line) -> dict:
        url = self._store_audio(session.conversation.id, item.clip.wav)
        return {
            "type": "line", "line_id": item.playback_id, "speaker": item.speaker.name,
            "speaker_ref_id": item.speaker.ref_id, "text": session.db.profile.cut_text(item.text),
            "duration": item.duration, "audio_url": url, "narration": item.is_narration,
            "silent": item.clip.silent, "actions": named_actions(item.actions),
        }

    async def _next(self, session: NativeSession, wait: float) -> dict:
        async with session.output:
            item = await session.conversation.next_item(wait, blocked=session.pause_playback)
            if isinstance(item, Line):
                return self._line(session, item)
            if isinstance(item, ActionItem):
                return {"type": "action", "actions": named_actions(item.actions),
                        "requires_response": item.requires_response,
                        "speaker": item.speaker.name if item.speaker else None}
            if isinstance(item, PlayerTurn):
                return {"type": "player_turn", "error": item.error}
            if isinstance(item, End):
                return {"type": "end", "reason": item.reason}
            if isinstance(item, KeepAlive):
                return {"type": "keepalive"}
            raise RuntimeError(f"Unexpected engine item: {type(item).__name__}")

    async def next(self, request: web.Request) -> web.Response:
        session = self._session(request)
        if session.socket is not None or session.output.locked():
            raise APIError("busy", "已经有客户端在取下一句", "Another client is reading this session", 409)
        pending = session.conversation.pending_playback
        if pending is not None and flag(request.query.get("replay")):
            return web.json_response(self._line(session, pending))
        wait = number(request.query.get("wait"))
        wait = 20 if wait is None else min(max(wait, 0), 60)
        conversation = session.conversation
        if session.heard:
            return web.json_response({"type": "heard", "text": session.heard.pop(0)})
        if flag(request.query.get("hold_turn")) and conversation.state is State.PLAYER_TURN:
            # A polling game client: while it is the player's turn, hold the request until the turn changes
            # instead of answering player_turn at once, so the client does not spin.
            try:
                await asyncio.wait_for(conversation.wait_state_change(State.PLAYER_TURN), wait)
            except asyncio.TimeoutError:
                return web.json_response({"type": "player_turn", "error": None})
            if session.heard:
                return web.json_response({"type": "heard", "text": session.heard.pop(0)})
        return web.json_response(await self._next(session, wait))

    async def stream(self, request: web.Request) -> web.WebSocketResponse:
        session = self._session(request)
        if session.socket is not None or session.output.locked():
            raise APIError("busy", "已经有客户端在取下一句", "Another client is reading this session", 409)
        socket = session.socket = web.WebSocketResponse(heartbeat=20, max_msg_size=128 * 1024)
        tasks = []

        async def send_previews() -> None:
            while not socket.closed:
                value = await session.events.get()
                await socket.send_json(value)

        async def push() -> None:
            while not socket.closed:
                value = await self._next(session, 20)
                kind = value["type"]
                if kind == "line":
                    value["type"] = "line_ready"
                await socket.send_json(value)
                if kind == "end":
                    await socket.close()
                    return
                if kind == "player_turn":
                    await session.conversation.wait_state_change(State.PLAYER_TURN)

        try:
            await socket.prepare(request)
            pending = session.conversation.pending_playback
            if pending is not None:
                await socket.send_json({**self._line(session, pending), "type": "line_ready", "replayed": True})
            tasks = [asyncio.create_task(push()), asyncio.create_task(send_previews())]
            async for message in socket:
                if message.type != WSMsgType.TEXT:
                    continue
                try:
                    data = object_value(json.loads(message.data), "message")
                    kind = data.get("type")
                    if kind == "playback":
                        async with session.input:
                            await self._ack(session, data)
                    elif kind == "input":
                        await self._input(session, data)
                    elif kind == "interrupt":
                        await self._interrupt(session, data)
                    elif kind == "heartbeat":
                        session.conversation.heartbeat(flag(data.get("paused")))
                    else:
                        raise ValueError("Expected input, playback, interrupt or heartbeat")
                except (ValueError, TypeError) as error:
                    await socket.send_json({"type": "error", "error": redact(str(error))})
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            session.socket = None
            while not session.events.empty():
                session.events.get_nowait()
        return socket

    async def delete(self, request: web.Request) -> web.Response:
        session = self._session(request)
        await session.conversation.end(reason="client_ended")
        self._prune(request.match_info["session_id"])
        return web.json_response({"ok": True})

    async def audio(self, request: web.Request) -> web.Response:
        audio = self.clips.get(request.match_info["clip_id"])
        if audio is None:
            raise APIError("not_found", "音频已过期或不存在", "Audio has expired or is missing", 404)
        return web.Response(body=audio[1], content_type="audio/wav", headers={"Cache-Control": "no-store"})

    async def shutdown(self, _: web.Application) -> None:
        sockets = [session.socket for session in self.sessions.values() if session.socket is not None]
        await asyncio.gather(*(socket.close(code=1001) for socket in sockets), return_exceptions=True)
