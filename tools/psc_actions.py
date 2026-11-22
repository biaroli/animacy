"""List the actions the installed game-side scripts handle and the argument keys each one reads.

usage: python tools/psc_actions.py <Scripts/Source folder> [out.json]
Prints one line per action: identifier, legacy/advanced handler, argument keys with their Papyrus getter type.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

CONST = re.compile(r'string\s+property\s+(\w+)\s*=\s*"([^"]*)"', re.IGNORECASE)
REGISTER = re.compile(r"RegisterForModEvent\(\s*EventInterface\.(EVENT_ADVANCED_ACTIONS_PREFIX|EVENT_ACTIONS_PREFIX)\s*\+\s*"
                      r"mConsts\.(\w+)", re.IGNORECASE)
GET = re.compile(r"SKSE_HTTP\.get(\w+)\(\s*argumentsHandle\s*,\s*(?:\"([^\"]+)\"|mConsts\.(\w+))", re.IGNORECASE)


def main() -> None:
    source = Path(sys.argv[1])
    constants = dict(CONST.findall((source / "MantellaConstants.psc").read_text(encoding="utf-8", errors="replace")))
    actions: dict[str, dict] = {}
    for path in sorted(source.glob("MantellaA*Action_*.psc")):
        text = path.read_text(encoding="utf-8", errors="replace")
        args = {}
        for getter, literal, const in GET.findall(text):
            key = literal or constants.get(const, const)
            args[key] = getter.lower()
        for prefix, const in REGISTER.findall(text):
            identifier = constants.get(const, const)
            entry = actions.setdefault(identifier, {"scripts": [], "legacy": False, "advanced": False, "arguments": {}})
            entry["scripts"].append(path.stem)
            if prefix.upper() == "EVENT_ADVANCED_ACTIONS_PREFIX":
                entry["advanced"] = True
                entry["arguments"].update(args)
            else:
                entry["legacy"] = True
    for identifier, entry in sorted(actions.items()):
        kinds = "+".join(k for k in ("legacy", "advanced") if entry[k])
        arguments = ", ".join(f"{k}:{v}" for k, v in entry["arguments"].items())
        print(f"{identifier:36} {kinds:16} {arguments}  ({', '.join(sorted(set(entry['scripts'])))})")
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(actions, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
