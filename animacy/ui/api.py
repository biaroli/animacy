"""Bilingual settings, service tests and live conversation status."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from aiohttp import web

from animacy.core.log import say
from animacy.core.files import atomic_write_json
from animacy.core.paths import native_plugin_log
from animacy.core.secrets import describe_source, redact, resolve
from animacy.core.settings import SettingsUpdateError, definitions
from animacy.engine.characters import Character
from animacy.engine.memory import MemoryStore
from animacy.games.character_db import table_id
from animacy.llm.client import Deadlines
from animacy.llm.errors import LLMError
from animacy.protocols.native_v1 import APIError
from animacy.protocols.payloads import object_value
from animacy.voice.http import VoiceError

if TYPE_CHECKING:
    from animacy.app import Services

STATIC = Path(__file__).parent / "static"
_SENSITIVE = re.compile(r"authorization|password|(?:^|[-_])(?:secret|token)$|api[-_]?key", re.I)


def _safe_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return redact(value)
    if not parsed.scheme or not parsed.netloc:
        return redact(value)
    netloc = parsed.netloc.split("@")[-1]
    query = [(name, "***" if _SENSITIVE.search(name) or name.lower() == "key" else redact(item))
             for name, item in parse_qsl(parsed.query, keep_blank_values=True)]
    return urlunsplit(parsed._replace(netloc=netloc, query=urlencode(query)))


def _safe(value):
    if isinstance(value, dict):
        return {key: "***" if _SENSITIVE.search(str(key)) and item else _safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_safe(item) for item in value]
    if isinstance(value, str):
        return _safe_url(value) if value.startswith(("http://", "https://")) else redact(value)
    return value


def _restore_masks(before, after):
    if isinstance(before, dict) and isinstance(after, dict):
        return {key: _restore_masks(before.get(key), value) for key, value in after.items()}
    if isinstance(before, list) and isinstance(after, list):
        return [_restore_masks(before[i] if i < len(before) else None, value) for i, value in enumerate(after)]
    if isinstance(before, str) and isinstance(after, str) and (after == _safe(before) or after == "***"):
        return before
    return after


_OTHER_CLIENT_SETTINGS = {
    "game", "game_mod_voice_path", "poll_keepalive_seconds", "voice_per_character_folder",
    "fuz_tools_path", "xwma_encode_path", "fo4vr_bridge_folder", "input_mode",
    "voice_playback", "playback_device", "reply_filler_seconds", "lip_enabled", "lip_facefx_path", "lip_timeout",
    "server_port", "server_host", "access_token",
}


class SettingsUI:
    def __init__(self, services: Services):
        self.services = services
        self.settings = services.settings
        self.visible = [setting for setting in definitions()
                        if not services.native_only or setting.key not in _OTHER_CLIENT_SETTINGS]
        self.sockets: set[web.WebSocketResponse] = set()

    def register(self, app: web.Application) -> None:
        app.router.add_get("/", self.redirect)
        app.router.add_get("/ui", self.index)
        app.router.add_get("/ui/", self.index)
        app.router.add_static("/ui/static/", STATIC, show_index=False, follow_symlinks=False)
        app.router.add_get("/v1/settings/schema", self.schema)
        app.router.add_get("/v1/settings", self.values)
        app.router.add_put("/v1/settings", self.update)
        app.router.add_get("/v1/status", self.status)
        app.router.add_get("/v1/logs/{kind:service|plugin}", self.log_tail)
        app.router.add_get("/v1/status/stream", self.stream)
        app.router.add_get("/v1/actions", self.actions)
        app.router.add_get("/v1/characters", self.characters)
        app.router.add_put("/v1/characters", self.character_update)
        app.router.add_get("/v1/memory", self.memory_folders)
        app.router.add_get("/v1/memory/{world}/{character}", self.memories)
        app.router.add_put("/v1/memory/{world}/{character}/{entry}", self.memory_write)
        app.router.add_delete("/v1/memory/{world}/{character}/{entry}", self.memory_write)
        app.router.add_post("/v1/test/llm", self.model_test)
        app.router.add_post("/v1/test/tts", self.speech_test)
        app.router.add_post("/v1/test/stt", self.recognition_test)
        app.on_shutdown.append(self.shutdown)

    async def redirect(self, _: web.Request) -> web.Response:
        raise web.HTTPFound("/ui")

    async def index(self, _: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC / "index.html", headers={
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; media-src 'self' blob:",
            "X-Content-Type-Options": "nosniff",
        })

    async def schema(self, _: web.Request) -> web.Response:
        return web.json_response({"settings": [setting.schema() for setting in self.visible]})

    def _values(self) -> dict:
        specs = {setting.key: self.settings[setting.key] for setting in self.visible if setting.type == "secret"}
        for value in specs.values():
            resolve(value, self.services.data_dir)
        return {
            setting.key: ({"set": bool(specs[setting.key].strip()), "source": describe_source(specs[setting.key])}
                          if setting.type == "secret" else _safe(self.settings[setting.key]))
            for setting in self.visible
        }

    async def values(self, _: web.Request) -> web.Response:
        return web.json_response({"values": self._values()}, headers={"Cache-Control": "no-store"})

    async def update(self, request: web.Request) -> web.Response:
        changes = object_value(await request.json(), "settings")
        before = self.settings.as_dict()
        for setting in definitions():
            if setting.type == "secret" or setting.key not in changes:
                continue
            value = changes[setting.key]
            if setting.type == "json" and isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    continue
            changes[setting.key] = _restore_masks(before[setting.key], value)
        try:
            updated = self.settings.update(changes)
        except SettingsUpdateError as error:
            fields = {key: _safe(value) for key, value in error.as_dict().items()}
            for setting in definitions():
                if setting.type == "secret" and setting.key in fields:
                    fields[setting.key] = {"zh": "应填写字符串", "en": "Expected a string"}
            return web.json_response({"ok": False, "fields": fields}, status=400)
        restart = [setting.key for setting in definitions() if setting.restart_required and setting.key in updated
                   and before[setting.key] != updated[setting.key]]
        return web.json_response({"ok": True, "values": self._values(), "restart_required": restart},
                                 headers={"Cache-Control": "no-store"})

    def _status(self) -> dict:
        return _safe({"game": self.services.profile.id, "ai_enabled": self.settings["ai_enabled"],
                      "game_label": {"zh": self.services.profile.display_name("zh"), "en": self.services.profile.name},
                      "sessions": self.services.sessions.status(), "models_on_hold": self.services.chain.state.snapshot(),
                      "synthesis": self.settings["tts_service"], "recognition": self.settings["stt_service"]})

    async def status(self, _: web.Request) -> web.Response:
        return web.json_response(self._status(), headers={"Cache-Control": "no-store"})

    async def log_tail(self, request: web.Request) -> web.Response:
        def tail() -> str:
            plugin = request.match_info["kind"] == "plugin"
            path = native_plugin_log(self.services.profile.id) if plugin else (
                self.services.data_dir / "logs" / "animacy.log" if self.services.data_dir else None)
            if path:
                try:
                    with path.open("rb") as stream:
                        start = max(0, stream.seek(0, 2) - 65536)
                        stream.seek(start)
                        chunk = stream.read(65536)
                    if start:
                        chunk = chunk.partition(b"\n")[2]
                    lines = chunk.decode("utf-8", errors="replace").splitlines()
                    if lines:
                        return redact("\n".join(lines[-200:]))
                except FileNotFoundError:
                    pass
            if plugin:
                return say("还没有游戏插件日志。请通过脚本扩展启动游戏。", "No plugin log yet. Start the game through its script extender.")
            return say("还没有服务日志。", "No service log yet.")

        return web.Response(text=await asyncio.to_thread(tail), content_type="text/plain",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    async def stream(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse(heartbeat=20)
        await socket.prepare(request)
        self.sockets.add(socket)
        previous = None
        try:
            while not socket.closed:
                current = self._status()
                if current != previous:
                    await socket.send_json(current)
                    previous = current
                try:
                    await socket.receive(timeout=0.5)
                except asyncio.TimeoutError:
                    continue
        except (OSError, RuntimeError):
            pass
        finally:
            self.sockets.discard(socket)
        return socket

    async def shutdown(self, _: web.Application) -> None:
        await asyncio.gather(*(socket.close(code=1001) for socket in list(self.sockets)), return_exceptions=True)

    async def actions(self, _: web.Request) -> web.Response:
        engine = self.services.deps(self.services.profile).actions
        return web.json_response({"actions": [
            {"id": action.identifier, "zh": action.label_zh, "en": action.label_en, "enabled": action.enabled}
            for action in engine.catalogue if engine.game in action.games or "all" in action.games
        ]})

    async def characters(self, request: web.Request) -> web.Response:
        game = request.query.get("game", self.services.profile.id)
        if game not in self.services.profiles:
            raise APIError("unknown_game", "未找到游戏配置", "Unknown game profile", 404)
        fields = ("name", "bio", "base_id", "ref_id", "race", "voice_model", "lang_override")
        db = self.services.character_db(game)
        rows = []
        for character in db.search(request.query.get("name", "")):
            row = {key: character.get(key, "") for key in fields}
            row["voice_model"] = character.get("advanced_voice_model") or row["voice_model"]
            rows.append(row)
        return web.json_response({"game": game, "characters": _safe(rows)})

    async def character_update(self, request: web.Request) -> web.Response:
        data = object_value(await request.json(), "character")
        game = str(data.get("game") or self.services.profile.id)
        if game not in self.services.profiles:
            raise APIError("unknown_game", "未找到游戏配置", "Unknown game profile", 404)
        root = self.services.data_dir
        if root is None:
            raise APIError("no_storage", "没有可写的角色目录", "No character data directory", 409)
        fields = ("name", "bio", "base_id", "ref_id", "race", "voice_model", "lang_override")
        row = {key: str(data.get(key) or "").strip() for key in fields}
        if not 0 < len(row["name"]) <= 160 or len(row["bio"]) > 12000:
            raise APIError("bad_character", "角色需要姓名，简介最多 12000 字",
                           "Enter a character name and a bio up to 12,000 characters.")
        for key in ("base_id", "ref_id"):
            if row[key]:
                row[key] = table_id(row[key])
                if not row[key]:
                    raise APIError("bad_form_id", "角色 ID 应为十六进制", "Use a hexadecimal form ID")
        row["advanced_voice_model"] = row["voice_model"]
        identity = "\x00".join((row["name"].casefold(), row["base_id"], row["ref_id"]))
        ident = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
        path = root / "characters" / game / f"zz-ui-{ident}.json"
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Character editor path points outside the data directory")
        atomic_write_json(path, row)
        self.services.character_db(game).reload(root)
        return web.json_response({"ok": True})

    def _memory_store(self) -> MemoryStore:
        store = self.services.memory
        if not isinstance(store, MemoryStore):
            raise APIError("no_storage", "没有记忆目录", "No memory data directory", 409)
        return store

    async def memory_folders(self, _: web.Request) -> web.Response:
        folders = await asyncio.to_thread(self._memory_store().summary_folders)
        return web.json_response({"folders": folders})

    async def memories(self, request: web.Request) -> web.Response:
        store = self._memory_store()
        args = request.match_info
        try:
            data = await asyncio.to_thread(store.list_summaries, args["world"], args["character"])
        except FileNotFoundError as error:
            raise APIError("not_found", "找不到角色记忆", "Character memories not found", 404) from error
        return web.json_response({"memories": _safe(data)}, headers={"Cache-Control": "no-store"})

    async def memory_write(self, request: web.Request) -> web.Response:
        store = self._memory_store()
        args = request.match_info
        text = None
        if request.method == "PUT":
            data = object_value(await request.json(), "memory")
            text = data.get("text")
            if not isinstance(text, str) or not 0 < len(text.strip()) <= 20000:
                raise APIError("bad_memory", "摘要最多 20000 字", "Enter a summary up to 20,000 characters")
            text = text.strip()
        try:
            changed = await store.edit_summary(args["world"], args["character"], args["entry"], text)
        except FileNotFoundError as error:
            raise APIError("not_found", "找不到角色记忆", "Character memories not found", 404) from error
        if not changed:
            raise APIError("stale_summary", "摘要已变化，请重新读取", "The summary changed. Reload it first.", 409)
        return web.json_response({"ok": True})

    def _check_ai(self) -> None:
        if not self.settings["ai_enabled"]:
            raise APIError("paused", "AI 服务已暂停", "AI services are paused", 503)

    async def model_test(self, _: web.Request) -> web.Response:
        self._check_ai()
        try:
            entries = await self.services.chain.entries()
        except LLMError as error:
            raise APIError("llm_failed", "无法读取模型列表", "Could not load the model list", 502) from error
        loop = asyncio.get_running_loop()

        async def try_model(entry):
            start = loop.time()
            key = self.services.chain.api_key_for(entry)
            answer = self.services.llm.stream(entry.base_url, entry.model, [{"role": "user", "content": "Reply OK."}],
                                              api_key=key, headers=self.settings["llm_extra_headers"],
                                              params=self.settings["llm_params"], deadlines=Deadlines(3, 8, 3, 8))
            detail = {"model": _safe(entry.model), "url": _safe_url(entry.base_url)}
            try:
                async for delta in answer:
                    if delta.text.strip():
                        return {**detail, "ok": True, "first_token_s": round(loop.time() - start, 3)}
                return {**detail, "ok": False, "error": "empty"}
            except LLMError as error:
                return {**detail, "ok": False, "error": error.kind, "http_status": error.status_code}
            finally:
                await answer.aclose()

        return web.json_response({"models": await asyncio.gather(*(try_model(entry) for entry in entries[:10]))})

    async def speech_test(self, request: web.Request) -> web.Response:
        self._check_ai()
        data = object_value(await request.json(), "speech test")
        text = str(data.get("text") or "").strip()
        if not text or len(text) > 300:
            raise APIError("bad_text", "请输入 1 到 300 个字符", "Enter 1 to 300 characters")
        actor = Character("Preview", voice=str(data.get("voice") or ""))
        try:
            clip = await asyncio.wait_for(self.services.voice.speech.synthesize(
                text, actor, self.settings["language"], self.services.profile.sample_rate), self.settings["tts_timeout"])
        except (VoiceError, ValueError, asyncio.TimeoutError) as error:
            raise APIError("tts_failed", f"语音预览失败（{error}）", f"Speech preview failed ({error})", 502) from error
        return web.Response(body=clip.wav, content_type="audio/wav", headers={"Cache-Control": "no-store"})

    async def recognition_test(self, request: web.Request) -> web.Response:
        self._check_ai()
        wav = await request.read()
        if len(wav) > 8 * 1024 * 1024:
            raise APIError("large_audio", "WAV 请小于 8 MB", "Use a WAV under 8 MiB")
        try:
            text = await self.services.voice.recognition.transcribe(wav, self.settings["language"], [])
        except VoiceError as error:
            raise APIError("stt_failed", f"识别失败（{error}）", f"Recognition failed ({error})", 502) from error
        return web.json_response({"text": _safe(text)})
