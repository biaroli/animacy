"""Run the same game requests against Animacy and, optionally, an isolated copy of a reference server
executable, then compare the results."""
from __future__ import annotations

import argparse
import asyncio
import configparser
import itertools
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import time
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime
from pathlib import Path

import aiohttp

from animacy.core.files import atomic_write_json
from animacy.llm.tokens import count_messages
from animacy.protocols import bethesda_keys as k
from tests.fakes import fake_openai as f
from tests.fakes.fake_tts import FakeTTS
from tests.test_game_protocols import NPC, PLAYER

ROOT = Path(__file__).resolve().parents[1]
ACTORS = [PLAYER, NPC]
THIRD_NPC = {**NPC, "mantella_actor_name": "傲达威英", "mantella_actor_baseid": 0xAB40830F - 2**32,
             "mantella_actor_refid": 0xAB408311 - 2**32}
CTX = {k.CONTEXT: {"mantella_location": "龙堡", "mantella_time": 15,
                   "mantella_gamedays": 41.6, "mantella_ingame_events": []}}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def listing(path: Path) -> dict:
    files = {}
    for file in path.rglob("*"):
        if file.is_file():
            stat = file.stat()
            files[str(file.relative_to(path))] = (stat.st_size, stat.st_mtime_ns)
    return files


def mantle_config(install: Path, work: Path, port: int, llm, tts, extra, game: str) -> tuple[list[str], Path]:
    exe = work / "MantellaSoftware"
    exe.mkdir()
    shutil.copy2(install / "Mantella.exe", exe / "Mantella.exe")
    for folder in ("_internal", "src", "data"):
        if (install / folder).is_dir():
            shutil.copytree(install / folder, exe / folder, ignore=shutil.ignore_patterns(
                "piper", "moonshine", "whisper", "*SECRET*", "secret_keys*", ".env", "personas", "*.log"))
    data = work / "userdata"
    data.mkdir()
    mod = work / "game"
    mod.mkdir()
    (mod / "Sound" / "Voice" / "Mantella.esp" / "MantellaVoice00").mkdir(parents=True)
    (exe / "custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {data}\n", encoding="utf-8")
    # The executable may require these files even when using unauthenticated local fake providers.
    (data / "GPT_SECRET_KEY.txt").write_text("animacy-comparison-fixture", encoding="utf-8")
    config = configparser.ConfigParser(interpolation=None)
    config.read_dict({
        "Game": {"game": {"skyrim": "Skyrim", "skyrimvr": "SkyrimVR"}[game],
                 "skyrim_mod_folder": str(mod), "skyrimvr_mod_folder": str(mod)},
        "LLM": {"llm_api": llm.base_url, "model": "npc-main",
                "custom_llm_backup_model": f"backup, third@{extra.base_url}", "custom_llm_backup_after": "1.0",
                "custom_token_count": "32768", "summary_llm_enabled": "False", "random_llm_enabled": "False",
                "narration_handling": "Cut narrations"},
        "TTS": {"tts_service": "Custom API", "custom_tts_provider": "OpenAI-Compatible",
                "custom_tts_url": tts.url + "/v1", "custom_tts_model": "fake-speech",
                "custom_tts_voice_map": '{"default": "alloy"}', "custom_tts_timeout": "2",
                "custom_tts_retries": "2", "custom_tts_audio_format": "wav", "custom_tts_warmup": "False",
                "custom_tts_silence_on_failure": "True", "fast_response_mode": "True",
                "facefx_folder": str(mod / "Sound" / "Voice" / "Processing")},
        "STT": {"stt_service": "Custom API", "custom_stt_provider": "OpenAI-Compatible",
                "custom_stt_url": tts.url + "/v1"},
        "Vision": {"vision_enabled": "False", "save_screenshot": "False"},
        "Actions": {"advanced_actions_enabled": "True"},
        "Language": {"language": "zh"},
        "Startup": {"auto_launch_ui": "False", "remove_mei_folders": "False"},
        "Other": {"port": str(port), "automatic_greeting": "True", "save_audio_data_to_character_folder": "False",
                  "enable_telemetry": "False"},
    })
    with (data / "config.ini").open("w", encoding="utf-8") as out:
        config.write(out)
    return [str(exe / "Mantella.exe")], data


def animacy_config(work: Path, port: int, llm, tts, extra, game: str) -> tuple[list[str], Path]:
    data = work / "userdata"
    data.mkdir()
    atomic_write_json(data / "settings.json", {
        "game": game, "game_mod_voice_path": str(work / "game" / "Mantella.esp"),
        "llm_api_url": llm.base_url, "llm_model": "npc-main", "llm_backup_after": 1.0, "llm_give_up_after": 60.0,
        "llm_backup_models": f"backup, third@{extra.base_url}", "tts_service": "openai", "tts_url": tts.url + "/v1",
        "tts_voice": "alloy", "tts_model": "fake-speech", "tts_timeout": 2, "language": "zh",
    })
    return [sys.executable, "-m", "animacy", "serve", "--data-dir", str(data), "--port", str(port)], data


@asynccontextmanager
async def start_server(work: Path, port: int, command: list[str]):
    scratch = work / "temp"
    scratch.mkdir()
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "ANIMACY_DATA_DIR": str(work / "userdata"),
           "TEMP": str(scratch), "TMP": str(scratch)}
    out_path = work / "console.log"
    with out_path.open("wb") as output:
        process = subprocess.Popen(command, cwd=ROOT if command[0] == sys.executable else Path(command[0]).parent,
                                   env=env, stdout=output, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            async with aiohttp.ClientSession(base_url=f"http://127.0.0.1:{port}",
                                             timeout=aiohttp.ClientTimeout(total=65)) as client:
                for _ in range(150):
                    if process.poll() is not None:
                        raise RuntimeError(f"Exited with code {process.returncode}. See {out_path}")
                    try:
                        async with client.post("/mantella", json={k.REQUEST: k.INIT},
                                               timeout=aiohttp.ClientTimeout(total=1.5)) as response:
                            result = await response.json()
                            if result.get(k.REPLY) == k.INITIALIZED:
                                break
                            if result.get(k.REPLY) == "error":
                                raise RuntimeError(f"Initialization failed: {result.get(k.MESSAGE)}. See {out_path}")
                    except (aiohttp.ClientError, asyncio.TimeoutError):
                        await asyncio.sleep(0.2)
                else:
                    raise RuntimeError(f"No initialize reply before deadline. See {out_path}")
                yield client, process.pid
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    await asyncio.to_thread(process.wait, 6)
                except subprocess.TimeoutExpired:
                    process.kill()
                    await asyncio.to_thread(process.wait, 6)


class Driver:
    def __init__(self, client, llm, alternate, tts, data: Path, pause: float):
        self.client, self.llm, self.alt, self.tts = client, llm, alternate, tts
        self.data = data
        self.pause = pause
        self.result = {}
        self.calls: list[dict] = []

    async def post(self, kind: str, **params):
        started = time.monotonic()
        async with self.client.post("/mantella", json={k.REQUEST: kind, **params}) as response:
            try:
                data = await response.json(content_type=None)
            except (ValueError, aiohttp.ClientError):
                data = {}
            self.calls.append({"request": kind, "http": response.status,
                               "elapsed_s": round(time.monotonic() - started, 3), "reply": data})
            return data

    async def begin(self, world, actors=None):
        reply = await self.post(k.START, **{k.WORLD: world, k.ACTORS: actors or ACTORS,
                                           k.INPUT_TYPE: "mantella_text_input", **CTX})
        if reply.get(k.REPLY) != k.STARTED:
            raise RuntimeError("The server did not start the conversation")

    async def run_turn(self, text=None):
        since = time.monotonic()
        if text is not None:
            await self.post(k.INPUT, **{k.INPUT: text, **CTX})
        times, lines, speakers = [], [], []
        topic = 1
        for _ in range(30):
            data = await self.post(k.CONTINUE, **{k.TOPIC: topic})
            kind = data.get(k.REPLY)
            line = data.get(k.NPC_TALK)
            if line:
                times.append(time.monotonic() - since)
                lines.append(line.get(k.TEXT, ""))
                speakers.append(line.get(k.SPEAKER, ""))
                topic = 3 - topic
            elif kind not in (k.NPC_TALK, k.NPC_ACTION):
                break
        return {"first_line_s": round(times[0], 3) if times else None,
                "total_s": round(time.monotonic() - since, 3),
                "gaps_s": [round(b - a, 3) for a, b in itertools.pairwise(times)], "lines": lines,
                "speakers": speakers, "reply_type": kind}

    def models(self, main=None, backup=None, third=None):
        self.llm.script("npc-main", main or f.answer("小帕：我们就在龙堡。"))
        self.llm.script("backup", backup or f.answer("小帕：备用路线经过龙堡。"))
        self.alt.script("third", third or f.answer("小帕：第三个模型已经回答。"))

    async def scenario(self, key):
        turn_data = {}
        self.models()
        self.tts.script("ok")
        if key == "S2":
            self.models(f.hang_before_headers(), f.hang_before_headers())
        elif key == "S3":
            self.models(f.hang_before_headers(), f.hang_before_headers(), f.hang_before_headers())
        elif key == "S4":
            self.models(f.status(429, {"error": {"message": "Your credits reset in 1 hours"}}))
        elif key == "S5":
            self.models(f.stall_mid_stream("小帕：先听我把这个消息说清楚。"))
        elif key == "S6":
            self.llm.script("npc-main", f.json_body("小帕：已经收到。"), f.malformed_sse("小帕：坏帧之后还能回复。"))
        elif key == "S7":
            self.tts.script("hang", "500", "ok")
        elif key == "S13":
            self.models(f.answer("小帕：我去过那里。\n", "傲达威英：我后来才到。"))
        elif key == "S16":
            self.tts.script(("slow", 0.3))
            self.models(f.answer("小帕：我见到一队士兵。", "他们去了城外。", "我可以带路。", gap=0.32))

        if key == "S12":
            async with self.client.post("/mantella", data="{") as response:
                turn_data["malformed_http"] = response.status
            turn_data["unknown"] = await self.post("bad_request")
            turn_data["pass"] = (await self.post(k.INIT)).get(k.REPLY) == k.INITIALIZED
            return turn_data

        await self.begin(key, ACTORS + [THIRD_NPC] if key == "S13" else ACTORS)
        if key == "S9":
            await asyncio.sleep(self.pause)
        turn = await self.run_turn()
        turn_data["turns"] = [turn]
        if key == "S8":
            self.models(f.answer("小帕：两个问题我都听见了。", delay=1.2))
            await self.post(k.INPUT, **{k.INPUT: "先问档案甲", **CTX})
            await self.post(k.INPUT, **{k.INPUT: "再问档案乙", **CTX})
            turn_data["turns"].append(await self.run_turn())
        if key == "S10":
            await self.begin("S10-replaced")
            turn_data["turns"].append(await self.run_turn())
        count = {"S1": 1, "S4": 1, "S6": 1, "S11": 4, "S14": 50, "S15": 10, "S16": 5}.get(key, 0)
        for i in range(count):
            if key in ("S1", "S11", "S14", "S15"):
                self.models(f.answer(f"小帕：第 {i + 1} 个信使到了，正在等你的答复。"))
            elif key == "S16":
                self.models(f.answer(f"小帕：第 {i + 1} 支队伍到了。", f"他们要在 {i + 1} 号城门集合。",
                                     f"出发前取 {i + 2} 支火把。", gap=0.32))
            turn_data["turns"].append(await self.run_turn(f"第 {i + 1} 轮，附近有什么消息？"))
        turn_data["ended"] = (await self.post(k.END, **{k.TIMESTAMP: 42.0})).get(k.REPLY)

        if key == "S11":
            folders = (self.data / "worlds" / "S11", self.data / "data" / "Skyrim" / "conversations" / "S11")
            saved = []
            for _ in range(40):
                saved = list(folders[0].rglob("summaries.jsonl")) + list(folders[1].rglob("*_summary_*.txt"))
                if saved:
                    break
                await asyncio.sleep(0.1)
            turn_data["summary_saved"] = any(path.stat().st_size > 0 for path in saved)
        lines = [value for item in turn_data["turns"] for value in item["lines"]]
        turn_data["pass"] = (
            turn["reply_type"] == k.PLAYER_TALK and not lines if key == "S3" else
            bool(lines) and turn_data["ended"] == k.END and turn_data.get("summary_saved", True)
        )
        if key == "S2":
            turn_data["pass"] &= bool(lines and "第三个模型" in lines[0])
        if key == "S13":
            turn_data["pass"] &= {"小帕", "傲达威英"} <= set(turn["speakers"])
        if key in ("S1", "S14", "S15", "S16"):
            turn_data["pass"] &= all(item["lines"] and item["reply_type"] == k.PLAYER_TALK
                                     for item in turn_data["turns"])
        if key == "S5":
            turn_data["pass"] &= turn["reply_type"] == k.PLAYER_TALK
        return turn_data

    async def all(self, selected, output: Path):
        for key in selected:
            self.calls = []
            llm_start = len(self.llm.requests), len(self.alt.requests)
            tts_start = len(self.tts.requests)
            try:
                result = await self.scenario(key)
            except (RuntimeError, aiohttp.ClientError, asyncio.TimeoutError) as error:
                result = {"pass": False, "error": str(error) or type(error).__name__}
                try:
                    await asyncio.wait_for(self.post(k.END), 3)
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    pass
            requests = sorted(self.llm.requests[llm_start[0]:] + self.alt.requests[llm_start[1]:], key=lambda row: row.at)
            prompts = [req.json.get("messages", []) for req in requests if isinstance(req.json, dict)
                       and req.json.get("stream") is True]
            result["prompt_tokens_estimated"] = [count_messages(messages) for messages in prompts]
            packed = [json.dumps(messages, ensure_ascii=False, sort_keys=True) for messages in prompts]
            result["prompt_prefix_chars"] = [len(os.path.commonprefix(pair)) for pair in itertools.pairwise(packed)]
            result["llm_requests"] = [{"model": req.model, "behaviour": req.behaviour, "closed_by_client": req.closed_by_client}
                                      for req in requests]
            if key == "S8":
                result["both_inputs_in_one_prompt"] = any("档案甲" in body and "档案乙" in body for body in packed)
                result["pass"] &= result["both_inputs_in_one_prompt"]
            if key == "S4":
                result["pass"] &= sum(row.model == "npc-main" and row.behaviour == "status" for row in requests) == 1
            if key == "S2":
                result["pass"] &= sum(row.closed_by_client for row in requests if row.behaviour == "hang_before_headers") >= 2
            result["tts_attempts"] = [row.behaviour for row in self.tts.requests[tts_start:]]
            if key == "S7":
                result["pass"] &= "ok" in result["tts_attempts"]
            result["http"] = self.calls
            values = [item["first_line_s"] for item in result.get("turns", []) if item["first_line_s"] is not None]
            result["median_first_line_s"] = statistics.median(values) if values else None
            if values:
                result["p90_first_line_s"] = sorted(values)[min(len(values) - 1, int(0.9 * len(values)))]
            self.result[key] = result
            atomic_write_json(output, self.result)
            print(f"{output.stem} {key} {'PASS' if result['pass'] else 'FAIL'} {result['median_first_line_s']}", flush=True)
        return self.result


async def compare(work: Path, install: Path | None, selected, pause: float, game: str):
    work.mkdir(parents=True)
    name = "mantella" if install else "animacy"
    output = work.parent / f"{name}.json"
    before = await asyncio.to_thread(listing, install) if install else None
    result = {}
    try:
        with ExitStack() as stack:
            fake = stack.enter_context(f.FakeOpenAI())
            other = stack.enter_context(f.FakeOpenAI())
            tts = stack.enter_context(FakeTTS())
            port = free_port()
            if install:
                command, data = await asyncio.to_thread(mantle_config, install, work, port, fake, tts, other, game)
            else:
                command, data = animacy_config(work, port, fake, tts, other, game)
            async with start_server(work, port, command) as (client, _):
                result.update(await Driver(client, fake, other, tts, data, pause).all(selected, output))
    except (OSError, RuntimeError) as error:
        result["error"] = str(error)
        print(f"{name}: {error}", flush=True)
    finally:
        if install:
            result["installation_files_unchanged"] = await asyncio.to_thread(listing, install) == before
        atomic_write_json(output, result)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mantella-install", type=Path)
    parser.add_argument("--game", choices=["skyrim", "skyrimvr"], default="skyrimvr")
    parser.add_argument("--pause", type=float, default=90)
    parser.add_argument("--scenarios", nargs="+", default=[
        "S1", "S6", "S7", "S8", "S9", "S10", "S11", "S12", "S13", "S14", "S15", "S16", "S2", "S5", "S3", "S4",
    ])
    args = parser.parse_args()
    dest = ROOT / ".tmp" / f"comparison-{datetime.now():%Y%m%d-%H%M%S-%f}"
    print(dest, flush=True)
    jobs = [compare(dest / "animacy", None, args.scenarios, args.pause, args.game)]
    if args.mantella_install:
        jobs.append(compare(dest / "mantella", args.mantella_install.resolve(strict=True), args.scenarios, args.pause, args.game))
    await asyncio.gather(*jobs)


if __name__ == "__main__":
    asyncio.run(main())
