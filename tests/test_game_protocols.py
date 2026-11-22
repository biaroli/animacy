from __future__ import annotations

import asyncio
import io
import json
import time
import wave
from contextlib import asynccontextmanager

import aiohttp
from aiohttp import web

from animacy.app import Services, create_app
from animacy.core.secrets import resolve
from animacy.core.settings import Settings
from animacy.engine.characters import Character
from animacy.games.character_db import CharacterDB
from animacy.games.importer import import_setup
from animacy.games.profiles import get_profile
from animacy.protocols.fo4vr_bridge import FILENAME
from animacy.protocols import bethesda_keys as k
from tests.engine.helpers import make_settings
from tests.fakes import fake_openai as f
from tests.helpers import run


PLAYER = {"mantella_actor_baseid": 7, "mantella_actor_refid": 20, "mantella_actor_name": "旅人",
          "mantella_actor_is_player": True, "mantella_actor_gender": 1, "mantella_actor_race": "NordRace",
          "mantella_actor_voicetype": "[VoiceType <FemaleEvenToned (00013ADD)>]", "mantella_actor_relationshiprank": 0,
          "mantella_actor_is_in_combat": False, "mantella_actor_is_enemy": False,
          "mantella_actor_custom_values": {"mantella_pc_description": "", "mantella_pc_voiceplayerinput": False},
          "mantella_equipment": {"body": "法师长袍", "head": ""}}
NPC = {"mantella_actor_baseid": 0xFE18380E - 2**32, "mantella_actor_refid": 0xFE183810 - 2**32,
       "mantella_actor_name": "小帕", "mantella_actor_gender": 1, "mantella_actor_race": "NordRace",
       "mantella_actor_voicetype": "[VoiceType <FemaleEvenToned (00013ADD)>]", "mantella_actor_custom_values": None,
       "mantella_actor_is_player": False, "mantella_actor_relationshiprank": 4, "mantella_actor_is_in_combat": False,
       "mantella_actor_is_enemy": False, "mantella_equipment": {}}


@asynccontextmanager
async def server(settings, tmp_path, **kwargs):
    services = Services(settings, tmp_path, **kwargs)
    runner = web.AppRunner(create_app(services), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    port = runner.addresses[0][1]
    try:
        async with aiohttp.ClientSession(base_url=f"http://127.0.0.1:{port}") as client:
            yield client, services
    finally:
        await runner.cleanup()


async def legacy(client, kind, **data):
    async with client.post("/MaNtElLa", json={k.REQUEST: kind, **data}) as response:
        assert response.status == 200
        return await response.json()


async def pump(client, topic=2):
    for _ in range(50):
        item = await legacy(client, k.CONTINUE, **{k.TOPIC: topic})
        if item != {k.REPLY: k.NPC_TALK}:
            return item
    raise AssertionError("The game never got a line or turn boundary")


def test_game_microphone_honors_server_push_to_talk(fake_llm, tmp_path):
    async def replay():
        async with server(make_settings(fake_llm, input_mode="ptt"), tmp_path) as (client, services):
            actors = {k.ACTORS: [PLAYER, NPC]}
            for mode, expected in (("mic_input", "ptt"), ("text_input", "text")):
                result = await legacy(client, k.START, **actors, **{k.INPUT_TYPE: "mantella_" + mode})
                assert result[k.REPLY] == k.STARTED
                assert services.sessions.get().input_mode == expected
            await legacy(client, k.INPUT, **{k.INPUT_TYPE: "mantella_mic_input"})
            assert services.sessions.get().input_mode == "ptt"
    run(replay())


def test_import_elevenlabs_voices_without_copying_the_key(tmp_path, monkeypatch):
    ini = tmp_path / "config.ini"
    key, changed_key = "original-key-01234", "updated-key-56789"
    text = ('[TTS]\ncustom_tts_provider=ElevenLabs\ncustom_tts_model=eleven_flash_v2_5\n'
            'custom_tts_voice_map={"小帕":"dragon-voice"}\ncustom_tts_api_key=' + key + '\n\n'
            '[STT]\ncustom_stt_provider=ElevenLabs\nptt_enabled=True\nptt_hotkey=V\n')
    ini.write_text(text, encoding="utf-8-sig")
    dest = tmp_path / "animacy"
    assert import_setup([], dest, voice_config=ini, dry_run=True).voice_mappings == 1
    assert not dest.exists()
    import_setup([], dest, voice_config=ini)
    settings = Settings(dest / "settings.json")
    assert settings["tts_voice_map"] == {"小帕": "dragon-voice"}
    assert settings["input_mode"] == "ptt" and settings["ptt_hotkey"] == "V"
    assert settings["stt_service"] == "elevenlabs"
    assert key not in settings.path.read_text(encoding="utf-8")
    assert resolve(settings["tts_api_key"]) == key
    ini.write_text(text.replace(key, changed_key), encoding="utf-8")
    assert resolve(settings["tts_api_key"]) == changed_key

    voice_key = tmp_path / "voice key.txt"
    voice_key.write_text(key, encoding="utf-8")
    ini.write_text(text.replace(key, 'file:"voice key.txt"'), encoding="utf-8")
    assert resolve(settings["tts_api_key"]) == key

    monkeypatch.setenv("TEST_IMPORTED_VOICE_KEY", changed_key)
    ini.write_text(text.replace(key, "env:TEST_IMPORTED_VOICE_KEY"), encoding="utf-8")
    assert resolve(settings["tts_api_key"]) == changed_key


def test_game_protocol_backup_timeout_and_voice_drop(fake_llm, second_llm, tmp_path):
    fake_llm.script("npc-model", f.hang_before_headers())
    fake_llm.script("backup", f.hang_before_headers())
    second_llm.script("other", f.answer("我们到了，旅人。"), f.hang_before_headers())
    voice = tmp_path / "game-voice"
    settings = make_settings(fake_llm, game="skyrim", game_mod_voice_path=str(voice),
                             automatic_greeting=True, llm_backup_after=0.1, llm_give_up_after=0.85,
                             llm_backup_models=f"backup, other@{second_llm.base_url}",
                             poll_keepalive_seconds=0.08)

    async def replay():
        async with server(settings, tmp_path) as (client, services):
            assert (await legacy(client, k.INIT))[k.REPLY] == k.INITIALIZED
            assert (await legacy(client, k.CONTINUE))[k.REPLY] == k.END
            async with client.post("/mantella", data="{") as response:
                assert (await response.json())[k.REPLY] == "error"
            assert (await legacy(client, "unknown"))[k.REPLY] == "error"
            start = await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC], k.WORLD: "Replay",
                                                     k.CONTEXT: {"mantella_location": "龙堡"}})
            assert start[k.REPLY] == k.STARTED
            conversation = services.sessions.get()
            assert conversation.roster.npcs[0].ref_id == "FE183810"
            assert (await legacy(client, k.CONTINUE)) == {k.REPLY: k.NPC_TALK}
            row = (await pump(client))[k.NPC_TALK]
            assert row[k.SPEAKER] == "小帕" and "到了" in row[k.TEXT] and row[k.TOPIC] == 2
            path = voice / "MantellaVoice00" / "MantellaDi_MantellaDialogu_0018B644_1.wav"
            with wave.open(str(path), "rb") as audio:
                assert audio.getnchannels() == 1 and audio.getnframes() > 0
            assert (await pump(client))[k.REPLY] == k.PLAYER_TALK
            started = time.monotonic()
            assert (await legacy(client, k.INPUT, **{k.INPUT: "你看到雪了吗？"}))[k.REPLY] == k.NPC_TALK
            assert (await pump(client))[k.REPLY] == k.PLAYER_TALK
            assert time.monotonic() - started < 2.0
            assert (await legacy(client, k.END, **{k.TIMESTAMP: 35.5}))[k.REPLY] == k.END
            await conversation.wait_saved(3)
            records = list((tmp_path / "worlds" / "Replay").rglob("transcripts/*.json"))
            assert len(records) == 1
            assert json.loads(records[0].read_text(encoding="utf-8"))["game_days"] == 35.5

    run(replay())
    assert fake_llm.chat_requests("npc-model")[0].closed_at is not None
    assert fake_llm.chat_requests("backup")[0].closed_at is not None


def test_native_acknowledges_only_heard_lines_and_keeps_sessions_separate(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.answer("第一句必须听清楚。"), f.answer("来自另一场对话。"))

    async def replay():
        async with server(make_settings(fake_llm), tmp_path) as (client, services):
            async def start(name):
                async with client.post("/v1/sessions", json={"game": "generic", "world_id": name, "actors": [
                    {"name": "旅人", "is_player": True}, {"name": name, "ref_id": "00000023"}]}) as response:
                    assert response.status == 201
                    return "/v1/sessions/" + (await response.json())["session_id"]

            a = await start("甲")
            b = await start("乙")
            await client.post(a + "/context", json={"events": [
                {"text": "旧天气", "key": "weather", "context_only": True},
                {"text": "新天气", "key": "weather", "context_only": True},
            ], "reply": True})
            assert (await (await client.get(a + "/next")).json())["type"] == "player_turn"
            assert (await client.post(a + "/input", json={"text": "问甲"})).status == 202
            line = await (await client.get(a + "/next?wait=2")).json()
            assert line["type"] == "line"
            assert (await (await client.get(a + "/next?wait=0")).json())["type"] == "keepalive"
            async with client.get(line["audio_url"]) as response:
                with wave.open(io.BytesIO(await response.read())) as decoded:
                    assert decoded.getnframes() > 0
            ca = services.sessions.get(a.split("/")[-1])
            assert all(item.is_player for item in ca.transcript)
            assert (await client.post(a + "/interrupt", json={"line_id": line["line_id"],
                                                              "played_ms": 500 * line["duration"]})).status == 200
            assert ca.transcript[-1].text.endswith("…") and ca.transcript[-1].text != line["text"]
            assert (await client.post(a + "/playback", json={"line_id": line["line_id"]})).status == 409
            async with client.ws_connect(b + "/stream") as socket:
                assert (await socket.receive_json(timeout=2))["type"] == "player_turn"
                await socket.send_json({"type": "input", "text": "问乙"})
                reply = await socket.receive_json(timeout=2)
                assert reply["type"] == "line_ready" and reply["speaker"] == "乙"
                await socket.send_json({"type": "playback", "line_id": reply["line_id"]})
                assert (await socket.receive_json(timeout=2))["type"] == "player_turn"
                await client.delete(b)
                assert (await socket.receive_json(timeout=2))["type"] == "end"
            await client.delete(a)
    run(replay())
    bodies = [json.dumps(record.json, ensure_ascii=False) for record in fake_llm.chat_requests()
              if record.json.get("stream")]
    assert "问甲" in bodies[0] and "新天气" in bodies[0] and "旧天气" not in bodies[0]
    assert "问乙" in bodies[1] and "问甲" not in bodies[1]


def test_file_bridge_and_listen_address_token(fake_llm, tmp_path):
    settings = make_settings(fake_llm, game="fallout4vr", fo4vr_bridge_folder=str(tmp_path), access_token="test-token")
    exchange = tmp_path / FILENAME
    exchange.write_text(json.dumps({"Mantella_Route": "Mantella", "Mantella_Request_Type": k.INIT}), encoding="utf-8")

    async def replay():
        async with server(settings, tmp_path, host="0.0.0.0") as (client, _):
            assert (await client.get("/v1/info")).status == 401
            assert (await client.get("/v1/info", headers={"Authorization": "Bearer test-token"})).status == 200
            for _ in range(60):
                reply = json.loads(exchange.read_text(encoding="utf-8"))
                if reply.get(k.REPLY) == k.INITIALIZED:
                    break
                await asyncio.sleep(0.02)
            assert reply == {k.REPLY: k.INITIALIZED}
    run(replay())


def test_light_form_matching_and_read_only_import(fake_llm, tmp_path):
    source = tmp_path / "source"
    data = source / "data" / "Skyrim"
    source_summary = data / "conversations" / "Save" / "小帕 - 000810" / "小帕_summary_1.txt"
    source_summary.parent.mkdir(parents=True)
    source_summary.write_text("我们昨天去过龙堡。", encoding="utf-8")
    table = data / "skyrim_characters.csv"
    table.write_bytes("name,base_id,race,bio\n小帕,FE18380E,NordRace,记得这张表。".encode("gbk"))
    snapshot = {p.relative_to(source): p.read_bytes() for p in source.rglob("*") if p.is_file()}
    dest = tmp_path / "dest"
    assert import_setup([source], dest, dry_run=True).memories == 1 and not dest.exists()
    assert import_setup([source], dest).as_dict() == {"overrides": 0, "tables": 1, "summary_files": 1, "memories": 1}
    assert import_setup([source], dest).memories == 0
    assert {p.relative_to(source): p.read_bytes() for p in source.rglob("*") if p.is_file()} == snapshot

    from animacy.core.settings import Settings
    settings = Settings(dest / "settings.json")
    db = CharacterDB(get_profile("skyrim"), settings, dest)
    npc = Character("小帕", base_id="FE18380E", ref_id="FE183810", race="NordRace")
    assert db.enrich(npc, "zh").bio == "记得这张表。"
    assert db.lookup(Character("小帕", base_id="FE1FF80E", race="NordRace")) is None
    services = Services(make_settings(fake_llm), dest)
    assert services.memory.entries("Save", npc)[0]["text"] == "我们昨天去过龙堡。"
    assert len(get_profile("fallout4").cut_text("要" * 500).encode("utf-8")) < 448


def test_complete_first_sentence_does_not_wait_for_stream_timeout(fake_llm, tmp_path):
    fake_llm.script("npc-model", f.stall_mid_stream("小帕：我们已经到龙堡了。"))
    settings = make_settings(fake_llm, llm_idle_timeout=2, first_line_grace_ms=100)

    async def replay():
        async with server(settings, tmp_path) as (client, _):
            await legacy(client, k.START, **{k.ACTORS: [PLAYER, NPC]})
            await legacy(client, k.INPUT, **{k.INPUT: "我们到了吗？"})
            first = await asyncio.wait_for(pump(client), 1.0)
            assert "到龙堡" in first[k.NPC_TALK][k.TEXT]
            assert (await pump(client))[k.REPLY] == k.PLAYER_TALK
    run(replay())
