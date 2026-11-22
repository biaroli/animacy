"""Fake OpenAI-compatible chat service with scripted behaviour per model.

    with FakeOpenAI() as fake:
        fake.script("main", hang_before_headers())
        fake.script("backup", status(503), answer("好。"))   # first request 503, later ones answer
        client.stream(fake.base_url, "main", ...)

Behaviours are consumed in order per model; the last one repeats. Models without a script use `fake.default`.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from typing import Any

from tests.fakes.base import FakeServer, Record


@dataclass
class Behaviour:
    kind: str
    parts: tuple[str, ...] = ()
    delay: float = 0.0      # before the response headers
    gap: float = 0.0        # between stream chunks
    status: int = 200
    body: str = ""
    tool: tuple[str, str] | None = None   # (name, JSON arguments)
    tool_split: int = 3
    reasoning: tuple[str, ...] = ()
    keepalive: bool = False


def answer(*parts: str, delay: float = 0.0, gap: float = 0.0, reasoning: tuple[str, ...] = ()) -> Behaviour:
    return Behaviour("answer", parts or ("好。",), delay=delay, gap=gap, reasoning=reasoning)


def hang_before_headers() -> Behaviour:
    return Behaviour("hang_before_headers")


def hang_after_headers(keepalive: bool = False) -> Behaviour:
    return Behaviour("hang_after_headers", keepalive=keepalive)


def stall_mid_stream(*parts: str) -> Behaviour:
    return Behaviour("stall", parts or ("我想说，",))


def status(code: int, body: str | dict | None = None) -> Behaviour:
    if body is None:
        body = {"error": {"message": f"fake error {code}", "code": code}}
    return Behaviour("status", status=code, body=body if isinstance(body, str) else json.dumps(body))


def malformed_sse(*parts: str) -> Behaviour:
    return Behaviour("malformed", parts or ("还行。",))


def json_body(text: str = "好。") -> Behaviour:
    return Behaviour("json_body", (text,))


def empty_stream() -> Behaviour:
    return Behaviour("empty")


def tool_call(name: str, arguments: str, split: int = 3, text: str = "") -> Behaviour:
    return Behaviour("tool_call", (text,) if text else (), tool=(name, arguments), tool_split=split)


def _chunk(model: str, delta: dict, finish: str | None = None) -> dict:
    return {"id": "chatcmpl-fake", "object": "chat.completion.chunk", "created": 0, "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def _event(obj: Any) -> bytes:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")


class FakeOpenAI(FakeServer):
    def __init__(self, default: Behaviour | None = None, models: tuple[str, ...] = ("fake-model",)):
        self.default = default or answer("你好。")
        self.models = list(models)
        self._scripts: dict[str, list[Behaviour]] = {}
        super().__init__()

    @property
    def base_url(self) -> str:
        return f"{self.url}/v1"

    def script(self, model: str, *behaviours: Behaviour) -> None:
        self._scripts[model] = list(behaviours)

    def _next(self, model: str) -> Behaviour:
        with self._lock:
            queue = self._scripts.get(model)
            if not queue:
                return self.default
            return queue.pop(0) if len(queue) > 1 else queue[0]

    def chat_requests(self, model: str | None = None) -> list[Record]:
        return [r for r in self.requests if r.path.endswith("/chat/completions") and (model is None or r.model == model)]

    def handle(self, h: BaseHTTPRequestHandler, record: Record) -> None:
        if h.command == "GET" and h.path.rstrip("/").endswith("/models"):
            self.send_json(h, {"object": "list", "data": [{"id": m, "object": "model"} for m in self.models]})
            return
        if not h.path.endswith("/chat/completions"):
            self.send_json(h, {"error": {"message": "not found"}}, 404)
            return
        body = record.json or {}
        model = str(body.get("model", ""))
        record.model = model
        stream = bool(body.get("stream"))
        b = self._next(model)
        record.behaviour = b.kind
        self.pause(h, record, b.delay)

        if b.kind == "hang_before_headers":
            self.hold(h, record)
            return
        if b.kind == "status":
            self.send_bytes(h, b.body.encode("utf-8"), "application/json", b.status)
            return
        if b.kind == "json_body" or (not stream and b.kind in ("answer", "tool_call")):
            message: dict[str, Any] = {"role": "assistant", "content": "".join(b.parts)}
            if b.tool:
                message["tool_calls"] = [{"id": "call_1", "type": "function",
                                          "function": {"name": b.tool[0], "arguments": b.tool[1]}}]
            self.send_json(h, {"id": "chatcmpl-fake", "object": "chat.completion", "created": 0, "model": model,
                               "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                               "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})
            return

        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Cache-Control", "no-cache")
        h.end_headers()
        write = h.wfile.write

        if b.kind == "hang_after_headers":
            if b.keepalive:
                end = time.monotonic() + self.max_hold
                while time.monotonic() < end and not self._stop.is_set():
                    write(b": keep-alive\n\n")
                    self.pause(h, record, 0.1)
            else:
                write(b": waiting\n\n")
                self.hold(h, record)
            return
        if b.kind == "empty":
            write(_event(_chunk(model, {"role": "assistant"})))
            write(_event(_chunk(model, {}, "stop")))
            write(b"data: [DONE]\n\n")
            return
        if b.kind == "malformed":
            write(b"data: {not json\n\n")
            write(b"event: ping\ndata: \n\n")
            for part in b.parts:
                write(f"data:{json.dumps(_chunk(model, {'content': part}), ensure_ascii=False)}\r\n\r\n".encode())
            write(b"data: [DONE]\n\n")
            return
        if b.kind == "tool_call":
            for part in b.parts:
                write(_event(_chunk(model, {"role": "assistant", "content": part})))
            name, arguments = b.tool
            size = max(1, -(-len(arguments) // max(1, b.tool_split)))
            pieces = [arguments[i:i + size] for i in range(0, len(arguments), size)] or [""]
            write(_event(_chunk(model, {"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                                       "function": {"name": name, "arguments": pieces[0]}}]})))
            for piece in pieces[1:]:
                self.pause(h, record, b.gap)
                write(_event(_chunk(model, {"tool_calls": [{"index": 0, "function": {"arguments": piece}}]})))
            write(_event(_chunk(model, {}, "tool_calls")))
            write(b"data: [DONE]\n\n")
            return

        for piece in b.reasoning:
            write(_event(_chunk(model, {"role": "assistant", "content": None, "reasoning_content": piece})))
        for i, part in enumerate(b.parts):
            if i:
                self.pause(h, record, b.gap)
            write(_event(_chunk(model, {"role": "assistant", "content": part})))
        if b.kind == "stall":
            self.hold(h, record)
            return
        write(_event(_chunk(model, {}, "stop")))
        write(b"data: [DONE]\n\n")
