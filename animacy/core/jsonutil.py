"""Forgiving JSON parsing for text written by language models (tool arguments, JSON replies, keyword actions).

Models break JSON in a handful of ways. Each step below fixes one of them, and the first step that yields a value
wins:
1. plain json.loads (control characters inside strings allowed);
2. the first complete value found by a bracket scan that respects strings, so prose before or after is ignored;
3. repair_json(): single quotes, unescaped inner quotes, raw line breaks in strings, comments, bare keys and
   words, Python literals (True, None), trailing commas, missing closing brackets (a truncated stream);
4. a value that is itself a JSON string ("{\\"a\\": 1}") is decoded once more.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterator

_FENCE_OPEN = re.compile(r"^\s*```[\w-]*[ \t]*\n?")
_FENCE_CLOSE = re.compile(r"\n?```\s*$")
_BARE_WORD = re.compile(r"(?:[^\W\d]|\$)[\w$.-]*")
_LITERALS = {"true": "true", "false": "false", "null": "null", "none": "null", "undefined": "null", "nan": "null"}
_CLOSERS = {"{": "}", "[": "]"}


def strip_fence(text: str) -> str:
    text = text.strip().lstrip("\ufeff")
    if text.startswith("```"):
        text = _FENCE_CLOSE.sub("", _FENCE_OPEN.sub("", text, count=1))
    return text.strip()


def _loads(text: str) -> tuple[bool, Any]:
    try:
        return True, json.loads(text, strict=False)
    except ValueError:
        return False, None


def lenient_loads(text: Any, default: Any = None) -> Any:
    """Parse JSON written by a model. Returns `default` when nothing usable is found."""
    if text is None:
        return default
    if not isinstance(text, str):
        return text
    raw = strip_fence(text)
    if not raw:
        return default
    ok, value = _loads(raw)
    if not ok:
        start = _first_bracket(raw)
        if start < 0:
            return default
        end = scan_value(raw, start)
        if end > 0:
            ok, value = _loads(raw[start:end])
            if not ok:
                ok, value = _loads(repair_json(raw[start:end]))
        if not ok:
            ok, value = _loads(repair_json(raw[start:]))
        if not ok:
            return default
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        inner = lenient_loads(value, default=None)
        if inner is not None:
            return inner
    return value


def _first_bracket(text: str) -> int:
    found = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    return min(found) if found else -1


def scan_value(text: str, start: int) -> int:
    """Index just past the bracketed value that opens at `start`, or -1 when it never closes. Quotes inside strings,
    escapes and both quote styles are respected."""
    depth = 0
    quote = ""
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def iter_json_values(text: str) -> Iterator[Any]:
    """Every JSON object or array in `text`, in order, each parsed leniently. Prose between them is skipped."""
    pos = 0
    text = text or ""
    while True:
        start = _first_bracket(text[pos:])
        if start < 0:
            return
        start += pos
        end = scan_value(text, start)
        chunk = text[start:] if end < 0 else text[start:end]
        value = lenient_loads(chunk, default=None)
        if value is not None:
            yield value
        if end < 0:
            return
        pos = end


def _string_closes(text: str, i: int) -> bool:
    """A quote at text[i] ends the string when what follows it is structure (, : } ] or the end)."""
    j = i + 1
    while j < len(text) and text[j] in " \t\r\n":
        j += 1
    return j >= len(text) or text[j] in ",:}]：，"


def repair_json(text: str) -> str:
    """Rewrite almost-JSON into JSON. Only structure is changed; the text inside strings is kept."""
    out: list[str] = []
    stack: list[str] = []
    i, n = 0, len(text)

    def drop_trailing_comma() -> None:
        while out and out[-1].strip() == "":
            out.pop()
        if out and out[-1] == ",":
            out.pop()

    while i < n:
        ch = text[i]
        if ch in "\"'“”":
            quote = '"' if ch in "“”" else ch
            closing = ("”", '"') if ch == "“" else (quote,)
            j = i + 1
            buf: list[str] = []
            while j < n:
                c = text[j]
                if c == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    buf.append("'" if (quote == "'" and nxt == "'") else c + nxt)
                    j += 2
                    continue
                if c in closing and _string_closes(text, j):
                    break
                if c == '"':
                    buf.append('\\"')
                elif c == "\n":
                    buf.append("\\n")
                elif c == "\r":
                    pass
                elif c == "\t":
                    buf.append("\\t")
                else:
                    buf.append(c)
                j += 1
            out.append('"' + "".join(buf) + '"')
            i = j + 1
            continue
        if ch == "/" and text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if ch == "/" and text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        if ch == "#" and (not out or "".join(out).rstrip()[-1:] in ",{[" or out[-1] == "\n"):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if ch in "{[":
            stack.append(_CLOSERS[ch])
            out.append(ch)
            i += 1
            continue
        if ch in "}]":
            drop_trailing_comma()
            if ch in stack:
                while stack and stack[-1] != ch:
                    out.append(stack.pop())
                if stack:
                    out.append(stack.pop())
            i += 1
            continue
        match = _BARE_WORD.match(text, i)
        if match:
            word = match.group(0)
            j = match.end()
            while j < n and text[j] in " \t":
                j += 1
            if j < n and text[j] in ":：":
                out.append(json.dumps(word, ensure_ascii=False))
                out.append(":")
                i = j + 1
                continue
            literal = _LITERALS.get(word.lower())
            out.append(literal if literal else json.dumps(word, ensure_ascii=False))
            i = match.end()
            continue
        if ch == "：":
            out.append(":")
        elif ch == "，":
            out.append(",")
        else:
            out.append(ch)
        i += 1
    while out and out[-1].strip() in ("", ","):
        out.pop()
    if out and out[-1] == ":":
        out.append("null")
    out.extend(reversed(stack))
    return "".join(out)
