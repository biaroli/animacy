from __future__ import annotations

import json
import logging
import os

import pytest

import animacy.llm.config  # noqa: F401  (registers the llm settings)
from animacy.core import files
from animacy.core.settings import REGISTRY, Setting, Settings, SettingsUpdateError, coerce, register

register(
    Setting("test_number", "float", 2.5, "advanced", "测试数", "Test number", minimum=0, maximum=10),
    Setting("test_flag", "bool", False, "advanced", "测试开关", "Test flag"),
    Setting("test_mode", "choice", "a", "advanced", "测试模式", "Test mode", choices=("a", "b")),
    Setting("test_list", "list", [], "advanced", "测试列表", "Test list"),
)


def test_defaults_without_a_file(tmp_path):
    s = Settings(tmp_path / "settings.json")
    assert s["server_port"] == 4999
    assert s["llm_backup_after"] == 6.0
    assert s["test_mode"] == "a"
    assert not (tmp_path / "settings.json").exists()


@pytest.mark.parametrize("key, value, expected", [
    ("test_number", "3", 3.0),
    ("test_number", 4, 4.0),
    ("server_port", "5000", 5000),
    ("test_flag", "yes", True),
    ("test_flag", "关", False),
    ("test_flag", 1, True),
    ("test_list", "a, b，c", ["a", "b", "c"]),
    ("llm_params", '{"temperature": 0.5}', {"temperature": 0.5}),
])
def test_coercion(key, value, expected):
    assert coerce(REGISTRY[key], value) == expected


@pytest.mark.parametrize("key, value", [
    ("test_number", 11), ("test_number", "x"), ("server_port", 1.5), ("test_mode", "c"),
    ("test_flag", "maybe"), ("llm_params", "[1, 2]"), ("test_number", True),
])
def test_invalid_values_are_rejected_with_both_languages(key, value):
    s = Settings()
    with pytest.raises(SettingsUpdateError) as info:
        s.set(key, value)
    errors = info.value.as_dict()
    assert errors[key]["zh"] and errors[key]["en"]


def test_invalid_value_in_the_file_falls_back_to_the_default_with_one_warning(tmp_path, animacy_logs):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"test_number": "lots", "server_port": 5001}), encoding="utf-8")
    s = Settings(path)
    assert s["test_number"] == 2.5
    assert s["server_port"] == 5001
    warnings = [r for r in animacy_logs.records if r.levelno == logging.WARNING and "test_number" in r.getMessage()]
    assert len(warnings) == 1


def test_unknown_keys_survive_a_save(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"from_a_newer_version": {"x": 1}, "server_port": 5002}), encoding="utf-8")
    s = Settings(path)
    s.set("test_flag", True)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["from_a_newer_version"] == {"x": 1}
    assert saved["server_port"] == 5002 and saved["test_flag"] is True


def test_one_bad_value_rejects_the_whole_update(tmp_path):
    s = Settings(tmp_path / "settings.json")
    with pytest.raises(SettingsUpdateError):
        s.update({"test_flag": True, "test_number": 99})
    assert s["test_flag"] is False


def test_change_listeners_get_only_real_changes():
    s = Settings()
    seen = []
    s.on_change(seen.append)
    s.set("test_number", 3)
    s.set("test_number", 3)
    s.set("test_mode", "b")
    assert seen == [{"test_number": 3.0}, {"test_mode": "b"}]


def test_a_failed_write_leaves_the_old_file_intact(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    s = Settings(path)
    s.set("test_number", 1)
    before = path.read_bytes()

    def broken_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(files.os, "replace", broken_replace)
    with pytest.raises(OSError):
        s.set("test_number", 7)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]  # no temp file left behind


def test_registering_a_different_definition_twice_fails():
    with pytest.raises(ValueError):
        register(Setting("test_flag", "bool", True, "advanced", "x", "x"))


def test_schema_has_both_languages():
    schema = REGISTRY["llm_backup_models"].schema()
    assert schema["label_zh"] and schema["label_en"] and schema["help_zh"] and schema["help_en"]
