"""Shared bounded HTTP transport for speech providers."""
from __future__ import annotations

import asyncio
import json
import re
from contextlib import asynccontextmanager
from urllib.parse import quote, urlsplit, urlunsplit

import aiohttp

from animacy.core.secrets import KeyStore, redact, resolve
from animacy.voice.audio import MAX_AUDIO_BYTES


class VoiceError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, status: int = 0):
        super().__init__(redact(message))
        self.retryable = retryable
        self.status = status


def origin(url: str) -> str:
    parsed = urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def ws_url(url: str) -> str:
    parts = urlsplit(url)
    scheme = {"http": "ws", "https": "wss", "ws": "ws", "wss": "wss"}.get(parts.scheme)
    if scheme is None:
        raise VoiceError("Expected an HTTP(S) or WS(S) service URL")
    return urlunsplit(parts._replace(scheme=scheme))


def api_key(keys: KeyStore, url: str, explicit: str) -> str:
    return resolve(explicit, keys.data_dir) or keys.key_for(url) or keys.key_for(origin(url)) or ""


def endpoint(base: str, suffix: str) -> str:
    base = base.rstrip("/")
    return base if base.endswith(suffix) else base + suffix


def elevenlabs_base(url: str) -> str:
    return (url.strip() or "https://api.elevenlabs.io").rstrip("/").removesuffix("/v1")


_VARIABLE = re.compile(r"\{([A-Za-z_][\w.\-]*)\}")


def template(value, variables: dict, *, url: bool = False):
    if isinstance(value, dict):
        return {key: template(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [template(item, variables) for item in value]
    if not isinstance(value, str):
        return value

    def lookup(path: str):
        item = variables
        for key in path.split("."):
            if not isinstance(item, dict) or key not in item:
                return "{" + path + "}"
            item = item[key]
        return item

    def substitute(match):
        item = lookup(match[1])
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        return quote(text, safe="") if url else text

    whole = _VARIABLE.fullmatch(value)
    return lookup(whole[1]) if whole and not url else _VARIABLE.sub(substitute, value)


def json_path(value, path: str):
    for part in re.findall(r"[^.\[\]]+", path):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            raise VoiceError(f"Speech response has no {path!r} field")
    return value


def form_fields(data: dict) -> dict:
    return {key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            for key, value in data.items() if value is not None}


def auth_headers(provider: str, key: str, extra: dict, accept: str) -> dict[str, str]:
    headers = {"Accept": accept}
    if key and provider == "elevenlabs":
        headers["xi-api-key"] = key
    elif key and provider in ("openai", "gpt_sovits"):
        headers["Authorization"] = f"Bearer {key}"
    for name, value in template(extra, {"api_key": key}).items():
        text = str(value).strip()
        if name.lower() in ("authorization", "xi-api-key", "api-key", "x-api-key") and text.lower() in ("", "bearer"):
            continue
        headers[name] = text
    return headers


class VoiceHTTP:
    def __init__(self, settings):
        self.settings = settings
        self.session: aiohttp.ClientSession | None = None

    def client(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            # Keep TLS connections across an NPC line and the player's next spoken turn.
            connector = aiohttp.TCPConnector(limit_per_host=12, keepalive_timeout=60)
            self.session = aiohttp.ClientSession(connector=connector, trust_env=False)
        return self.session

    @asynccontextmanager
    async def open(self, method: str, url: str, *, timeout: float = 15, **kwargs):
        if not self.settings["ai_enabled"]:
            raise VoiceError("AI services are paused")
        if not url.startswith(("http://", "https://")):
            raise VoiceError("Speech service URL must use HTTP or HTTPS")
        try:
            async with self.client().request(
                method, url, timeout=aiohttp.ClientTimeout(total=timeout, connect=min(4, timeout),
                                                           sock_read=min(8, timeout)),
                proxy=self.settings["http_proxy"].strip() or None, allow_redirects=False, **kwargs,
            ) as result:
                if not 200 <= result.status < 300:
                    status = result.status
                    raise VoiceError(f"Speech service {origin(url)} returned HTTP {status}", status=status,
                                     retryable=status in (408, 425, 429) or status >= 500)
                yield result
        except (asyncio.TimeoutError, aiohttp.ClientError) as error:
            raise VoiceError(f"Speech service {origin(url)} did not respond ({type(error).__name__})",
                             retryable=True) from error

    async def stream(self, method: str, url: str, **kwargs):
        async with self.open(method, url, **kwargs) as response:
            total = 0
            async for data in response.content.iter_chunked(16384):
                total += len(data)
                if total > MAX_AUDIO_BYTES:
                    raise VoiceError("Speech response is too large")
                if data:
                    yield data
            if not total:
                raise VoiceError("Speech service returned an empty response", retryable=True)

    async def read(self, method: str, url: str, **kwargs) -> bytes:
        return b"".join([part async for part in self.stream(method, url, **kwargs)])

    async def socket(self, url: str, **kwargs) -> aiohttp.ClientWebSocketResponse:
        if not self.settings["ai_enabled"]:
            raise VoiceError("AI services are paused")
        try:
            return await asyncio.wait_for(self.client().ws_connect(
                ws_url(url), proxy=self.settings["http_proxy"].strip() or None, heartbeat=15,
                max_msg_size=2 * 1024 * 1024, **kwargs,
            ), timeout=4)
        except (asyncio.TimeoutError, aiohttp.ClientError) as error:
            raise VoiceError(f"Speech WebSocket failed to connect ({type(error).__name__})", retryable=True) from error

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()
