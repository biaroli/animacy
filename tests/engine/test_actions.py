"""Action engine: fast commands, the intent guard, argument checks, and every way the model may ask for an action.
Several cases come from the user's playtest logs."""
from __future__ import annotations

import asyncio

from animacy.engine.actions import ActionEngine, longest_matches
from animacy.engine.characters import Character
from animacy.engine.context import NearbyActor
from animacy.engine.conversation import Conversation
from animacy.engine.pipeline import ActionItem, Line
from animacy.llm.client import ToolCall
from tests.engine.helpers import context, drain, make_deps, make_settings, player, roster, xiaohong, xiaopa
from tests.fakes import fake_openai as f
from tests.helpers import run


class _NoServer:
    base_url = "http://127.0.0.1:9/v1"


def odahviing() -> Character:
    return Character("奥杜因", ref_id="FE183812", gender=0, relationship_rank=3)


def setup(*chars, said="", nearby=(), **overrides):
    deps = make_deps(_NoServer(), **overrides)
    engine = ActionEngine(deps.settings)
    deps.actions = engine
    ctx = context()
    ctx.nearby = [NearbyActor(n) for n in nearby]
    conv = Conversation(deps, roster(*(chars or (player(), xiaopa()))), ctx)
    if said is not None:
        conv._add_user(said)
    return conv, engine


def ids(items):
    return [p["identifier"] for item in items for p in item.actions]


def calls(*pairs):
    return [ToolCall(f"call_{i}", name, args) for i, (name, args) in enumerate(pairs)]


async def tool_payloads(engine, conv, *pairs):
    items = await engine.on_tool_calls(conv, calls(*pairs), conv._gen)
    return [p for item in items for p in item.actions]


def test_longest_phrase_wins():
    candidates = [("teleport", ["传送过来", "传过来"]), ("moveto", ["过来", "快过来"]), ("follow", ["跟过来"]),
                  ("wait", ["等我回来"]), ("back", ["回来"])]
    assert longest_matches("快传送过来！", candidates) == ["teleport"]
    assert longest_matches("你跟过来吧", candidates) == ["follow"]
    assert longest_matches("在这等我回来", candidates) == ["wait"]
    assert longest_matches("快过来，然后跟过来", candidates) == ["moveto", "follow"]
    assert longest_matches("快过来，别跟过来", candidates) == ["moveto"]  # 别 negates the second one


def test_watch_the_house_gives_wait_only_for_the_named_npc():
    """05:49:04 in the log: '奥杜因，你还是看家。' produced both unfollow and wait."""
    conv, engine = setup(player(), odahviing(), xiaopa(), said="奥杜因，你还是看家。")
    items = engine.immediate(conv, conv._gen)
    assert ids(items) == ["mantella_npc_wait"]
    assert items[0].actions[0]["arguments"]["source"] == ["奥杜因"]
    assert "<game>" in conv.history[-1].text and "奥杜因已经照做" in conv.history[-1].text

    async def go():
        return await tool_payloads(engine, conv, ("stop_following", '{"source": ["奥杜因"]}'),
                                   ("wait_here", '{"source": ["奥杜因"]}'))

    assert run(go()) == []


def test_come_here_moves_everyone_to_the_player():
    conv, engine = setup(player(), xiaopa(), xiaohong(), said="你们发什么呆呢？快点过来呀。")
    items = engine.immediate(conv, conv._gen)
    assert ids(items) == ["mantella_npc_moveto"]
    args = items[0].actions[0]["arguments"]
    assert args == {"source": ["小帕", "傲达威英"], "target": "碧落琉琴"}


def test_wait_for_me_to_return_does_not_also_make_the_group_walk_over():
    conv, engine = setup(player(), xiaopa(), xiaohong(), said="你们在这里等我，回来。")
    items = engine.immediate(conv, conv._gen)
    assert ids(items) == ["mantella_npc_wait"]
    assert items[0].actions[0]["arguments"]["source"] == ["小帕", "傲达威英"]

    async def go():
        return await tool_payloads(engine, conv, ("walk_to", '{"source": ["小帕"]}'))

    assert run(go()) == []


def test_separate_wait_and_return_commands_keep_their_own_targets():
    conv, engine = setup(player(), xiaopa(), xiaohong(), said="小帕，在这里等我。小红，回来。")
    items = engine.immediate(conv, conv._gen)
    assert ids(items) == ["mantella_npc_wait", "mantella_npc_moveto"]
    assert [item.actions[0]["arguments"]["source"] for item in items] == [["小帕"], ["傲达威英"]]


def test_group_stop_order_targets_group_even_when_the_next_clause_names_two():
    conv, engine = setup(player(), xiaopa(), xiaohong(), odahviing(),
                         said="你们三个停手，不准打架。小帕，你和小红又打起来了。")
    items = engine.immediate(conv, conv._gen)
    assert ids(items) == ["mantella_npc_forgiven"]
    assert items[0].actions[0]["arguments"]["source"] == ["小帕", "傲达威英", "奥杜因"]


def test_teleport_is_not_also_a_walk():
    conv, engine = setup(said="小帕，传送过来。")
    assert ids(engine.immediate(conv, conv._gen)) == ["mantella_npc_teleport"]


def test_negated_command_does_nothing():
    conv, engine = setup(said="别跟上来了，我自己去。")
    assert "mantella_npc_follow" not in ids(engine.immediate(conv, conv._gen))


def test_unrequested_unfollow_and_wait_are_dropped():
    conv, engine = setup(said="今天天气不错。")

    async def go():
        return await tool_payloads(engine, conv, ("stop_following", '{"source": ["小帕"]}'),
                                   ("wait_here", '{"source": ["小帕"]}'))

    assert run(go()) == []
    assert {r for _, r in engine.turns[conv.id].dropped} == {"the player did not ask for it"}


def test_quoted_hypothetical_and_negated_requests_do_not_drive_movement():
    for text in ("别跟过来。", "如果我说跟我来，你会怎么做？", "小帕说：“跟我来。”", "你为什么要跟我来？",
                 'She said "follow me".', "They asked about 'follow me'.", "小帕说：“跟我来", "Do not ever follow me."):
        conv, engine = setup(said=text)
        assert not engine.immediate(conv, conv._gen), text
        assert not run(tool_payloads(engine, conv, ("follow_player", '{"source":["小帕"]}'))), text


def test_independent_commands_and_late_correction_resolve_per_recipient():
    for divider in ("。", "，"):
        conv, engine = setup(player(), xiaopa(), xiaohong(), said=f"小帕，在这里等我{divider}小红，跟我来。")
        sent = [item.actions[0] for item in engine.immediate(conv, conv._gen)]
        assert [(item["identifier"], item["arguments"]["source"]) for item in sent] == [
            ("mantella_npc_wait", ["小帕"]), ("mantella_npc_follow", ["傲达威英"])]
    conv, engine = setup(said="跟我来。算了，在这里等我。")
    assert ids(engine.immediate(conv, conv._gen)) == ["mantella_npc_wait"]
    for polite in ("你能跟我来吗？", "如果方便的话，请跟我来。", "If you don't mind, follow me."):
        conv, engine = setup(said=polite)
        assert ids(engine.immediate(conv, conv._gen)) == ["mantella_npc_follow"]


def test_no_actions_on_a_turn_where_the_player_said_nothing():
    conv, engine = setup(player(), xiaopa(), xiaohong(), said=None)
    conv._add_user("", system_note="碧落琉琴没说话。", banter=True)
    assert conv.is_banter_turn()

    async def go():
        return await tool_payloads(engine, conv, ("follow_player", '{"source": ["小帕"]}'))

    assert run(go()) == []


def test_fragmented_and_sloppy_arguments_are_read():
    conv, engine = setup(said="跟我来吧，小帕。")

    async def go():
        engine.turns.clear()
        return await tool_payloads(engine, conv, ("follow_player", "{'source': ['小帕',]"))

    payloads = run(go())
    assert payloads == [{"identifier": "mantella_npc_follow", "arguments": {"source": ["小帕"]}}]


def test_unknown_names_are_dropped_and_nicknames_resolve():
    conv, engine = setup(player(), xiaopa(), xiaohong(), said="小红，跟我走。")

    async def go():
        known = await tool_payloads(engine, conv, ("follow_player", '{"source": ["小红"]}'))
        engine.turns.clear()
        unknown = await tool_payloads(engine, conv, ("walk_to", '{"source": ["小帕"], "target": "纳兹姆"}'))
        return known, unknown

    known, unknown = run(go())
    assert known[0]["arguments"]["source"] == ["傲达威英"]
    assert unknown == []


def test_invite_only_someone_the_player_named():
    conv, engine = setup(said="把卫兵也叫来一起聊。", nearby=["卫兵", "铁匠"])

    async def go():
        named = await tool_payloads(engine, conv, ("invite_to_talk", '{"source": ["卫兵"]}'))
        engine.turns.clear()
        unnamed = await tool_payloads(engine, conv, ("invite_to_talk", '{"source": ["铁匠"]}'))
        return named, unnamed

    named, unnamed = run(go())
    assert named[0]["arguments"]["source"] == ["卫兵"] and unnamed == []


def test_emote_name_becomes_the_idle_form_id():
    conv, engine = setup(said="跳个舞给我看。")

    async def go():
        return await tool_payloads(engine, conv, ("gesture", '{"emote": "dance"}'))

    payload = run(go())[0]
    assert payload["identifier"] == "mantella_npc_emote"
    assert payload["arguments"] == {"source": ["小帕"], "emote_name_id": 0x000F7C8A}


def test_tool_definitions_are_sorted_and_stable():
    conv, engine = setup(said="你好。")
    first = engine.tools(conv)
    names = [t["function"]["name"] for t in first]
    assert names == sorted(names) and first == engine.tools(conv)
    assert "碧落琉琴" not in engine.prompt_text(conv)


def test_action_names_cover_tool_names_identifiers_labels_and_keywords():
    conv, engine = setup(said="你好。")
    names = engine.action_names(conv)
    assert names["follow_player"] == names["mantella_npc_follow"] == names["跟随"] == "mantella_npc_follow"


# ---- through a real conversation and the fake model ----

def live(fake, *chars, **overrides):
    deps = make_deps(fake, **overrides)
    deps.actions = ActionEngine(deps.settings)
    return deps, Conversation(deps, roster(*(chars or (player(), xiaopa()))), context())


def test_native_tool_call_with_fragmented_arguments(fake_llm):
    fake_llm.script("npc-model", f.tool_call("follow_player", '{"source": ["小帕"]}', split=5, text="好，我跟着你。"))
    deps, conv = live(fake_llm)

    async def go():
        await conv.start()
        await conv.player_input("一起去龙堡吧。")
        items = await drain(conv)
        await deps.chain.client.close()
        return items

    items = run(go())
    assert [i.text for i in items if isinstance(i, Line)] == ["好，我跟着你。"]
    assert "mantella_npc_follow" in ids([i for i in items if isinstance(i, ActionItem)])
    assert fake_llm.chat_requests()[0].json["tools"]


def test_tool_call_written_as_text_is_carried_out(fake_llm):
    fake_llm.script("npc-model", f.answer('<tool_call>{"name": "gesture", "arguments": {"emote": "dance"}}</tool_call>',
                                          "好啊，看我的。"))
    deps, conv = live(fake_llm)

    async def go():
        await conv.start()
        await conv.player_input("跳个舞吧。")
        items = await drain(conv)
        await deps.chain.client.close()
        return items

    items = run(go())
    lines = [i for i in items if isinstance(i, Line)]
    assert [l.text for l in lines] == ["好啊，看我的。"]
    assert lines[0].actions[0]["identifier"] == "mantella_npc_emote"


def test_service_without_tool_support_switches_to_action_words(fake_llm):
    fake_llm.script("npc-model", f.status(400, {"error": {"message": "tools are not supported"}}),
                    f.answer("跟随：好，走吧。"))
    deps, conv = live(fake_llm)

    async def go():
        await conv.start()
        await conv.player_input("一起去龙堡吧。")
        items = await drain(conv)
        await conv.player_input("走快点。")
        await drain(conv)
        await deps.chain.client.close()
        return items

    items = run(go())
    lines = [i for i in items if isinstance(i, Line)]
    assert [l.text for l in lines] == ["好，走吧。"]
    assert lines[0].actions[0]["identifier"] == "mantella_npc_follow"
    first, retry, later = fake_llm.chat_requests()
    assert first.json.get("tools") and not retry.json.get("tools") and not later.json.get("tools")
    assert "跟随：" in retry.json["messages"][-1]["content"]
    assert "可用的动作词" in later.json["messages"][0]["content"]


def test_fast_command_goes_out_before_the_model_answers(fake_llm):
    fake_llm.script("npc-model", f.answer("来了来了。", delay=0.5))
    deps, conv = live(fake_llm)

    async def go():
        await conv.start()
        await conv.player_input("小帕，传送过来。")
        first = await conv.next_item(5)
        rest = await drain(conv)
        await deps.chain.client.close()
        return first, rest

    first, rest = run(go())
    assert isinstance(first, ActionItem) and ids([first]) == ["mantella_npc_teleport"]
    assert "小帕已经照做" in [m for m in fake_llm.chat_requests()[0].json["messages"] if m["role"] == "user"][-1][
        "content"]
    assert [i.text for i in rest if isinstance(i, Line)] == ["来了来了。"]


def test_settings_turn_actions_off():
    deps = make_deps(_NoServer(), actions_mode="off")
    engine = ActionEngine(make_settings(_NoServer(), actions_mode="off"))
    conv = Conversation(deps, roster(player(), xiaopa()), context())
    conv._add_user("传送过来。")
    assert engine.immediate(conv, conv._gen) == [] and engine.tools(conv) is None and engine.action_names(conv) == {}


def test_a_line_that_is_only_an_action_word_forces_it():
    conv, engine = setup(said="跟随。")
    assert ids(engine.immediate(conv, conv._gen)) == ["mantella_npc_follow"]


def test_the_same_action_is_not_repeated_without_a_new_request():
    conv, engine = setup(said="陪我走走，跟我来。")

    async def go():
        first = await tool_payloads(engine, conv, ("follow_player", '{"source": ["小帕"]}'))
        conv._add_user("刚才那里真漂亮。")
        conv._gen += 1
        again = await tool_payloads(engine, conv, ("follow_player", '{"source": ["小帕"]}'))
        conv._add_user("你觉得呢？")
        conv._gen += 3  # three turns later the window has passed
        later = await tool_payloads(engine, conv, ("follow_player", '{"source": ["小帕"]}'))
        return first, again, later

    first, again, later = run(go())
    assert len(first) == 1 and again == [] and len(later) == 1


def test_two_calls_in_one_reply_keep_only_what_the_player_asked_for():
    conv, engine = setup(said="小帕，你在这等我。")

    async def go():
        return await tool_payloads(engine, conv, ("follow_player", '{"source": ["小帕"]}'),
                                   ("wait_here", '{"source": ["小帕"]}'))

    assert [p["identifier"] for p in run(go())] == ["mantella_npc_wait"]


def test_telling_someone_copies_the_memory(tmp_path):
    from animacy.engine.memory import MemoryStore

    calls_seen = []

    class Memory(MemoryStore):
        async def share_latest(self, world_id, source, recipient, recipient_ref=""):
            calls_seen.append((source.name, recipient))
            return True

    conv, engine = setup(said="把这事告诉卫兵。", nearby=["卫兵"])
    conv.deps.memory = Memory(tmp_path, conv.settings)

    async def go():
        payloads = await tool_payloads(engine, conv, ("tell_someone", '{"recipient": "卫兵"}'))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return payloads

    payloads = run(go())
    assert payloads[0]["arguments"] == {"debug_message": "小帕会把这次的话转告给卫兵。", "recipient_succeeded": True}
    assert calls_seen == [("小帕", "卫兵")]
