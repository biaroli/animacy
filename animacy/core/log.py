"""Logging: UTF-8 file in the data folder plus the console, with every known secret masked.

Lines meant for players go through `say(zh, en)`, which picks the language set by `set_language()`.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from pathlib import Path

from animacy.core.secrets import redact

_language = "zh"
_FORMAT = "%(asctime)s %(levelname).1s %(name)s: %(message)s"


def set_language(language: str) -> None:
    global _language
    _language = "en" if language == "en" else "zh"


def language() -> str:
    return _language


def say(zh: str, en: str) -> str:
    return en if _language == "en" else zh


class RedactFilter(logging.Filter):
    """Formats the record once and masks secrets in the result, including exception text."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        record.msg, record.args = redact(message), None
        if record.exc_info:
            formatted = logging.Formatter().formatException(record.exc_info)
            record.exc_text = redact(formatted)
            record.exc_info = None
            record.msg = f"{record.msg}\n{record.exc_text}"
            record.exc_text = None
        return True


def setup_logging(data_dir: str | os.PathLike | None, level: int = logging.INFO, console: bool = True) -> Path | None:
    """Configure the 'animacy' logger. Returns the log file path (None without a data folder)."""
    logger = logging.getLogger("animacy")
    logger.setLevel(level)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.propagate = False
    formatter = logging.Formatter(_FORMAT, "%H:%M:%S")
    redactor = RedactFilter()
    path = None
    if data_dir is not None:
        path = Path(data_dir) / "logs" / "animacy.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(_FORMAT))
        file_handler.addFilter(redactor)
        logger.addHandler(file_handler)
    if console:
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(formatter)
        stream.addFilter(redactor)
        logger.addHandler(stream)
    return path
