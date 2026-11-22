"""Typed settings registry.

Every module registers the settings it reads (`register(Setting(...))`) at import time. A `Settings` object holds
the values for one data folder: it loads `settings.json`, coerces each value to its declared type, falls back to the
default (with one warning) when a stored value is invalid, keeps keys it does not know untouched, and saves with an
atomic replace so a crash during the write never leaves a half-written file.
"""
from __future__ import annotations

import copy
import json
import logging
import math
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from animacy.core.files import atomic_write_json, read_json

log = logging.getLogger("animacy.settings")

TYPES = ("str", "int", "float", "bool", "choice", "list", "json", "secret")
GROUPS = ("llm", "tts", "stt", "game", "conversation", "memory", "actions", "vision", "server", "advanced")


@dataclass(frozen=True)
class Setting:
    key: str
    type: str
    default: Any
    group: str
    label_zh: str
    label_en: str
    help_zh: str = ""
    help_en: str = ""
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    advanced: bool = False
    restart_required: bool = False

    def __post_init__(self) -> None:
        if self.type not in TYPES:
            raise ValueError(f"setting {self.key}: unknown type {self.type}")
        if self.group not in GROUPS:
            raise ValueError(f"setting {self.key}: unknown group {self.group}")
        if self.type == "choice" and self.default not in self.choices:
            raise ValueError(f"setting {self.key}: default {self.default!r} is not one of {self.choices}")

    def schema(self) -> dict[str, Any]:
        return {
            "key": self.key, "type": self.type, "default": self.default, "group": self.group,
            "label_zh": self.label_zh, "label_en": self.label_en, "help_zh": self.help_zh, "help_en": self.help_en,
            "min": self.minimum, "max": self.maximum, "choices": list(self.choices),
            "advanced": self.advanced, "restart_required": self.restart_required,
        }


class SettingError(ValueError):
    """A value that cannot be used for a setting. Carries a message in both languages."""

    def __init__(self, key: str, zh: str, en: str):
        self.key, self.zh, self.en = key, zh, en
        super().__init__(f"{key}: {en}")


REGISTRY: dict[str, Setting] = {}
_registry_lock = threading.Lock()


def register(*settings: Setting) -> None:
    """Add settings to the registry. Registering the same definition twice is allowed (module reloads in tests)."""
    with _registry_lock:
        for setting in settings:
            old = REGISTRY.get(setting.key)
            if old is not None and old != setting:
                raise ValueError(f"setting {setting.key} registered twice with different definitions")
            REGISTRY[setting.key] = setting


def definitions(group: str | None = None) -> list[Setting]:
    return [s for s in REGISTRY.values() if group is None or s.group == group]


_TRUE = {"1", "true", "yes", "on", "y", "是", "开"}
_FALSE = {"0", "false", "no", "off", "n", "", "否", "关"}


def coerce(setting: Setting, value: Any) -> Any:
    """`value` converted to the setting's type, or SettingError."""
    kind = setting.type
    try:
        if kind in ("str", "secret"):
            if value is None:
                return ""
            if not isinstance(value, (str, int, float)):
                raise TypeError
            return str(value)
        if kind == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and value in (0, 1):
                return bool(value)
            text = str(value).strip().lower()
            if text in _TRUE:
                return True
            if text in _FALSE:
                return False
            raise ValueError
        if kind in ("int", "float"):
            if isinstance(value, bool):
                raise TypeError
            number = float(str(value).strip()) if isinstance(value, str) else float(value)
            if not math.isfinite(number):
                raise ValueError
            if kind == "int":
                if number != int(number):
                    raise ValueError
                number = int(number)
            if setting.minimum is not None and number < setting.minimum:
                raise SettingError(setting.key, f"不能小于 {setting.minimum:g}", f"must be at least {setting.minimum:g}")
            if setting.maximum is not None and number > setting.maximum:
                raise SettingError(setting.key, f"不能大于 {setting.maximum:g}", f"must be at most {setting.maximum:g}")
            return number
        if kind == "choice":
            text = str(value)
            if text not in setting.choices:
                raise SettingError(setting.key, f"只能是 {'、'.join(setting.choices)} 之一",
                                   f"must be one of {', '.join(setting.choices)}")
            return text
        if kind == "list":
            if value is None:
                return []
            if isinstance(value, str):
                parts = value.replace("，", ",").replace("\n", ",").split(",")
                return [p.strip() for p in parts if p.strip()]
            if isinstance(value, (list, tuple)):
                return [str(v).strip() for v in value if str(v).strip()]
            raise TypeError
        if kind == "json":
            if isinstance(value, str):
                value = json.loads(value) if value.strip() else copy.deepcopy(setting.default)
            if not isinstance(value, type(setting.default)):
                raise TypeError
            return copy.deepcopy(value)
    except SettingError:
        raise
    except (TypeError, ValueError, OverflowError):
        pass
    raise SettingError(setting.key, f"值 {value!r} 的类型不对，需要 {kind}", f"value {value!r} is not a valid {kind}")


Listener = Callable[[dict[str, Any]], None]


class Settings:
    """Values for one data folder. `path` None keeps everything in memory (tests, one-off tools)."""

    def __init__(self, path: str | Path | None = None, values: dict[str, Any] | None = None):
        self.path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        self._values: dict[str, Any] = {}
        self._unknown: dict[str, Any] = {}
        self._listeners: list[Listener] = []
        if self.path is not None:
            self.load()
        if values:
            for key, value in values.items():
                self.set(key, value, save=False)

    # reading

    def get(self, key: str) -> Any:
        setting = REGISTRY.get(key)
        if setting is None:
            raise KeyError(f"unknown setting {key}")
        with self._lock:
            if key in self._values:
                return copy.deepcopy(self._values[key])
        return copy.deepcopy(setting.default)

    __getitem__ = get

    def is_set(self, key: str) -> bool:
        with self._lock:
            return key in self._values

    def as_dict(self) -> dict[str, Any]:
        return {key: self.get(key) for key in REGISTRY}

    # writing

    def set(self, key: str, value: Any, save: bool = True) -> Any:
        return self.update({key: value}, save=save)[key]

    def update(self, changes: dict[str, Any], save: bool = True) -> dict[str, Any]:
        """Apply several changes at once. All are validated first; one bad value rejects the whole update."""
        coerced: dict[str, Any] = {}
        errors: list[SettingError] = []
        for key, value in changes.items():
            setting = REGISTRY.get(key)
            if setting is None:
                errors.append(SettingError(key, "没有这个设置", "unknown setting"))
                continue
            try:
                coerced[key] = coerce(setting, value)
            except SettingError as error:
                errors.append(error)
        if errors:
            raise SettingsUpdateError(errors)
        with self._lock:
            changed = {k: v for k, v in coerced.items() if self._values.get(k, REGISTRY[k].default) != v}
            previous = self._values.copy()
            self._values.update(coerced)
            try:
                if save and self.path is not None:
                    self.save()
            except (OSError, ValueError, TypeError):
                self._values = previous
                raise
        if changed:
            self._notify(changed)
        return coerced

    def reset(self, key: str, save: bool = True) -> None:
        with self._lock:
            existed = self._values.pop(key, None) is not None
            if save and self.path is not None:
                self.save()
        if existed:
            self._notify({key: REGISTRY[key].default})

    def on_change(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    def _notify(self, changed: dict[str, Any]) -> None:
        for listener in list(self._listeners):
            try:
                listener(dict(changed))
            except Exception:
                log.exception("settings listener failed")

    # files

    def load(self) -> None:
        if self.path is None:
            return
        try:
            raw = read_json(self.path, default={})
        except (OSError, ValueError) as error:
            log.warning("settings file %s could not be read (%s); using defaults", self.path, error)
            raw = {}
        if not isinstance(raw, dict):
            log.warning("settings file %s does not hold an object; using defaults", self.path)
            raw = {}
        values, unknown = {}, {}
        for key, value in raw.items():
            setting = REGISTRY.get(key)
            if setting is None:
                unknown[key] = value
                continue
            try:
                values[key] = coerce(setting, value)
            except SettingError as error:
                log.warning("setting %s: %s; using the default %r", key, error.en, setting.default)
        with self._lock:
            self._values, self._unknown = values, unknown

    def save(self) -> None:
        if self.path is None:
            return
        with self._lock:
            data = dict(self._unknown)
            data.update(self._values)
            atomic_write_json(self.path, dict(sorted(data.items())))


class SettingsUpdateError(ValueError):
    def __init__(self, errors: Iterable[SettingError]):
        self.errors = list(errors)
        super().__init__("; ".join(str(e) for e in self.errors))

    def as_dict(self) -> dict[str, dict[str, str]]:
        return {e.key: {"zh": e.zh, "en": e.en} for e in self.errors}


# Settings that belong to the server itself.
register(
    Setting("ai_enabled", "bool", True, "server", "启用 AI 服务", "Enable AI services",
            "关闭时结束当前对话，暂停模型、语音合成和识别请求。",
            "Ends active conversations and pauses model, speech synthesis and recognition requests when turned off."),
    Setting("server_host", "str", "127.0.0.1", "server", "监听地址", "Listen address",
            "只在本机用就保持 127.0.0.1。改成别的地址时必须同时设置访问口令。",
            "Keep 127.0.0.1 unless another machine has to connect. Any other address requires an access token.",
            advanced=True, restart_required=True),
    Setting("server_port", "int", 4999, "server", "端口", "Port",
            "游戏模组连接的端口。Mantella 的游戏端默认用 4999。",
            "Port the game mod connects to. The Mantella game-side mod uses 4999 by default.",
            minimum=1, maximum=65535, restart_required=True),
    Setting("access_token", "secret", "", "server", "访问口令", "Access token",
            "监听地址不是本机时，请求必须带上这个口令。可以写 file:路径 或 env:变量名。",
            "Required on every request when the server listens on a non-loopback address. Accepts file:path or env:NAME.",
            advanced=True),
    Setting("ui_language", "choice", "zh", "server", "界面语言", "Interface language",
            "设置页和给玩家看的日志用哪种语言。", "Language of the settings page and of log lines meant for players.",
            choices=("zh", "en")),
    Setting("show_http_debug", "bool", False, "advanced", "记录每个游戏请求", "Log every game request",
            "把游戏发来的请求和回复写进日志（密钥会被遮住），排查问题时用。",
            "Write each game request and reply to the log (keys are masked). For troubleshooting.", advanced=True),
)
