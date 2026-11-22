from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-X", "utf8", "-m", "animacy", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def test_check_passes():
    result = _run("check")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "animacy check OK" in result.stdout


def test_version():
    result = _run("version")
    assert result.returncode == 0 and result.stdout.strip()
