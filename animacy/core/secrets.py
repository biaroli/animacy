"""API keys and other secrets.

A secret setting holds one of:
  ""              no key; requests go out without an auth header (local servers, keyless proxies)
  "file:<path>"   the first non-empty line of that file (relative paths are resolved against the data folder)
  "env:<NAME>"    the value of an environment variable
  "ini:<path>#<section>.<option>"  a value or file:/env: reference in an existing INI file
  anything else   the key itself

Models on other services (`model@URL` entries of the model chain) take their key from `secret_keys.json` in the data
folder: {"https://host/v1": "key or file:/env: reference"}. Every resolved value is remembered so `redact()` can
mask it in logs and error messages.
"""
from __future__ import annotations

import os
import re
import threading
from configparser import ConfigParser, Error as ConfigError
from pathlib import Path
from typing import Any

from animacy.core.files import read_json

_known: set[str] = set()
_known_lock = threading.Lock()
_AUTH_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._\-~+/=]{6,})"),
    re.compile(r"(?i)((?:xi-api-key|x-api-key|api[_-]?key|authorization)[\"']?\s*[:=]\s*[\"']?)([^\s\"',}]{6,})"),
    re.compile(r"\b(sk-)([A-Za-z0-9_\-]{12,})"),
)


def remember(value: str | None) -> None:
    """Mask `value` in every later `redact()` call."""
    if value and len(value) >= 4:
        with _known_lock:
            _known.add(value)


def describe_source(spec: str | None) -> str | None:
    """Where a secret comes from, safe to show in a UI."""
    spec = (spec or "").strip()
    if not spec:
        return None
    if spec.startswith("file:"):
        return "file"
    if spec.startswith("env:"):
        return "env"
    if spec.startswith("ini:"):
        return "ini"
    return "literal"


def _reference_path(value: str, base_dir: str | os.PathLike | None) -> Path:
    path = Path(value.strip().strip('"\''))
    return Path(base_dir) / path if not path.is_absolute() and base_dir is not None else path


def resolve(spec: str | None, base_dir: str | os.PathLike | None = None) -> str | None:
    """The secret value for `spec`, or None when there is none. Never raises for a missing file or variable."""
    spec = (spec or "").strip()
    if not spec:
        return None
    if spec.startswith("file:"):
        try:
            text = _reference_path(spec[5:], base_dir).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            return None
        value = next((line.strip() for line in text.splitlines() if line.strip()), None)
    elif spec.startswith("env:"):
        value = (os.environ.get(spec[4:].strip()) or "").strip() or None
    elif spec.startswith("ini:"):
        filename, _, field = spec[4:].rpartition("#")
        section, _, option = field.partition(".")
        if not (filename and section and option):
            return None
        try:
            path = _reference_path(filename, base_dir)
            with path.open(encoding="utf-8-sig") as source:
                ini = ConfigParser(interpolation=None, strict=False)
                ini.read_file(source)
                value = (ini.get(section, option, fallback="") or "").strip() or None
        except (OSError, ConfigError, UnicodeError, ValueError):
            return None
        kind, separator, reference = (value or "").partition(":")
        if separator and kind.lower() in ("file", "env"):
            return resolve(f"{kind.lower()}:{reference}", path.parent)
    else:
        value = spec
    remember(value)
    return value


def _norm_url(url: str) -> str:
    return url.strip().rstrip("/").lower()


class KeyStore:
    """Keys per service URL, read from `<data_dir>/secret_keys.json` (re-read when the file changes)."""

    def __init__(self, data_dir: str | os.PathLike | None):
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.path = self.data_dir / "secret_keys.json" if self.data_dir is not None else None
        self._mtime: float | None = None
        self._keys: dict[str, str] = {}
        self._extra: dict[str, str] = {}

    def set(self, url: str, spec: str) -> None:
        """Add a key in memory (tests, or keys passed on the command line)."""
        self._extra[_norm_url(url)] = spec

    def _reload(self) -> None:
        if self.path is None:
            return
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            self._keys, self._mtime = {}, None
            return
        if mtime == self._mtime:
            return
        try:
            raw: Any = read_json(self.path, default={})
        except (OSError, ValueError):
            raw = {}
        self._keys = {_norm_url(k): str(v) for k, v in (raw or {}).items() if isinstance(k, str) and v is not None}
        self._mtime = mtime

    def key_for(self, url: str) -> str | None:
        self._reload()
        norm = _norm_url(url)
        spec = self._extra.get(norm, self._keys.get(norm))
        return resolve(spec, self.data_dir)

    def has_key_for(self, url: str) -> bool:
        self._reload()
        return _norm_url(url) in self._extra or _norm_url(url) in self._keys


def redact(text: str) -> str:
    """`text` with every known secret and anything shaped like an auth header masked."""
    if not text:
        return text
    with _known_lock:
        known = sorted(_known, key=len, reverse=True)
    for value in known:
        if value in text:
            text = text.replace(value, mask(value))
    for pattern in _AUTH_PATTERNS:
        text = pattern.sub(lambda m: m.group(1) + "***", text)
    return text


def mask(value: str) -> str:
    return "***"
