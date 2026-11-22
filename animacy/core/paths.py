"""Where Animacy keeps its data: --data-dir, then ANIMACY_DATA_DIR, then Documents\\My Games\\Animacy."""
from __future__ import annotations

import os
from ipaddress import ip_address
from pathlib import Path

ENV_DATA_DIR = "ANIMACY_DATA_DIR"


def default_data_dir() -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return home / "Documents" / "My Games" / "Animacy"


def resolve_data_dir(explicit: str | os.PathLike | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get(ENV_DATA_DIR, "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return default_data_dir()


def is_loopback(host: str) -> bool:
    host = (host or "").strip().strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False
