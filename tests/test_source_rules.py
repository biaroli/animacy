"""Rules for the package source: no heavy or replaced dependencies, nothing Python 3.10 cannot run."""
from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "animacy"
FORBIDDEN = {"openai", "pandas", "gradio", "fastapi", "pydantic", "requests", "audioop", "tomllib",
             "piper", "whisper", "faster_whisper", "moonshine", "onnxruntime", "silero"}


def _sources():
    return sorted(PACKAGE.rglob("*.py"))


def test_no_forbidden_imports():
    found = []
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            for name in names:
                if name.split(".")[0] in FORBIDDEN:
                    found.append(f"{path.relative_to(PACKAGE)}: {name}")
    assert not found, found


def test_every_module_uses_postponed_annotations():
    missing = []
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        has_code = any(not isinstance(n, ast.Expr) for n in tree.body)
        if has_code and "from __future__ import annotations" not in text:
            missing.append(str(path.relative_to(PACKAGE)))
    assert not missing, missing


def test_no_em_dashes_in_text_meant_for_people():
    offenders = [str(p.relative_to(PACKAGE)) for p in _sources() if "\u2014" in p.read_text(encoding="utf-8")]
    assert not offenders, offenders
