"""Incremental Server-Sent-Events decoder for chat completion streams.

Feed raw bytes as they arrive; each call returns the parsed payloads that are complete so far: dicts (one per JSON
object) or the string DONE. Handles CRLF / LF / CR line ends split across chunks, ':' comments and keep-alives,
'data:' with or without a space, events spread over several data lines, several JSON objects in one event (servers
that forget the blank line between events), UTF-8 split across chunks, and a body that is one plain JSON
chat.completion (servers that ignore stream=true), which becomes one synthetic chunk when the body ends.
"""
from __future__ import annotations

import json
import re
from typing import Any

DONE = "[DONE]"
_NEWLINE = re.compile(rb"\r\n|\r|\n")
_BOM = b"\xef\xbb\xbf"


class SSEFormatError(ValueError):
    """The body was neither an event stream nor a JSON object."""


def completion_to_chunk(obj: dict) -> dict:
    """A non-streamed chat.completion turned into the shape of one streamed chunk."""
    choices = []
    for choice in obj.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        if "delta" in choice:
            choices.append(choice)
            continue
        message = choice.get("message") or {}
        delta: dict[str, Any] = {"role": "assistant"}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if content:
            delta["content"] = content
        reasoning = message.get("reasoning_content") or message.get("reasoning")
        if reasoning:
            delta["reasoning_content"] = reasoning
        tool_calls = message.get("tool_calls")
        if tool_calls:
            delta["tool_calls"] = [dict(call, index=i) for i, call in enumerate(tool_calls) if isinstance(call, dict)]
        if message.get("function_call"):
            delta["function_call"] = message["function_call"]
        choices.append({"index": choice.get("index", 0), "delta": delta, "finish_reason": choice.get("finish_reason")})
    chunk: dict[str, Any] = {"choices": choices}
    for key in ("usage", "model", "id"):
        if key in obj:
            chunk[key] = obj[key]
    if "error" in obj:
        chunk["error"] = obj["error"]
    return chunk


def parse_event_data(data: str) -> tuple[list[Any], int]:
    """(payloads, number of unreadable pieces) for the data of one event."""
    stripped = data.strip()
    if not stripped:
        return [], 0
    if stripped == DONE:
        return [DONE], 0
    try:
        return [json.loads(stripped)], 0
    except ValueError:
        pass
    payloads, bad = [], 0
    for line in stripped.split("\n"):
        line = line.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line:
            continue
        if line == DONE:
            payloads.append(DONE)
            continue
        try:
            payloads.append(json.loads(line))
        except ValueError:
            bad += 1
    return payloads, bad


class SSEDecoder:
    def __init__(self) -> None:
        self._buffer = b""
        self._data: list[str] = []
        self._mode: str | None = None  # None until the first byte that is not white space, then "sse" or "json"
        self._json = bytearray()
        self.bad_pieces = 0

    @property
    def mode(self) -> str | None:
        return self._mode

    def feed(self, chunk: bytes) -> list[Any]:
        if not chunk:
            return []
        if self._mode == "json":
            self._json += chunk
            return []
        self._buffer += chunk
        if self._mode is None:
            head = self._buffer.lstrip()
            if head.startswith(_BOM):
                head = head[len(_BOM):].lstrip()
            if not head:
                return []
            if head[:1] in (b"{", b"["):
                self._mode = "json"
                self._json += head
                self._buffer = b""
                return []
            self._mode = "sse"
            self._buffer = head
        return self._drain(final=False)

    def finish(self) -> list[Any]:
        """Payloads still held when the body ends."""
        if self._mode == "json":
            text = bytes(self._json).decode("utf-8", errors="replace").strip()
            self._json = bytearray()
            if not text:
                return []
            try:
                obj = json.loads(text)
            except ValueError as error:
                raise SSEFormatError(f"body is not valid JSON: {text[:120]}") from error
            if isinstance(obj, dict) and ("choices" in obj or "error" in obj):
                return [completion_to_chunk(obj) if "choices" in obj else obj]
            if isinstance(obj, dict):
                return [obj]
            raise SSEFormatError("JSON body is not an object")
        return self._drain(final=True)

    def _drain(self, final: bool) -> list[Any]:
        buffer = self._buffer
        hold = b""
        if not final and buffer.endswith(b"\r"):
            buffer, hold = buffer[:-1], b"\r"  # may be the first half of CRLF
        parts = _NEWLINE.split(buffer)
        lines, rest = (parts, b"") if final else (parts[:-1], parts[-1])
        self._buffer = rest + hold
        out: list[Any] = []
        for raw in lines:
            line = raw.decode("utf-8", errors="replace")
            if not line:
                self._dispatch(out)
                continue
            if line.startswith(":"):
                continue
            name, sep, value = line.partition(":")
            if sep and value.startswith(" "):
                value = value[1:]
            if name == "data":
                self._data.append(value)
            elif not sep and line.lstrip().startswith("{"):
                self._data.append(line)  # a bare JSON line without "data:"
        if final:
            self._dispatch(out)
        return out

    def _dispatch(self, out: list[Any]) -> None:
        if not self._data:
            return
        payloads, bad = parse_event_data("\n".join(self._data))
        self._data = []
        self.bad_pieces += bad
        out.extend(payloads)
