"""The aiohttp application: shared services, routes and error handling."""
from __future__ import annotations

import asyncio
import hmac
import logging
import platform
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from animacy import __version__
from animacy.core.log import say, set_language
from animacy.core.paths import is_loopback
from animacy.core.secrets import KeyStore, redact, resolve
from animacy.core.settings import Settings
from animacy.core.tasks import Supervisor
from animacy.engine.actions import ActionEngine
from animacy.engine.conversation import Conversation, EngineDeps
from animacy.engine.memory import MemoryStore
from animacy.engine.memory_base import NullMemory
from animacy.engine.sessions import SessionManager
from animacy.games import config as _game_config
from animacy.games.character_db import CharacterDB
from animacy.games.profiles import GameProfile, load_profiles
from animacy.games.voice_drop import VoiceDrop
from animacy.llm.chain import ModelChain
from animacy.llm.client import LLMClient
from animacy.llm.errors import short_error
from animacy.protocols.fo4vr_bridge import FileBridge
from animacy.protocols.bethesda_http import BethesdaClient
from animacy.protocols.native_v1 import APIError, NativeAPI, errors as native_errors
from animacy.ui.api import SettingsUI
from animacy.vision import config as _vision_config
from animacy.vision.service import Vision
from animacy.voice import capture_config as _capture_config, config as _voice_config
from animacy.voice.http import VoiceError
from animacy.voice.ptt import PushToTalk
from animacy.voice.service import VoiceServices

log = logging.getLogger("animacy.app")

Closer = Callable[[], Awaitable[None]]


class Services:
    """Everything a request handler may need, created once per server."""

    def __init__(self, settings: Settings, data_dir: str | Path | None, *, host: str | None = None,
                 native_only: bool = False, game: str | None = None):
        self.settings = settings
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.keys = KeyStore(self.data_dir)
        self.llm = LLMClient(proxy=settings["http_proxy"].strip() or None)
        self.llm.enabled = settings["ai_enabled"]
        self.chain = ModelChain(settings, self.keys, self.llm)
        self.supervisor = Supervisor("server")
        self.host = host or settings["server_host"]
        self.native_only = native_only
        self.profiles = load_profiles(self.data_dir)
        self.profile = self.profiles.get(game or settings["game"], self.profiles["generic"])
        self.memory = MemoryStore(self.data_dir, settings, self.chain) if self.data_dir is not None else NullMemory()
        self.voice = VoiceServices(settings, self.keys)
        self.vision = Vision(settings)
        self._actions: dict[str, ActionEngine] = {}
        self.sessions = SessionManager(self.deps(self.profile))
        self._characters: dict[str, CharacterDB] = {}
        self.protocols = ["native_v1"]
        self._closers: list[Closer] = []
        self._unsubscribe = settings.on_change(self._settings_changed)

    def deps(self, profile: GameProfile) -> EngineDeps:
        if profile.id not in self._actions:
            self._actions[profile.id] = ActionEngine(self.settings, profile.family,
                                                     catalogue=None if profile.actions == "bethesda" else [])
        return EngineDeps(self.settings, self.chain, tts=self.voice.tts(profile, lip_files=not self.native_only),
                          memory=self.memory,
                          actions=self._actions[profile.id],
                          world=self.settings["world_description"] or profile.world_text(self.settings["language"]))

    def character_db(self, game: str) -> CharacterDB:
        if game not in self._characters:
            profile = self.profiles[game]
            weather = self.settings["weather_csv_path"].strip()
            if weather:
                profile = profile.with_weather_csv(weather)
            self._characters[game] = CharacterDB(profile, self.settings, self.data_dir)
        return self._characters[game]

    async def transcribe(self, wav: bytes, conversation: Conversation) -> str:
        if self.settings["stt_service"] == "none":
            raise APIError("stt_unavailable", "请先配置语音识别服务", "Configure a speech recognition service first", 503)
        try:
            return await self.voice.recognition.transcribe(wav, conversation.language, conversation.roster.names())
        except VoiceError as error:
            raise APIError("stt_failed", f"识别失败（{error}）", f"Speech recognition failed ({error})", 502) from error

    async def listen(self, conversation: Conversation) -> str:
        if self.settings["stt_service"] == "none":
            log.warning(say("游戏请求了语音识别，请先设置 stt_service", "The game requested voice input. Configure stt_service."))
            await asyncio.sleep(0.5)
            return ""

        try:
            title = self.settings["vision_window_title"].strip() or self.profile.window_title
            return await self.voice.listener.listen(conversation, title)
        except VoiceError as error:
            log.warning("%s", error)
            await asyncio.sleep(0.5)
            return ""

    def push_to_talk(self, conversation: Conversation, profile: GameProfile | None = None) -> PushToTalk:
        title = self.settings["vision_window_title"].strip() or (profile or self.profile).window_title
        return PushToTalk(conversation, self.voice.listener, title,
                          lambda paused: self.voice.playback.set_paused(conversation.id, paused))

    async def observe(self, conversation: Conversation, text: str, profile: GameProfile) -> str | None:
        requested = bool(conversation.context.custom.pop("vision_requested", False))
        return await self.vision.observe(text, profile.window_title, requested)

    def _settings_changed(self, changed: dict[str, Any]) -> None:
        if "http_proxy" in changed:
            self.llm.proxy = changed["http_proxy"].strip() or None
        if "character_csv_paths" in changed or "weather_csv_path" in changed:
            weather = self.settings["weather_csv_path"].strip()
            for db in self._characters.values():
                profile = self.profiles[db.profile.id]
                db.profile = profile.with_weather_csv(weather) if weather else profile
                db.reload(self.data_dir)
        if "ui_language" in changed:
            set_language(changed["ui_language"])
        if "ai_enabled" in changed:
            self.llm.enabled = changed["ai_enabled"]
            if not self.llm.enabled and self.sessions.sessions:
                conversations = list(self.sessions.sessions.values())
                self.supervisor.start(self._pause(conversations), "pause-ai")

    async def _pause(self, conversations: list[Conversation]) -> None:
        await asyncio.gather(*(conv.end(reason="ai_paused") for conv in conversations if not conv.ended))
        if not self.settings["ai_enabled"]:
            await self.voice.close()
            await self.llm.close()

    def add_closer(self, closer: Closer) -> None:
        self._closers.append(closer)

    async def close(self) -> None:
        self._unsubscribe()
        await self.supervisor.close()
        await self.sessions.close()
        if isinstance(self.memory, MemoryStore):
            await self.memory.close()
        for closer in reversed(self._closers):
            try:
                await closer()
            except Exception:
                log.exception("closing a service failed")
        await self.voice.close()
        await self.llm.close()


@web.middleware
async def error_middleware(request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]):
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except asyncio.CancelledError:
        raise
    except Exception as error:
        log.exception("%s %s failed", request.method, request.path)
        return web.json_response({"ok": False, "error": say("服务内部出错", "internal server error"),
                                  "detail": redact(short_error(error, 200))}, status=500)


def _register_game_client(app: web.Application, services: Services) -> None:
    """Register the compatibility transport for existing HTTP and file clients."""
    profile = services.profile
    db = services.character_db(profile.id)
    client = BethesdaClient(services.sessions, db, VoiceDrop(profile, services.settings),
                            transcribe=services.listen, playback=services.voice.playback,
                            observe=lambda conversation, text: services.observe(conversation, text, profile),
                            ptt_factory=services.push_to_talk)
    client.register(app)
    services.add_closer(client.close)
    services.protocols.insert(0, "bethesda_http")

    async def start_file_exchange(_: web.Application) -> None:
        folder = services.settings["fo4vr_bridge_folder"].strip()
        if profile.file_bridge and folder:
            exchange = FileBridge(Path(folder).expanduser(), client)
            services.supervisor.start(exchange.run(), "fallout4vr")

    app.on_startup.append(start_file_exchange)


def create_app(services: Services) -> web.Application:
    @web.middleware
    async def authorize(request: web.Request, handler):
        origin = request.headers.get("Origin")
        try:
            allowed_origin = not origin or (urlsplit(origin).scheme in ("http", "https") and
                                            urlsplit(origin).netloc.casefold() == request.host.casefold())
            loopback_host = is_loopback(urlsplit(f"//{request.host}").hostname or "")
        except ValueError:
            allowed_origin = loopback_host = False
        if not allowed_origin or (is_loopback(services.host) and not loopback_host):
            return web.json_response({"ok": False, "error": say("请求来源无效", "Invalid request origin")}, status=403)
        if not is_loopback(services.host):
            token = resolve(services.settings["access_token"], services.data_dir)
            scheme, _, credential = request.headers.get("Authorization", "").partition(" ")
            if not token or scheme.lower() != "bearer" or not hmac.compare_digest(
                    credential.encode("utf-8"), token.encode("utf-8")):
                return web.json_response({"ok": False, "error": say("需要访问口令", "Access token required")},
                                         status=401, headers={"WWW-Authenticate": "Bearer"})
        return await handler(request)

    app = web.Application(middlewares=[error_middleware, authorize, native_errors], client_max_size=12 * 1024 * 1024)
    if not services.native_only:
        _register_game_client(app, services)
    NativeAPI(services).register(app)
    SettingsUI(services).register(app)

    async def health(_: web.Request) -> web.Response:
        return web.json_response({"ok": True, "version": __version__}, headers={"X-Animacy-Version": __version__})

    async def info(_: web.Request) -> web.Response:
        return web.json_response({
            "name": "animacy", "version": __version__, "python": platform.python_version(),
            "aiohttp": aiohttp.__version__, "protocols": list(services.protocols), "games": list(services.profiles),
            "capabilities": {"playback_ack": True, "keyed_events": True, "audio_download": True, "voice_handoff": True,
                             "stream_preview": True, "vision": services.settings["vision_mode"] != "off",
                             "speech_input": services.settings["stt_service"] != "none"},
        })

    app.router.add_get("/health", health)
    app.router.add_get("/v1/info", info)

    async def on_startup(_: web.Application) -> None:
        services.sessions.start_watchdog()

    async def on_cleanup(_: web.Application) -> None:
        await services.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app
