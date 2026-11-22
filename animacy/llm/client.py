"""OpenAI-compatible chat client on aiohttp with a deadline on every wait.

`LLMClient.stream()` returns a ChatStream: an async iterator of Delta objects. Each wait is bounded:
  connect      opening the TCP connection
  headers      from sending the request to the response headers (bounded by the first-output deadline)
  first_token  from sending the request to the first text or tool-call fragment
  idle         between two pieces of output once the answer has started
  total        the whole request
Each raises LLMTimeout with that phase. Closing or cancelling the stream closes the HTTP connection at once, so the
service sees the client leave. Tool calls arrive in fragments; the stream assembles them and yields the complete
calls in its last Delta, together with finish_reason and usage.
"""
from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

import aiohttp

from animacy import __version__
from animacy.core.jsonutil import lenient_loads
from animacy.llm.errors import (LLMError, LLMTimeout, classify_status, message_from_body, message_from_error_object,
                                short_error)
from animacy.llm.sse import DONE, SSEDecoder, SSEFormatError

log = logging.getLogger("animacy.llm")


@dataclass(frozen=True)
class Deadlines:
    connect: float = 10.0
    first_output: float = 90.0
    idle: float = 20.0
    total: float = 180.0


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str = "{}"

    def parsed_arguments(self) -> dict:
        value = lenient_loads(self.arguments, default={})
        return value if isinstance(value, dict) else {}

    def as_message(self) -> dict:
        return {"id": self.id, "type": "function", "function": {"name": self.name, "arguments": self.arguments}}


@dataclass
class Delta:
    text: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    has_output: bool = False  # text or the start of a tool call
    finish_reason: str | None = None
    usage: dict | None = None


@dataclass
class Completion:
    text: str
    tool_calls: list[ToolCall]
    finish_reason: str | None = None
    usage: dict | None = None
    model: str = ""


def image_part(data: bytes, mime: str = "image/png", detail: str = "low") -> dict:
    """A message content part carrying an image as a data URL."""
    encoded = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}", "detail": detail}}


class _ToolAssembler:
    def __init__(self) -> None:
        self._calls: dict[int, dict] = {}
        self._by_id: dict[str, int] = {}

    def add(self, fragments: Any) -> bool:
        added = False
        for fragment in fragments if isinstance(fragments, list) else [fragments]:
            if not isinstance(fragment, dict):
                continue
            function = fragment.get("function") or {}
            index = fragment.get("index")
            call_id = fragment.get("id") or ""
            if not isinstance(index, int):
                if call_id and call_id in self._by_id:
                    index = self._by_id[call_id]
                elif call_id or not self._calls:
                    index = max(self._calls, default=-1) + 1
                else:
                    index = max(self._calls)
            call = self._calls.setdefault(index, {"id": "", "name": "", "args": []})
            if call_id:
                call["id"] = call_id
                self._by_id[call_id] = index
            name = function.get("name")
            if name and not call["name"]:
                call["name"] = str(name)
            arguments = function.get("arguments")
            if isinstance(arguments, (dict, list)):
                arguments = json.dumps(arguments, ensure_ascii=False)
            if arguments:
                call["args"].append(str(arguments))
            added = True
        return added

    def complete(self) -> list[ToolCall]:
        calls = []
        for n, index in enumerate(sorted(self._calls)):
            call = self._calls[index]
            if call["name"]:
                calls.append(ToolCall(call["id"] or f"call_{n}", call["name"], "".join(call["args"]) or "{}"))
        return calls


@dataclass
class _Request:
    base_url: str
    model: str
    body: dict
    headers: dict
    deadlines: Deadlines
    stream: bool
    proxy: str | None


class ChatStream:
    """Async iterator of Delta objects for one request. Use `async with` or call aclose() when stopping early."""

    def __init__(self, client: "LLMClient", request: _Request):
        self.model = request.model
        self.base_url = request.base_url
        self._gen = client._run(request)

    def __aiter__(self) -> "ChatStream":
        return self

    async def __anext__(self) -> Delta:
        return await self._gen.__anext__()

    async def aclose(self) -> None:
        await self._gen.aclose()

    async def __aenter__(self) -> "ChatStream":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()


def _origin(base_url: str) -> str:
    parts = urlsplit(base_url.strip())
    return f"{parts.scheme}://{parts.netloc}".lower()


async def _maybe_await(value: Any) -> None:
    if inspect.isawaitable(value):
        await value


def _merge_text_messages(messages: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for message in messages:
        if (merged and message.get("role") in ("user", "assistant") and merged[-1].get("role") == message["role"]
                and message.keys() == merged[-1].keys() == {"role", "content"}
                and isinstance(message["content"], str) and isinstance(merged[-1]["content"], str)):
            merged[-1] = {**message, "content": merged[-1]["content"] + "\n\n" + message["content"]}
        else:
            merged.append(message)
    return merged


class LLMClient:
    """One aiohttp session per service, created on first use inside the running event loop."""

    def __init__(self, proxy: str | None = None, limit_per_host: int = 8):
        self.proxy = proxy or None
        self.enabled = True
        self._limit_per_host = limit_per_host
        self._sessions: dict[str, tuple[asyncio.AbstractEventLoop, aiohttp.ClientSession]] = {}

    async def _session(self, base_url: str) -> aiohttp.ClientSession:
        loop = asyncio.get_running_loop()
        key = _origin(base_url)
        entry = self._sessions.get(key)
        if entry is not None and entry[0] is loop and not entry[1].closed:
            return entry[1]
        connector = aiohttp.TCPConnector(limit_per_host=self._limit_per_host, ttl_dns_cache=300)
        session = aiohttp.ClientSession(connector=connector, trust_env=False,
                                        headers={"User-Agent": f"Animacy/{__version__}"},
                                        timeout=aiohttp.ClientTimeout(total=None))
        self._sessions[key] = (loop, session)
        return session

    async def close(self) -> None:
        loop = asyncio.get_running_loop()
        sessions, self._sessions = self._sessions, {}
        for owner, session in sessions.values():
            if owner is loop and not session.closed:
                await session.close()
        await asyncio.sleep(0)

    # requests

    def _build(self, base_url: str, model: str, messages: list[dict], *, stream: bool, api_key: str | None,
               tools: list[dict] | None, tool_choice: Any, params: dict | None, headers: dict | None,
               deadlines: Deadlines, proxy: str | None) -> _Request:
        body: dict[str, Any] = {"model": model, "messages": _merge_text_messages(messages), "stream": stream}
        for key, value in (params or {}).items():
            if key not in ("model", "messages", "stream", "tools", "tool_choice"):
                body[key] = value
        if tools:
            body["tools"] = tools
            if tool_choice is not None:
                body["tool_choice"] = tool_choice
        sent_headers = {"Content-Type": "application/json",
                        "Accept": "text/event-stream" if stream else "application/json"}
        for key, value in (headers or {}).items():
            sent_headers[str(key)] = str(value)
        if api_key:
            sent_headers["Authorization"] = f"Bearer {api_key}"
        return _Request(base_url.rstrip("/"), model, body, sent_headers, deadlines, stream, proxy or self.proxy)

    def stream(self, base_url: str, model: str, messages: list[dict], *, api_key: str | None = None,
               tools: list[dict] | None = None, tool_choice: Any = None, params: dict | None = None,
               headers: dict | None = None, deadlines: Deadlines = Deadlines(),
               proxy: str | None = None) -> ChatStream:
        request = self._build(base_url, model, messages, stream=True, api_key=api_key, tools=tools,
                              tool_choice=tool_choice, params=params, headers=headers, deadlines=deadlines, proxy=proxy)
        return ChatStream(self, request)

    async def complete(self, base_url: str, model: str, messages: list[dict], *, api_key: str | None = None,
                       tools: list[dict] | None = None, tool_choice: Any = None, params: dict | None = None,
                       headers: dict | None = None, deadlines: Deadlines = Deadlines(),
                       proxy: str | None = None) -> Completion:
        """One request without streaming. Bounded by deadlines.total (and connect)."""
        whole = Deadlines(connect=deadlines.connect, first_output=deadlines.total, idle=deadlines.total,
                          total=deadlines.total)
        request = self._build(base_url, model, messages, stream=False, api_key=api_key, tools=tools,
                              tool_choice=tool_choice, params=params, headers=headers, deadlines=whole, proxy=proxy)
        text, calls, finish, usage = [], [], None, None
        stream = ChatStream(self, request)
        try:
            async for delta in stream:
                text.append(delta.text)
                calls.extend(delta.tool_calls)
                finish = delta.finish_reason or finish
                usage = delta.usage or usage
        finally:
            await stream.aclose()
        return Completion("".join(text), calls, finish, usage, model)

    async def list_models(self, base_url: str, api_key: str | None = None, timeout: float = 15.0,
                          proxy: str | None = None) -> list[str]:
        if not self.enabled:
            raise LLMError("config", "AI services are paused")
        session = await self._session(base_url)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        url = base_url.rstrip("/") + "/models"
        try:
            async with session.get(url, headers=headers, proxy=proxy or self.proxy,
                                   timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                text = await resp.text(errors="replace")
                if resp.status >= 400:
                    message = message_from_body(text)
                    raise LLMError(classify_status(resp.status, message), message, resp.status)
        except asyncio.TimeoutError as error:
            raise LLMTimeout("total", timeout) from error
        except aiohttp.ClientError as error:
            raise LLMError("network", f"{_origin(base_url)}: {short_error(error)}") from error
        data = lenient_loads(text, default={})
        items = data.get("data") if isinstance(data, dict) else data
        return [str(i.get("id")) for i in items or [] if isinstance(i, dict) and i.get("id")]

    async def _run(self, request: _Request) -> AsyncIterator[Delta]:
        if not self.enabled:
            raise LLMError("config", "AI services are paused")
        loop = asyncio.get_running_loop()
        d = request.deadlines
        start = loop.time()
        first_deadline = start + d.first_output
        total_deadline = start + d.total
        url = request.base_url + "/chat/completions"
        model = request.model
        resp: aiohttp.ClientResponse | None = None
        clean_end = False
        try:
            session = await self._session(request.base_url)
            timeout = aiohttp.ClientTimeout(total=None, connect=d.connect, sock_connect=d.connect)
            wait = min(first_deadline, total_deadline) - loop.time()

            async def send() -> aiohttp.ClientResponse:
                return await session.post(url, json=request.body, headers=request.headers, proxy=request.proxy,
                                          timeout=timeout)

            try:
                resp = await asyncio.wait_for(send(), timeout=max(0.001, wait))
            except aiohttp.ServerTimeoutError as error:
                raise LLMTimeout("connect", d.connect, model) from error
            except asyncio.TimeoutError as error:
                phase = "headers" if first_deadline <= total_deadline else "total"
                raise LLMTimeout(phase, min(d.first_output, d.total), model) from error
            except aiohttp.ClientError as error:
                raise LLMError("network", f"{_origin(request.base_url)}: {short_error(error)}", model=model) from error

            if resp.status >= 400:
                try:
                    body = await asyncio.wait_for(resp.text(errors="replace"), timeout=10)
                except (asyncio.TimeoutError, aiohttp.ClientError):
                    body = ""
                message = message_from_body(body) or resp.reason or "error"
                raise LLMError(classify_status(resp.status, message), message, resp.status, model)

            decoder = SSEDecoder()
            tools = _ToolAssembler()
            started = False
            last_output = start
            finish_reason, usage = None, None
            ended = False
            while not ended:
                now = loop.time()
                if not started:
                    deadline = min(first_deadline, total_deadline)
                    phase, limit = ("first_token", d.first_output) if first_deadline <= total_deadline else ("total", d.total)
                else:
                    idle_deadline = last_output + d.idle
                    deadline = min(idle_deadline, total_deadline)
                    phase, limit = ("idle", d.idle) if idle_deadline <= total_deadline else ("total", d.total)
                if deadline - now <= 0:
                    raise LLMTimeout(phase, limit, model)
                try:
                    chunk = await asyncio.wait_for(resp.content.readany(), timeout=deadline - now)
                except asyncio.TimeoutError as error:
                    raise LLMTimeout(phase, limit, model) from error
                except aiohttp.ClientError as error:
                    raise LLMError("network", f"stream broke off: {short_error(error)}", model=model) from error
                try:
                    payloads = decoder.feed(chunk) if chunk else decoder.finish()
                except SSEFormatError as error:
                    raise LLMError("format", str(error), model=model) from error
                if not chunk:
                    ended = True
                for payload in payloads:
                    if payload == DONE:
                        ended = True
                        break
                    if not isinstance(payload, dict):
                        continue
                    if payload.get("error") and not payload.get("choices"):
                        message = message_from_error_object(payload) or "error"
                        code = payload["error"].get("code") if isinstance(payload["error"], dict) else None
                        status = code if isinstance(code, int) else None
                        raise LLMError(classify_status(status or 0, message), message, status, model)
                    delta = self._delta(payload, tools)
                    if delta.usage:
                        usage = delta.usage
                    if delta.finish_reason:
                        finish_reason = delta.finish_reason
                    if delta.has_output:
                        started = True
                    if delta.has_output or (started and delta.reasoning):
                        last_output = loop.time()
                    if delta.text or delta.has_output or delta.reasoning:
                        yield Delta(text=delta.text, reasoning=delta.reasoning, has_output=delta.has_output)
            if decoder.bad_pieces:
                log.debug("%s: %d unreadable stream pieces skipped", model, decoder.bad_pieces)
            clean_end = True
            yield Delta(tool_calls=tools.complete(), finish_reason=finish_reason or "stop", usage=usage)
        finally:
            if resp is not None:
                if clean_end and resp.content.at_eof():
                    await _maybe_await(resp.release())
                else:
                    resp.close()

    @staticmethod
    def _delta(payload: dict, tools: _ToolAssembler) -> Delta:
        out = Delta(usage=payload.get("usage") if isinstance(payload.get("usage"), dict) else None)
        choices = payload.get("choices") or []
        choice = choices[0] if choices and isinstance(choices[0], dict) else {}
        delta = choice.get("delta") or choice.get("message") or {}
        if not isinstance(delta, dict):
            delta = {}
        content = delta.get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if isinstance(content, str) and content:
            out.text = content
            out.has_output = True
        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
        if isinstance(reasoning, str):
            out.reasoning = reasoning
        if delta.get("tool_calls") and tools.add(delta["tool_calls"]):
            out.has_output = True
        if isinstance(delta.get("function_call"), dict) and tools.add({"index": 0, "function": delta["function_call"]}):
            out.has_output = True
        out.finish_reason = choice.get("finish_reason") or None
        return out
