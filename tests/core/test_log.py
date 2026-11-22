from __future__ import annotations

import logging

from animacy.core.log import say, set_language, setup_logging
from animacy.core.secrets import resolve


def test_a_resolved_key_never_reaches_the_log_file(tmp_path):
    key = resolve("sk-log-test-secret-0123456789")
    path = setup_logging(tmp_path, console=False)
    log = logging.getLogger("animacy.test")
    log.warning("calling with key %s", key)
    try:
        raise RuntimeError(f"401 bad key {key}")
    except RuntimeError:
        log.exception("request failed")
    for handler in logging.getLogger("animacy").handlers:
        handler.flush()
    text = path.read_text(encoding="utf-8")
    assert "calling with key" in text and "request failed" in text
    assert key not in text
    setup_logging(None, console=False)


def test_say_follows_the_language():
    set_language("en")
    assert say("你好", "hello") == "hello"
    set_language("zh")
    assert say("你好", "hello") == "你好"
