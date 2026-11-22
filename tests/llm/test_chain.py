"""Model chain: which model is asked when, what happens when a service hangs, and when the line is dropped.
Scenarios from Parley's test_llm_backup.py plus the 2026-11-20 23:14 stall (two models on one service hang, the
third model on another service answers)."""
from __future__ import annotations

import time

import pytest

from animacy.core.clock import FakeClock
from animacy.core.secrets import KeyStore
from animacy.core.settings import Settings
from animacy.llm.chain import (BackupModel, ChainState, ModelChain, build_entries, parse_backup_models,
                               split_entry)
from animacy.llm.client import LLMClient
from animacy.llm.errors import LLMError, NoAnswer, NoModelAnswered, is_quota_or_busy
from tests.fakes import fake_openai as f
from tests.helpers import run

QUOTA = ("You've reached your usage limit for this model (resets in 7 hours, 41 minutes). Retry with an alternative "
         "Gemini model or upgrade your Google AI plan for higher limits.")
MSG = [{"role": "user", "content": "小红，帮我把地上的东西都捡起来。"}]


# ---- error classification and order (no network) ----

@pytest.mark.parametrize("message", [
    QUOTA,
    "This model is currently experiencing high demand. Spikes in demand are usually temporary.",
    "Quota exceeded for quota metric 'Generate requests' and limit 'Generate requests per minute per user'",
    "Error code: 429 - {'error': {'message': 'Too Many Requests'}}",
    "Error code: 503 - Service Unavailable",
    "Arrearage: 账户欠费",
])
def test_quota_and_busy_errors_are_recognised(message):
    assert is_quota_or_busy(message)


@pytest.mark.parametrize("message", ["Connection error.", "受保护请求网络错误: Post: unexpected EOF",
                                     "Error code: 400 - invalid request"])
def test_other_errors_are_not_quota_errors(message):
    assert not is_quota_or_busy(message)


def backup_model(chain=("main", "backup"), after=8.0):
    clock = FakeClock()
    return BackupModel(list(chain), after, ChainState(clock), sticky_seconds=600), clock


def test_main_model_first_then_backup():
    b, _ = backup_model()
    assert b.models_for_call() == ("main", "backup")


def test_quota_error_makes_the_backup_go_first_for_a_while():
    b, clock = backup_model()
    assert b.failed("main", "Error code: 429 - Too Many Requests") is True
    assert b.models_for_call() == ("backup", "backup")
    clock.advance(601)
    assert b.models_for_call() == ("main", "backup")


def test_quota_error_with_a_reset_time_waits_until_the_quota_is_back():
    b, clock = backup_model()
    assert b.failed("main", QUOTA) is True
    clock.advance(601)
    assert b.models_for_call() == ("backup", "backup")
    clock.advance(7 * 3600 + 41 * 60)
    assert b.models_for_call() == ("main", "backup")


def test_network_error_does_not_change_the_order_and_the_last_model_stays():
    b, _ = backup_model()
    assert b.failed("main", "unexpected EOF") is False
    assert b.failed("backup", QUOTA) is False  # nothing comes after the last model
    assert b.models_for_call() == ("main", "backup")


def test_losing_twice_in_a_row_leaves_a_model_out():
    b, _ = backup_model()
    assert b.answered_chain(["main", "backup"], 1, set()) == []
    assert b.answered_chain(["main", "backup"], 0, set()) == []  # the main model in between resets the count
    assert b.answered_chain(["main", "backup"], 1, set()) == []
    assert b.answered_chain(["main", "backup"], 1, set()) == ["main"]
    assert b.models_for_call() == ("backup", "backup")


def test_race_plan_waits():
    b, _ = backup_model(("a", "b", "c", "d"), after=6)
    assert b.race_plan() == (["a", "b", "c", "d"], [6.0, 5.0, 5.0])
    b.state.leave_out("a", 100, "test")
    assert b.race_plan() == (["b", "c", "d"], [5.0, 5.0])  # a backup asked first gets at most 5 s


def test_race_plan_with_one_usable_model_retries_only_on_failure():
    b, _ = backup_model(("only",))
    assert b.race_plan() == (["only", "only"], [0.0])


def test_parsing_backup_models():
    assert parse_backup_models("a, b，c；d  e@ https://h/v1 , a", "main") == ["a", "b", "c", "d", "e@https://h/v1"]
    assert parse_backup_models("main, x", "main") == ["x"]
    assert split_entry("m@https://h/v1") == ("m", "https://h/v1")
    assert split_entry("m") == ("m", None)


def test_entries_dedupe_and_mark_other_services():
    entries = build_entries("http://main/v1", "m", "m@http://main/v1/, x, y@http://other/v1")
    assert [(e.model, e.on_main_service) for e in entries] == [("m", True), ("x", True), ("y", False)]
    assert entries[2].label == "y（other）"


# ---- with fake services ----

def make_chain(fake, backups="", after=0.3, give_up=3.0, model="hydrogen", idle=0.5, keys=None, clock=None):
    settings = Settings(values={
        "llm_api_url": fake.base_url, "llm_model": model, "llm_backup_models": backups, "llm_backup_after": after,
        "llm_give_up_after": give_up, "llm_first_token_timeout": 30, "llm_idle_timeout": idle,
        "llm_total_timeout": 30, "llm_connect_timeout": 5,
    })
    return ModelChain(settings, keys or KeyStore(None), LLMClient(), ChainState(clock or FakeClock()))


async def ask(chain, messages=MSG, **kw):
    try:
        answer = await chain.stream(messages, **kw)
        return answer.model, await answer.text()
    finally:
        await chain.client.close()


def test_the_23_14_stall_third_model_on_another_service_answers(fake_llm, second_llm, animacy_logs):
    fake_llm.script("hydrogen", f.hang_before_headers())
    fake_llm.script("flash", f.hang_before_headers())
    second_llm.script("deepseek", f.answer("来了来了，", "Dovahkiin。"))
    keys = KeyStore(None)
    keys.set(second_llm.base_url, "sk-other-service-key")
    chain = make_chain(fake_llm, backups=f"flash, deepseek@{second_llm.base_url}", after=0.4, keys=keys)
    t0 = time.monotonic()
    model, text = run(ask(chain))
    took = time.monotonic() - t0
    assert model.startswith("deepseek") and text == "来了来了，Dovahkiin。"
    assert 0.75 < took < 0.8 + 1
    hung = fake_llm.chat_requests()
    assert [r.model for r in hung] == ["hydrogen", "flash"]
    assert fake_llm.wait_for(lambda: all(r.closed_by_client for r in hung), 3)
    assert second_llm.chat_requests()[0].headers["authorization"] == "Bearer sk-other-service-key"
    assert "authorization" not in hung[0].headers  # the main service has no key
    log = "\n".join(r.getMessage() for r in animacy_logs.records)
    assert "同时问 deepseek" in log or "also asking deepseek" in log


def test_every_model_silent_gives_up(fake_llm):
    fake_llm.script("hydrogen", f.hang_before_headers())
    fake_llm.script("flash", f.hang_after_headers())
    chain = make_chain(fake_llm, backups="flash", after=0.2, give_up=0.6)
    t0 = time.monotonic()
    with pytest.raises(NoModelAnswered) as info:
        run(ask(chain))
    took = time.monotonic() - t0
    assert info.value.models == ["hydrogen", "flash"]
    assert took < 0.2 + 0.6 + 1
    assert fake_llm.wait_for(lambda: all(r.closed_by_client for r in fake_llm.chat_requests()), 3)


def test_quota_with_reset_time_leaves_the_main_model_out_for_that_long(fake_llm):
    clock = FakeClock()
    state = ChainState(clock)
    fake_llm.script("hydrogen", f.status(429, {"error": {"message": "usage limit (resets in 1 hours)"}}),
                    f.answer("主模型回来了。"))
    fake_llm.script("flash", f.answer("备用。"))

    def chain():
        c = make_chain(fake_llm, backups="flash")
        c.state = state
        return c

    assert run(ask(chain()))[1] == "备用。"
    assert run(ask(chain()))[1] == "备用。"
    assert [r.model for r in fake_llm.chat_requests()] == ["hydrogen", "flash", "flash"]
    clock.advance(3601)
    assert run(ask(chain()))[1] == "主模型回来了。"


def test_one_model_is_not_asked_twice_for_slowness(fake_llm):
    fake_llm.script("hydrogen", f.hang_after_headers())
    chain = make_chain(fake_llm, after=0.1, give_up=0.5)
    with pytest.raises(NoModelAnswered):
        run(ask(chain))
    assert len(fake_llm.chat_requests()) == 1


def test_one_model_is_asked_again_after_a_server_error(fake_llm):
    fake_llm.script("hydrogen", f.status(500), f.answer("第二次好了。"))
    assert run(ask(make_chain(fake_llm)))[1] == "第二次好了。"
    assert len(fake_llm.chat_requests()) == 2


def test_one_model_is_not_asked_again_after_a_quota_error(fake_llm):
    fake_llm.script("hydrogen", f.status(429))
    with pytest.raises(LLMError) as info:
        run(ask(make_chain(fake_llm)))
    assert info.value.kind == "quota_busy"
    assert len(fake_llm.chat_requests()) == 1


def test_stall_after_the_answer_started_ends_it_with_the_partial_text(fake_llm):
    fake_llm.script("hydrogen", f.stall_mid_stream("我、我才不是"))
    chain = make_chain(fake_llm, idle=0.4)

    async def go():
        try:
            answer = await chain.stream(MSG)
            deltas = [d async for d in answer]
            return answer, deltas
        finally:
            await chain.client.close()

    t0 = time.monotonic()
    answer, deltas = run(go())
    assert time.monotonic() - t0 < 0.4 + 1
    assert "".join(d.text for d in deltas) == "我、我才不是"
    assert deltas[-1].finish_reason == "stalled" and answer.stalled
    assert fake_llm.wait_for(lambda: fake_llm.chat_requests()[0].closed_by_client, 3)


def test_main_model_still_wins_when_it_starts_first(fake_llm):
    fake_llm.script("hydrogen", f.answer("Drem Yol Lok。", delay=0.4))
    fake_llm.script("flash", f.answer("x", delay=1.5))
    model, text = run(ask(make_chain(fake_llm, backups="flash", after=0.2)))
    assert (model, text) == ("hydrogen", "Drem Yol Lok。")
    assert [r.model for r in fake_llm.chat_requests()] == ["hydrogen", "flash"]
    flash = fake_llm.chat_requests("flash")[0]
    assert fake_llm.wait_for(lambda: flash.closed_by_client, 3)  # the backup was asked, then dropped


def test_quick_main_answer_does_not_ask_the_backup(fake_llm):
    fake_llm.script("hydrogen", f.answer("快。"))
    run(ask(make_chain(fake_llm, backups="flash", after=0.3)))
    assert [r.model for r in fake_llm.chat_requests()] == ["hydrogen"]


def test_backup_answering_first_twice_makes_it_go_first(fake_llm):
    state = ChainState(FakeClock())
    fake_llm.script("hydrogen", f.answer("慢", delay=1.0))
    fake_llm.script("flash", f.answer("快"))
    for _ in range(3):
        chain = make_chain(fake_llm, backups="flash", after=0.1)
        chain.state = state
        assert run(ask(chain))[1] == "快"
    assert [r.model for r in fake_llm.chat_requests()] == ["hydrogen", "flash", "hydrogen", "flash", "flash"]


def test_empty_answer_goes_to_the_backup(fake_llm):
    fake_llm.script("hydrogen", f.empty_stream())
    fake_llm.script("flash", f.answer("开始狩猎吧。"))
    assert run(ask(make_chain(fake_llm, backups="flash")))[1] == "开始狩猎吧。"


def test_tool_call_counts_as_an_answer(fake_llm):
    fake_llm.script("hydrogen", f.tool_call("mantella_npc_loot", '{"source": ["傲达威英"]}'))

    async def go():
        chain = make_chain(fake_llm, backups="flash", after=0.3)
        try:
            answer = await chain.stream(MSG, tools=[{"type": "function", "function": {"name": "mantella_npc_loot"}}])
            return [d async for d in answer]
        finally:
            await chain.client.close()

    deltas = run(go())
    assert deltas[-1].tool_calls[0].name == "mantella_npc_loot"
    assert [r.model for r in fake_llm.chat_requests()] == ["hydrogen"]


def test_every_model_failing_raises_the_last_error(fake_llm):
    fake_llm.script("hydrogen", f.status(429, {"error": {"message": QUOTA}}))
    fake_llm.script("flash", f.status(500))
    with pytest.raises(LLMError) as info:
        run(ask(make_chain(fake_llm, backups="flash")))
    assert info.value.kind == "server"
    assert [r.model for r in fake_llm.chat_requests()] == ["hydrogen", "flash"]


def test_summary_path_tries_models_in_order_and_shares_the_left_out_state(fake_llm):
    state = ChainState(FakeClock())
    fake_llm.script("hydrogen", f.status(503))
    fake_llm.script("flash", f.json_body("摘要。"))

    async def go():
        chain = make_chain(fake_llm, backups="flash")
        chain.state = state
        try:
            return await chain.complete(MSG)
        finally:
            await chain.client.close()

    result = run(go())
    assert result.text == "摘要。" and result.model == "flash"
    assert [s["model"].split("@")[0] for s in state.snapshot()] == ["hydrogen"]
    chain = make_chain(fake_llm, backups="flash")
    chain.state = state
    run(ask(chain))
    assert [r.model for r in fake_llm.chat_requests()][-1] == "flash"  # streaming call skips it too


def test_no_model_set_uses_the_first_listed_one(fake_llm):
    fake_llm.models = ["listed-model"]
    fake_llm.script("listed-model", f.answer("我在。"))
    assert run(ask(make_chain(fake_llm, model=""))) == ("listed-model", "我在。")


def test_summary_path_raises_no_answer_for_empty_text(fake_llm):
    fake_llm.script("hydrogen", f.json_body(""))

    async def go():
        chain = make_chain(fake_llm)
        try:
            return await chain.complete(MSG)
        finally:
            await chain.client.close()

    with pytest.raises(NoAnswer):
        run(go())
