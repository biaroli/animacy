from __future__ import annotations

from animacy.core.settings import definitions
from animacy.engine.characters import Character
from tests.engine.helpers import make_settings
from tests.helpers import run
from tests.test_game_protocols import server


def test_service_log_is_bounded_and_masks_credentials(fake_llm, tmp_path, monkeypatch):
    plugin = tmp_path / "Animacy.log"
    monkeypatch.setattr("animacy.ui.api.native_plugin_log", lambda _game: plugin)
    async def replay():
        async with server(make_settings(fake_llm), tmp_path) as (client, _):
            empty = await client.get("/v1/logs/service")
            assert empty.status == 200
            path = tmp_path / "logs" / "animacy.log"
            path.parent.mkdir(exist_ok=True)
            path.write_text("旧" * 70000 + "\n" + "\n".join(str(n) for n in range(201))
                            + "\nAuthorization: Bearer example-123456789", encoding="utf-8")
            result = await client.get("/v1/logs/service")
            lines = (await result.text()).splitlines()
            assert result.headers["Cache-Control"] == "no-store"
            assert len(lines) == 200 and lines[0] == "2" and "example-123456789" not in lines[-1]
            plugin.write_text("F4SE plugin loaded", encoding="utf-8")
            assert await (await client.get("/v1/logs/plugin")).text() == "F4SE plugin loaded"
            assert (await client.get("/v1/logs/settings.json")).status == 404
    run(replay())


def test_settings_ui_schema_save_and_secret_redaction(fake_llm, tmp_path):
    value = "voice-test-key-never-echo"
    settings = make_settings(fake_llm)

    async def replay():
        async with server(settings, tmp_path) as (client, _):
            for path in ("/ui", "/ui/"):
                async with client.get(path) as response:
                    page = await response.text()
                    assert response.status == 200 and "<title>Animacy</title>" in page
                    assert 'rel="icon" href="/ui/static/logo.png"' in page
            schema = await (await client.get("/v1/settings/schema")).json()
            assert {row["key"] for row in schema["settings"]} == {row.key for row in definitions()}
            assert all(row["label_zh"] and row["label_en"] for row in schema["settings"])
            async with client.put("/v1/settings", json={"tts_api_key": value, "server_port": 40111}) as response:
                assert response.status == 200
                assert value not in await response.text()
                body = await response.json()
                assert body["restart_required"] == ["server_port"]
                assert body["values"]["tts_api_key"] == {"set": True, "source": "literal"}
            assert value not in await (await client.get("/v1/settings")).text()
            assert value not in await (await client.get("/v1/status")).text()
            assert (await client.put("/v1/settings", json={"tts_speed": 1e9})).status == 400
            probe = await (await client.post("/v1/test/llm")).json()
            assert probe["models"][0]["ok"]
            assert (await client.get("/v1/settings", headers={"Origin": "http://foreign.test"})).status == 403
    run(replay())


def test_status_updates_when_ai_paused(fake_llm, tmp_path):
    async def replay():
        async with server(make_settings(fake_llm), tmp_path) as (client, _):
            async with client.ws_connect("/v1/status/stream") as stream:
                assert (await stream.receive_json(timeout=2))["ai_enabled"]
                response = await client.post("/v1/sessions", json={"actors": [{"name": "NPC"}]})
                assert response.status == 201
                assert (await stream.receive_json(timeout=2))["sessions"]
                put = await client.put("/v1/settings", json={"ai_enabled": False})
                assert put.status == 200
                update = await stream.receive_json(timeout=2)
                assert not update["ai_enabled"]
                if update["sessions"]:
                    assert not (await stream.receive_json(timeout=2))["sessions"]
                stopped = await client.post("/v1/sessions", json={"actors": [{"name": "NPC"}]})
                assert stopped.status == 503
    run(replay())


def test_character_override_and_versioned_summary_edits(fake_llm, tmp_path):
    async def replay():
        async with server(make_settings(fake_llm), tmp_path) as (client, services):
            result = await client.put("/v1/characters", json={"name": "旅店老板", "ref_id": "0000AABB",
                                                               "bio": "记得曾经有过一场火灾。", "voice_model": "nova"})
            assert result.status == 200
            db = services.character_db(services.profile.id)
            character = db.enrich(Character("旅店老板", ref_id="0000AABB"), "zh")
            assert character.voice == "nova" and "火灾" in character.bio
            await services.memory._append("世界", character.name, character.ref_id,
                                          {"text": "昨天去过农场。", "conversation_id": "c1"})
            index = await (await client.get("/v1/memory")).json()
            folder = index["folders"][0]
            from urllib.parse import quote
            path = "/v1/memory/" + quote(folder["world"]) + "/" + quote(folder["character"])
            before = (await (await client.get(path)).json())["memories"][0]
            assert (await client.put(path + "/" + before["id"], json={"text": "昨天在农场帮忙。"})).status == 200
            assert (await client.delete(path + "/" + before["id"])).status == 409
            current = (await (await client.get(path)).json())["memories"][0]
            assert "帮忙" in current["text"]
            assert (await client.delete(path + "/" + current["id"])).status == 200
    run(replay())
