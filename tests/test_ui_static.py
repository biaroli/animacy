"""The settings page files: structure the script relies on, no external hosts, valid JavaScript."""
from __future__ import annotations

import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "animacy" / "ui" / "static"


class _Ids(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.symbols: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list) -> None:
        values = dict(attrs)
        if "id" in values:
            (self.symbols if tag == "symbol" else self.ids).add(values["id"])


def test_index_has_every_element_the_script_uses():
    parser = _Ids()
    parser.feed((STATIC / "index.html").read_text(encoding="utf-8"))
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    used = set(re.findall(r'\$\("([a-z-]+)"\)', script))
    assert used and used <= parser.ids, sorted(used - parser.ids)
    icons = set(re.findall(r'icon: "([a-z]+)"', script)) | {"sun", "moon", "search"}
    assert {"i-" + name for name in icons} <= parser.symbols


def test_static_files_reference_no_external_host():
    for path in STATIC.iterdir():
        if path.suffix in (".html", ".css", ".js"):
            text = path.read_text(encoding="utf-8")
            hosts = [url for url in re.findall(r"https?://[^\s\"')]+", text) if not url.startswith("http://www.w3.org/")]
            assert not hosts, (path.name, hosts)


def test_motion_is_switched_off_for_reduced_motion():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert "@media (prefers-reduced-motion: reduce)" in css


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_script_parses():
    result = subprocess.run([shutil.which("node"), "--check", str(STATIC / "app.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
