from pathlib import Path
import re

from clients.skyrim.tools.build_plugin import LIGHT, build
from clients.skyrim.tools.plugin_file import read_plugin


def test_skyrim_plugin_forms_match_the_native_client():
    client = Path(__file__).resolve().parents[1] / "clients" / "skyrim"
    source = (client / "src" / "Forms.h").read_text(encoding="utf-8")
    form_ids = {name: int(value, 16) for name, value in re.findall(r"\b(k\w+) = (0x\w+);", source)
                if name != "kDialogueFollowerQuest"}
    expected = {"kActiveGlobal": "GLOB", "kParticipantFaction": "FACT", "kEffect": "MGEF",
                "kPower": "SPEL", "kSpell": "SPEL", "kTopicStart": "DIAL", "kInfoStart": "INFO",
                "kTopicJoin": "DIAL", "kInfoJoin": "INFO", "kTopicLeave": "DIAL", "kInfoLeave": "INFO"}
    assert form_ids.keys() == expected.keys()
    for language in ("zh", "en"):
        data = build(language)
        header, records, _ = read_plugin(data)
        assert header.flags & LIGHT
        assert header.all("MAST") == [b"Skyrim.esm\0"]
        by_id = {record.form_id & 0xFFF: record for record in records}
        for name, kind in expected.items():
            assert by_id[form_ids[name]].kind == kind
        for suffix in ("Start", "Join", "Leave"):
            info = by_id[form_ids[f"kInfo{suffix}"]]
            assert info.parent_topic & 0xFFF == form_ids[f"kTopic{suffix}"]
        assert (client / "data" / language / "Animacy.esp").read_bytes() == data
