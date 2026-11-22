"""Regressions from the 2026-11-22 evening playtest on Skyrim SE.

What the player saw: conversations ended right after starting with "invalid game request fields", typed lines
could not be sent after a pause, and NPCs had forgotten earlier talks. Causes:
- an actor row without a name made the whole request fail, and the game ends the conversation on any error reply;
- the idle watchdog ended conversations while the game was waiting for the player;
- memories filed under the ASCII-only world name ("1" for 碧落琉琴1) were never read.
"""
from __future__ import annotations

import json

from animacy.engine.characters import Character
from animacy.engine.memory import MemoryStore, character_folder
from animacy.protocols import bethesda_keys as k
from tests.engine.helpers import make_settings
from tests.fakes import fake_openai as f
from tests.helpers import run
from tests.test_game_protocols import NPC, PLAYER, legacy, pump, server

BROKEN_ACTORS = [PLAYER, {}, {"mantella_actor_name": ""}, "not an actor", NPC | {"mantella_actor_name": None}]


def _said(fake_llm) -> str:
    return json.dumps([r.json for r in fake_llm.chat_requests()], ensure_ascii=False)


def test_unreadable_actor_rows_are_skipped_and_the_conversation_goes_on(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("我一直在这儿。"))
    settings = make_settings(fake_llm, game="skyrim", poll_keepalive_seconds=0.2)

    async def replay():
        async with server(settings, tmp_path) as (client, services):
            start = await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC, {}], k.WORLD: "碧落琉琴1"})
            assert start[k.REPLY] == k.STARTED
            assert (await pump(client))[k.REPLY] == k.PLAYER_TALK
            reply = await legacy(client, k.INPUT, **{k.INPUT: "你还在吗？", k.ACTORS: BROKEN_ACTORS})
            assert reply[k.REPLY] == k.NPC_TALK
            line = await pump(client)
            assert line[k.REPLY] == k.NPC_TALK and line[k.NPC_TALK][k.SPEAKER] == "小帕"
            assert [c.name for c in services.sessions.get().roster.npcs] == ["小帕"]
            assert (await pump(client))[k.REPLY] == k.PLAYER_TALK
            reply = await legacy(client, k.CONTINUE, **{k.ACTORS: [{}, PLAYER], k.TOPIC: 1})
            assert reply[k.REPLY] == k.PLAYER_TALK
            assert not services.sessions.get().ended
        assert "你还在吗" in _said(fake_llm)

    run(replay())


def test_a_player_line_after_a_server_restart_rebuilds_the_conversation(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("刚才说到哪儿了？"))
    settings = make_settings(fake_llm, game="skyrim", poll_keepalive_seconds=0.2, automatic_greeting=True)

    async def replay():
        async with server(settings, tmp_path) as (client, services):
            reply = await legacy(client, k.INPUT, **{k.INPUT: "我们接着说龙的事。", k.ACTORS: [PLAYER, NPC],
                                                    k.CONTEXT: {"mantella_location": "龙堡", "mantella_time": 21}})
            assert reply[k.REPLY] == k.NPC_TALK
            conversation = services.sessions.get()
            assert conversation.context.location == "龙堡"
            line = await pump(client)
            assert line[k.REPLY] == k.NPC_TALK and "说到哪儿" in line[k.NPC_TALK][k.TEXT]
            replies = [r for r in fake_llm.chat_requests() if (r.json or {}).get("stream")]
            assert len(replies) == 1, "a rebuilt conversation must not greet first"
        assert "我们接着说龙的事" in _said(fake_llm)

    run(replay())


def test_requests_for_a_missing_conversation_end_it_cleanly(fake_llm, tmp_path):
    settings = make_settings(fake_llm, game="skyrim", poll_keepalive_seconds=0.2)

    async def replay():
        async with server(settings, tmp_path) as (client, _):
            assert await legacy(client, k.CONTINUE, **{k.TOPIC: 1}) == {k.REPLY: k.END}
            assert await legacy(client, k.INPUT, **{k.INPUT: "有人吗？"}) == {k.REPLY: k.END}
            assert (await legacy(client, k.END))[k.REPLY] == k.END

    run(replay())


def test_a_failing_request_keeps_the_conversation_and_repeated_failures_end_it(fake_llm, tmp_path, monkeypatch):
    settings = make_settings(fake_llm, game="skyrim", poll_keepalive_seconds=0.2)

    async def replay():
        async with server(settings, tmp_path) as (client, services):
            assert (await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC]}))[k.REPLY] == k.STARTED
            conversation = services.sessions.get()

            async def broken(*_args, **_kwargs):
                raise RuntimeError("simulated bug")

            monkeypatch.setattr(conversation, "next_item", broken)
            replies = [await legacy(client, k.CONTINUE, **{k.TOPIC: 1}) for _ in range(5)]
            assert replies[:4] == [{k.REPLY: k.NPC_TALK}] * 4
            assert replies[4] == {k.REPLY: k.END}
            assert conversation.ended
            assert all(reply[k.REPLY] != "error" for reply in replies)

    run(replay())


def test_memories_under_the_ascii_world_name_are_found(tmp_path):
    settings = make_settings(type("Fake", (), {"base_url": "http://127.0.0.1:9"})(), memory_enabled=True)
    store = MemoryStore(tmp_path, settings)
    xiaopa = Character("小帕", ref_id="FE181810", base_id="FE18380E")
    imported = tmp_path / "worlds" / "1" / "characters" / character_folder("小帕", "000810") / "imported"
    imported.mkdir(parents=True)
    (imported / "a.jsonl").write_text(json.dumps({"text": "小帕在龙堡见过碧落琉琴。", "header": ""},
                                                 ensure_ascii=False) + "\n", encoding="utf-8")
    other = tmp_path / "worlds" / "1" / "characters" / character_folder("小帕", "FE181810")
    other.mkdir(parents=True)
    (other / "summaries.jsonl").write_text(json.dumps({"text": "小帕答应教她龙语。", "header": "第3天："},
                                                      ensure_ascii=False) + "\n", encoding="utf-8")
    memories = dict(store.memories_for("碧落琉琴1", [xiaopa]))
    assert memories["小帕"] == ["小帕在龙堡见过碧落琉琴。", "第3天：小帕答应教她龙语。"]
    assert store.world_names("碧落琉琴1") == ["碧落琉琴1", "1"]
    assert store.world_names("Dragonborn1") == ["Dragonborn1"]
    assert store.latest_world() == "1"
