from __future__ import annotations

import json
import os

import pytest

from animacy.engine.conversation import Conversation
from animacy.engine.memory import MemoryStore, memory_header
from animacy.engine.memory_base import ConversationRecord, TranscriptLine
from animacy.engine.sessions import SessionManager
from tests.engine.helpers import context, drain, make_deps, player, roster, xiaohong, xiaopa
from tests.fakes import fake_openai as f
from tests.helpers import run

SUMMARY = "<summary>碧落琉琴问小帕去不去龙堡，小帕答应了。</summary>"


def store_for(fake, tmp_path, **overrides):
    deps = make_deps(fake, **overrides)
    store = MemoryStore(tmp_path, deps.settings, deps.chain)
    deps.memory = store
    return deps, store


def record(*lines, chars=None, summary="", covers=0, cid="c1"):
    return ConversationRecord(cid, "w", chars or [player(), xiaopa()],
                              [TranscriptLine(s, t, is_player=(s == "碧落琉琴")) for s, t in lines],
                              game_days=41.6, hour=15, location="幽窟地穴", summary=summary, summary_covers=covers)


def folder(store, npc):
    return store.folder("w", npc.name, npc.ref_id)


def test_header_is_written_by_code():
    assert memory_header(41.6, 15, "幽窟地穴", "zh") == "第41天下午3点，在幽窟地穴："
    assert memory_header(41.6, 15, "Bleak Falls", "en") == "Day 41, 3 in the afternoon, at Bleak Falls: "
    assert memory_header(None, None, "", "zh") == ""


def test_end_writes_the_transcript_then_the_memory(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("好啊。"))
    deps, store = store_for(fake_llm, tmp_path)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context(), world_id="w")
        await conv.start()
        await conv.player_input("去龙堡吗？")
        await drain(conv)
        fake_llm.script("npc-model", f.answer(SUMMARY))
        await conv.end()
        await conv.wait_saved(5)
        await deps.chain.client.close()
        return conv

    conv = run(go())
    base = folder(store, xiaopa())
    transcript = json.loads((base / "transcripts" / f"{conv.id}.json").read_text(encoding="utf-8"))
    assert [l["text"] for l in transcript["lines"]] == ["去龙堡吗？", "好啊。"]
    entries = store.entries("w", xiaopa())
    assert len(entries) == 1 and entries[0]["text"] == "碧落琉琴问小帕去不去龙堡，小帕答应了。"
    assert store.memories_for("w", [player(), xiaopa()]) == [
        ("小帕", ["第41天下午3点，在幽窟地穴：碧落琉琴问小帕去不去龙堡，小帕答应了。"])]
    assert store.pending("w") == []
    request = [r for r in fake_llm.chat_requests() if r.json.get("stream") is False][-1]
    assert "<conversation>\n碧落琉琴：去龙堡吗？\n小帕：好啊。\n</conversation>" in request.json["messages"][1]["content"]


def test_a_failed_summary_stays_pending_and_the_next_start_writes_it(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.status(503))
    deps, store = store_for(fake_llm, tmp_path)

    async def go():
        await store.save(record(("碧落琉琴", "去龙堡吗？"), ("小帕", "好啊。")))
        pending_after_failure = store.pending("w")
        fake_llm.script("npc-model", f.answer(SUMMARY))
        sessions = SessionManager(deps)
        conv = await sessions.start(roster(player(), xiaopa()), context(), world_id="w", auto_start=False)
        await store.retry_pending_soon("w")
        await conv.end()
        await deps.chain.client.close()
        return pending_after_failure

    pending_after_failure = run(go())
    assert len(pending_after_failure) == 1
    assert (folder(store, xiaopa()) / "transcripts" / "c1.json").exists()
    assert store.pending("w") == []
    assert [e["conversation_id"] for e in store.entries("w", xiaopa())] == ["c1"]


def test_recent_turn_is_recalled_before_summary_and_not_duplicated_afterward(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.status(503))
    deps, store = store_for(fake_llm, tmp_path)

    async def go():
        await store.save(record(("碧落琉琴", "去龙堡吗？"), ("小帕", "好啊。")))
        _, memories = store.memories_for("w", [xiaopa()])[0]
        assert store.version("w") > 0 and any("去龙堡" in entry for entry in memories)
        assert store.memories_for("another-world", [xiaopa()]) == []
        assert store.memories_for("w", [xiaohong()]) == []
        fake_llm.script("npc-model", f.answer(SUMMARY))
        await store.retry_pending("w")
        _, memories = store.memories_for("w", [xiaopa()])[0]
        assert len(memories) == 1 and "近期对话摘录" not in memories[0]
        await deps.chain.client.close()

    run(go())


def test_a_crash_while_writing_keeps_the_old_memories(fake_llm, tmp_path, monkeypatch):
    fake_llm.script("npc-model", f.answer(SUMMARY))
    deps, store = store_for(fake_llm, tmp_path)
    run(store.save(record(("碧落琉琴", "第一次。"), ("小帕", "嗯。"), cid="c1")))
    path = folder(store, xiaopa()) / "summaries.jsonl"
    before = path.read_text(encoding="utf-8")

    def broken_replace(src, dst):
        raise OSError("disk unplugged")

    monkeypatch.setattr("animacy.core.files.os.replace", broken_replace)
    with pytest.raises(OSError):
        run(store.save(record(("碧落琉琴", "第二次。"), ("小帕", "嗯。"), cid="c2")))
    monkeypatch.setattr("animacy.core.files.os.replace", os.replace)
    run(deps.chain.client.close())
    assert path.read_text(encoding="utf-8") == before
    assert not [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]


def test_a_group_conversation_gives_every_npc_the_memory(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer(SUMMARY))
    deps, store = store_for(fake_llm, tmp_path)
    run(store.save(record(("碧落琉琴", "你们好。"), ("小帕", "嗨。"), chars=[player(), xiaopa(), xiaohong()])))
    run(deps.chain.client.close())
    assert store.entries("w", xiaopa())[0]["text"] == store.entries("w", xiaohong())[0]["text"]
    assert store.entries("w", xiaohong())[0]["participants"] == ["碧落琉琴", "小帕", "傲达威英"]


def test_old_memories_are_merged_past_the_limit(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("<summary>" + "很长的一段经历。" * 30 + "</summary>"))
    deps, store = store_for(fake_llm, tmp_path, memory_max_tokens=400)

    async def go():
        for i in range(4):
            await store.save(record(("碧落琉琴", f"第{i}次。"), ("小帕", "嗯。"), cid=f"c{i}"))
        fake_llm.script("npc-model", f.answer("<summary>合并后的旧事。</summary>"))
        await store.save(record(("碧落琉琴", "第四次。"), ("小帕", "嗯。"), cid="c4"))
        await deps.chain.client.close()

    run(go())
    entries = store.entries("w", xiaopa())
    assert entries[0]["kind"] == "merged"
    assert len(entries) < 5


def test_the_running_summary_is_reused_and_only_the_rest_is_sent(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer(SUMMARY))
    deps, store = store_for(fake_llm, tmp_path)
    lines = [("碧落琉琴", "很早的话。"), ("小帕", "很早的回答。"), ("碧落琉琴", "最后一句。"), ("小帕", "好。")]
    run(store.save(record(*lines, summary="早先聊了很久的天气。", covers=2)))
    run(deps.chain.client.close())
    sent = [r for r in fake_llm.chat_requests() if r.json.get("stream") is False][-1].json["messages"][1]["content"]
    assert "<previous_summary>\n早先聊了很久的天气。" in sent and "很早的话" not in sent and "最后一句" in sent


def test_sharing_copies_the_newest_memory(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer(SUMMARY))
    deps, store = store_for(fake_llm, tmp_path)
    run(store.save(record(("碧落琉琴", "保密哦。"), ("小帕", "好。"))))
    assert run(store.share_latest("w", xiaopa(), "法伦加")) is True
    run(deps.chain.client.close())
    shared = store.entries("w", type(xiaopa())("法伦加"))
    assert shared[0]["text"].startswith("小帕讲给我听的：") and shared[0]["kind"] == "shared"


def test_a_damaged_line_costs_only_that_line(tmp_path):
    deps = make_deps(type("X", (), {"base_url": "http://127.0.0.1:9/v1"})())
    store = MemoryStore(tmp_path, deps.settings)
    path = folder(store, xiaopa()) / "summaries.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text('{"text": "一"}\n{broken\n{"text": "二"}\n', encoding="utf-8")
    assert [e["text"] for e in store.entries("w", xiaopa())] == ["一", "二"]


def test_memory_can_be_switched_off(tmp_path):
    deps = make_deps(type("X", (), {"base_url": "http://127.0.0.1:9/v1"})(), memory_enabled=False)
    store = MemoryStore(tmp_path, deps.settings)
    run(store.save(record(("碧落琉琴", "你好。"))))
    assert not (tmp_path / "worlds").exists() and store.memories_for("w", [xiaopa()]) == []
