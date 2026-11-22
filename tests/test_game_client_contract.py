"""What Animacy's own game client relies on, exercised by a fake client over HTTP.

The client opens a native session, lets the server listen with push-to-talk, collects lines in order, reports each
line once it has played, and must survive a lost reply, a repeated request and a paused game without skipping or
repeating a line.
"""
from __future__ import annotations

import asyncio
import json

from tests.engine.helpers import make_settings
from tests.fakes import fake_openai as f
from tests.helpers import run
from tests.test_game_protocols import server
from tests.test_voice_integration import microphone_frames

ACTORS = [{"name": "碧落琉琴", "is_player": True, "ref_id": "00000014"},
          {"name": "小帕", "ref_id": "FE181810", "base_id": "FE18380E", "gender": 1}]


async def _next(client, session, **query):
    params = {"wait": "3", **query}
    async with client.get(f"/v1/sessions/{session}/next", params=params) as response:
        assert response.status == 200
        return await response.json()


async def _until(client, session, kind):
    for _ in range(30):
        item = await _next(client, session)
        if item["type"] == kind:
            return item
        if item["type"] == "line":
            await client.post(f"/v1/sessions/{session}/playback", json={"line_id": item["line_id"]})
    raise AssertionError(f"no {kind}")


def test_server_side_push_to_talk_feeds_a_native_session(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("我听见了。"))
    settings = make_settings(fake_llm, game="skyrim", stt_service="openai", ptt_min_press_seconds=0.06,
                             actions_mode="off")

    async def replay():
        pressed = False

        async def transcribe(_wav, _language, _names):
            return "小帕，过来一下。"

        async with server(settings, tmp_path) as (client, services):
            services.voice.listener.keys = lambda _title: lambda _code: pressed
            services.voice.listener.source = microphone_frames
            services.voice.recognition.transcribe = transcribe
            response = await client.post("/v1/sessions", json={"game": "skyrim", "world_id": "contract",
                                                               "actors": ACTORS, "options": {"listen": "ptt"}})
            session = (await response.json())["session_id"]
            assert (await _next(client, session))["type"] == "player_turn"
            pressed = True
            await asyncio.sleep(0.2)
            pressed = False
            line = await _until(client, session, "line")
            assert line["speaker"] == "小帕" and "听见" in line["text"]
            sent = json.dumps([r.json for r in fake_llm.chat_requests()], ensure_ascii=False)
            assert "过来一下" in sent
            await client.delete(f"/v1/sessions/{session}")
            assert services.sessions.find(session) is None

    run(replay())


def test_lost_reply_repeated_input_and_pause_never_skip_or_repeat_a_line(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("第一句。", "第二句。"), f.answer("回答你。"))
    settings = make_settings(fake_llm, game="skyrim", actions_mode="off", automatic_greeting=True)

    async def replay():
        async with server(settings, tmp_path) as (client, _):
            response = await client.post("/v1/sessions", json={"game": "skyrim", "world_id": "contract",
                                                               "actors": ACTORS})
            session = (await response.json())["session_id"]
            first = await _next(client, session)
            assert first["type"] == "line" and first["text"] == "第一句。"
            again = await _next(client, session, replay="1")  # the reply to the first request was lost
            assert again["line_id"] == first["line_id"] and again["text"] == first["text"]
            await client.post(f"/v1/sessions/{session}/playback", json={"line_id": first["line_id"]})
            paused = await (await client.post(f"/v1/sessions/{session}/heartbeat", json={"paused": True})).json()
            assert paused["paused"] is True
            await client.post(f"/v1/sessions/{session}/heartbeat", json={"paused": False})
            second = await _next(client, session)
            assert second["type"] == "line" and second["text"] == "第二句。"
            await client.post(f"/v1/sessions/{session}/playback", json={"line_id": second["line_id"]})
            assert (await _until(client, session, "player_turn"))["type"] == "player_turn"
            for _ in range(2):  # the game sent the same input twice
                accepted = await client.post(f"/v1/sessions/{session}/input",
                                             json={"text": "你好。", "request_id": "input-1"})
                assert accepted.status == 202
            answer = await _until(client, session, "line")
            assert answer["text"] == "回答你。"
            await client.post(f"/v1/sessions/{session}/playback", json={"line_id": answer["line_id"]})
            assert (await _until(client, session, "player_turn"))["type"] == "player_turn"
        replies = [r for r in fake_llm.chat_requests() if (r.json or {}).get("stream")]
        assert len(replies) == 2

    run(replay())


def test_a_held_poll_waits_for_the_turn_to_change(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("好的。"))
    settings = make_settings(fake_llm, game="skyrim", actions_mode="off")

    async def replay():
        async with server(settings, tmp_path) as (client, _):
            response = await client.post("/v1/sessions", json={"game": "skyrim", "actors": ACTORS})
            session = (await response.json())["session_id"]
            quiet = await _next(client, session, hold_turn="1", wait="0.3")
            assert quiet["type"] == "player_turn"
            held = asyncio.create_task(_next(client, session, hold_turn="1", wait="5"))
            await asyncio.sleep(0.3)
            assert not held.done()
            await client.post(f"/v1/sessions/{session}/input", json={"text": "走吧。"})
            line = await asyncio.wait_for(held, 5)
            assert line["type"] in ("line", "keepalive")
            if line["type"] != "line":
                line = await _until(client, session, "line")
            assert line["text"] == "好的。"

    run(replay())
