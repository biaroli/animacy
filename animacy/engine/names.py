"""Misheard names in speech recognition output, fixed before the text reaches the model or the memory.

Ported from Parley's names.py and made data-driven: the table comes from the setting `stt_name_fixes`
({"heard": "meant"}). Entries of three or more characters (or Latin words) are replaced anywhere in the sentence;
two-character entries such as 小胖 -> 小帕 only where a name is used to address someone: at the start of the
sentence or after punctuation, and followed by punctuation or a word that usually follows a name ("小胖你背得动吗",
"小派快点跟上"), so an ordinary word like 小胖子 stays as it is.
"""
from __future__ import annotations

import re

_PUNCT = r"，。！？、,.!?；;：:\s…~～\"'“”‘’（）()"
_FOLLOWERS = "你您我咱快帮跟来过去看听别不要能会在是的呀啊呢吧啦哦嘛嗯也都还就给陪们"


class NameFixer:
    def __init__(self, table: dict[str, str] | None = None):
        self._anywhere: list[tuple[str, str]] = []
        self._address: list[tuple[re.Pattern, str, str]] = []
        for heard, meant in sorted((table or {}).items(), key=lambda kv: -len(kv[0])):
            heard, meant = str(heard).strip(), str(meant).strip()
            if not heard or not meant or heard == meant:
                continue
            if len(heard) >= 3 or re.fullmatch(r"[A-Za-z][A-Za-z' -]+", heard):
                self._anywhere.append((heard, meant))
            else:
                pattern = re.compile(rf"(?:^|(?<=[{_PUNCT}])){re.escape(heard)}(?=$|[{_PUNCT}]|[{_FOLLOWERS}])")
                self._address.append((pattern, heard, meant))

    def fix(self, text: str) -> tuple[str, list[str]]:
        """(fixed text, ["小胖→小帕", ...])."""
        if not text:
            return text, []
        changes: list[str] = []
        for heard, meant in self._anywhere:
            if heard in text:
                text = text.replace(heard, meant)
                changes.append(f"{heard}→{meant}")
        for pattern, heard, meant in self._address:
            text, count = pattern.subn(meant, text)
            if count:
                changes.append(f"{heard}→{meant}")
        return text, changes
