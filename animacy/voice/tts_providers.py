"""Parley speech providers using the server's shared async transport."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote, urljoin, urlsplit
from uuid import uuid4

import aiohttp

from animacy.core.log import say
from animacy.core.paths import is_loopback
from animacy.engine.characters import Character
from animacy.engine.tts import AudioClip, SilentTTS
from animacy.voice.audio import MAX_AUDIO_BYTES, decode_clip, raw_sample_rate
from animacy.voice.http import (
    VoiceError, VoiceHTTP, api_key, auth_headers, elevenlabs_base, endpoint, form_fields, json_path, origin, template,
)

log = logging.getLogger("animacy.voice")
_NO_LANGUAGE_CODE = {"eleven_multilingual_v2", "eleven_monolingual_v1", "eleven_flash_v2", "eleven_turbo_v2",
                     "eleven_v3"}
_VOICE_SETTINGS = {"stability", "similarity_boost", "style", "use_speaker_boost", "speed"}
_LABELS = {"name", "comment", "note", "notes", "description", "_comment", "gender"}
_DEFAULT_MODELS = {"elevenlabs": "eleven_flash_v2_5", "openai": "tts-1"}
_DEFAULT_URLS = {"elevenlabs": "https://api.elevenlabs.io", "openai": "https://api.openai.com/v1",
                 "gpt_sovits": "http://127.0.0.1:9880", "template": ""}
_VOICE_ALIASES = ("voice_id", "voice", "id", "speaker")
PCMConsumer = Callable[[bytes, int], bool]


def _pick(value, key: str):
    if not isinstance(value, list):
        return value
    choices = [item for item in value if item]
    index = int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big")
    return choices[index % len(choices)] if choices else None


def _merge(base: dict, updates: dict) -> dict:
    merged = base.copy()
    for key, value in updates.items():
        if value is None:
            merged.pop(key, None)
        elif isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _voice_parts(value) -> tuple[str, dict]:
    if not isinstance(value, dict):
        return str(value or ""), {}
    voice = next((str(value[key]) for key in _VOICE_ALIASES if value.get(key)), "")
    return voice, {key: part for key, part in value.items() if key not in _LABELS | set(_VOICE_ALIASES)}


async def _hedged(factory, delay: float):
    """Race bounded first packets and close whichever request loses."""
    primary = factory()
    iterators = [primary]
    pending = {asyncio.create_task(anext(primary)): primary}
    winner = None
    try:
        if delay > 0:
            ready, _ = await asyncio.wait(pending, timeout=delay)
            if not ready:
                backup = factory()
                iterators.append(backup)
                pending[asyncio.create_task(anext(backup))] = backup
        failure = None
        while pending:
            finished, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in finished:
                stream = pending.pop(task)
                try:
                    first = task.result()
                except (VoiceError, StopAsyncIteration) as error:
                    failure = error
                    continue
                if winner is None:
                    winner, first_packet = stream, first
            if winner is not None:
                break
        if winner is None:
            if isinstance(failure, VoiceError):
                raise failure
            raise VoiceError("Speech service returned no audio", retryable=True)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for stream in iterators:
            if stream is not winner:
                await stream.aclose()
        yield first_packet
        async for packet in winner:
            yield packet
    finally:
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.gather(*(iterator.aclose() for iterator in iterators), return_exceptions=True)


class ElevenSpeechSocket:
    """A reusable connection per voice and model with separately finalized sentence contexts."""

    def __init__(self, transport: VoiceHTTP):
        self.transport = transport
        self._sockets: dict[tuple, aiohttp.ClientWebSocketResponse] = {}
        self._locks: dict[tuple, asyncio.Lock] = {}

    async def stream(self, url: str, model: str, fmt: str, headers: dict, body: dict):
        language = body.get("language_code")
        ident = (url, model, fmt, language, tuple(sorted(headers.items())))
        lock = self._locks.setdefault(ident, asyncio.Lock())
        async with lock:
            socket = self._sockets.get(ident)
            if socket is None or socket.closed:
                params = {"model_id": model, "output_format": fmt}
                if language:
                    params["language_code"] = str(language)
                socket = await self.transport.socket(url, params=params, headers=headers)
                self._sockets[ident] = socket
            context = uuid4().hex
            completed = False
            initial = {"context_id": context, "text": " "}
            if body.get("voice_settings"):
                initial["voice_settings"] = body["voice_settings"]
            try:
                await socket.send_json(initial)
                await socket.send_json({"context_id": context, "text": body["text"] + " ", "flush": True})
                await socket.send_json({"context_id": context, "close_context": True})
                while True:
                    reply = await socket.receive_json(timeout=5)
                    if reply.get("error"):
                        raise VoiceError("ElevenLabs rejected the speech context", retryable=True)
                    if (reply.get("context_id") or reply.get("contextId")) != context:
                        continue
                    if reply.get("audio"):
                        yield base64.b64decode(reply["audio"], validate=True)
                    if reply.get("is_final") or reply.get("isFinal"):
                        completed = True
                        return
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, RuntimeError) as error:
                await socket.close()
                if isinstance(error, VoiceError):
                    raise
                raise VoiceError("ElevenLabs speech WebSocket closed before completion", retryable=True) from error
            finally:
                if not completed and not socket.closed:
                    await socket.close()

    async def close(self) -> None:
        await asyncio.gather(*(socket.close() for socket in self._sockets.values()), return_exceptions=True)
        self._sockets.clear()


@dataclass
class VoiceSlot:
    provider: str
    url: str
    model: str
    key: str
    voice: Any
    backup: bool


class Speech:
    def __init__(self, settings, keys, transport: VoiceHTTP):
        self.settings = settings
        self.keys = keys
        self.transport = transport
        self.sockets = ElevenSpeechSocket(transport)
        self._weights: dict[str, dict[str, str]] = {}
        self._weight_locks: dict[str, asyncio.Lock] = {}
        self._voice_lists: dict[tuple[str, str], list] = {}
        self._voice_list_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._lang_rejected: set[tuple[str, str]] = set()

    def _slot(self, backup: bool, speaker: Character) -> VoiceSlot:
        prefix = "tts_backup_" if backup else "tts_"
        provider = self.settings[prefix + "service"]
        url = self.settings[prefix + "url"].strip() or _DEFAULT_URLS.get(provider, "")
        key = api_key(self.keys, url, self.settings[prefix + "api_key"])
        if (backup and not key and provider == self.settings["tts_service"]
                and url.rstrip("/") == (self.settings["tts_url"].strip() or _DEFAULT_URLS.get(provider, "")).rstrip("/")):
            key = api_key(self.keys, url, self.settings["tts_api_key"])
        model = self.settings[prefix + "model"].strip() or _DEFAULT_MODELS.get(provider, "")
        voice = self.settings[prefix + "voice"].strip()
        if not backup or (provider == self.settings["tts_service"] and not voice):
            table = {key.casefold(): value for key, value in self.settings["tts_voice_map"].items()}
            candidates = (speaker.name, speaker.base_name, speaker.voice, speaker.voice_type)
            seed = speaker.voice_type.casefold() or speaker.name.casefold()
            selection = next((_pick(table[v.casefold()], seed) for v in candidates if table.get(v.casefold())), None)
            gender = "female" if speaker.gender == 1 else "male"
            pool = table.get(gender) or self.settings[f"tts_voice_pool_{gender}"]
            voice = (selection or _pick(pool, seed) or _pick(table.get("default"), seed)
                     or voice or self.settings["tts_voice"].strip() or speaker.voice)
        return VoiceSlot(provider, url, model, key, voice, backup)

    async def _get_eleven_voice(self, url: str, key: str, headers: dict, actor: Character) -> str:
        cache_key = (url, key)
        if cache_key not in self._voice_lists:
            async with self._voice_list_locks.setdefault(cache_key, asyncio.Lock()):
                if cache_key not in self._voice_lists:
                    raw = await self.transport.read("GET", url + "/v1/voices", headers=headers, timeout=5)
                    data = json.loads(raw)
                    voices = data.get("voices") if isinstance(data, dict) else None
                    available = [v for v in voices if isinstance(v, dict) and v.get("voice_id")] if isinstance(voices, list) else []
                    if not available:
                        raise VoiceError("No ElevenLabs voice is configured or available")
                    self._voice_lists[cache_key] = available
        voices = self._voice_lists[cache_key]
        gender = "female" if actor.gender == 1 else "male"
        pool = [voice["voice_id"] for voice in voices
                if voice.get("voice_id") and (voice.get("labels") or {}).get("gender") == gender]
        if not pool:
            pool = [voice["voice_id"] for voice in voices if voice.get("voice_id")]
        voice = _pick(pool, actor.voice_type or actor.name)
        if not voice:
            raise VoiceError("No ElevenLabs voice is configured or available")
        return voice

    async def synthesize(self, text: str, speaker: Character, language: str, rate: int,
                         on_pcm: PCMConsumer | None = None) -> AudioClip:
        slot = self._slot(False, speaker)
        if slot.provider == "none" or not self.settings["ai_enabled"]:
            return await SilentTTS(rate).synthesize(text, speaker, language)
        emitted = False

        def forward(data: bytes, sample_rate: int) -> bool:
            nonlocal emitted
            if on_pcm is not None:
                sent = on_pcm(data, sample_rate)
                emitted = emitted or sent
                return sent
            return False

        try:
            return await self._clip(slot, text, speaker, speaker.language or language, rate, forward)
        except (ValueError, VoiceError) as error:
            backup = self._slot(True, speaker)
            if emitted:
                raise VoiceError(str(error)) from error
            if backup.provider == "none":
                if isinstance(error, VoiceError):
                    raise
                raise VoiceError(str(error)) from error
            log.warning(say(f"语音主服务失败，切到备用：{error}", f"Primary speech service failed. Trying backup ({error})."))
            return await self._clip(backup, text, speaker, speaker.language or language, rate, forward)

    async def _clip(self, slot: VoiceSlot, text: str, speaker: Character, language: str, rate: int,
                    on_pcm: PCMConsumer) -> AudioClip:
        service = slot.provider
        voice, custom = _voice_parts(slot.voice)
        extra = {} if slot.backup and service != self.settings["tts_service"] else self.settings["tts_extra_params"]
        headers = auth_headers(service, slot.key, self.settings["tts_headers"] if not slot.backup else {},
                               "audio/*, application/json")
        fmt = self.settings["tts_output_format"].strip()
        language = self.settings["tts_language_code"].strip() or language
        speed = self.settings["tts_speed"]

        if service == "elevenlabs":
            base = elevenlabs_base(slot.url)
            voice = voice or await self._get_eleven_voice(base, slot.key, headers, speaker)
            model = str(custom.pop("model_id", None) or custom.pop("model", None) or slot.model)
            fmt = fmt or ("pcm_44100" if rate == 44100 else "pcm_22050")
            language_code = custom.pop("language_code", language)
            body = {"text": text, "model_id": model}
            if language_code and model not in _NO_LANGUAGE_CODE and (base, model) not in self._lang_rejected:
                body["language_code"] = language_code
            voice_settings = {key: custom.pop(key) for key in tuple(custom) if key in _VOICE_SETTINGS}
            if speed != 1.0:
                voice_settings.setdefault("speed", max(0.7, min(1.2, speed)))
            body = _merge(_merge(body, extra), custom)
            if voice_settings:
                body["voice_settings"] = _merge(body.get("voice_settings", {}), voice_settings)
            url = f"{base}/v1/text-to-speech/{quote(voice, safe='')}"
            return await self._eleven_clip(url, base, model, body, fmt, headers, rate, on_pcm)

        if service == "openai":
            output_format = fmt or "wav"
            body = {"input": text, "voice": voice or "alloy", "model": slot.model, "response_format": output_format}
            if speed != 1.0:
                body["speed"] = speed
            body = _merge(_merge(body, extra), custom)
            return await self._http_clip("POST", endpoint(slot.url, "/audio/speech"), slot,
                                         str(body["response_format"]), rate, on_pcm, json=body, headers=headers)

        if service == "gpt_sovits":
            return await self._sovits(slot, text, voice, language, speed, fmt or "wav", custom, extra,
                                      rate, headers, on_pcm)

        if service == "template":
            variables = {"text": text, "voice": slot.voice or "", "voice_spec": slot.voice or {}, "model": slot.model,
                         "speed": speed, "language": language, "api_key": slot.key, "format": fmt}
            body = _merge(template(self.settings["tts_request_template"], variables), template(extra, variables))
            url = template(slot.url, variables, url=True)
            method = self.settings["tts_template_method"]
            options = {"params": form_fields(body)} if method == "get" else (
                {"data": form_fields(body)} if method == "post_form" else {"json": body})
            verb = "GET" if method == "get" else "POST"
            mode = self.settings["tts_response_type"]
            if mode == "audio":
                return await self._http_clip(verb, url, slot, fmt, rate, on_pcm, headers=headers, **options)
            payload = json_path(json.loads(await self.transport.read(verb, url, headers=headers, **options)),
                                self.settings["tts_response_path"])
            if not isinstance(payload, str) or not payload.strip():
                raise VoiceError("Template response has no audio")
            if mode == "url":
                audio_url = urljoin(url, payload)
                download_headers = headers if origin(audio_url) == origin(url) else {}
                return await self._http_clip("GET", audio_url, slot, fmt, rate, on_pcm, headers=download_headers)
            if mode == "base64":
                encoded = payload.split(",", 1)[-1]
                data = base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True)
            else:
                data = bytes.fromhex(payload)
            return await decode_clip(data, fmt, rate)
        raise VoiceError(f"Unknown speech service: {service}")

    async def _eleven_clip(self, url, base, model, body, fmt, headers, rate, on_pcm):
        if self.settings["tts_elevenlabs_websocket"]:
            packets = self.sockets.stream(url + "/multi-stream-input", model, fmt, headers, body)
            streamed = False

            def forward(data, sample_rate):
                nonlocal streamed
                sent = on_pcm(data, sample_rate)
                streamed = streamed or sent
                return sent

            try:
                return await self._join(packets, fmt, rate, forward)
            except (VoiceError, ValueError):
                if streamed:
                    raise
        if self.settings["tts_stream"]:
            url += "/stream"
        slot = VoiceSlot("elevenlabs", base, model, "", "", False)
        try:
            return await self._http_clip("POST", url, slot, fmt, rate, on_pcm,
                                         params={"output_format": fmt}, json=body, headers=headers)
        except VoiceError as error:
            if error.status in (400, 422) and "language_code" in body:
                body.pop("language_code")
                self._lang_rejected.add((base, model))
            elif not (error.status in (400, 403, 422) and fmt == "pcm_44100"):
                raise
            fallback = "pcm_24000" if fmt == "pcm_44100" else fmt
            return await self._http_clip("POST", url, slot, fallback, rate, on_pcm,
                                         params={"output_format": fallback}, json=body, headers=headers)

    async def _sovits(self, slot, text, voice, language, speed, fmt, custom, extra, rate, headers, on_pcm):
        url = endpoint(slot.url, "/tts")
        body = _merge(_merge({"text": text, "text_lang": language, "prompt_lang": language, "ref_audio_path": voice,
                             "media_type": fmt, "speed_factor": speed}, extra), custom)
        root = url.removesuffix("/tts")
        async with self._weight_locks.setdefault(root, asyncio.Lock()):
            remembered = self._weights.setdefault(root, {})
            for key, route in (("gpt_weights_path", "/set_gpt_weights"), ("sovits_weights_path", "/set_sovits_weights")):
                weights = body.pop(key, None)
                if weights and remembered.get(key) != weights:
                    await self.transport.read("GET", root + route, params={"weights_path": weights}, headers=headers)
                    remembered[key] = weights
            return await self._http_clip("POST", url, slot, str(body["media_type"]), rate, on_pcm, json=body,
                                         headers=headers)

    async def _http_clip(self, method, url, slot, fmt, rate, on_pcm, **kwargs):
        hedge = self.settings["tts_hedge_after"]
        if is_loopback(urlsplit(url).hostname or "") or slot.provider == "gpt_sovits":
            hedge = 0
        elif hedge and not self.settings["tts_stream"]:
            hedge += 0.03 * min(300, len(str((kwargs.get("json") or {}).get("text", ""))))
        return await self._join(_hedged(lambda: self.transport.stream(method, url, **kwargs), hedge),
                                fmt, rate, on_pcm)

    async def _join(self, stream, fmt, rate, on_pcm):
        data = bytearray()
        pcm_rate = raw_sample_rate(fmt)
        carried = b""
        first = True
        async with aclosing(stream):
            async for packet in stream:
                if len(data) + len(packet) > MAX_AUDIO_BYTES:
                    raise VoiceError("Speech response is too large")
                data.extend(packet)
                if pcm_rate is not None:
                    packet = carried + packet
                    if first:
                        if len(packet) < 12:
                            carried = packet
                            continue
                        first = False
                        if packet.startswith(b"RIFF"):
                            pcm_rate = None
                            continue
                        if packet.startswith((b'{"', b"<!DOCTYPE", b"<html")):
                            raise VoiceError("Speech endpoint returned text in place of PCM")
                    end = len(packet) & ~1
                    carried = packet[end:]
                    if end:
                        on_pcm(packet[:end], pcm_rate)
        return await decode_clip(bytes(data), fmt, rate)
