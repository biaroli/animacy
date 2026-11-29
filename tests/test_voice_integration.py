from __future__ import annotations

import asyncio
import base64
import io
import json
import threading
import wave
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp import WSMsgType, web

from animacy.protocols import bethesda_http, bethesda_keys as k
from animacy.vision.window import png_rgb
from animacy.voice.capture import Listener
from animacy.voice.audio import read_wav
from animacy.voice.http import VoiceError
from animacy.voice.stt_providers import LiveTranscript
from animacy.voice.tts_providers import Speech
from animacy.engine.characters import Character
from tests.engine.helpers import make_settings
from tests.fakes import fake_openai as f
from tests.fakes.fake_stt import FakeSTT
from tests.fakes.fake_tts import FakeTTS, make_wav
from tests.helpers import run
from tests.test_game_protocols import NPC, PLAYER, legacy, pump, server


@asynccontextmanager
async def microphone_frames(_device):
    frames = asyncio.Queue()

    async def feed():
        while True:
            await frames.put(b"\x18\x02" * 320)
            await asyncio.sleep(0.015)

    task = asyncio.create_task(feed())
    try:
        yield frames
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_group_tts_shares_one_voice_lookup_and_recovers_after_empty_response():
    requests = []

    async def read(*args, **kwargs):
        requests.append(args)
        await asyncio.sleep(0)
        return json.dumps({"voices": [] if len(requests) == 1 else [
            {"voice_id": "f", "labels": {"gender": "female"}}, {"voice_id": "m", "labels": {"gender": "male"}}]})

    async def replay():
        speech = Speech(None, None, SimpleNamespace(read=read))
        async def voice(actor):
            return await speech._get_eleven_voice("http://localhost", "", {}, actor)

        with pytest.raises(VoiceError):
            await voice(Character("A"))
        assert await asyncio.gather(voice(Character("A", gender=1)), voice(Character("B"))) == ["f", "m"]
        assert len(requests) == 2
    run(replay())


def test_live_voice_backup_and_native_wav_input_use_no_auth(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("我听见你了。"))
    with FakeTTS() as primary, FakeTTS() as backup, FakeSTT() as failed_stt, FakeSTT("我想去龙堡") as stt:
        primary.script("500")
        failed_stt.script("500")
        settings = make_settings(fake_llm,
                                 tts_service="openai", tts_url=primary.url + "/v1",
                                 tts_backup_service="openai", tts_backup_url=backup.url + "/v1",
                                 stt_service="openai", stt_url=failed_stt.url + "/v1",
                                 stt_backup_service="openai", stt_backup_url=stt.url + "/v1")

        async def replay():
            async with server(settings, tmp_path) as (client, _):
                async with client.post("/v1/sessions", json={"actors": [
                    {"name": "旅人", "is_player": True}, {"name": "小帕"}],
                    "options": {"playback_ack": False}}) as response:
                    path = "/v1/sessions/" + (await response.json())["session_id"]
                wav = base64.b64encode(make_wav()).decode("ascii")
                assert (await client.post(path + "/input", json={"audio_wav_base64": wav})).status == 202
                item = await (await client.get(path + "/next?wait=3")).json()
                assert item["type"] == "line" and not item["silent"]
                async with client.get(item["audio_url"]) as response:
                    with wave.open(io.BytesIO(await response.read())) as result:
                        assert any(result.readframes(result.getnframes()))
                assert (await client.delete(path)).status == 200
        run(replay())
        assert primary.requests and backup.requests and failed_stt.requests and stt.requests
        assert all("authorization" not in req.headers and "xi-api-key" not in req.headers
                   for req in primary.requests + backup.requests + failed_stt.requests + stt.requests)
        assert any("我想去龙堡" in str(req.json) for req in fake_llm.chat_requests())


def test_voice_providers_fall_back_to_the_backup_service_after_upstream_failure(fake_llm, tmp_path):
    with FakeTTS() as speech, FakeTTS() as backup_speech, FakeSTT() as stt, FakeSTT("等一下。") as backup_stt:
        speech.script("500")
        stt.script("500")
        settings = make_settings(fake_llm, tts_service="openai", tts_url=speech.url + "/v1",
                                 tts_backup_service="openai", tts_backup_url=backup_speech.url + "/v1",
                                 stt_service="openai", stt_url=stt.url + "/v1",
                                 stt_backup_service="openai", stt_backup_url=backup_stt.url + "/v1")
        sample = make_wav()

        async def replay():
            async with server(settings, tmp_path) as (client, _):
                async with client.post("/v1/test/stt", data=sample) as response:
                    assert response.status == 200 and (await response.json())["text"] == "等一下。"
                async with client.post("/v1/test/tts", json={"text": "好，我等你。"}) as response:
                    assert response.status == 200 and any(read_wav(await response.read())[0])

        run(replay())
        assert speech.requests and stt.requests
        assert backup_speech.requests and backup_stt.requests


def test_windows_system_speech_is_not_offered():
    from animacy.core.settings import REGISTRY

    for key in ("tts_service", "tts_backup_service", "stt_service", "stt_backup_service"):
        assert "windows" not in REGISTRY[key].choices


def test_realtime_stt_keeps_an_error_that_arrived_before_commit():
    class Socket:
        async def __aiter__(self):
            yield SimpleNamespace(type=WSMsgType.TEXT, data='{"message_type":"auth_error"}')

        async def close(self):
            pass

    async def replay():
        live = LiveTranscript(Socket(), 16000, "", "zh")
        try:
            await asyncio.wait((live._reader,))
            with pytest.raises(VoiceError, match="auth_error"):
                await live.commit()
        finally:
            await live.close()

    run(replay())


def test_live_asr_batches_frames_and_commits_the_tail_on_release(fake_llm):
    settings = make_settings(fake_llm)
    packets = []

    class Stream:
        async def send(self, pcm):
            packets.append(pcm)

        async def commit(self, pcm):
            packets.append(pcm)
            return "在这里等我"

        async def close(self):
            pass

    async def replay():
        async def connect(*args):
            return Stream()

        listener = Listener(settings, SimpleNamespace(realtime=connect))
        queue = asyncio.Queue()
        frames = [bytes([n]) * 640 for n in range(13)]
        for frame in frames:
            queue.put_nowait(frame)
        queue.put_nowait(None)
        result = await listener.stream_transcript(queue, "zh", [], "")
        assert result == "在这里等我" and list(map(len, packets)) == [3200, 3200, 1920]
        assert b"".join(packets) == b"".join(frames)
    run(replay())


def test_final_asr_timeout_cancels_stream_and_uploads_complete_pcm_once(fake_llm):
    settings = make_settings(fake_llm, stt_final_timeout=0.3)
    uploads = []
    frames = [b"\x01\x00" * 320, b"\x02\x00" * 320]

    async def upload(wav, language, names):
        uploads.append(wav)
        return "跟我来"

    async def replay():
        listener = Listener(settings, SimpleNamespace(transcribe=upload))
        pending = asyncio.create_task(asyncio.sleep(30))
        assert await asyncio.wait_for(listener.final_text(frames, pending, "zh", []), 2) == "跟我来"
        assert pending.cancelled() and len(uploads) == 1
        with wave.open(io.BytesIO(uploads[0])) as audio:
            assert audio.readframes(640) == b"".join(frames)
        committed = asyncio.create_task(asyncio.sleep(0, result="等等"))
        assert await listener.final_text(frames, committed, "zh", []) == "等等"
        assert len(uploads) == 1
    run(replay())


def test_two_ptt_presses_interrupt_and_keep_order_with_fresh_game_context(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("路上还有石像鬼。", "找找灵魂石冢的石像鬼。", gap=0.23),
                    f.answer("这是寒犁农场。先在这里歇一下。"))
    settings = make_settings(fake_llm, game="skyrim", stt_service="openai", ptt_min_press_seconds=0.06,
                             poll_keepalive_seconds=2, actions_mode="off")

    async def replay():
        pressed = False
        playback_pauses = []
        playback_stops = []
        first_started, second_finished, finish_first = asyncio.Event(), asyncio.Event(), asyncio.Event()
        starts = 0

        async def transcribe(_wav, _language, _names):
            nonlocal starts
            starts += 1
            if starts == 1:
                first_started.set()
                await finish_first.wait()
                return "先等我说完。"
            second_finished.set()
            return "我们现在到农场了。"

        async def press_v():
            nonlocal pressed
            pressed = True
            await asyncio.sleep(0.14)
            pressed = False

        async with server(settings, tmp_path) as (client, services):
            services.voice.listener.keys = lambda _title: lambda _code: pressed
            services.voice.listener.source = microphone_frames
            services.voice.recognition.transcribe = transcribe
            services.voice.playback.set_paused = lambda _ident, paused: playback_pauses.append(paused)
            services.voice.playback.abort = playback_stops.append
            await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC], k.INPUT_TYPE: "mantella_push_to_talk",
                                             k.CONTEXT: {"mantella_location": "灵魂石冢", "mantella_gamedays": 45.7}})
            await legacy(client, k.INPUT, **{k.INPUT: "等一下，那边发生了什么？"})
            first_line = (await pump(client))[k.NPC_TALK]
            assert "石像鬼" in first_line[k.TEXT]
            pending = asyncio.create_task(pump(client))
            await press_v()
            await asyncio.wait_for(first_started.wait(), 2)
            await press_v()
            await asyncio.wait_for(second_finished.wait(), 2)
            assert not pending.done()
            finish_first.set()
            speech = await asyncio.wait_for(pending, 2)
            assert speech[k.REPLY] == k.TRANSCRIPTION_REPLY
            assert speech[k.TRANSCRIPT] == "先等我说完。\n我们现在到农场了。"
            assert playback_pauses == [True] and not playback_stops

            await legacy(client, k.INPUT, **{k.INPUT: speech[k.TRANSCRIPT], k.CONTEXT: {
                "mantella_location": "寒犁农场", "mantella_gamedays": 45.9,
                "mantella_ingame_events": ["The location is now 灵魂石冢.", "石像鬼 hit 小帕."],
            }})
            line = (await pump(client))[k.NPC_TALK]
            assert "寒犁农场" in line[k.TEXT] and "石像鬼" not in line[k.TEXT]
            assert playback_pauses == [True, False] and playback_stops
            conv = services.sessions.get()
            assert all("找找灵魂石冢" not in item.text for item in conv.transcript)
            assert conv.context.location == "寒犁农场"
            assert conv._run.timings.voice_segments == 2

    run(replay(), timeout=12)
    live = [record.json for record in fake_llm.chat_requests() if record.json.get("stream")]
    last = json.dumps(live[-1]["messages"], ensure_ascii=False)
    assert last.index("先等我说完") < last.index("我们现在到农场了")
    assert "现在在寒犁农场" in last and "石像鬼 hit 小帕" not in last


@pytest.mark.parametrize("transcript,missing_handoff", [("  …。  ", False), ("算了", False), ("请等一下。", True)])
def test_ptt_without_new_input_resumes_the_delivered_line(fake_llm, tmp_path, monkeypatch, transcript, missing_handoff):
    monkeypatch.setattr(bethesda_http, "PTT_HANDOFF_SECONDS", 0.15)
    first = "沿着那条小路能走到河边。"
    second = "过桥以后，我们继续往北走。"
    fake_llm.script("npc-model", f.answer(first, second))
    with FakeTTS() as speech:
        settings = make_settings(fake_llm, game="skyrim", stt_service="openai", tts_service="openai",
                                 tts_url=speech.url + "/v1", voice_playback="local_stream",
                                 game_mod_voice_path=str(tmp_path / "voice"), actions_mode="off",
                                 ptt_min_press_seconds=0.06, poll_keepalive_seconds=0.3)

        async def replay():
            pressed = False
            loop = asyncio.get_running_loop()
            paused, transcribing, recognized = asyncio.Event(), asyncio.Event(), asyncio.Event()
            first_chunk, resumed_chunk = asyncio.Event(), asyncio.Event()
            release_first, finish_audio = threading.Event(), threading.Event()
            outputs = []

            class Output:
                def __init__(self, rate, _device):
                    self.rate = rate
                    self.chunks = []
                    self.aborted = False
                    outputs.append(self)

                def write(self, pcm):
                    self.chunks.append(pcm)
                    if self is outputs[0]:
                        if len(self.chunks) == 1:
                            loop.call_soon_threadsafe(first_chunk.set)
                            release_first.wait(5)
                        elif len(self.chunks) == 2:
                            loop.call_soon_threadsafe(resumed_chunk.set)
                            finish_audio.wait(5)

                def abort(self):
                    self.aborted = True

                def stop(self):
                    pass

                close = stop

            async def transcribe(_wav, _language, _names):
                transcribing.set()
                await recognized.wait()
                return transcript

            async with server(settings, tmp_path) as (client, services):
                playback = services.voice.playback
                set_paused = playback.set_paused

                def watch_pause(ident, value):
                    set_paused(ident, value)
                    if value:
                        paused.set()

                playback.set_paused = watch_pause
                playback.open_output = Output
                services.voice.listener.keys = lambda _title: lambda _code: pressed
                services.voice.listener.source = microphone_frames
                services.voice.recognition.transcribe = transcribe
                pending = None
                try:
                    await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC], k.INPUT_TYPE: "mantella_push_to_talk"})
                    await legacy(client, k.INPUT, **{k.INPUT: "接下来怎么走？"})
                    assert (await pump(client))[k.NPC_TALK][k.TEXT] == first
                    await asyncio.wait_for(first_chunk.wait(), 2)
                    conv = services.sessions.get()
                    assert conv.transcript[-1].text == first

                    pressed = True
                    pending = asyncio.create_task(pump(client, topic=1))
                    await asyncio.wait_for(paused.wait(), 2)
                    release_first.set()
                    await asyncio.sleep(0.9)
                    assert len(outputs[0].chunks) == 1 and not pending.done()
                    pressed = False
                    await asyncio.wait_for(transcribing.wait(), 2)
                    assert not pending.done() and conv.transcript[-1].text == first
                    status = await (await client.get("/v1/status")).json()
                    assert status["sessions"][0]["stage"] == "voice_input"

                    recognized.set()
                    if missing_handoff:
                        speech_reply = await asyncio.wait_for(pending, 2)
                        assert speech_reply[k.REPLY] == k.TRANSCRIPTION_REPLY
                        assert speech_reply[k.TRANSCRIPT] == transcript
                    await asyncio.wait_for(resumed_chunk.wait(), 2)
                    if missing_handoff:
                        # The game never echoed the transcript, and the delivered audio resumed without another poll.
                        pending = asyncio.create_task(pump(client, topic=1))
                    assert len(outputs) == 1 and not pending.done()
                    finish_audio.set()
                    assert (await asyncio.wait_for(pending, 2))[k.NPC_TALK][k.TEXT] == second
                    assert not outputs[0].aborted
                    assert sum(map(len, outputs[0].chunks)) == round(speech.seconds * outputs[0].rate) * 2
                    assert [line.text for line in conv.transcript if not line.is_player] == [first, second]
                finally:
                    release_first.set()
                    finish_audio.set()
                    if pending is not None and not pending.done():
                        pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)

        run(replay())
    assert len([req for req in fake_llm.chat_requests() if req.json.get("stream")]) == 1


def test_ptt_does_not_restart_an_in_progress_game_poll_timeout(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.hang_before_headers())
    settings = make_settings(fake_llm, game="skyrim", stt_service="openai", ptt_min_press_seconds=0.06,
                             poll_keepalive_seconds=0.45, actions_mode="off")

    async def replay():
        pressed = False
        polled = asyncio.Event()
        async with server(settings, tmp_path) as (client, services):
            services.voice.listener.source = microphone_frames
            services.voice.listener.keys = lambda _title: lambda _code: pressed
            poll = services.voice.playback.poll

            def watch_poll(conversation):
                poll(conversation)
                polled.set()

            services.voice.playback.poll = watch_poll
            await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC], k.INPUT_TYPE: "mantella_push_to_talk"})
            await legacy(client, k.INPUT, **{k.INPUT: "等一下。"})
            status = await (await client.get("/v1/status")).json()
            assert status["sessions"][0]["stage"] == "waiting_model"
            assert status["sessions"][0]["current_turn"] is not None

            pending = asyncio.create_task(legacy(client, k.CONTINUE, **{k.TOPIC: 1}))
            await asyncio.wait_for(polled.wait(), 2)
            await asyncio.sleep(0.26)
            assert not pending.done()
            pressed = True
            reply = await asyncio.wait_for(pending, 0.33)
            assert reply == {k.REPLY: k.NPC_TALK}
            assert (await (await client.get("/v1/status")).json())["sessions"][0]["stage"] == "voice_input"

    run(replay())


def test_native_first_audio_chunk_arrives_before_synthesis_completes(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("快听我说。"))

    async def replay():
        released = asyncio.Event()

        async def pcm(request):
            assert "Authorization" not in request.headers
            response = web.StreamResponse(headers={"Content-Type": "application/octet-stream"})
            await response.prepare(request)
            await response.write(b"\x01\x80" * 512)
            await asyncio.wait_for(released.wait(), 3)
            await response.write(b"\x07\x80" * 512)
            return response

        remote = web.Application()
        remote.router.add_post("/v1/audio/speech", pcm)
        runner = web.AppRunner(remote)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        try:
            port = runner.addresses[0][1]
            settings = make_settings(fake_llm, tts_service="openai", tts_url=f"http://127.0.0.1:{port}/v1",
                                     tts_output_format="pcm", tts_timeout=4)
            async with server(settings, tmp_path) as (client, _):
                async with client.post("/v1/sessions", json={
                    "actors": [{"name": "旅人", "is_player": True}, {"name": "小帕"}],
                    "options": {"stream_preview": True},
                }) as response:
                    path = "/v1/sessions/" + (await response.json())["session_id"] + "/stream"
                async with client.ws_connect(path) as socket:
                    assert (await socket.receive_json(timeout=2))["type"] == "player_turn"
                    await socket.send_json({"type": "input", "text": "什么事？", "request_id": "input-1"})
                    text = await socket.receive_json(timeout=2)
                    first = await socket.receive_json(timeout=2)
                    assert text["type"] == "text_delta" and first["type"] == "audio_chunk"
                    assert first["line_id"] == text["line_id"]
                    assert base64.b64decode(first["audio_base64"])[:2] == b"\x01\x80"
                    released.set()
                    for _ in range(3):
                        line = await socket.receive_json(timeout=2)
                        if line["type"] == "line_ready":
                            break
                    assert line["type"] == "line_ready" and not line["silent"]
                    await socket.send_json({"type": "playback", "line_id": line["line_id"]})
                    assert (await socket.receive_json(timeout=2))["type"] == "player_turn"
                    await socket.send_json({"type": "input", "text": "什么事？", "request_id": "input-1"})
        finally:
            released.set()
            await runner.cleanup()
    run(replay())
    prompts = [req for req in fake_llm.chat_requests() if req.json.get("stream")]
    assert len(prompts) == 1


def test_window_image_reaches_the_game_turn_once(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("确实，有东西。"), f.answer("从那扇门出去就到了。"))
    settings = make_settings(fake_llm, vision_mode="on_request", vision_window_title="Fixture")

    async def replay():
        async with server(settings, tmp_path) as (client, services):
            captures = []

            def capture(title, size):
                captures.append((title, size))
                return png_rgb(1, 1, b"\x20\x80\xaa\x00")

            services.vision.capture = capture
            await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC]})
            await legacy(client, k.INPUT, **{k.INPUT: "看看这扇门。"})
            assert (await pump(client))[k.REPLY] == k.NPC_TALK
            await pump(client)
            await legacy(client, k.INPUT, **{k.INPUT: "这条路通到哪里？"})
            assert (await pump(client))[k.REPLY] == k.NPC_TALK
            assert captures == [("Fixture", 1024)]
    run(replay())
    prompts = [req.json["messages"] for req in fake_llm.chat_requests() if req.json.get("stream")]
    assert any(isinstance(message["content"], list) for message in prompts[0])
    assert all(isinstance(message["content"], str) for message in prompts[1])


def test_local_speaker_starts_before_the_game_audio_file_is_ready(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("说完我们就出发。"))
    heard = threading.Event()

    class Output:
        def write(self, data):
            if any(data):
                heard.set()

        def close(self):
            pass

        stop = abort = close

    async def replay():
        continue_synthesis = asyncio.Event()
        send_first = asyncio.Event()

        async def pcm(request):
            out = web.StreamResponse(headers={"Content-Type": "application/octet-stream"})
            await out.prepare(request)
            await asyncio.wait_for(send_first.wait(), 2)
            await out.write(b"\x11\x11" * 256)
            await asyncio.wait_for(continue_synthesis.wait(), 2)
            await out.write(b"\x22\x22" * 256)
            return out

        service = web.Application()
        service.router.add_post("/v1/audio/speech", pcm)
        runner = web.AppRunner(service)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        try:
            port = runner.addresses[0][1]
            settings = make_settings(fake_llm, tts_service="openai", tts_url=f"http://127.0.0.1:{port}/v1",
                                     tts_output_format="pcm", tts_timeout=4, voice_playback="first_line_local",
                                     game="skyrim", game_mod_voice_path=str(tmp_path / "voice"))
            async with server(settings, tmp_path) as (client, services):
                services.voice.playback.open_output = lambda *_: Output()
                await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC]})
                await legacy(client, k.INPUT, **{k.INPUT: "什么时候出发？"})
                pending = asyncio.create_task(pump(client))
                for _ in range(50):
                    if services.voice.playback._polling is not None:
                        break
                    await asyncio.sleep(0.01)
                send_first.set()
                assert await asyncio.to_thread(heard.wait, 1)
                assert not pending.done()
                continue_synthesis.set()
                line = (await pending)[k.NPC_TALK]
                with wave.open(line[k.VOICE_FILE], "rb") as delivered:
                    assert not any(delivered.readframes(delivered.getnframes()))
        finally:
            send_first.set()
            continue_synthesis.set()
            await runner.cleanup()

    run(replay())


def test_voice_filler_returns_to_game_without_entering_transcript(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("从龙堡出发，沿路往北走。", delay=0.9))
    with FakeTTS() as speech:
        settings = make_settings(fake_llm, game="skyrim", tts_service="openai", tts_url=speech.url + "/v1",
                                 reply_filler_seconds=0.1, llm_give_up_after=3,
                                 game_mod_voice_path=str(tmp_path / "voice"))

        async def replay():
            async with server(settings, tmp_path) as (client, services):
                await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC], k.INPUT_TYPE: "mantella_push_to_talk"})
                await legacy(client, k.INPUT, **{k.INPUT: "怎么过去？"})
                first = (await pump(client))[k.NPC_TALK]
                assert first[k.TEXT] == "嗯？"
                answer = (await pump(client))[k.NPC_TALK]
                assert "龙堡" in answer[k.TEXT]
                transcript = services.sessions.get().transcript
                assert len(transcript) == 2 and all(line.text != "嗯？" for line in transcript)
        run(replay())
