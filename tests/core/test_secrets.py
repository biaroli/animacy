from __future__ import annotations

import json

from animacy.core import secrets
from animacy.core.secrets import KeyStore, describe_source, redact, resolve


def test_file_env_literal_and_empty(tmp_path, monkeypatch):
    key_file = tmp_path / "key.txt"
    key_file.write_text("\ufeff\n  sk-test-file-0123456789  \nsecond line\n", encoding="utf-8")
    monkeypatch.setenv("ANIMACY_TEST_KEY", "env-key-0123456789")
    assert resolve(f"file:{key_file}") == "sk-test-file-0123456789"
    assert resolve("file:key.txt", base_dir=tmp_path) == "sk-test-file-0123456789"
    assert resolve("env:ANIMACY_TEST_KEY") == "env-key-0123456789"
    assert resolve("literal-key-0123") == "literal-key-0123"
    assert resolve("") is None and resolve(None) is None and resolve("   ") is None


def test_missing_file_or_variable_gives_no_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANIMACY_NOT_SET", raising=False)
    assert resolve(f"file:{tmp_path / 'nope.txt'}") is None
    assert resolve("env:ANIMACY_NOT_SET") is None


def test_describe_source():
    assert describe_source("file:x") == "file"
    assert describe_source("env:X") == "env"
    assert describe_source("abc") == "literal"
    assert describe_source("") is None


def test_url_key_map_ignores_trailing_slash_and_case(tmp_path):
    (tmp_path / "secret_keys.json").write_text(json.dumps({"https://Example.com/v1/": "url-key-0123456789"}),
                                               encoding="utf-8")
    store = KeyStore(tmp_path)
    assert store.key_for("https://example.com/v1") == "url-key-0123456789"
    assert store.key_for("https://example.com/v1/") == "url-key-0123456789"
    assert store.key_for("https://other.com/v1") is None


def test_url_key_map_is_reread_after_a_change(tmp_path):
    path = tmp_path / "secret_keys.json"
    path.write_text(json.dumps({"http://a/v1": "first-key-0123"}), encoding="utf-8")
    store = KeyStore(tmp_path)
    assert store.key_for("http://a/v1") == "first-key-0123"
    path.write_text(json.dumps({"http://a/v1": "second-key-0123"}), encoding="utf-8")
    import os
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    assert store.key_for("http://a/v1") == "second-key-0123"


def test_redact_masks_known_values_and_auth_headers():
    resolve("very-secret-value-42")
    text = ("failed with very-secret-value-42; Authorization: Bearer abcdef123456; "
            "xi-api-key: qwerty987654 sk-abcdefghijklmnop")
    out = redact(text)
    assert "very-secret-value-42" not in out
    assert "abcdef123456" not in out
    assert "qwerty987654" not in out
    assert "abcdefghijklmnop" not in out
    assert "failed with" in out


def test_short_values_are_not_remembered():
    secrets.remember("abc")
    assert redact("abc abc") == "abc abc"
