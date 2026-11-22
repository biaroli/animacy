"""Parley-compatible upload recognition and ElevenLabs streaming recognition."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import wave

import aiohttp

from animacy.core.log import say
from animacy.voice import windows_speech
from animacy.voice.audio import read_wav
from animacy.voice.http import VoiceError, VoiceHTTP, api_key, auth_headers, elevenlabs_base, endpoint, form_fields
from animacy.voice.http import json_path, template

_IGNORED = {"you", "thank you for watching", "thanks for watching", "字幕由amara.org社区提供", "请不吝点赞订阅转发"}
_ONLY_TAGS = re.compile(r"^\s*(?:\([^)]*\)|\[[^\]]*\]|（[^）]*）|【[^】]*】)(?:\s|[.!。！])*$")
log = logging.getLogger("animacy.voice")


def clean_transcription(value: str) -> str:
    text = str(value or "").strip()
    compare = re.sub(r"[^\w\s]", "", text.casefold()).strip()
    return "" if compare in _IGNORED or _ONLY_TAGS.fullmatch(text) else text


def _flatten(value, joiner: str) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return joiner.join(filter(None, (_flatten(part, joiner) for part in value)))
    if isinstance(value, dict):
        for key in ("text", "transcript", "transcripts", "segments"):
            if key in value:
                return _flatten(value[key], joiner)
    return ""


class LiveTranscript:
    def __init__(self, socket: aiohttp.ClientWebSocketResponse, rate: int, previous_text: str, language: str):
        self.socket = socket
        self.rate = rate
        self.previous_text = previous_text
        self._sent = False
        self._last = ""
        self._parts: list[str] = []
        self._committed = asyncio.Event()
        self._joiner = "" if language == "zh" else " "
        self._reader = asyncio.create_task(self._receive())

    async def _receive(self) -> None:
        try:
            async for message in self.socket:
                if message.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(message.data)
                event = str(data.get("message_type") or "")
                if event == "partial_transcript":
                    self._last = str(data.get("text") or "")
                elif event in ("committed_transcript", "committed_transcript_with_timestamps"):
                    if data.get("text"):
                        self._parts.append(str(data["text"]))
                    self._committed.set()
                elif event.endswith("_error") or event in ("error", "rate_limited", "quota_exceeded"):
                    raise VoiceError(f"Realtime recognition ended ({event})", retryable=True)
        finally:
            self._committed.set()

    async def send(self, pcm: bytes, *, commit: bool = False) -> None:
        if self._reader.done():
            self._reader.result()
            raise VoiceError("Realtime recognition disconnected", retryable=True)
        message = {"message_type": "input_audio_chunk", "audio_base_64": base64.b64encode(pcm).decode("ascii"),
                   "sample_rate": self.rate, "commit": commit}
        if not self._sent and self.previous_text:
            message["previous_text"] = self.previous_text
        await self.socket.send_json(message)
        self._sent = True

    async def commit(self) -> str:
        if not self._reader.done():
            self._committed.clear()
            await self.send(b"", commit=True)
            await asyncio.wait_for(self._committed.wait(), 4)
        if self._reader.done():
            self._reader.result()
        return clean_transcription(self._joiner.join(self._parts))

    async def close(self) -> None:
        self._reader.cancel()
        await asyncio.gather(self._reader, return_exceptions=True)
        await self.socket.close()


class Recognition:
    def __init__(self, settings, keys, transport: VoiceHTTP):
        self.settings = settings
        self.keys = keys
        self.transport = transport
        self._minimal: set[tuple[str, str]] = set()

    def _config(self, provider: str, language: str, backup: bool = False) -> tuple[str, str, str, str]:
        prefix = "stt_backup_" if backup else "stt_"
        url = self.settings[prefix + "url"].strip()
        if provider == "elevenlabs":
            url = elevenlabs_base(url)
        elif provider == "openai":
            url = url or "https://api.openai.com/v1"
        key = api_key(self.keys, url, self.settings[prefix + "api_key"])
        if provider == "elevenlabs" and not key and self.settings["tts_service"] == "elevenlabs":
            if elevenlabs_base(self.settings["tts_url"]) == url:
                key = api_key(self.keys, url, self.settings["tts_api_key"])
        model = self.settings[prefix + "model"].strip() or {"elevenlabs": "scribe_v2", "openai": "whisper-1"}.get(provider, "")
        code = self.settings["stt_language"].lower().strip()
        return url, key, model, (language if code in ("", "auto") else code)

    def _terms(self, names: list[str]) -> list[str]:
        terms = [name.strip() for name in names + self.settings["stt_keyterms"] if name.strip()]
        return list(dict.fromkeys(terms))[:50]

    async def transcribe(self, wav: bytes, language: str, names: list[str]) -> str:
        provider = self.settings["stt_service"]
        if provider == "none":
            raise VoiceError("Speech recognition is disabled")
        try:
            await asyncio.to_thread(read_wav, wav)
        except (ValueError, EOFError, OSError, wave.Error) as error:
            raise VoiceError("Speech input must be PCM WAV") from error
        try:
            return await self._upload(wav, language, names, provider, backup=False)
        except VoiceError as error:
            backup = self.settings["stt_backup_service"]
            if backup == "none":
                raise
            if (backup == provider and self._config(backup, language, True)[:3] == self._config(provider, language)[:3]):
                raise
            log.warning(say(f"主识别服务失败，改用备用服务（{error}）",
                            f"Primary recognition failed. Trying the configured backup ({error})."))
            return await self._upload(wav, language, names, backup, backup=True)

    async def _upload(self, wav: bytes, language: str, names: list[str], provider: str, *, backup: bool) -> str:
        if provider == "windows":
            _, _, _, code = self._config(provider, language, backup)
            return clean_transcription(await windows_speech.recognize(wav, code, self.settings["stt_timeout"]))
        url, key, model, code = self._config(provider, language, backup)
        prompt = self.settings["stt_prompt"] or ("以下是普通话的句子，请使用简体中文。" if code == "zh" else "")
        terms = self._terms(names)
        if terms:
            prompt = (prompt + " " + ", ".join(terms)).strip()
        config = {"model": model, "language": code, "prompt": prompt, "api_key": key}
        use_template = not backup or provider == "template"
        extra = template(self.settings["stt_extra_params"], config) if use_template else {}
        headers = auth_headers(provider, key, self.settings["stt_headers"] if use_template else {},
                               "application/json, text/plain")
        file_field = "file"

        if provider == "elevenlabs":
            url += "/v1/speech-to-text"
            data = {"model_id": model, "tag_audio_events": False}
            optional = {"language_code": code} if code else {}
        elif provider == "openai":
            url = endpoint(url, "/audio/transcriptions")
            data = {"model": model}
            optional = {"language": code or None, "prompt": prompt or None, "response_format": "json"}
        else:
            url = template(url, config, url=True)
            data, optional = {}, {}
            file_field = self.settings["stt_file_field"] or "file"

        async def send(fields) -> bytes:
            form = aiohttp.FormData()
            form.add_field(file_field, wav, filename="speech.wav", content_type="audio/wav")
            for field, value in form_fields({**data, **fields, **extra}).items():
                form.add_field(field, value)
            return await self.transport.read("POST", url, data=form, headers=headers, timeout=self.settings["stt_timeout"])

        minimum = (url, model) in self._minimal
        try:
            raw = await send({} if minimum else optional)
        except VoiceError as error:
            if minimum or not optional or error.status not in (400, 422):
                raise
            raw = await send({})
            self._minimal.add((url, model))

        path = self.settings["stt_text_path"] if provider == "template" else ""
        text = raw.decode("utf-8-sig", errors="replace")
        if provider == "template" and not path:
            return clean_transcription(text)
        try:
            payload = json.loads(text)
        except ValueError:
            return clean_transcription(text)
        if path:
            payload = json_path(payload, path)
        return clean_transcription(_flatten(payload, "" if code == "zh" else " "))

    async def realtime(self, language: str, names: list[str], previous_text: str = "") -> LiveTranscript | None:
        if self.settings["stt_service"] != "elevenlabs" or not self.settings["stt_realtime"]:
            return None
        url, key, _, code = self._config("elevenlabs", language)
        params = [("model_id", self.settings["stt_realtime_model"].strip() or "scribe_v3_live"),
                  ("audio_format", "pcm_16000"), ("commit_strategy", "manual")]
        if code:
            params.append(("language_code", code))
        params.extend(("keyterms", term) for term in self._terms(names))
        headers = auth_headers("elevenlabs", key, self.settings["stt_headers"], "application/json")
        socket = await self.transport.socket(url + "/v1/speech-to-text/realtime", params=params, headers=headers)
        return LiveTranscript(socket, 16000, previous_text[-320:], code)
