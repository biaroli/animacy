"""Markup in model output: what is never spoken, what is an action, what is speech in a wrapper.

MarkupFilter runs on the streamed text before the line parser and returns, in order, plain text pieces and Blocks:
- hidden blocks are removed with their content: reasoning (<think>, <thinking>, <reasoning>, <analysis>, ...), our
  own notes when the model echoes them (<game>, <reminder>), out-of-character notes (<ooc>, <note>);
- a closing reasoning tag without an opening one (models whose chat template already opened it) becomes
  Block("orphan_close") so the parser can throw away what it is still holding;
- tool calls written as text become Block("tool"): <tool_call>...</tool_call> (Qwen, Hermes), <function=name>...
  </function> (Llama), <action>...</action>, [TOOL_CALLS] [...] (Mistral);
- a code fence becomes Block("fence") and a line that starts a JSON object or array becomes Block("json"); the
  parser decides whether they hold speech, actions or nothing;
- speech wrappers (<speech>, <say>, <line speaker="X">, <response>) keep their content; a speaker attribute becomes
  a "X：" prefix; special tokens (<|im_end|>, <｜end▁of▁sentence｜>) and any other tag markup are dropped.
Tags and fences cut across stream pieces are held back until they can be recognised.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

HIDDEN = frozenset({
    "think", "thinking", "thought", "thoughts", "reasoning", "reason", "analysis", "analyze", "reflection",
    "scratchpad", "plan", "planning", "inner_monologue", "monologue", "internal", "reflect", "game", "reminder",
    "situation", "context", "system", "system-reminder", "system_reminder", "note", "notes", "ooc", "meta",
    "instructions", "rules", "规则", "提醒",
})
CAPTURE = frozenset({
    "tool_call", "tool_calls", "toolcall", "function_call", "function_calls", "functioncall", "tool_use", "tool",
    "tools", "invoke", "action", "actions", "command", "call", "function",
})
SPEECH = frozenset({
    "speech", "say", "says", "dialogue", "dialog", "line", "lines", "reply", "response", "answer", "output", "text",
    "npc", "character", "voice", "speak", "utterance", "message", "content", "final", "result",
})
SPEAKER_ATTRS = ("speaker", "name", "character", "npc", "who", "role", "from", "by")

_TAG = re.compile(r"<(/?)([A-Za-z\u3400-\u9fff][\w\u3400-\u9fff-]*)((?:\s[^<>]*?)?)(/?)>")
_FUNCTION_TAG = re.compile(r"<function=([\w.-]+)\s*>")
_SPECIAL = re.compile(r"<[|｜][^<>]{0,60}?[|｜]>")
_MAYBE_TAG = re.compile(r"<(?:/?[A-Za-z\u3400-\u9fff][\w\u3400-\u9fff-]*(?:\s[^<>]*)?|/|[|｜][^<>]*|function=[\w.-]*)?$")
_ATTR = re.compile(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_MAX_TAG = 200
_MAX_JSON = 8000
_TOOL_MARK = "[TOOL_CALLS]"


@dataclass
class Block:
    kind: str                      # tool, json, fence, orphan_close
    content: str = ""
    name: str = ""                 # tag name, or the function name of <function=name>
    attrs: dict[str, str] = field(default_factory=dict)


def parse_attrs(text: str) -> dict[str, str]:
    out = {}
    for m in _ATTR.finditer(text or ""):
        out[m.group(1).lower()] = next(g for g in m.groups()[1:] if g is not None)
    return out


class MarkupFilter:
    def __init__(self) -> None:
        self._buf = ""
        self._mode = ""            # "", hide, capture, fence, json
        self._tag = ""
        self._name = ""
        self._attrs: dict[str, str] = {}
        self._content: list[str] = []
        self._depth = 0
        self._quote = ""
        self._escaped = False
        self._line_start = True
        self._text: list[str] = []
        self._out: list[Any] = []
        self.hidden_chars = 0      # how much reasoning was removed (for the log)

    def feed(self, text: str) -> list[Any]:
        if text:
            self._buf += text
            self._scan(final=False)
        return self._take()

    def finish(self) -> list[Any]:
        self._scan(final=True)
        if self._mode == "capture":
            self._emit(Block("tool", "".join(self._content), self._name, self._attrs))
        elif self._mode == "fence":
            self._emit(Block("fence", "".join(self._content)))
        elif self._mode == "json":
            self._emit(Block("json", "".join(self._content)))
        self._mode = ""
        rest, self._buf = self._buf, ""
        if rest and not rest.startswith("<"):
            self._text.append(rest)
        return self._take()

    # internals

    def _take(self) -> list[Any]:
        self._flush_text()
        out, self._out = self._out, []
        return out

    def _flush_text(self) -> None:
        if self._text:
            self._out.append("".join(self._text))
            self._text = []

    def _emit(self, block: Block) -> None:
        self._flush_text()
        self._out.append(block)

    def _put(self, text: str) -> None:
        self._text.append(text)
        for ch in text:
            if ch == "\n":
                self._line_start = True
            elif not ch.isspace():
                self._line_start = False

    def _scan(self, final: bool) -> None:
        buf = self._buf
        i = 0
        while i < len(buf):
            if self._mode in ("hide", "capture"):
                i, done = self._until_close(buf, i, final)
                if not done:
                    break
                continue
            if self._mode == "fence":
                j = buf.find("```", i)
                if j < 0:
                    cut = len(buf) if final else max(i, len(buf) - 2)
                    self._content.append(buf[i:cut])
                    i = cut
                    break
                self._content.append(buf[i:j])
                self._emit(Block("fence", "".join(self._content)))
                self._mode = ""
                i = j + 3
                continue
            if self._mode == "json":
                i = self._json_chars(buf, i)
                if self._mode == "json":
                    break
                continue
            ch = buf[i]
            if ch == "<":
                step = self._angle(buf, i, final)
                if step is None:
                    break
                i = step
                continue
            if ch == "`" and buf.startswith("```", i):
                self._mode, self._content = "fence", []
                i += 3
                continue
            if ch == "`" and not final and len(buf) - i < 3 and "```".startswith(buf[i:]):
                break
            if ch == "[" and buf.startswith(_TOOL_MARK, i):
                self._mode, self._content, self._depth, self._quote = "json", [], 0, ""
                i += len(_TOOL_MARK)
                while i < len(buf) and buf[i] in " \t\r\n":
                    i += 1
                continue
            if ch == "[" and not final and len(buf) - i < len(_TOOL_MARK) and _TOOL_MARK.startswith(buf[i:]):
                break
            if ch in "{[" and self._line_start:
                k = i + 1
                while k < len(buf) and buf[k] in " \t\r\n":
                    k += 1
                if k >= len(buf) and not final:
                    break
                nxt = buf[k] if k < len(buf) else ""
                if (ch == "{" and nxt in "\"'}“") or (ch == "[" and nxt in "{\"["):
                    self._mode, self._content, self._depth, self._quote, self._escaped = "json", [], 0, "", False
                    continue
            self._put(ch)
            i += 1
        self._buf = buf[i:]

    def _until_close(self, buf: str, i: int, final: bool) -> tuple[int, bool]:
        close = f"</{self._tag}"
        j = buf.lower().find(close, i)
        if j < 0:
            cut = len(buf) if final else max(i, len(buf) - len(close) - 1)
            self._keep(buf[i:cut])
            return cut, False
        end = buf.find(">", j)
        if end < 0:
            if not final:
                self._keep(buf[i:j])
                return j, False
            end = len(buf) - 1
        self._keep(buf[i:j])
        if self._mode == "capture":
            self._emit(Block("tool", "".join(self._content), self._name, self._attrs))
        self._mode = ""
        return end + 1, True

    def _keep(self, text: str) -> None:
        if self._mode == "capture":
            self._content.append(text)
        else:
            self.hidden_chars += len(text)

    def _json_chars(self, buf: str, i: int) -> int:
        start = i
        while i < len(buf):
            ch = buf[i]
            i += 1
            if self._quote:
                if self._escaped:
                    self._escaped = False
                elif ch == "\\":
                    self._escaped = True
                elif ch == self._quote or (self._quote == "“" and ch == "”"):
                    self._quote = ""
                continue
            if ch in "\"'“":
                self._quote = ch
            elif ch in "{[":
                self._depth += 1
            elif ch in "}]":
                self._depth -= 1
                if self._depth <= 0:
                    self._content.append(buf[start:i])
                    self._emit(Block("json", "".join(self._content)))
                    self._mode = ""
                    self._line_start = False
                    return i
        self._content.append(buf[start:i])
        if sum(len(c) for c in self._content) > _MAX_JSON:  # not JSON after all: give the text back
            self._mode = ""
            self._put("".join(self._content))
            self._content = []
        return i

    def _angle(self, buf: str, i: int, final: bool) -> int | None:
        """Handle '<' at buf[i]. Returns the index to continue from, or None to wait for more text."""
        special = _SPECIAL.match(buf, i)
        if special:
            return special.end()
        function = _FUNCTION_TAG.match(buf, i)
        if function:
            self._mode, self._tag, self._name, self._attrs, self._content = (
                "capture", "function", "function", {"name": function.group(1)}, [])
            return function.end()
        tag = _TAG.match(buf, i)
        if tag:
            self._tag_found(*tag.groups())
            return tag.end()
        rest = buf[i:i + _MAX_TAG]
        if not final and len(buf) - i < _MAX_TAG and _MAYBE_TAG.match(rest):
            return None
        self._put("<")
        return i + 1

    def _tag_found(self, closing: str, name: str, attrs_text: str, self_closing: str) -> None:
        lname = name.lower()
        if lname in HIDDEN:
            if closing:
                self._emit(Block("orphan_close", name=lname))
            elif not self_closing:
                self._mode, self._tag = "hide", lname
            return
        if lname in CAPTURE:
            if closing:
                return
            attrs = parse_attrs(attrs_text)
            if self_closing:
                self._emit(Block("tool", "", lname, attrs))
            else:
                self._mode, self._tag, self._name, self._attrs, self._content = "capture", lname, lname, attrs, []
            return
        if lname == "br":
            self._put("\n")
            return
        if lname in SPEECH:
            if closing:
                self._put("\n")
                return
            attrs = parse_attrs(attrs_text)
            speaker = next((attrs[k] for k in SPEAKER_ATTRS if attrs.get(k)), "")
            if speaker:
                self._put(f"\n{speaker}：")


def strip_markup(text: str) -> tuple[str, list[Block]]:
    """Whole-text version: (visible text, blocks). Text before an orphan closing reasoning tag is dropped."""
    f = MarkupFilter()
    items = f.feed(text or "") + f.finish()
    pieces: list[str] = []
    blocks: list[Block] = []
    for item in items:
        if isinstance(item, Block):
            if item.kind == "orphan_close":
                pieces = []
            else:
                blocks.append(item)
        else:
            pieces.append(item)
    return "".join(pieces), blocks


def extract_tag(text: str, tag: str) -> str | None:
    """Content of the first top-level <tag>...</tag> (any case, attributes allowed). An opening tag that is never
    closed yields everything after it. None when the tag does not occur."""
    if not text:
        return None
    pattern = re.compile(rf"<(/?){re.escape(tag)}(?:\s[^<>]*)?>", re.IGNORECASE)
    depth = 0
    start = None
    for m in pattern.finditer(text):
        if not m.group(1):
            if depth == 0:
                start = m.end()
            depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0 and start is not None:
                inner = text[start:m.start()].strip()
                if inner:
                    return inner
                start = None
    if start is not None:
        inner = text[start:].strip()
        return inner or None
    return None
