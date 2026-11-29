"""What the Skyrim game client needs beyond plain lines: the words the server heard, the push-to-talk key, short
action names, and a session that only offers the actions the client can carry out."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from animacy.engine.actions import load_catalogue
from animacy.protocols.native_v1 import client_action_names, named_actions
from animacy.vision.window import png_rgb
from tests.engine.helpers import make_settings
from tests.fakes import fake_openai as f
from tests.helpers import run
from tests.test_game_client_contract import ACTORS, _next, _until
from tests.test_game_protocols import server
from tests.test_voice_integration import microphone_frames

FOLLOW = next(a for a in load_catalogue() if a.identifier == "mantella_npc_follow")
FOLLOW_PHRASE = FOLLOW.fast["zh"][0]


@pytest.mark.parametrize(("game", "window"), [("skyrim", "Skyrim Special Edition"), ("fallout4", "Fallout4")])
def test_native_vision_and_equipment_reach_the_same_turn(fake_llm, tmp_path, game, window):
    fake_llm.script("npc-model", f.answer("我看见了。"))
    settings = make_settings(fake_llm, vision_mode="on_request", automatic_greeting=False)
    roster = [dict(ACTORS[0], equipment={"right_hand": "玩家的手杖"}),
              dict(ACTORS[1], equipment={"LeftHand": "随从的火把"})]

    async def replay():
        async with server(settings, tmp_path, native_only=True) as (client, services):
            windows = []

            def capture(title, _size):
                windows.append(title)
                return png_rgb(1, 1, b"\x20\x80\xaa\x00")

            services.vision.capture = capture
            response = await client.post("/v1/sessions", json={"game": game, "actors": roster,
                                         "context": {"location": "试验大厅", "hour": 18}})
            session = (await response.json())["session_id"]
            reply = await client.post(f"/v1/sessions/{session}/input", json={"text": "看看我们手里拿的东西。"})
            assert reply.status == 202
            await _until(client, session, "line")
            assert windows == [window]
        request = next(r.json for r in fake_llm.chat_requests() if r.json.get("stream"))
        prompt = json.dumps(request["messages"], ensure_ascii=False)
        assert all(s in prompt for s in ("image_url", "试验大厅", "玩家的手杖", "随从的火把"))

    run(replay())


def test_action_payloads_carry_the_short_name():
    sent = named_actions([{"identifier": "mantella_npc_follow", "arguments": {"source": ["A"]}}, "odd"])
    assert sent[0]["name"] == "follow_player" and sent[0]["identifier"] == "mantella_npc_follow"
    assert sent[1] == "odd"
    assert named_actions(None) == []


def test_client_action_list_is_validated():
    assert client_action_names(None) is None
    assert client_action_names(["follow_player", " "]) == {"follow_player"}
    with pytest.raises(ValueError):
        client_action_names("follow_player")


def test_push_to_talk_session_reports_the_key_and_what_was_heard(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("听见了。"))
    settings = make_settings(fake_llm, game="skyrim", stt_service="openai", ptt_min_press_seconds=0.06,
                             actions_mode="off", ptt_hotkey="v")

    async def replay():
        pressed = False

        async def transcribe(_wav, _language, _names):
            return "小帕，听得见我说话吗？"

        async with server(settings, tmp_path) as (client, services):
            services.voice.listener.keys = lambda _title: lambda _code: pressed
            services.voice.listener.source = microphone_frames
            services.voice.recognition.transcribe = transcribe
            response = await client.post("/v1/sessions", json={"game": "skyrim", "actors": ACTORS,
                                                               "options": {"listen": "ptt"}})
            started = await response.json()
            assert started["listen_key"] == "v"
            session = started["session_id"]
            held = asyncio.create_task(_next(client, session, hold_turn="1", wait="5"))
            await asyncio.sleep(0.2)
            pressed = True
            await asyncio.sleep(0.2)
            pressed = False
            heard = await asyncio.wait_for(held, 5)
            assert heard == {"type": "heard", "text": "小帕，听得见我说话吗？"}
            line = await _until(client, session, "line")
            assert line["text"] == "听见了。"

    run(replay())


@pytest.mark.parametrize("game", ["skyrim", "fallout4"])
def test_voice_handoff_keeps_delivered_lines_and_resumes_after_silence(fake_llm, tmp_path, game):
    fake_llm.script("npc-model", f.answer("第一句已经听完。", "第二句说到这里。"), f.answer("轮到你说。"))
    settings = make_settings(fake_llm, game=game, automatic_greeting=True,
                             stt_service="openai", ptt_min_press_seconds=0.06, actions_mode="off")

    async def replay():
        pressed = False
        spoken = ""
        audible = False
        recordings = []

        @asynccontextmanager
        async def microphone(_device):
            frames = asyncio.Queue(maxsize=1)

            async def feed():
                while True:
                    await frames.put((b"\x18\x02" if audible else b"\0\0") * 320)
                    await asyncio.sleep(0.025)

            task = asyncio.create_task(feed())
            try:
                yield frames
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        async def transcribe(*_):
            recordings.append(spoken)
            return spoken or "误识别出来的台词"

        async with server(settings, tmp_path) as (client, services):
            services.voice.listener.keys = lambda _title: lambda _code: pressed
            services.voice.listener.source = microphone
            services.voice.recognition.transcribe = transcribe
            started = await (await client.post("/v1/sessions", json={"actors": ACTORS,
                                    "options": {"listen": "ptt", "voice_handoff": True}})).json()
            session = started["session_id"]
            root = f"/v1/sessions/{session}"
            conv = services.sessions.find(session)

            async def voice_until(predicate):
                for _ in range(80):
                    body = await (await client.get(root + "/voice")).json()
                    if predicate(body):
                        return body
                    await asyncio.sleep(0.025)
                raise AssertionError("voice state did not change")

            first = await _until(client, session, "line")
            await client.post(root + "/playback", json={"line_id": first["line_id"]})
            second = await _until(client, session, "line")
            pressed = True
            await voice_until(lambda info: info["paused"])
            await asyncio.sleep(1)
            pressed = False
            quiet = await voice_until(lambda info: not info["paused"])
            assert quiet["input"] is None
            assert recordings == []
            assert conv.pending_playback.playback_id == second["line_id"]
            assert [record.text for record in conv.transcript] == [first["text"]]

            spoken = "等一下，我来说。"
            audible = True
            pressed = True
            await voice_until(lambda info: info["paused"])
            await asyncio.sleep(0.15)
            pressed = False
            pending = (await voice_until(lambda info: info["input"] is not None))["input"]
            assert pending["text"] == spoken
            assert conv.pending_playback.playback_id == second["line_id"]
            packet = {"voice_input_id": pending["id"], "playback": {
                "line_id": second["line_id"], "played_ms": second["duration"] * 500}}
            for _ in range(2):
                assert (await client.post(root + "/input", json=packet)).status == 202
            assert (await voice_until(lambda info: not info["paused"]))["input"] is None
            reply = await _until(client, session, "line")
            assert reply["text"] == "轮到你说。"
            transcript = [record.text for record in conv.transcript]
            assert transcript[0] == first["text"] and transcript[1].endswith("…")
            assert transcript.count(spoken) == 1

    run(replay())


def test_a_session_without_listening_reports_no_key(fake_llm, tmp_path):
    settings = make_settings(fake_llm, game="skyrim", actions_mode="off")

    async def replay():
        async with server(settings, tmp_path) as (client, _):
            response = await client.post("/v1/sessions", json={"game": "skyrim", "actors": ACTORS})
            assert "listen_key" not in await response.json()

    run(replay())


def test_native_voice_handoff_preserves_the_order_of_consecutive_v_presses(fake_llm, tmp_path):
    settings = make_settings(fake_llm, game="skyrim", stt_service="openai", ptt_min_press_seconds=0.06,
                             automatic_greeting=False, actions_mode="off")
    fake_llm.script("npc-model", f.answer("我听到了。"))

    async def replay():
        pressed = False
        count = 0
        first_started = asyncio.Event()
        second_started = asyncio.Event()
        finish_first = asyncio.Event()

        async def transcribe(*_):
            nonlocal count
            count += 1
            if count == 1:
                first_started.set()
                await finish_first.wait()
                return "等等，先听我说。"
            second_started.set()
            return "我在那里看到一扇门。"

        async with server(settings, tmp_path) as (client, services):
            services.voice.listener.keys = lambda _title: lambda _code: pressed
            services.voice.listener.source = microphone_frames
            services.voice.recognition.transcribe = transcribe
            payload = {"actors": ACTORS, "options": {"listen": "ptt", "voice_handoff": True}}
            started = await (await client.post("/v1/sessions", json=payload)).json()
            root = f"/v1/sessions/{started['session_id']}"

            pressed = True
            await asyncio.sleep(0.2)
            pressed = False
            await asyncio.wait_for(first_started.wait(), 2)
            pressed = True
            await asyncio.sleep(0.2)
            pressed = False
            await asyncio.wait_for(second_started.wait(), 2)
            queued = await (await client.get(root + "/voice")).json()
            assert queued == {"paused": True, "input": None}
            finish_first.set()
            for _ in range(50):
                queued = await (await client.get(root + "/voice")).json()
                if queued["input"]:
                    break
                await asyncio.sleep(0.025)
            assert queued["input"]["text"] == "等等，先听我说。\n我在那里看到一扇门。"
            response = await client.post(root + "/input", json={"voice_input_id": queued["input"]["id"]})
            assert response.status == 202
            reply = await _until(client, started["session_id"], "line")
            assert reply["text"] == "我听到了。"

    run(replay())


def _first_action(fake_llm, tmp_path, options):
    fake_llm.script("npc-model", f.answer("好。"))
    settings = make_settings(fake_llm, game="skyrim", actions_mode="tools", actions_fast_commands=True)
    found = []

    async def replay():
        async with server(settings, tmp_path) as (client, _):
            response = await client.post("/v1/sessions", json={"game": "skyrim", "actors": ACTORS,
                                                               "options": options})
            session = (await response.json())["session_id"]
            await _until(client, session, "player_turn")
            await client.post(f"/v1/sessions/{session}/input", json={"text": f"小帕，{FOLLOW_PHRASE}。"})
            for _ in range(10):
                item = await _next(client, session)
                found.extend(item.get("actions") or [])
                if item["type"] == "line":
                    await client.post(f"/v1/sessions/{session}/playback", json={"line_id": item["line_id"]})
                if item["type"] == "player_turn" or found:
                    break

    run(replay())
    return found, fake_llm


def test_a_fast_command_reaches_the_client_with_its_short_name(fake_llm, tmp_path):
    found, _ = _first_action(fake_llm, tmp_path, {"actions": ["follow_player", "wait_here"]})
    assert found and found[0]["name"] == "follow_player"
    assert found[0]["arguments"]["source"]


def test_actions_the_client_cannot_carry_out_are_not_offered(fake_llm, tmp_path):
    found, llm = _first_action(fake_llm, tmp_path, {"actions": ["teleport_to"]})
    assert not found
    tools = [t["function"]["name"] for r in llm.chat_requests() for t in (r.json or {}).get("tools") or []]
    assert tools and set(tools) == {"teleport_to"}
