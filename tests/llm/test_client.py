from __future__ import annotations

import asyncio
import json
import socket
import time

import pytest

from animacy.llm.client import Deadlines, LLMClient, image_part
from animacy.llm.errors import LLMError, LLMTimeout
from tests.fakes import fake_openai as f
from tests.helpers import run

MSG = [{"role": "user", "content": "你好"}]
FAST = Deadlines(connect=2, first_output=0.6, idle=0.4, total=5)


async def collect(client, url, model="m", deadlines=FAST, **kw):
    deltas = []
    stream = client.stream(url, model, MSG, deadlines=deadlines, **kw)
    try:
        async for delta in stream:
            deltas.append(delta)
    finally:
        await stream.aclose()
        await client.close()
    return deltas


def text_of(deltas):
    return "".join(d.text for d in deltas)


def test_streamed_answer(fake_llm):
    fake_llm.script("m", f.answer("来了，", "Dovahkiin。"))
    deltas = run(collect(LLMClient(), fake_llm.base_url))
    assert text_of(deltas) == "来了，Dovahkiin。"
    assert deltas[-1].finish_reason == "stop"
    body = fake_llm.chat_requests("m")[0].json
    assert body["stream"] is True and body["messages"] == MSG


def test_no_auth_header_without_a_key(fake_llm):
    run(collect(LLMClient(), fake_llm.base_url, api_key=None))
    run(collect(LLMClient(), fake_llm.base_url, api_key="sk-fake-key-123456"))
    first, second = fake_llm.chat_requests()
    assert "authorization" not in first.headers
    assert second.headers["authorization"] == "Bearer sk-fake-key-123456"


def test_params_and_extra_headers_are_sent(fake_llm):
    run(collect(LLMClient(), fake_llm.base_url, params={"temperature": 0.3, "model": "ignored"},
                headers={"X-Test": "1"}))
    record = fake_llm.chat_requests()[0]
    assert record.json["temperature"] == 0.3 and record.json["model"] == "m"
    assert record.headers["x-test"] == "1"


def _timed_failure(coro):
    t0 = time.monotonic()
    with pytest.raises(LLMError) as info:
        run(coro)
    return info.value, time.monotonic() - t0


def test_no_headers_times_out_and_closes_the_connection(fake_llm):
    fake_llm.script("m", f.hang_before_headers())
    error, took = _timed_failure(collect(LLMClient(), fake_llm.base_url))
    assert isinstance(error, LLMTimeout) and error.phase == "headers"
    assert took < FAST.first_output + 1
    assert fake_llm.wait_for(lambda: fake_llm.chat_requests()[0].closed_by_client, 3)


def test_headers_without_tokens_times_out_on_first_token(fake_llm):
    fake_llm.script("m", f.hang_after_headers())
    error, took = _timed_failure(collect(LLMClient(), fake_llm.base_url))
    assert isinstance(error, LLMTimeout) and error.phase == "first_token"
    assert took < FAST.first_output + 1
    assert fake_llm.wait_for(lambda: fake_llm.chat_requests()[0].closed_by_client, 3)


def test_keepalive_comments_do_not_count_as_output(fake_llm):
    fake_llm.script("m", f.hang_after_headers(keepalive=True))
    error, took = _timed_failure(collect(LLMClient(), fake_llm.base_url))
    assert isinstance(error, LLMTimeout) and error.phase == "first_token"
    assert took < FAST.first_output + 1


def test_stall_mid_stream_times_out_on_idle_after_the_partial_text(fake_llm):
    fake_llm.script("m", f.stall_mid_stream("我想说，", "其实"))
    got = []

    async def go():
        client = LLMClient()
        stream = client.stream(fake_llm.base_url, "m", MSG, deadlines=FAST)
        try:
            async for delta in stream:
                got.append(delta.text)
        finally:
            await stream.aclose()
            await client.close()

    error, took = _timed_failure(go())
    assert isinstance(error, LLMTimeout) and error.phase == "idle"
    assert "".join(got) == "我想说，其实"
    assert took < FAST.idle + 1
    assert fake_llm.wait_for(lambda: fake_llm.chat_requests()[0].closed_by_client, 3)


def test_total_limit(fake_llm):
    fake_llm.script("m", f.answer(*["字"] * 20, gap=0.15))
    deadlines = Deadlines(connect=2, first_output=2, idle=2, total=0.8)
    error, took = _timed_failure(collect(LLMClient(), fake_llm.base_url, deadlines=deadlines))
    assert isinstance(error, LLMTimeout) and error.phase == "total"
    assert took < 0.8 + 1


@pytest.mark.parametrize("code, kind", [(429, "quota_busy"), (503, "quota_busy"), (401, "auth"), (403, "auth"),
                                        (400, "bad_request"), (404, "bad_request"), (500, "server")])
def test_http_errors_are_classified(fake_llm, code, kind):
    fake_llm.script("m", f.status(code))
    error, _ = _timed_failure(collect(LLMClient(), fake_llm.base_url))
    assert error.kind == kind and error.status_code == code
    assert f"fake error {code}" in str(error)


def test_quota_message_keeps_the_reset_time(fake_llm):
    fake_llm.script("m", f.status(429, {"error": {"message": "usage limit reached (resets in 1 hours)"}}))
    error, _ = _timed_failure(collect(LLMClient(), fake_llm.base_url))
    assert "resets in 1 hours" in str(error) and "429" in str(error)


def test_error_object_inside_the_stream(fake_llm):
    fake_llm.script("m", f.status(200, {"error": {"message": "Resource has been exhausted", "code": 429}}))
    error, _ = _timed_failure(collect(LLMClient(), fake_llm.base_url))
    assert error.kind == "quota_busy"


def test_malformed_sse_keeps_the_good_parts(fake_llm):
    fake_llm.script("m", f.malformed_sse("还", "行。"))
    assert text_of(run(collect(LLMClient(), fake_llm.base_url))) == "还行。"


def test_json_body_instead_of_sse(fake_llm):
    fake_llm.script("m", f.json_body("整段一次给。"))
    deltas = run(collect(LLMClient(), fake_llm.base_url))
    assert text_of(deltas) == "整段一次给。"
    assert any(d.has_output for d in deltas)


def test_empty_stream_has_no_output(fake_llm):
    fake_llm.script("m", f.empty_stream())
    deltas = run(collect(LLMClient(), fake_llm.base_url))
    assert not any(d.has_output for d in deltas) and text_of(deltas) == ""


def test_tool_call_is_assembled_from_fragments(fake_llm):
    args = json.dumps({"source": ["傲达威英"], "target": "碧落琉琴"}, ensure_ascii=False)
    fake_llm.script("m", f.tool_call("mantella_npc_follow", args, split=4))
    deltas = run(collect(LLMClient(), fake_llm.base_url, tools=[{"type": "function", "function": {"name": "x"}}]))
    calls = deltas[-1].tool_calls
    assert len(calls) == 1 and calls[0].name == "mantella_npc_follow" and calls[0].id == "call_1"
    assert calls[0].parsed_arguments() == {"source": ["傲达威英"], "target": "碧落琉琴"}
    assert deltas[0].has_output  # the first fragment already counts as output
    assert fake_llm.chat_requests()[0].json["tools"]


def test_reasoning_does_not_count_as_first_output(fake_llm):
    fake_llm.script("m", f.answer("好。", reasoning=("想一想", "再想想")))
    deltas = run(collect(LLMClient(), fake_llm.base_url))
    assert [d.has_output for d in deltas if d.reasoning] == [False, False]
    assert text_of(deltas) == "好。"


def test_closing_the_stream_early_closes_the_connection(fake_llm):
    fake_llm.script("m", f.answer(*["一", "二", "三", "四", "五"], gap=0.5))

    async def go():
        client = LLMClient()
        stream = client.stream(fake_llm.base_url, "m", MSG, deadlines=Deadlines(total=10, idle=5, first_output=5))
        async for delta in stream:
            if delta.text:
                break
        closed_at = time.monotonic()
        await stream.aclose()
        await client.close()
        return closed_at

    closed_at = run(go())
    assert fake_llm.wait_for(lambda: fake_llm.chat_requests()[0].closed_by_client, 3)
    assert fake_llm.chat_requests()[0].closed_at - closed_at < 1.0


def test_cancelling_the_task_closes_the_connection(fake_llm):
    fake_llm.script("m", f.hang_after_headers())

    async def go():
        client = LLMClient()
        stream = client.stream(fake_llm.base_url, "m", MSG, deadlines=Deadlines(total=30, first_output=30))

        async def read():
            async for _ in stream:
                pass

        task = asyncio.ensure_future(read())
        await asyncio.sleep(0.3)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await client.close()

    run(go())
    assert fake_llm.wait_for(lambda: fake_llm.chat_requests()[0].closed_by_client, 3)


def test_connection_refused_is_a_network_error():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # Windows retries a refused loopback connection for about 2 s before reporting it
    slow = Deadlines(connect=6, first_output=8, idle=2, total=10)
    error, took = _timed_failure(collect(LLMClient(), f"http://127.0.0.1:{port}/v1", deadlines=slow))
    assert error.kind == "network" and took < 6


def test_complete_with_json_and_with_sse(fake_llm):
    fake_llm.script("m", f.json_body("摘要一。"))
    fake_llm.script("s", f.malformed_sse("摘要", "二。"))  # streams even though stream=false was asked

    async def go():
        client = LLMClient()
        try:
            a = await client.complete(fake_llm.base_url, "m", MSG, deadlines=FAST)
            b = await client.complete(fake_llm.base_url, "s", MSG, deadlines=FAST)
            return a, b
        finally:
            await client.close()

    a, b = run(go())
    assert a.text == "摘要一。" and b.text == "摘要二。"
    assert fake_llm.chat_requests("m")[0].json["stream"] is False


def test_list_models(fake_llm):
    fake_llm.models = ["alpha", "beta"]

    async def go():
        client = LLMClient()
        try:
            return await client.list_models(fake_llm.base_url)
        finally:
            await client.close()

    assert run(go()) == ["alpha", "beta"]


def test_image_part_is_a_data_url():
    part = image_part(b"\x89PNG", "image/png")
    assert part["type"] == "image_url" and part["image_url"]["url"].startswith("data:image/png;base64,")
