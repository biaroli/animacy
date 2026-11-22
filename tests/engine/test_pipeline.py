from __future__ import annotations

import asyncio
import time

from animacy.engine.parser import ResponseParser
from animacy.engine.pipeline import Line, TurnDone, TurnRun
from tests.engine.helpers import ScriptedTTS, make_deps, player, roster, xiaopa
from tests.fakes import fake_openai as f
from tests.helpers import run

MSG = [{"role": "system", "content": "你是小帕。"}, {"role": "user", "content": "你好"}]


def make_run(deps, tts=None, retries=2):
    r = roster(player(), xiaopa())
    parser = ResponseParser(r, min_chars=0)
    return TurnRun(1, deps.chain, MSG, parser, tts or deps.tts, "zh", tts_parallel=2, tts_timeout=1.0,
                   tts_retries=retries).start()


async def collect(turn, timeout=5):
    items = []
    while True:
        item = await turn.next(timeout)
        assert item is not None, "timed out"
        items.append(item)
        if isinstance(item, TurnDone):
            return items


def test_first_line_arrives_while_the_model_is_still_writing(fake_llm):
    fake_llm.script("npc-model", f.answer("第一句。", "第二句。", "第三句。", gap=0.6))
    deps = make_deps(fake_llm)

    async def go():
        turn = make_run(deps)
        t0 = time.monotonic()
        first = await turn.next(5)
        took = time.monotonic() - t0
        still_open = fake_llm.chat_requests()[0].finished_at is None
        rest = await collect(turn)
        await deps.chain.client.close()
        return first, took, still_open, rest

    first, took, still_open, rest = run(go())
    assert isinstance(first, Line) and first.text == "第一句。"
    assert still_open and took < 0.6 + 0.5
    assert [i.text for i in rest if isinstance(i, Line)] == ["第二句。", "第三句。"]
    assert rest[-1].outcome == "ok"


def test_order_is_kept_when_later_speech_is_ready_first(fake_llm):
    fake_llm.script("npc-model", f.answer("慢的一句。", "快的一句。"))
    deps = make_deps(fake_llm)
    tts = ScriptedTTS({"慢的一句。": 0.4, "快的一句。": 0.0})

    async def go():
        items = await collect(make_run(deps, tts))
        await deps.chain.client.close()
        return items

    items = run(go())
    assert [i.text for i in items if isinstance(i, Line)] == ["慢的一句。", "快的一句。"]
    assert tts.calls == ["慢的一句。", "快的一句。"]


def test_a_failed_or_hung_speech_request_is_tried_again_and_the_line_is_voiced(fake_llm):
    fake_llm.script("npc-model", f.answer("坏掉一次的一句。", "卡住一次的一句。"))
    deps = make_deps(fake_llm)
    tts = ScriptedTTS({"坏掉一次的一句。": [RuntimeError("tts 500"), None], "卡住一次的一句。": [3.0, None]})

    async def go():
        items = await collect(make_run(deps, tts))
        await deps.chain.client.close()
        return items

    t0 = time.monotonic()
    lines = [i for i in run(go()) if isinstance(i, Line)]
    assert [l.text for l in lines] == ["坏掉一次的一句。", "卡住一次的一句。"]
    assert not any(l.tts_failed or l.clip.silent for l in lines)
    assert tts.calls.count("坏掉一次的一句。") == 2 and tts.calls.count("卡住一次的一句。") == 2
    assert time.monotonic() - t0 < 1.0 + 1.5  # one timeout of 1 s, then the retry answers at once


def test_speech_that_keeps_failing_still_gives_the_line_with_silence(fake_llm):
    fake_llm.script("npc-model", f.answer("坏掉的一句。", "很慢的一句。"))
    deps = make_deps(fake_llm)
    tts = ScriptedTTS({"坏掉的一句。": RuntimeError("tts 500"), "很慢的一句。": 3.0})

    async def go():
        items = await collect(make_run(deps, tts, retries=1))
        await deps.chain.client.close()
        return items

    t0 = time.monotonic()
    lines = [i for i in run(go()) if isinstance(i, Line)]
    assert [l.text for l in lines] == ["坏掉的一句。", "很慢的一句。"]
    assert all(l.tts_failed and l.clip.silent and l.duration > 0 for l in lines)
    assert tts.calls.count("坏掉的一句。") == 2
    assert time.monotonic() - t0 < 2 * 1.0 + 1.5  # two attempts of 1 s each


def test_cancel_closes_the_model_connection_and_drops_lines(fake_llm):
    fake_llm.script("npc-model", f.answer("一。", "二。", "三。", gap=1.0))
    deps = make_deps(fake_llm)

    async def go():
        turn = make_run(deps)
        await turn.next(5)
        await turn.cancel()
        later = await turn.next(0.2)
        await deps.chain.client.close()
        return later

    later = run(go())
    assert not isinstance(later, Line)
    assert fake_llm.wait_for(lambda: fake_llm.chat_requests()[0].closed_by_client, 3)


def test_timings_are_measured(fake_llm):
    fake_llm.script("npc-model", f.answer("好。", "走吧。"))
    deps = make_deps(fake_llm)

    async def go():
        turn = make_run(deps)
        await collect(turn)
        await deps.chain.client.close()
        return turn.timings.as_dict()

    t = run(go())
    assert t["model"] == "npc-model" and t["lines"] == 2 and t["outcome"] == "ok"
    assert 0 <= t["first_output_s"] <= t["first_line_s"] <= t["finished_s"]
    assert t["prompt_tokens"] > 0
