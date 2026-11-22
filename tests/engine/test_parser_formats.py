"""Everything a model might write, and what must come out of it. Each case runs twice: the whole reply in one
piece and one character at a time, as a slow stream delivers it."""
from __future__ import annotations

import pytest

from animacy.engine.characters import Character
from animacy.engine.parser import ActionKeyword, ResponseParser, SentenceEvent, call_arguments
from tests.engine.helpers import player, roster, xiaohong, xiaopa

ACTIONS = {"npc_follow": "mantella_npc_follow", "mantella_npc_follow": "mantella_npc_follow",
           "npc_wait": "mantella_npc_wait", "跟随": "mantella_npc_follow", "follow": "mantella_npc_follow"}


def lydia() -> Character:
    return Character("Lydia", ref_id="000A2C94", gender=1)


def run(text, chars, *, by_char, **options):
    options.setdefault("min_chars", 0)
    options.setdefault("action_names", ACTIONS)
    p = ResponseParser(roster(*chars), **options)
    events = []
    for piece in (list(text) if by_char else [text]):
        events += p.feed(piece)
    events += p.finish()
    return events, p


def said(events):
    return [(e.speaker.name, e.text) for e in events if isinstance(e, SentenceEvent) and not e.is_narration]


def actions(events):
    return [(a.identifier, a.arguments) for a in events if isinstance(a, ActionKeyword)]


ONE = (player(), xiaopa())
GROUP = (player(), xiaopa(), xiaohong())

CASES = [
    # (id, text, characters, expected spoken lines, expected actions, options)
    ("think_block", "<think>玩家想让我跟上，我应该调用工具。</think>来了，别催。", ONE, [("小帕", "来了，别催。")], [], {}),
    ("thinking_upper", "<THINKING>\nplan\n</THINKING>\n好。我们走。", ONE, [("小帕", "好。"), ("小帕", "我们走。")], [], {}),
    ("orphan_close", "用户让我过去。我需要回答。</think>来了。", ONE, [("小帕", "来了。")], [], {}),
    ("echoed_game_note", "<game>下午3点，下雨</game>\n这雨下得真烦。", ONE, [("小帕", "这雨下得真烦。")], [], {}),
    ("special_tokens", "好的。<|im_end|>", ONE, [("小帕", "好的。")], [], {}),
    ("deepseek_token", "走吧。<｜end▁of▁sentence｜>", ONE, [("小帕", "走吧。")], [], {}),
    ("speech_tag", "<speech>你好呀。</speech>", ONE, [("小帕", "你好呀。")], [], {}),
    ("speaker_attr", '<line speaker="小红">哼。</line><line speaker="小帕">嘿嘿。</line>', GROUP,
     [("傲达威英", "哼。"), ("小帕", "嘿嘿。")], [], {}),
    ("bold_label", "**小帕**：你好。\n**小红：** 哼。", GROUP, [("小帕", "你好。"), ("傲达威英", "哼。")], [], {}),
    ("bracket_label", "【小红】快走。\n[小帕]：等等我。", GROUP, [("傲达威英", "快走。"), ("小帕", "等等我。")], [], {}),
    ("label_with_action", "小红（笑）：笨蛋。", GROUP, [("傲达威英", "笨蛋。")], [], {}),
    ("label_with_verb", "小帕笑着说道：好啊。\n傲达威英说：不行。", GROUP, [("小帕", "好啊。"), ("傲达威英", "不行。")], [], {}),
    ("english_label", "Lydia says: I am sworn to carry your burdens.", (player(), lydia(), xiaopa()),
     [("Lydia", "I am sworn to carry your burdens.")], [], {}),
    ("list_markers", "- 小帕：好。\n- 小红：哼。", GROUP, [("小帕", "好。"), ("傲达威英", "哼。")], [], {}),
    ("mid_line_switch", "小帕：好啊，傲达威英：不要。", GROUP, [("小帕", "好啊，"), ("傲达威英", "不要。")], [], {}),
    ("novel_prefix", "小帕笑了笑，说道：“来了，别催。”", ONE, [("小帕", "来了，别催。")], [], {}),
    ("novel_pronoun", "她笑了笑，说道：“来了。”", ONE, [("小帕", "来了。")], [], {}),
    ("novel_after", "“快走，”小红说，“别磨蹭。”", GROUP, [("傲达威英", "快走，"), ("傲达威英", "别磨蹭。")], [], {}),
    ("novel_after_period", "“来了。”她说。", ONE, [("小帕", "来了。")], [], {}),
    ("novel_english", '"Coming," Lydia said. "Don\'t rush me."', (player(), lydia(), xiaopa()),
     [("Lydia", "Coming,"), ("Lydia", "Don't rush me.")], [], {}),
    ("novel_then_narration", "小帕笑了笑，说道：“好。”\n小帕转身走了。", ONE, [("小帕", "好。")], [], {}),
    ("quotes_wrap", "“来了，别催。”", ONE, [("小帕", "来了，别催。")], [], {}),
    ("corner_quotes", "「走吧。」", ONE, [("小帕", "走吧。")], [], {}),
    ("quote_inside_speech", "他说过“别回头”。", ONE, [("小帕", "他说过“别回头”。")], [], {}),
    ("hidden_label", "思考：玩家想让我过去。\n\n回答：来了。", ONE, [("小帕", "来了。")], [], {}),
    ("keep_label", "Response: Coming.", (player(), lydia()), [("Lydia", "Coming.")], [], {}),
    ("narration_label", "动作：点头\n好的。", ONE, [("小帕", "好的。")], [], {}),
    ("hermes_tool_call", '好，我跟着你。<tool_call>{"name": "npc_follow", "arguments": {"source": ["小帕"]}}</tool_call>',
     ONE, [("小帕", "好，我跟着你。")], [("mantella_npc_follow", {"source": ["小帕"]})], {}),
    ("llama_function", '<function=npc_follow>{"source": ["小帕"]}</function>走吧。', ONE, [("小帕", "走吧。")],
     [("mantella_npc_follow", {"source": ["小帕"]})], {}),
    ("mistral_tool_calls", '[TOOL_CALLS] [{"name": "npc_wait", "arguments": {"source": ["小帕"]}}]\n我在这等你。', ONE,
     [("小帕", "我在这等你。")], [("mantella_npc_wait", {"source": ["小帕"]})], {}),
    ("json_reply", '{"speaker": "小帕", "text": "我在这。", "action": "npc_wait"}', ONE, [("小帕", "我在这。")],
     [("mantella_npc_wait", {})], {}),
    ("json_fence_lines", '```json\n{"lines": [{"speaker": "小红", "text": "哼。"}, {"speaker": "小帕", "text": "嘿嘿。"}]}\n```',
     GROUP, [("傲达威英", "哼。"), ("小帕", "嘿嘿。")], [], {}),
    ("json_name_keys", '{"小帕": "好呀。", "傲达威英": "不去。"}', GROUP, [("小帕", "好呀。"), ("傲达威英", "不去。")], [], {}),
    ("json_broken", "{'response': '来了，别催。'", ONE, [("小帕", "来了，别催。")], [], {}),
    ("openai_shape", '{"type": "function", "function": {"name": "npc_follow", "arguments": "{\\"source\\": [\\"小帕\\"]}"}}',
     ONE, [], [("mantella_npc_follow", {"source": ["小帕"]})], {}),
    ("text_call", "npc_follow(source=[\"小帕\"])\n走吧。", ONE, [("小帕", "走吧。")],
     [("mantella_npc_follow", {"source": ["小帕"]})], {}),
    ("code_fence_code", "```python\nprint('x')\n```\n好。", ONE, [("小帕", "好。")], [], {}),
    ("unknown_cjk_speaker_in_group", "小帕：嗯。\n卫兵：站住！", GROUP, [("小帕", "嗯。")], [], {}),
    ("nearby_name_single", "嗯。\n卫兵：站住！", ONE, [("小帕", "嗯。")], [], {"other_names": ["卫兵"]}),
    ("group_word_colon_kept", "小帕：听着：我们得走了。", GROUP, [("小帕", "听着：我们得走了。")], [], {}),
    ("player_label_stops", "小帕：好。\n碧落琉琴说：我也去。", GROUP, [("小帕", "好。")], [], {}),
    ("heading_and_bullets", "### 回复\n1. 好的。", ONE, [("小帕", "好的。")], [], {}),
    ("emoji", "好呀😊！", ONE, [("小帕", "好呀！")], [], {}),
    ("first_clause", "好啊好啊好啊，我们这就出发去龙堡。", ONE, [("小帕", "好啊好啊好啊，"), ("小帕", "我们这就出发去龙堡。")], [],
     {"first_clause_chars": 6}),
    ("first_clause_not_attribution", "小帕笑了笑，说道：“好。”", ONE, [("小帕", "好。")], [], {"first_clause_chars": 4}),
]


@pytest.mark.parametrize("by_char", [False, True], ids=["whole", "by_char"])
@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_format(case, by_char):
    _, text, chars, expected_lines, expected_actions, options = case
    events, p = run(text, chars, by_char=by_char, **options)
    assert said(events) == expected_lines, p.dropped
    assert actions(events) == expected_actions


def test_reasoning_without_tags_is_held_until_the_closing_tag():
    events, p = run("好的，用户让我跟上，我应该调用工具。然后回答。</think>来了。", ONE, by_char=True)
    assert said(events) == [("小帕", "来了。")]


def test_a_reply_that_opens_with_a_leak_is_still_said_when_no_closing_tag_comes():
    events, _ = run("在动作上，我应该先移动到你身边。来了，别催。", ONE, by_char=False)
    assert said(events) == [("小帕", "来了，别催。")]


def test_call_arguments():
    assert call_arguments('source=["小帕"], target="碧落琉琴"') == {"source": ["小帕"], "target": "碧落琉琴"}
    assert call_arguments('{"source": ["小帕"]}') == {"source": ["小帕"]}
    assert call_arguments("小帕, 傲达威英") == {"source": ["小帕", "傲达威英"]}
    assert call_arguments("") == {}
