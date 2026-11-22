from __future__ import annotations

from animacy.engine.memory_base import TranscriptLine, trim_memories
from animacy.engine.prompts import MULTI, RADIANT, SINGLE, HistoryMessage, PromptBuilder, fill
from animacy.llm.tokens import estimate
from tests.engine.helpers import context, make_settings, player, roster, xiaohong, xiaopa


class _Fake:
    base_url = "http://127.0.0.1:9/v1"


def builder(**overrides):
    return PromptBuilder(make_settings(_Fake(), **overrides))


def test_three_kinds():
    b = builder()
    one = roster(player(), xiaopa())
    group = roster(player(), xiaopa(), xiaohong())
    npcs_only = roster(xiaopa(), xiaohong())
    assert (b.kind_for(one), b.kind_for(group), b.kind_for(npcs_only)) == (SINGLE, MULTI, RADIANT)
    single = b.build_system(one, context())
    assert "# 你扮演的角色\n你是小帕。\n一条小龙。" in single and "玩家叫碧落琉琴。" in single
    assert single.rstrip().endswith("# 地点\n幽窟地穴")
    multi = b.build_system(group, context())
    assert "你扮演小帕和傲达威英。" in multi and "## 傲达威英\n红色的龙。" in multi and "行首写说话人的名字" in multi
    radiant = b.build_system(npcs_only, context())
    assert "玩家不在场" in radiant and "# 玩家" not in radiant
    english = builder(language="en").build_system(one, context(), world="The story is set in Skyrim.")
    assert "# World\nThe story is set in Skyrim." in english and "You are 小帕." in english
    assert "{" not in single + multi + radiant + english


def test_rules_come_first_and_name_no_one():
    """The rules are the same text in every conversation, so providers that cache prompt prefixes reuse them."""
    b = builder()
    first = b.build_system(roster(player(), xiaopa()), context())
    other = b.build_system(roster(player(), xiaohong()), context(location="雪漫城"))
    rules_end = first.index("# 你扮演的角色")
    assert first[:rules_end] == other[:other.index("# 你扮演的角色")]
    assert "小帕" not in first[:rules_end] and "碧落琉琴" not in first[:rules_end]


def test_no_decorative_symbols_in_the_built_in_prompts():
    from animacy.engine.prompts import REMINDERS, TEMPLATES
    text = str(TEMPLATES) + str(REMINDERS)
    for mark in ("【", "】", "「", "」", "……", "——", "\u2014"):
        assert mark not in text, mark


def test_reminder_is_tagged():
    b = builder()
    assert b.reminder(roster(player(), xiaopa())).startswith("<reminder>小帕回一到三句口语")
    group = b.reminder(roster(player(), xiaopa(), xiaohong()), addressed=["小帕"])
    assert "由小帕回答" in group and group.endswith("</reminder>")


def test_system_prompt_does_not_change_when_only_time_weather_or_nearby_change():
    b = builder()
    r = roster(player(), xiaopa())
    first = b.build_system(r, context(hour=9))
    second = b.build_system(r, context(hour=15, weather="下雪"))
    assert first == second


def test_unknown_placeholders_are_left_alone():
    assert fill('{"a": 1} {npc_name}', {"npc_name": "小帕"}) == '{"a": 1} 小帕'


def test_budget_keeps_the_newest_messages():
    b = builder()
    history = [HistoryMessage("user", f"第{i}句" + "字" * 200) for i in range(10)]
    messages, dropped = b.fit("系统", history, False, budget=700)
    assert dropped > 0
    assert messages[0]["role"] == "system"
    assert messages[-1]["content"].startswith("第9句")
    assert [m["content"][:3] for m in messages[1:]] == [f"第{i}句" for i in range(dropped, 10)]


def test_assistant_lines_are_written_with_names_in_groups():
    message = HistoryMessage("assistant", lines=[TranscriptLine("小帕", "好。"), TranscriptLine("傲达威英", "哼。")])
    assert message.content(multi=True) == "小帕：好。\n傲达威英：哼。"
    assert message.content(multi=False) == "好。哼。"


def test_fair_share_memories_across_three_npcs():
    memories = [("A", ["a" * 40] * 10), ("B", ["b" * 8]), ("C", ["c" * 40] * 10)]
    kept = trim_memories(memories, 120, estimate)
    by_name = {name: (entries, left_out) for name, entries, left_out in kept}
    assert by_name["B"] == (["b" * 8], False)  # needs little, keeps everything
    assert by_name["A"][1] and by_name["C"][1]
    assert len(by_name["A"][0]) == len(by_name["C"][0]) > 0  # the rest is split evenly, newest kept


def test_memories_and_relationship_appear():
    b = builder()
    text = b.build_system(roster(player(), xiaopa()), context(), memories=[("小帕", ["第40天：一起去了龙堡。"])])
    assert "## 小帕记得的事\n第40天：一起去了龙堡。" in text
    assert "小帕把碧落琉琴当作最亲近的人" in text
