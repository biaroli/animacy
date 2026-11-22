from __future__ import annotations

import asyncio
import time

from animacy.engine.conversation import Conversation, State
from animacy.engine.pipeline import End, Line, PlayerTurn
from animacy.engine.sessions import SessionManager
from tests.engine.helpers import (RecordingMemory, context, drain, make_deps, player, roster, xiaohong, xiaopa)
from tests.fakes import fake_openai as f
from tests.helpers import run


def last_user(record):
    return [m for m in record.json["messages"] if m["role"] == "user"][-1]["content"]


async def close(deps):
    await deps.chain.client.close()


def test_two_inputs_before_the_reply_starts_are_answered_together(fake_llm):
    fake_llm.script("npc-model", f.answer("我在呢。", delay=0.6))
    deps = make_deps(fake_llm)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("你们发什么呆呢？")
        await asyncio.sleep(0.1)
        await conv.player_input("快点过来呀。")
        items = await drain(conv)
        await close(deps)
        return conv, items

    conv, items = run(go())
    requests = fake_llm.chat_requests()
    assert len(requests) == 2
    text = last_user(requests[-1])
    assert text.index("你们发什么呆呢？") < text.index("快点过来呀。")
    assert [i.text for i in items if isinstance(i, Line)] == ["我在呢。"]
    assert fake_llm.wait_for(lambda: requests[0].closed_by_client, 3)  # the first request was dropped
    assert [l.text for l in conv.transcript] == ["你们发什么呆呢？", "快点过来呀。", "我在呢。"]


def test_only_lines_handed_to_the_game_enter_the_history(fake_llm):
    fake_llm.script("npc-model", f.answer("第一句。", "第二句。", "第三句。", gap=0.8), f.answer("好，我停下。"))
    deps = make_deps(fake_llm)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("说说看。")
        first = await conv.next_item(5)
        await conv.player_input("等等。")
        items = await drain(conv)
        await close(deps)
        return conv, first, items

    conv, first, items = run(go())
    assert first.text == "第一句。"
    assistant = [m.content(False) for m in conv.history if m.role == "assistant"]
    assert assistant == ["第一句。", "好，我停下。"]
    second_request = fake_llm.chat_requests()[-1].json["messages"]
    assert {"role": "assistant", "content": "第一句。"} in second_request
    assert "打断" in last_user(fake_llm.chat_requests()[-1])


def test_finish_turn_mode_answers_after_the_reply(fake_llm):
    fake_llm.script("npc-model", f.answer("第一句。", "第二句。", gap=0.3), f.answer("回你了。"))
    deps = make_deps(fake_llm, interrupt_mode="finish_turn")

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("说说看。")
        await conv.next_item(5)
        await conv.player_input("还有呢？")
        items = await drain(conv, timeout=6)
        await close(deps)
        return items

    items = run(go())
    assert [i.text for i in items if isinstance(i, Line)] == ["第二句。", "回你了。"]
    assert "还有呢？" in last_user(fake_llm.chat_requests()[-1])


def test_greeting_and_system_prompt_stay_put_while_the_time_changes(fake_llm):
    deps = make_deps(fake_llm, automatic_greeting=True)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context(hour=9))
        await conv.start()
        await drain(conv)
        conv.update_context(hour=15)
        await conv.player_input("几点了？")
        await drain(conv)
        await conv.player_input("那走吧。")
        await drain(conv)
        await close(deps)

    run(go())
    first, second, third = fake_llm.chat_requests()
    systems = [r.json["messages"][0]["content"] for r in (first, second, third)]
    assert systems[0] == systems[1] == systems[2]
    assert "走过来" in last_user(first) and "上午9点" in last_user(first)
    assert "下午3点" in last_user(second)
    assert "点" not in last_user(third).replace("那走吧。", "")  # nothing changed, no note


def test_group_chat_goes_on_after_silence_and_stops_after_the_limit(fake_llm):
    fake_llm.script("npc-model", f.answer("小帕：嗯。\n小红：哼。"))
    deps = make_deps(fake_llm, group_silence_seconds=0.2, group_max_rounds=3)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa(), xiaohong()), context(), input_mode="ptt")
        await conv.start()
        await conv.player_input("你们聊吧。")
        turns = 0
        loop = asyncio.get_running_loop()
        end = loop.time() + 8
        while loop.time() < end and len(fake_llm.chat_requests()) < 5:
            items = await drain(conv, timeout=1)
            turns += sum(isinstance(i, PlayerTurn) for i in items)
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.6)
        await close(deps)
        return conv, turns

    conv, turns = run(go())
    requests = fake_llm.chat_requests()
    assert len(requests) == 1 + 3
    assert all("碧落琉琴没说话，在听你们聊" in last_user(r) for r in requests[1:])
    assert all("<game>" in last_user(r) and "\n碧落琉琴：" not in last_user(r) for r in requests[1:])
    assert conv.state is State.PLAYER_TURN


def test_holding_the_talk_key_pauses_the_group_chat_timer(fake_llm):
    fake_llm.script("npc-model", f.answer("小帕：嗯。\n小红：哼。"))
    deps = make_deps(fake_llm, group_silence_seconds=0.2, group_max_rounds=3)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa(), xiaohong()), context(), input_mode="ptt")
        await conv.start()
        await conv.player_input("你们聊吧。")
        await drain(conv)
        conv.player_activity(True)
        await asyncio.sleep(0.6)
        paused = len(fake_llm.chat_requests())
        conv.player_activity(False)
        await asyncio.sleep(1.8)  # 0.2 s of silence counted after the last line's audio (about 1 s) has played
        resumed = len(fake_llm.chat_requests())
        await conv.end()
        await close(deps)
        return paused, resumed

    paused, resumed = run(go())
    assert paused == 1 and resumed == 2


def test_no_group_chat_with_text_input(fake_llm):
    fake_llm.script("npc-model", f.answer("小帕：嗯。"))
    deps = make_deps(fake_llm, group_silence_seconds=0.1)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa(), xiaohong()), context(), input_mode="text")
        await conv.start()
        await conv.player_input("你们好。")
        await drain(conv)
        await asyncio.sleep(0.4)
        await close(deps)

    run(go())
    assert len(fake_llm.chat_requests()) == 1


def test_give_up_returns_the_turn_with_an_error_flag(fake_llm):
    fake_llm.script("npc-model", f.hang_before_headers())
    deps = make_deps(fake_llm, llm_give_up_after=0.5)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("喂，听得见吗？")
        t0 = time.monotonic()
        item = await conv.next_item(10)
        took = time.monotonic() - t0
        await close(deps)
        return conv, item, took

    conv, item, took = run(go())
    assert isinstance(item, PlayerTurn) and item.error == "gave_up"
    assert took < 0.5 + 1
    assert conv.state is State.PLAYER_TURN
    assert len(fake_llm.chat_requests()) == 1  # no automatic retry of the same silent model


def test_a_stalled_answer_ends_the_turn_with_what_arrived(fake_llm):
    fake_llm.script("npc-model", f.stall_mid_stream("说到一半。", "然后"))
    deps = make_deps(fake_llm, llm_idle_timeout=0.4)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("然后呢？")
        t0 = time.monotonic()
        items = await drain(conv, timeout=5)
        took = time.monotonic() - t0
        await close(deps)
        return items, took

    items, took = run(go())
    assert [i.text for i in items if isinstance(i, Line)] == ["说到一半。", "然后"]
    assert isinstance(items[-1], PlayerTurn) and items[-1].error is None
    assert took < 0.4 + 1.5


def test_goodbye_ends_the_conversation_and_saves_once(fake_llm):
    memory = RecordingMemory()
    deps = make_deps(fake_llm, memory=memory)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("你好。")
        await drain(conv)
        await conv.player_input("再见！")
        items = await drain(conv)
        await conv.end()
        await conv.wait_saved(2)
        await close(deps)
        return items

    items = run(go())
    assert isinstance(items[0], Line) and items[0].text == "保重。" and items[0].ends_conversation
    assert isinstance(items[-1], End)
    assert len(memory.saved) == 1
    assert [l.text for l in memory.saved[0].lines] == ["你好。", "你好。", "再见！", "保重。"]
    assert len(fake_llm.chat_requests()) == 1  # the goodbye needs no model call


def test_npcs_among_themselves_end_after_the_rounds(fake_llm):
    fake_llm.script("npc-model", f.answer("小帕：天气真好。\n小红：嗯。"))
    deps = make_deps(fake_llm, radiant_max_rounds=2)

    async def go():
        conv = Conversation(deps, roster(xiaopa(), xiaohong()), context())
        await conv.start()
        items = await drain(conv, timeout=6)
        await close(deps)
        return items

    items = run(go())
    assert isinstance(items[-1], End) and items[-1].reason == "radiant_done"
    assert len(fake_llm.chat_requests()) == 2


def test_unknown_speaker_note_reaches_the_next_request(fake_llm):
    fake_llm.script("npc-model", f.answer("小帕：好。\nNazeem: Hello."), f.answer("小帕：嗯。"))
    deps = make_deps(fake_llm)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa(), xiaohong()), context())
        await conv.start()
        await conv.player_input("大家好。")
        await drain(conv)
        await conv.player_input("继续。")
        await drain(conv)
        await close(deps)

    run(go())
    assert "Nazeem不在这场对话里" in last_user(fake_llm.chat_requests()[-1])


def test_old_history_is_compacted_in_the_background(fake_llm):
    fake_llm.script("npc-model", f.answer("知道了。"))
    deps = make_deps(fake_llm, llm_context_tokens=1600, compact_keep_messages=2)
    long = "龙" * 450

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        for i in range(4):
            await conv.player_input(f"第{i}段：{long}")
            await drain(conv)
        await asyncio.sleep(0.3)
        await conv.player_input("还记得吗？")
        await drain(conv)
        await close(deps)
        return conv

    conv = run(go())
    summaries = [r for r in fake_llm.chat_requests() if r.json.get("stream") is False]
    assert summaries, "the oldest part was not summarised"
    assert "<summary>" in summaries[0].json["messages"][0]["content"]
    assert conv.summary == "知道了。"
    assert conv.compactor.folds >= 1 and conv.compactor.covers_transcript > 0
    system = fake_llm.chat_requests()[-1].json["messages"][0]["content"]
    assert "# 这次对话早先的内容\n知道了。" in system
    assert len(conv.history) < 9


def test_a_change_of_place_folds_the_old_scene(fake_llm):
    fake_llm.script("npc-model", f.answer("<summary>在雪漫城打死了一头熊。之后到了白漫城。</summary>"))
    deps = make_deps(fake_llm)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context(location="雪漫城"))
        await conv.start()
        conv.update_context(events=["碧落琉琴 hit 熊 with 铁剑.", "熊 is no longer in combat."])
        await conv.player_input("这熊真难打，" + "龙" * 200)
        await drain(conv)
        conv.update_context(events=["The location is now 白漫城."])
        await conv.player_input("到白漫城了。")
        await drain(conv)
        await asyncio.sleep(0.3)
        await conv.player_input("接下来去哪？")
        await drain(conv)
        await close(deps)
        return conv

    conv = run(go())
    streamed = [r for r in fake_llm.chat_requests() if r.json.get("stream") is not False]
    second = last_user(streamed[1])
    assert "离开雪漫城" in second and "熊" not in second.split("</game>")[0].replace("雪漫城", "")
    assert conv.summary.startswith("在雪漫城打死了一头熊")
    assert "这熊真难打" not in str(streamed[-1].json["messages"])


def test_a_reply_not_yet_heard_starts_again_when_the_place_changes(fake_llm):
    fake_llm.script("npc-model", f.answer("我们在雪漫城。", delay=0.8), f.answer("到白漫城了。"))
    deps = make_deps(fake_llm)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context(location="雪漫城"))
        await conv.start()
        conv.update_context(events=["小帕 hit 熊 with 铁剑."])
        await conv.player_input("这是哪？")
        await asyncio.sleep(0.2)
        conv.update_context(events=["The location is now 白漫城."])
        items = await drain(conv)
        await close(deps)
        return items

    items = run(go())
    assert [i.text for i in items if isinstance(i, Line)] == ["到白漫城了。"]
    requests = fake_llm.chat_requests()
    assert len(requests) == 2 and "现在在白漫城" in last_user(requests[1])
    assert "熊" in last_user(requests[0]) and "hit 熊" not in last_user(requests[1])
    assert fake_llm.wait_for(lambda: requests[0].closed_by_client, 3)


def test_the_npc_can_end_the_conversation(fake_llm):
    memory = RecordingMemory()
    deps = make_deps(fake_llm, memory=memory)
    fake_llm.script("npc-model", f.answer("我要走了。"))

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("滚吧。")
        conv.request_end()
        items = await drain(conv)
        await conv.wait_saved(2)
        await close(deps)
        return items

    items = run(go())
    assert isinstance(items[-1], End) and items[-1].reason == "npc_ended"
    assert len(memory.saved) == 1


def test_end_is_idempotent(fake_llm):
    memory = RecordingMemory()
    deps = make_deps(fake_llm, memory=memory)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        first = await conv.end(reason="test")
        second = await conv.end(reason="again")
        await conv.wait_saved(2)
        item = await conv.next_item(0.1)
        await close(deps)
        return first, second, item

    first, second, item = run(go())
    assert first is second and len(memory.saved) == 1
    assert isinstance(item, End)


def test_idle_watchdog_ends_and_saves_once(fake_llm):
    fake_llm.script("npc-model", f.hang_before_headers())
    memory = RecordingMemory()
    deps = make_deps(fake_llm, memory=memory, idle_end_seconds=600, automatic_greeting=True)

    async def go():
        sessions = SessionManager(deps)
        conv = await sessions.start(roster(player(), xiaopa()), context())
        assert conv.state.value == "npc_turn"
        deps.clock.advance(599)
        assert await sessions.check_idle() == []
        deps.clock.advance(2)
        ended = await sessions.check_idle()
        again = await sessions.check_idle()
        await conv.wait_saved(2)
        await close(deps)
        return conv, ended, again

    conv, ended, again = run(go())
    assert ended == ["default"] and again == [] and conv.ended and conv.end_reason == "idle"
    assert len(memory.saved) == 1


def test_idle_watchdog_never_ends_a_conversation_waiting_for_the_player(fake_llm):
    """While it is the player's turn the game sends nothing until the player types or speaks. The 2026-11-22
    playtest lost two conversations to a 600 s watchdog during such pauses."""
    deps = make_deps(fake_llm, idle_end_seconds=600)

    async def go():
        sessions = SessionManager(deps)
        conv = await sessions.start(roster(player(), xiaopa()), context())
        assert conv.state.value == "player_turn"
        deps.clock.advance(7200)
        ended = await sessions.check_idle()
        still_running = not conv.ended
        await close(deps)
        return ended, still_running

    ended, still_running = run(go())
    assert ended == [] and still_running


def test_a_reply_with_nothing_to_say_aloud_is_asked_for_once_more(fake_llm):
    fake_llm.script("npc-model", f.answer("<think>玩家想让我过去，我应该先想想。</think>"), f.answer("来了。"))
    deps = make_deps(fake_llm)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("过来一下。")
        items = await drain(conv)
        await close(deps)
        return items

    items = run(go())
    assert [i.text for i in items if isinstance(i, Line)] == ["来了。"]
    first, second = fake_llm.chat_requests()
    assert "上一次没有写出能说出口的话" in last_user(second) and "上一次" not in last_user(first)


def test_an_empty_retry_gives_the_turn_back(fake_llm):
    fake_llm.script("npc-model", f.answer("<think>嗯</think>"))
    deps = make_deps(fake_llm)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("在吗？")
        items = await drain(conv)
        await close(deps)
        return items

    items = run(go())
    assert isinstance(items[-1], PlayerTurn) and len(fake_llm.chat_requests()) == 2


def test_merged_inputs_carry_a_hint(fake_llm):
    fake_llm.script("npc-model", f.answer("我在呢。", delay=0.6))
    deps = make_deps(fake_llm)

    async def go():
        conv = Conversation(deps, roster(player(), xiaopa()), context())
        await conv.start()
        await conv.player_input("小帕？")
        await asyncio.sleep(0.1)
        await conv.player_input("你在哪？")
        await drain(conv)
        await close(deps)

    run(go())
    text = last_user(fake_llm.chat_requests()[-1])
    assert "连着说了2句" in text and text.index("小帕？") < text.index("你在哪？")
