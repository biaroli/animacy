"""Turns the model's streamed text into lines to speak and actions to run, whatever format the model chose.

Stages, all fed piece by piece as the stream arrives:
1. MarkupFilter (engine/markup.py) removes reasoning, echoed notes, special tokens and tag markup, and hands over
   tool calls, code fences and JSON as blocks.
2. The segmenter cuts plain text into segments: at 。！？；… ! ? ; and line breaks (closing quotes and brackets stay
   with the line; an English period ends a line only before white space, so 3.5 and Mr. Smith stay whole), at a
   comma when a line gets long, and at the first comma of the reply once it holds `first_clause_chars` (the first
   clip is short, so the first audio comes sooner). Text in *...*, (...), （...） or [...] is narration.
3. Each segment is read for:
   - speaker labels in every common form: 小帕：, **小帕**：, 【小帕】, [小帕], 小帕（笑）：, 小帕说：, 小帕笑着说道：,
     Lydia says:, a speaker attribute on a tag, a speaker field in JSON. The player's name stops the reply (the
     model started writing the player's lines); a label naming someone who is not in the conversation stops it too;
   - label lines: 思考：/Thought: hide the paragraph, 回答：/Response: are dropped and the text kept, 动作：/Action:
     are narration;
   - novel-style dialogue: 小帕笑了笑，说道：“来了。” or “来了，”她说。 Only the quoted words are spoken and the
     speaker comes from the attribution;
   - tool calls written as text: JSON objects, name(arguments), [TOOL_CALLS], <tool_call>, for known actions only;
   - keyword actions (跟随：) when the endpoint has no tool support.
4. Spoken lines lose Markdown, emoji and wrapping quotes. A line with an out-of-character phrase stops the reply;
   reasoning or tool talk, blocked terms and lines already said in this conversation are dropped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from animacy.core.jsonutil import lenient_loads, strip_fence
from animacy.engine.characters import Character, Roster
from animacy.engine.markup import Block, MarkupFilter

END_CHARS = set("。！？；…!?;")
CLOSERS = set("」』”’\"）)】]》〉")
QUOTES = {"“": "”", "「": "」", "『": "』", '"': '"'}
NARRATION_OPEN = {"*": "*", "(": ")", "（": "）", "[": "]"}
COMMAS = set("，,、")
_ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "st", "jr", "sr", "vs", "etc", "mt", "prof", "no"}
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F000-\U0001F02F\U00002600-\U000026FF\uFE0F]")
_MARKDOWN = re.compile(r"(\*\*|__|`+|^#+\s*|^\s*[-*•>]\s+|^\s*\d+[.)、]\s+)", re.MULTILINE)
_LINE_MARK = re.compile(r"^\s*(?:#{1,6}\s+|[-•>]\s+|\d{1,2}[.)、]\s+)")
_LETTERS = re.compile(r"[\w\u3400-\u9fff]")
_LATIN_NAME = re.compile(r"[A-Z][\w'-]*(?: [A-Z][\w'-]*){0,2}")
_CJK_LABEL = re.compile(r"[\u3400-\u9fff·]{2,8}")
# reasoning or tool talk the model sometimes writes into the spoken text (seen in the user's logs)
_LEAK = re.compile(r"`|mantella_|\btool[_ ]?call|\bfunction[_ ]?call|^\s*thought\b|^\s*(?:思考|分析|推理)[:：]"
                   r"|在动作上|我应该(?:使用|调用|执行)|(?:调用|使用)(?:工具|函数)|根据(?:规则|要求|设定|提示)"
                   r"|玩家(?:问|说|想|在问|要求|让我)|用户|我(?:需要|应该|得)(?:回答|回复|回应|扮演)|语音识别|系统提示"
                   r"|\bthe (?:player|user) (?:asks|said|wants)|\bI (?:need|should) (?:to )?(?:respond|reply|call|use)\b",
                   re.IGNORECASE)
_NORMALIZE = re.compile(r"[\s，。！？、,.!?;；:：~～…\"'“”‘’（）()「」『』\-]+")

ZH_VERBS = ("说道|问道|答道|喊道|叫道|笑道|叹道|骂道|嚷道|低声道|轻声道|冷声道|开口道|回答道|说|道|问|答|回答|喊|嚷|"
            "嘟囔|嘀咕|开口")
EN_VERBS = ("says|said|asks|asked|replies|replied|answers|answered|whispers|whispered|shouts|shouted|mutters|"
            "muttered|adds|added|calls|called|growls|growled|laughs|laughed|sighs|sighed|snaps|snapped")
_PRONOUNS = "他们|她们|他|她|它|he|she|they"
_DAO_VERB = re.compile(r"(?:说道|问道|答道|喊道|叫道|笑道|叹道|骂道|嚷道|低声道|轻声道|冷声道|开口道|回答道)$")
_HIDDEN_LABELS = {"思考", "分析", "推理", "计划", "想法", "内心", "心理", "心理活动", "内心独白", "备注", "注", "说明",
                  "理由", "思路", "思考过程", "thought", "thoughts", "thinking", "reasoning", "analysis", "plan",
                  "note", "notes", "inner thoughts", "internal", "explanation"}
_KEEP_LABELS = {"回答", "回复", "台词", "对白", "发言", "输出", "最终回答", "回应", "response", "answer", "reply",
                "dialogue", "dialog", "output", "speech", "say", "line", "final answer", "npc"}
_NARRATION_LABELS = {"动作", "神态", "表情", "旁白", "描写", "场景", "action", "actions", "narration", "narrator",
                     "emote", "gesture", "stage direction"}
_NOT_A_NAME = {"听着", "记住", "注意", "问题是", "总之", "还有", "另外", "对了", "告诉你", "我说", "你听", "所以", "但是",
               "不过", "首先", "其次", "最后", "结论", "比如", "例如", "好消息", "坏消息", "重点", "真相", "答案", "原因",
               "结果", "规矩", "条件", "我的意思是", "简单说", "说白了", "换句话说", "你记好", "听好"}
_NAME_ENDINGS = set("着吧吗呢了啊呀哦嘛的是说道过么呗得")

SPEECH_KEYS = ("text", "speech", "say", "says", "line", "lines", "dialogue", "dialog", "content", "message", "reply",
               "response", "answer", "utterance", "output", "words", "spoken", "voice_line", "台词", "说", "内容",
               "回答", "回复")
SPEAKER_KEYS = ("speaker", "character", "npc", "who", "role", "from", "by", "name", "说话人", "角色", "名字")
NAME_KEYS = ("name", "tool", "tool_name", "function", "function_name", "action", "action_name", "identifier",
             "command", "动作")
ARG_KEYS = ("arguments", "args", "parameters", "params", "input", "kwargs", "参数")
_CALL_ARG = re.compile(r"""([\w\u3400-\u9fff]+)\s*[=:：]\s*("[^"]*"|'[^']*'|\[[^\]]*\]|[^,，)]+)""")


def normalize(text: str) -> str:
    return _NORMALIZE.sub("", text or "").lower()


def visible_length(text: str) -> int:
    return len(_LETTERS.findall(text))


def strip_quotes(text: str) -> str:
    """Remove quotes that wrap the line or are left over from a quote split across lines."""
    text = text.strip()
    for _ in range(2):
        if len(text) >= 2 and text[0] in QUOTES and text[-1] == QUOTES[text[0]] and \
                text[0] not in text[1:-1] and QUOTES[text[0]] not in text[1:-1]:
            text = text[1:-1].strip()
    if text and text[0] in QUOTES and QUOTES[text[0]] not in text[1:]:
        text = text[1:].strip()
    if text and text[-1] in "”」』\"" and not any(o in text[:-1] for o, c in QUOTES.items() if c == text[-1]):
        text = text[:-1].strip()
    return text


def clean_line(text: str) -> str:
    text = _EMOJI.sub("", text)
    text = _MARKDOWN.sub("", text)
    text = text.replace("*", "")
    text = re.sub(r"\s+", " ", text).strip().lstrip(":：").strip()
    text = strip_quotes(text).strip("'‘’").strip()
    return text


def _alternation(names: Iterable[str]) -> str:
    unique = sorted({n for n in names if n}, key=len, reverse=True)
    return "|".join(re.escape(n) for n in unique) or r"(?!x)x"


def call_arguments(text: str) -> dict:
    """Arguments of a call written as text: JSON ({...}) or key=value pairs."""
    text = (text or "").strip()
    if not text:
        return {}
    value = lenient_loads(text if text.startswith("{") else "{" + text + "}", default=None)
    if isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for key, raw in _CALL_ARG.findall(text):
        parsed = lenient_loads(raw, default=None)
        out[key] = parsed if parsed is not None else raw.strip().strip("\"'")
    if not out and text:
        out["source"] = [t.strip().strip("\"'") for t in re.split(r"[,，、]", text) if t.strip()]
    return out


@dataclass
class SentenceEvent:
    speaker: Character
    text: str
    is_narration: bool = False


@dataclass
class ActionKeyword:
    identifier: str
    speaker: Character | None
    arguments: dict[str, Any] = field(default_factory=dict)
    origin: str = "keyword"   # keyword, text_call, json, tag


def json_parts(value: Any, is_action: Callable[[str], bool], is_speaker: Callable[[str], bool],
               speaker: str | None = None) -> list[tuple]:
    """Speech and actions inside a JSON reply, in order: ("line", speaker or None, text) and
    ("action", name, arguments, speaker or None)."""
    out: list[tuple] = []
    if isinstance(value, str):
        if value.strip():
            out.append(("line", speaker, value))
        return out
    if isinstance(value, list):
        for item in value:
            out += json_parts(item, is_action, is_speaker, speaker)
        return out
    if not isinstance(value, dict):
        return out
    lowered = {str(k).strip().lower(): v for k, v in value.items()}
    used: set[str] = set()
    for key in SPEAKER_KEYS:
        found = lowered.get(key)
        if isinstance(found, str) and is_speaker(found) and not is_action(found):
            speaker = found
            used.add(key)
            break
    for key in NAME_KEYS:
        found = lowered.get(key)
        if isinstance(found, dict):
            used.add(key)
            out += json_parts(found, is_action, is_speaker, speaker)
            break
        if isinstance(found, str) and is_action(found):
            args: Any = next((lowered[a] for a in ARG_KEYS if a in lowered), None)
            if isinstance(args, str):
                args = lenient_loads(args, default={})
            if not isinstance(args, dict):
                skip = set(NAME_KEYS) | set(SPEECH_KEYS) | {"type", "id"}
                args = {k: v for k, v in value.items() if str(k).lower() not in skip and str(k).lower() not in used}
            out.append(("action", found, args, speaker))
            used.add(key)
            used.update(ARG_KEYS)
            break
    for key in SPEECH_KEYS:
        if key in used or key not in lowered:
            continue
        found = lowered[key]
        used.add(key)
        if isinstance(found, (str, list, dict)):
            out += json_parts(found, is_action, is_speaker, speaker)
    for key, found in value.items():
        lkey = str(key).strip().lower()
        if lkey in used or lkey in ("type", "id", "index"):
            continue
        if isinstance(found, str) and is_speaker(str(key)):
            out.append(("line", str(key), found))
        elif isinstance(found, str) and lkey in ("emote", "gesture", "actions") and is_action(found):
            out.append(("action", found, {}, speaker))
        elif isinstance(found, (list, dict)):
            out += json_parts(found, is_action, is_speaker, speaker)
    return out


class ResponseParser:
    def __init__(self, roster: Roster, *, narration_mode: str = "skip", min_chars: int = 3, max_chars: int = 120,
                 max_sentences: int = 6, refusal_phrases: list[str] | None = None,
                 action_keywords: dict[str, str] | None = None, multi_npc: bool | None = None,
                 recent_lines: set[str] | None = None, blocked_terms: list[str] | None = None,
                 action_names: dict[str, str] | None = None, other_names: Iterable[str] = (),
                 first_clause_chars: int = 0):
        self.roster = roster
        self.narration_mode = narration_mode
        self.min_chars = max(0, min_chars)
        self.max_chars = max(10, max_chars)
        self.max_sentences = max(1, max_sentences)
        self.first_clause_chars = max(0, first_clause_chars)
        self.refusals = [p.lower() for p in (refusal_phrases or []) if p]
        self.action_keywords = {k.strip().lower(): v for k, v in (action_keywords or {}).items() if k.strip()}
        self.action_names = {k.strip().lower(): v for k, v in (action_names or {}).items() if k.strip()}
        self.multi_npc = roster.multiple_npcs if multi_npc is None else multi_npc
        self.recent = set(recent_lines or ())
        self.blocked_terms = [t.lower() for t in (blocked_terms or []) if t and len(t) >= 4]
        self.dropped: list[tuple[str, str]] = []  # (reason, text)
        self.discarded_names: list[str] = []
        self.stopped = False
        self.stop_reason = ""
        self.sentences = 0
        self.speaker: Character | None = roster.default_speaker()
        self._variants = [(v.lower(), c) for v, c in roster.speaker_variants()]
        names = _alternation(v for v, _ in roster.speaker_variants())
        self._other = {n.strip().lower() for n in other_names if n and n.strip()}
        self._label_re = re.compile(
            r"^\s*(?:\*\*|__)?\s*[\[【「<]?\s*(?P<name>%s)\s*[\]】」>]?\s*(?:\*\*|__)?"
            r"(?P<mid>(?![，,、])[^。！？!?：:“”「」\"\n]{0,12}?)"
            r"\s*(?P<verb>%s|%s)?\s*(?:\*\*|__)?\s*[:：]\s*(?:\*\*|__)?\s*" % (names, ZH_VERBS, EN_VERBS),
            re.IGNORECASE)
        self._bracket_re = re.compile(r"^\s*[【「]\s*(?P<name>%s)\s*[】」]\s*[:：]?\s*" % names, re.IGNORECASE)
        self._switch_re = re.compile(r"(?<=[。！？!?；;…，,\s])(?P<name>%s)\s*[:：]" % names, re.IGNORECASE)
        self._attr_before = re.compile(
            r"^(?P<who>%s|%s)?(?P<mid>[^“”「」『』\"]{0,24}?)(?P<verb>%s|%s)?\s*[：:，,]\s*$"
            % (names, _PRONOUNS, ZH_VERBS, EN_VERBS), re.IGNORECASE)
        self._attr_after = re.compile(
            r"^\s*[，,]?\s*(?:(?P<who>%s|%s)\s*[^“”「」『』\"。！？.!?]{0,10}?(?P<verb>%s|%s)"
            r"|(?P<verb2>%s)\s+(?P<who2>%s|%s))[^“”「」『』\"]{0,12}?$"
            % (names, _PRONOUNS, ZH_VERBS, EN_VERBS, EN_VERBS, names, _PRONOUNS), re.IGNORECASE)
        self._narration_start = re.compile(r"^(?P<who>%s|%s)(?![，,、！!？?：:。.\s]*$)(?![，,、！!？?：:])"
                                           % (names, _PRONOUNS), re.IGNORECASE)
        calls = _alternation(list(self.action_names) + list(self.action_keywords))
        self._call_re = re.compile(r"^\W*(?P<name>%s)\s*[(（](?P<args>.*)[)）]\W*$" % calls, re.IGNORECASE)
        self._markup = MarkupFilter()
        # segmenter state
        self._speech = ""
        self._narration = ""
        self._closer: str | None = None
        self._quote = ""
        self._seg_quote = ""
        self._pending_end = False
        self._pending_dot = False
        self._pending_star = False
        self._call_depth = 0
        self._line_start = True
        self._seg_line_start = True
        self._blank = False
        self._deferred_narration: list[str] = []
        # reading state
        self._held: SentenceEvent | None = None
        self._attr_wait: SentenceEvent | None = None
        self._novel = False
        self._hidden_label = False
        self._narration_line = False
        self._suspect = False
        self._suspect_held: list[SentenceEvent] = []
        self._out: list[Any] = []

    # ---- public ----

    def feed(self, text: str) -> list[Any]:
        if self.stopped or not text:
            return self._take()
        for item in self._markup.feed(text):
            if self.stopped:
                break
            self._item(item)
        return self._take()

    @property
    def has_plain_sentence_boundary(self) -> bool:
        if (self.stopped or self._quote or self._closer is not None or self._call_depth or self._pending_star
                or self._suspect or self._attr_wait is not None or self._speech.lstrip()[:1] in QUOTES):
            return False
        if self._pending_end:
            return True
        return bool(self._pending_dot and self._speech[-2:-1].isalpha() and not self._is_abbreviation())

    def flush_sentence_boundary(self) -> list[Any]:
        """Release an unambiguous sentence during a pause without closing the model stream."""
        if self.has_plain_sentence_boundary:
            self._end_segment()
        return self._take()

    def finish(self) -> list[Any]:
        if not self.stopped:
            for item in self._markup.finish():
                if self.stopped:
                    break
                self._item(item)
        if not self.stopped:
            self._pending_star = False
            if self._closer is not None:
                self._close_narration(final=True)
            self._end_segment()
            self._release_attr_wait()
            if self._suspect:
                self._suspect = False
                held, self._suspect_held = self._suspect_held, []
                for event in held:
                    self._emit(event)
        self._flush_held()
        return self._take()

    @property
    def emitted(self) -> int:
        return self.sentences

    # ---- markup items and blocks ----

    def _take(self) -> list[Any]:
        out, self._out = self._out, []
        return out

    def _stop(self, reason: str) -> None:
        self.stopped = True
        self.stop_reason = reason
        self._speech = ""

    def _item(self, item: Any) -> None:
        if isinstance(item, Block):
            self._block(item)
        else:
            self._chars(item)

    def _is_action(self, name: str) -> bool:
        return str(name or "").strip().lower() in self.action_names

    def _is_speaker(self, name: str) -> bool:
        return self._find(name) is not None

    def _find(self, name: str) -> Character | None:
        lowered = str(name or "").strip().lower()
        if not lowered:
            return None
        return next((c for v, c in self._variants if v == lowered), None)

    def _action(self, name: str, arguments: dict | None, speaker: Character | None, origin: str) -> bool:
        identifier = self.action_names.get(str(name or "").strip().lower())
        if identifier is None:
            return False
        self._end_segment()
        self._out.append(ActionKeyword(identifier, speaker or self.speaker, dict(arguments or {}), origin))
        return True

    def _block(self, block: Block) -> None:
        if block.kind == "orphan_close":
            self._end_segment()
            if self._suspect or not self.sentences:
                self.dropped.append(("reasoning", self._speech))
                self._speech = ""
                self._held = None
                self._attr_wait = None
                self._suspect = False
                self._suspect_held = []
            else:
                self.dropped.append(("reasoning_spoken", block.name))
            return
        if block.kind == "tool" and block.name not in ("action", "actions", "command") and not block.content.strip():
            name = block.attrs.get("name") or block.attrs.get("function") or ""
            self._action(name, {k: v for k, v in block.attrs.items() if k != "name"}, None, "tag")
            return
        if block.kind == "tool" and block.name == "function":
            self._action(block.attrs.get("name", ""), lenient_loads(block.content, default={}) or {}, None, "tag")
            return
        content = strip_fence(block.content) if block.kind == "fence" else block.content.strip()
        if block.kind == "fence" and re.match(r"^[A-Za-z]+\n", content):
            content = content.split("\n", 1)[1]
        if block.kind == "tool" and block.name not in ("action", "actions", "command"):
            named = block.attrs.get("name")
            if named and self._action(named, lenient_loads(content, default={}) or {}, None, "tag"):
                return
        value = lenient_loads(content, default=None)
        if value is None or isinstance(value, (int, float, bool)):
            if self._text_call(content):
                return
            if block.kind == "tool" and block.name in ("action", "actions", "command"):
                if not self._action(content, {}, None, "tag"):
                    self._narration_text(content)
                return
            if block.kind == "json":
                self._chars(content + "\n")
                return
            self.dropped.append((block.kind, content[:80]))
            return
        parts = json_parts(value, self._is_action, self._is_speaker)
        if not parts:
            self.dropped.append((block.kind, content[:80]))
            return
        self._end_segment()
        for part in parts:
            if self.stopped:
                return
            if part[0] == "action":
                _, name, args, who = part
                self._action(name, args if isinstance(args, dict) else {}, self._find(who) if who else None,
                             "json")
            else:
                _, who, text = part
                self._line_break()
                self._chars((f"{who}：" if who else "") + str(text) + "\n")

    def _text_call(self, text: str) -> bool:
        match = self._call_re.match(text.strip())
        if not match:
            return False
        name = match.group("name")
        if name.lower() in self.action_names:
            return self._action(name, call_arguments(match.group("args")), None, "text_call")
        return False

    # ---- segmenter ----

    def _chars(self, text: str) -> None:
        for ch in text:
            if self.stopped:
                return
            self._char(ch)

    def _char(self, ch: str) -> None:
        if self._call_depth:
            self._speech += ch  # inside name(...) of a known action: brackets and quotes are arguments
            if ch in "(（":
                self._call_depth += 1
            elif ch in ")）":
                self._call_depth -= 1
            elif ch in "\r\n":
                self._call_depth = 0
                self._end_segment()
                self._line_break()
            return
        if self._pending_star:
            self._pending_star = False
            if ch == "*":
                return  # "**": Markdown bold, not narration
            self._open_narration("*")
        if self._closer is not None:
            if ch not in "\r\n":
                if ch == self._closer:
                    self._close_narration()
                else:
                    self._narration += ch
                return
            self._close_narration()
        if self._pending_dot:
            self._pending_dot = False
            if (ch.isspace() or ch in CLOSERS) and not self._is_abbreviation():
                self._pending_end = True
        if self._pending_end:
            if ch in END_CHARS or (ch in CLOSERS and (ch != '"' or self._quote == '"')):
                self._speech += ch
                self._track_quote(ch)
                return
            self._end_segment()
        if ch == "*":
            self._pending_star = True
            return
        if ch in "(（" and self.action_names:
            word = re.search(r"([A-Za-z_][\w.]*|[\u3400-\u9fff]{2,6})\s*$", self._speech)
            if word and word.group(1).lower() in self.action_names:
                self._speech += ch
                self._call_depth = 1
                return
        if ch in NARRATION_OPEN:
            self._open_narration(ch)
            return
        if ch in "\r\n":
            self._end_segment()
            self._line_break()
            return
        was_quoted = bool(self._quote)
        self._speech += ch
        if not ch.isspace():
            self._line_start = False
        self._track_quote(ch)
        if was_quoted and not self._quote and self._speech.lstrip()[:1] in QUOTES:
            self._end_segment()  # “来了，”小帕说: the attribution after the quote is read on its own
            return
        if ch in END_CHARS:
            self._pending_end = True
        elif ch == ".":
            self._pending_dot = True
        elif ch in COMMAS and self._comma_cut():
            self._end_segment()

    def _track_quote(self, ch: str) -> None:
        if self._quote:
            if ch == self._quote or (self._quote == "”" and ch == '"'):
                self._quote = ""
        elif ch in QUOTES:
            self._quote = QUOTES[ch]

    def _is_abbreviation(self) -> bool:
        if re.fullmatch(r"\s*\d{1,3}\.", self._speech) and self._seg_line_start:
            return True  # "1. " starts a list item, it does not end a sentence
        words = re.findall(r"[A-Za-z]+\.$", self._speech)
        return bool(words) and words[-1][:-1].lower() in _ABBREVIATIONS

    def _label_free(self, text: str) -> str:
        match = self._label_re.match(text) or self._bracket_re.match(text)
        return text[match.end():] if match else text

    def _comma_cut(self) -> bool:
        body = self._label_free(self._speech)
        length = visible_length(body)
        if length >= self.max_chars:
            return True
        return bool(self.first_clause_chars and not self.sentences and self._held is None
                    and self._attr_wait is None and not self._suspect and not self._novel
                    and length >= self.first_clause_chars and not self._narration_start.match(body.strip()))

    def _open_narration(self, opener: str) -> None:
        self._closer = NARRATION_OPEN[opener]
        self._narration = ""

    def _close_narration(self, final: bool = False) -> None:
        text, self._narration, self._closer = self._narration, "", None
        if final:
            return  # never closed: a cut-off stage direction is not worth saying
        self._narration_piece(text)

    def _narration_piece(self, text: str) -> None:
        inner = clean_line(text).rstrip(":：").strip()
        if not inner:
            return
        who = self._find(inner)
        if who is not None:  # [小帕] or (小帕) used as a speaker label
            self._end_segment()
            self._switch(who)
            return
        lowered = inner.lower()
        if lowered in self.action_keywords:
            self._end_segment()
            self._out.append(ActionKeyword(self.action_keywords[lowered], self.speaker))
            return
        if self._is_action(inner):
            self._action(inner, {}, None, "tag")
            return
        if self._text_call(inner):
            return
        self._narration_text(inner)

    def _narration_text(self, text: str) -> None:
        text = clean_line(text)
        if not text or not _LETTERS.search(text):
            return
        if self.narration_mode == "speak":
            self._speech += text
        elif self.narration_mode == "narrator" and self.speaker is not None:
            if visible_length(self._speech):
                self._deferred_narration.append(text)
            else:
                self._flush_held()
                self._release_attr_wait()
                self._emit(SentenceEvent(self.speaker, text, True))

    def _line_break(self) -> None:
        blank = self._line_start
        self._line_start = True
        self._seg_line_start = True
        self._narration_line = False
        self._release_attr_wait()
        if blank:
            self._hidden_label = False

    def _end_segment(self) -> None:
        self._pending_end = False
        self._pending_dot = False
        raw, self._speech = self._speech, ""
        line_start, start_quote = self._seg_line_start, self._seg_quote
        self._seg_line_start = False
        self._seg_quote = self._quote
        if raw.strip():
            self._segment(raw, line_start, start_quote)
        deferred, self._deferred_narration = self._deferred_narration, []
        for text in deferred:
            if self.stopped or self.speaker is None:
                break
            self._flush_held()
            self._emit(SentenceEvent(self.speaker, text, True))

    # ---- reading a segment ----

    def _segment(self, raw: str, line_start: bool, start_quote: str) -> None:
        if line_start and re.match(r"^\s*#{1,6}\s", raw):
            self.dropped.append(("heading", raw.strip()))  # Markdown headings are never speech
            return
        text = _LINE_MARK.sub("", raw, count=1) if line_start else raw
        text = text.replace("**", "").replace("__", "").strip()
        if not text:
            return
        if self._hidden_label:
            label = self._label_re.match(text)
            if line_start and ((label and self._label_ok(label)) or self._plain_label(text) in _KEEP_LABELS):
                self._hidden_label = False
            else:
                self.dropped.append(("hidden", text))
                return
        if self._attr_wait is not None:
            text = self._attribution_after(text)
            if not text:
                return
        consumed_label = False
        label = self._label_re.match(text)
        if label and self._label_ok(label):
            self._switch(self._find(label.group("name")))
            if label.group("mid").strip():
                self._novel = True  # 小帕笑了笑，说道： is novel-style narration around the words
            text, consumed_label = text[label.end():], True
        else:
            bracket = self._bracket_re.match(text)
            if bracket:
                self._switch(self._find(bracket.group("name")))
                text, consumed_label = text[bracket.end():], True
        if self.stopped:
            return
        rest = self._other_label(text, line_start and not consumed_label)
        if rest is None or self.stopped:
            return
        self._speech_with_switches(rest, "" if consumed_label else start_quote)

    @staticmethod
    def _label_ok(match: re.Match) -> bool:
        return not match.group("mid").strip() or bool(match.group("verb"))

    @staticmethod
    def _plain_label(text: str) -> str:
        match = re.match(r"^\s*([^:：]{1,16})\s*[:：]", text)
        return match.group(1).strip().lower() if match else ""

    def _other_label(self, text: str, line_start: bool) -> str | None:
        """Labels that are not participants. Returns the text to read on, or None when the segment is used up."""
        for _ in range(3):
            match = re.match(r"^\s*(?P<label>[A-Za-z][\w' -]{0,30}?|[^\s:：，,。！？!?“”\"「」【】\[\]()（）]{1,16}?)"
                             r"\s*(?P<colon>[:：])\s*", text)
            if not match:
                return text
            label, colon = match.group("label").strip(), match.group("colon")
            lowered = label.lower()
            rest = text[match.end():]
            if lowered in self.action_keywords:
                self._out.append(ActionKeyword(self.action_keywords[lowered], self.speaker))
                text = rest
                continue
            if lowered in _HIDDEN_LABELS:
                self._hidden_label = True
                self.dropped.append(("hidden", text))
                return None
            if lowered in _KEEP_LABELS:
                text = rest
                continue
            if lowered in _NARRATION_LABELS:
                self._narration_line = True
                if not self._action(rest.strip(), {}, None, "tag"):
                    self._narration_text(rest)
                return None
            if line_start and (lowered in self._other or self._looks_like_name(label, colon)):
                self.discarded_names.append(label)
                self._release_attr_wait()
                self._flush_held()
                self._stop("unknown_speaker")
                return None
            return text
        return text

    def _looks_like_name(self, label: str, colon: str) -> bool:
        if colon == ":" and _LATIN_NAME.fullmatch(label) and len(label) <= 24:
            return True
        if colon == ":" and self.multi_npc and len(label) <= 12 and not re.search(r"[，,。！？]", label):
            return True
        if not self.multi_npc or not _CJK_LABEL.fullmatch(label):
            return False
        return (label not in _NOT_A_NAME and label[-1] not in _NAME_ENDINGS
                and not re.search(r"[我你咱您]", label))

    def _attribution_after(self, text: str) -> str:
        """The segment after a quote-first line: “来了，”小帕说，... Assigns the held quote to the named speaker and
        returns what is left to read."""
        lead_end = min([text.find(q) for q in QUOTES if text.find(q) >= 0] or [len(text)])
        lead = text[:lead_end]
        match = self._attr_after.match(lead.strip()) if _LETTERS.search(lead) else None
        if not match:
            before = self._attr_before.match(lead.strip()) if lead_end < len(text) else None
            if before and before.group("who") and self._find(before.group("who")):
                match = before
        if not match:
            self._release_attr_wait()
            return text
        name = match.groupdict().get("who") or match.groupdict().get("who2")
        who = self._find(name) if name else None
        self._novel = True
        if who is not None and not who.is_player and self._attr_wait is not None:
            self._attr_wait = SentenceEvent(who, self._attr_wait.text)
            if who is not self.speaker:
                self._flush_held()
            self.speaker = who
        self._release_attr_wait()
        return text[lead_end:]

    def _speech_with_switches(self, text: str, start_quote: str) -> None:
        while not self.stopped:
            match = self._switch_re.search(text)
            if not match:
                break
            self._speech_piece(text[:match.start()], start_quote)
            start_quote = ""
            if self.stopped:
                return
            self._switch(self._find(match.group("name")))
            text = text[match.end():]
            rest = self._other_label(text, False)
            if rest is None:
                return
            text = rest
        if not self.stopped:
            self._speech_piece(text, start_quote)

    def _speech_piece(self, text: str, start_quote: str) -> None:
        text = text.strip()
        if not text or not _LETTERS.search(text):
            return
        if self._narration_line:
            self._narration_text(text)
            return
        if self._text_call(text):
            return
        parts = _quote_parts(text, start_quote)
        if any(q and _LETTERS.search(s) for q, s in parts):
            kind, who = self._novel_split(parts)
            if kind == "novel":
                self._novel = True
                if who is not None:
                    self._switch(who)
                for quoted, piece in parts:
                    if self.stopped:
                        return
                    if quoted:
                        self._say(piece)
                    elif _LETTERS.search(piece):
                        self._narration_text(piece)
                return
            if kind == "strip":
                waits = text[-1:] in "”」』\"" and (text[:1] in QUOTES or start_quote) and len(parts) == 1
                self._say("".join(s for q, s in parts if q), wait_attr=waits)
                return
        elif self._novel and self._narration_start.match(text):
            self._narration_text(text)  # 小帕笑了笑。 after novel-style lines
            return
        self._say(text)

    def _novel_split(self, parts: list[tuple[bool, str]]) -> tuple[str, Character | None]:
        """("novel", speaker or None) when the unquoted text is attribution or narration around quoted speech,
        ("strip", None) when the quotes only wrap the line, ("plain", None) for quotes inside ordinary speech."""
        first_quoted, first = parts[0]
        if not first_quoted and _LETTERS.search(first):
            prefix = first.strip()
            match = self._attr_before.match(prefix)
            if match:
                who_text = match.group("who")
                who = self._find(who_text) if who_text else None
                bare = prefix.rstrip("：:，, ")
                if who is not None and not who.is_player:
                    return "novel", who
                verb = (match.group("verb") or "").lower()
                if (who_text and (_DAO_VERB.search(bare) or verb in EN_VERBS.split("|"))) or \
                        (not who_text and _DAO_VERB.search(bare)):
                    return "novel", None
            return ("novel", None) if self._novel else ("plain", None)
        rest = [s for q, s in parts if not q and _LETTERS.search(s)]
        if not rest:
            return "strip", None
        who = None
        for piece in rest:
            match = self._attr_after.match(piece.strip()) or self._attr_before.match(piece.strip())
            if not match:
                return ("novel", who) if self._novel else ("plain", None)
            name = match.groupdict().get("who") or match.groupdict().get("who2")
            found = self._find(name) if name else None
            who = who or (found if found is not None and not found.is_player else None)
        return "novel", who

    # ---- speakers and output ----

    def _switch(self, character: Character | None) -> None:
        if character is None:
            return
        if character.is_player:
            self._release_attr_wait()
            self._flush_held()
            self._stop("player")
            return
        if character is not self.speaker:
            self._release_attr_wait()
            self._flush_held()
        self.speaker = character

    def _say(self, text: str, wait_attr: bool = False) -> None:
        raw = text
        text = clean_line(text)
        if not text or not _LETTERS.search(text) or self.speaker is None:
            return
        lowered = text.lower()
        if any(p in lowered for p in self.refusals):
            self._held = None
            self._attr_wait = None
            self._stop("refusal")
            return
        if _LEAK.search(raw) or any(t in lowered for t in self.blocked_terms):
            self.dropped.append(("leak", text))
            if not self.sentences and self._held is None and _LEAK.search(raw):
                self._suspect = True  # the reply opened with reasoning: hold the rest until it is clear
            return
        key = normalize(text)
        if len(key) >= 4 and key in self.recent:
            self.dropped.append(("repeat", text))
            return
        self.recent.add(key)
        event = SentenceEvent(self.speaker, text)
        if wait_attr:
            self._release_attr_wait()
            self._attr_wait = event
            return
        self._queue(event)

    def _queue(self, event: SentenceEvent) -> None:
        if self._suspect:
            self._suspect_held.append(event)
            return
        if self._held is not None:
            if self._held.speaker is event.speaker:
                event = SentenceEvent(event.speaker, self._joined(self._held.text, event.text))
                self._held = None
            else:
                self._flush_held()
        if visible_length(event.text) < self.min_chars:
            self._held = event
            return
        self._emit(event)

    def _release_attr_wait(self) -> None:
        if self._attr_wait is not None:
            event, self._attr_wait = self._attr_wait, None
            self._queue(event)

    @staticmethod
    def _joined(first: str, second: str) -> str:
        if re.search(r"[A-Za-z0-9.,!?;:]$", first) and re.match(r"[A-Za-z0-9]", second):
            return f"{first} {second}"
        return first + second

    def _flush_held(self) -> None:
        if self._held is not None:
            held, self._held = self._held, None
            if self._suspect:
                self._suspect_held.append(held)
            else:
                self._emit(held)

    def _emit(self, event: SentenceEvent) -> None:
        if self.sentences >= self.max_sentences:
            self._stop("max_sentences")
            return
        self._out.append(event)
        if not event.is_narration:
            self.sentences += 1
            self.roster.last_speaker = event.speaker
            if self.sentences >= self.max_sentences:
                self._stop("max_sentences")


def _quote_parts(text: str, start_quote: str = "") -> list[tuple[bool, str]]:
    """[(quoted, text)] in order. `start_quote` is the closing quote when the text starts inside a quotation."""
    parts: list[tuple[bool, str]] = []
    closer = start_quote
    buf = ""
    for ch in text:
        if closer:
            if ch == closer or (closer == "”" and ch == '"'):
                parts.append((True, buf))
                buf, closer = "", ""
            else:
                buf += ch
        elif ch in QUOTES:
            parts.append((False, buf))
            buf, closer = "", QUOTES[ch]
        else:
            buf += ch
    parts.append((bool(closer), buf))
    return [(q, s) for q, s in parts if s]
