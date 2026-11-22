"""Error types of the LLM layer and the helpers that classify them."""
from __future__ import annotations

import json
import re

_QUOTA_OR_BUSY = re.compile(
    r"\b429\b|\b503\b|usage limit|quota|rate[ _-]?limit|resource[ _-]?exhausted|too many requests|"
    r"high demand|overloaded|service unavailable|throttl|arrearage|insufficient[ _-]?quota|allocation[ _-]?quota|"
    r"free[ _-]?tier|good standing|额度|限额|繁忙|欠费|余额",
    re.IGNORECASE)

_RESETS_IN = re.compile(
    r"resets? in\s+(?:(?P<h>\d+)\s*h(?:ours?|rs?)?)?[\s,，and]*(?:(?P<m>\d+)\s*m(?:inutes?|ins?)?)?[\s,，and]*"
    r"(?:(?P<s>\d+)\s*s(?:econds?|ecs?)?)?", re.IGNORECASE)

KINDS = ("quota_busy", "auth", "bad_request", "server", "network", "timeout", "empty", "format", "gave_up",
         "config", "other")


class LLMError(Exception):
    """A request to a model failed. `kind` is one of KINDS; `status_code` is the HTTP status when there was one."""

    def __init__(self, kind: str, message: str, status: int | None = None, model: str | None = None):
        self.kind = kind if kind in KINDS else "other"
        self.status_code = status
        self.model = model
        self.message = message
        super().__init__(f"{status} {message}" if status else message)


class LLMTimeout(LLMError):
    """A wait ran past its deadline. phase: connect, headers, first_token, idle or total."""

    def __init__(self, phase: str, seconds: float, model: str | None = None):
        self.phase, self.seconds = phase, seconds
        super().__init__("timeout", f"{phase} timeout after {seconds:g} s", model=model)


class NoAnswer(LLMError):
    """The model answered with nothing: no text and no tool call."""

    def __init__(self, model: str | None = None):
        super().__init__("empty", f"{model or 'model'}: empty answer", model=model)


class NoModelAnswered(LLMError):
    """No model of the chain started answering in time; every request was cancelled."""

    def __init__(self, models: list[str], seconds: float):
        self.models, self.seconds = list(models), seconds
        super().__init__("gave_up", f"{len(models)} requests, none started answering {seconds:g} s after the last one")


def is_quota_or_busy(error: BaseException | str) -> bool:
    """True for errors that mean the model will keep failing for a while (quota used up, rate limit, overload)."""
    if isinstance(error, LLMTimeout):
        return False
    text = f"{getattr(error, 'status_code', '') or ''} {error}"
    return _QUOTA_OR_BUSY.search(text) is not None


def quota_reset_seconds(error: BaseException | str) -> float | None:
    """Seconds until the quota is back, from messages like 'usage limit ... (resets in 6 hours, 48 minutes)'."""
    match = _RESETS_IN.search(str(error))
    if not match or not any(match.group(k) for k in ("h", "m", "s")):
        return None
    hours, minutes, seconds = (int(match.group(k) or 0) for k in ("h", "m", "s"))
    return float(hours * 3600 + minutes * 60 + seconds)


def short_error(error: BaseException | str, limit: int = 120) -> str:
    text = " ".join(str(error).split()) or type(error).__name__
    return text if len(text) <= limit else text[:limit] + "…"


def classify_status(status: int, message: str = "") -> str:
    if status in (429, 503) or _QUOTA_OR_BUSY.search(message or ""):
        return "quota_busy"
    if status in (401, 403):
        return "auth"
    if status in (400, 404, 405, 409, 413, 415, 422):
        return "bad_request"
    if status >= 500:
        return "server"
    return "other"


def message_from_error_object(obj: object) -> str:
    """The human-readable part of an error object from an OpenAI-style API."""
    if isinstance(obj, dict):
        for key in ("error", "detail", "message", "msg", "errors"):
            if key in obj:
                inner = obj[key]
                if isinstance(inner, (dict, list)):
                    found = message_from_error_object(inner)
                    if found:
                        return found
                elif inner:
                    return str(inner)
        return ""
    if isinstance(obj, list):
        return "; ".join(m for m in (message_from_error_object(o) for o in obj) if m)
    return str(obj) if obj else ""


def message_from_body(text: str, limit: int = 300) -> str:
    try:
        found = message_from_error_object(json.loads(text))
    except ValueError:
        found = ""
    return short_error(found or text or "", limit)
