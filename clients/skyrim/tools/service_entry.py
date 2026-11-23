"""Entry point for the Windows service shipped beside the Skyrim plugin."""
import os
import sys

from animacy.__main__ import main


if __name__ == "__main__":
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = sys.stdout
    raise SystemExit(main(native_only=True))
