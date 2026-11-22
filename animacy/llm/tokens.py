"""Token counts for budgeting prompts.

tiktoken (cl100k_base) is used only when it is installed and its encoding file is already in its cache: loading it
otherwise means a download, which can hang without internet. The fallback counts each CJK character as one token
and other text as one token per four characters, which is close enough for keeping a prompt under a budget.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
from functools import lru_cache
from typing import Any

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef\u3000-\u303f]")
_BLOB = "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"


def _tiktoken_cached() -> bool:
    cache_dir = (os.environ.get("TIKTOKEN_CACHE_DIR") or os.environ.get("DATA_GYM_CACHE_DIR")
                 or os.path.join(tempfile.gettempdir(), "data-gym-cache"))
    return os.path.isfile(os.path.join(cache_dir, hashlib.sha1(_BLOB.encode()).hexdigest()))


@lru_cache(maxsize=1)
def _encoder() -> Any:
    if os.environ.get("ANIMACY_NO_TIKTOKEN") or not _tiktoken_cached():
        return None
    try:
        import tiktoken  # type: ignore
        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def estimate(text: str) -> int:
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    return cjk + math.ceil((len(text) - cjk) / 4)


def count_tokens(text: str) -> int:
    if not text:
        return 0
    encoder = _encoder()
    if encoder is not None:
        try:
            return len(encoder.encode(text, disallowed_special=()))
        except Exception:
            pass
    return estimate(text)


def message_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def count_messages(messages: list[dict]) -> int:
    """Tokens of a message list, with a few tokens of overhead per message and 85 per image."""
    total = 0
    for message in messages:
        total += 4 + count_tokens(message_text(message))
        content = message.get("content")
        if isinstance(content, list):
            total += 85 * sum(1 for p in content if isinstance(p, dict) and p.get("type") == "image_url")
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            total += count_tokens(function.get("name", "")) + count_tokens(function.get("arguments", ""))
    return total + 2
