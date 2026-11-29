"""Time native session input to a playable WAV and to delivery of a direct command, on loopback.

Run from the checkout with python -m tools.measure_realtime (requires the test dependencies).
The scripted model pauses for 350 ms between two complete sentences. The TTS waits 80 ms.
"""
import asyncio
import math
import statistics
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from tests.engine.helpers import make_settings
from tests.fakes.fake_openai import FakeOpenAI, answer
from tests.fakes.fake_tts import FakeTTS
from tests.test_game_protocols import server


async def measure():
    with TemporaryDirectory() as folder, FakeOpenAI(answer("我听清了。", "我们出发吧。", gap=0.35)) as llm, FakeTTS(0.15) as tts:
        tts.script(("slow", 0.08))
        settings = make_settings(llm, tts_service="openai", tts_url=tts.url + "/v1")
        async with server(settings, Path(folder), native_only=True) as (client, _):
            for game in ("skyrim", "fallout4"):
                voice, action = [], []
                for index in range(12):
                    for phrase, kind, timings in (("我们去哪儿？", "line", voice), ("在这里等我。", "action", action)):
                        response = await client.post("/v1/sessions", json={"game": game, "world_id": f"trial-{index}",
                            "actors": [{"name": "Player", "is_player": True}, {"name": "Piper"}],
                            "options": {"actions": ["wait_here"]}})
                        route = "/v1/sessions/" + (await response.json())["session_id"]
                        try:
                            started = perf_counter()
                            response = await client.post(route + "/input", json={"text": phrase})
                            assert response.status == 202
                            event = await (await client.get(route + "/next?hold_turn=1&wait=3")).json()
                            assert event["type"] == kind, event
                            if kind == "line":
                                audio = await (await client.get(event["audio_url"])).read()
                                assert audio.startswith(b"RIFF")
                            else:
                                assert event["actions"][0]["name"] == "wait_here"
                            timings.append(1000 * (perf_counter() - started))
                        finally:
                            await client.delete(route)
                for label, values in (("first WAV", voice), ("wait action", action)):
                    print(f"{game} {label} n={len(values)} median={statistics.median(values):.1f} ms "
                          f"p90={sorted(values)[math.ceil(.90 * len(values)) - 1]:.1f} ms", flush=True)


if __name__ == "__main__":
    asyncio.run(measure())
