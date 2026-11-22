from __future__ import annotations

from animacy.engine.parser import ActionKeyword, ResponseParser, SentenceEvent
from tests.engine.helpers import player, roster, xiaohong, xiaopa


def parse(text, *chars, by_char=False, **options):
    r = roster(*(chars or (player(), xiaopa())))
    options.setdefault("min_chars", 0)
    p = ResponseParser(r, **options)
    events = []
    for piece in (list(text) if by_char else [text]):
        events += p.feed(piece)
    events += p.finish()
    return events, p


def lines(events):
    return [(e.speaker.name, e.text) if not e.is_narration else ("*", e.text) for e in events
            if isinstance(e, SentenceEvent)]


def texts(events):
    return [t for _, t in lines(events)]


def test_cjk_punctuation():
    events, _ = parse("你好。今天天气不错！要走了吗？")
    assert texts(events) == ["你好。", "今天天气不错！", "要走了吗？"]


def test_repeated_end_marks_and_closing_quotes_stay_with_the_line():
    events, _ = parse("真的吗？！他说「快走。」然后就走了……")
    assert texts(events) == ["真的吗？！", "他说「快走。」", "然后就走了……"]


def test_decimals_and_abbreviations():
    events, _ = parse("价格是3.5金币。Mr. Smith is here! Is it 3.5 now? Yes.")
    assert texts(events) == ["价格是3.5金币。", "Mr. Smith is here!", "Is it 3.5 now?", "Yes."]


def test_streaming_char_by_char_gives_the_same_lines():
    text = "小帕：你好呀。\n小红：哼，来了。*甩了甩尾巴*走吧！"
    whole, _ = parse(text, player(), xiaopa(), xiaohong())
    pieces, _ = parse(text, player(), xiaopa(), xiaohong(), by_char=True)
    assert lines(whole) == lines(pieces)


def test_full_width_colon_switches_speaker_and_nickname_resolves():
    events, _ = parse("小帕：你好呀。\n小红：哼，来了。", player(), xiaopa(), xiaohong())
    assert lines(events) == [("小帕", "你好呀。"), ("傲达威英", "哼，来了。")]


def test_speaker_switch_in_the_middle_of_a_line():
    events, _ = parse("小帕：好啊。傲达威英：不要。", player(), xiaopa(), xiaohong())
    assert lines(events) == [("小帕", "好啊。"), ("傲达威英", "不要。")]


def test_markdown_bold_name():
    events, _ = parse("**小帕**：你好。", player(), xiaopa(), xiaohong())
    assert lines(events) == [("小帕", "你好。")]


def test_the_player_is_never_voiced():
    events, p = parse("小帕：好。\n碧落琉琴：我也去。", player(), xiaopa(), xiaohong())
    assert lines(events) == [("小帕", "好。")]
    assert p.stopped and p.stop_reason == "player"


def test_unknown_latin_name_with_ascii_colon_stops_the_reply():
    events, p = parse("小帕：嗯。\nNazeem: Do you get to the Cloud District very often?", player(), xiaopa(), xiaohong())
    assert lines(events) == [("小帕", "嗯。")]
    assert p.stop_reason == "unknown_speaker" and p.discarded_names == ["Nazeem"]


def test_full_width_colon_after_a_word_is_punctuation():
    events, p = parse("听着：我们得走了。")
    assert texts(events) == ["听着：我们得走了。"] and not p.stopped


def test_ascii_colon_after_chinese_words_in_a_one_on_one_talk_is_kept():
    events, p = parse("我只说一句: 不行。")
    assert texts(events) == ["我只说一句: 不行。"] and not p.stopped


def test_narration_modes():
    text = "*叹了口气*好吧。（小声）走吧。"
    skipped, _ = parse(text, narration_mode="skip")
    assert texts(skipped) == ["好吧。", "走吧。"]
    narrated, _ = parse(text, narration_mode="narrator")
    assert lines(narrated) == [("*", "叹了口气"), ("小帕", "好吧。"), ("*", "小声"), ("小帕", "走吧。")]
    spoken, _ = parse(text, narration_mode="speak")
    assert texts(spoken) == ["叹了口气好吧。", "小声走吧。"]


def test_unclosed_narration_at_the_end_is_dropped():
    events, _ = parse("好的。*转身离开")
    assert texts(events) == ["好的。"]


def test_short_lines_join_the_next_one():
    events, _ = parse("嗯。好的，我们走吧。", min_chars=3)
    assert texts(events) == ["嗯。好的，我们走吧。"]


def test_a_short_last_line_is_still_said():
    events, _ = parse("我们走吧。好。", min_chars=3)
    assert texts(events) == ["我们走吧。", "好。"]


def test_long_line_is_cut_at_a_comma():
    events, _ = parse("这是一句非常非常长的话，里面有很多很多的字，一直说一直说一直说，终于说完了。", max_chars=12)
    assert len(texts(events)) >= 2
    assert "".join(texts(events)) == "这是一句非常非常长的话，里面有很多很多的字，一直说一直说一直说，终于说完了。"


def test_out_of_character_phrase_stops_the_reply():
    events, p = parse("嗯。作为一个AI，我不能扮演角色。后面的话。", refusal_phrases=["作为一个AI"])
    assert texts(events) == ["嗯。"] and p.stop_reason == "refusal"


def test_max_sentences():
    events, p = parse("一。二。三。四。", max_sentences=2)
    assert texts(events) == ["一。", "二。"] and p.stopped


def test_emoji_and_markdown_are_removed():
    events, _ = parse("好呀😊！**一定**去。")
    assert texts(events) == ["好呀！", "一定去。"]


def test_keyword_action_prefix():
    events, _ = parse("跟随：我跟你走。", action_keywords={"跟随": "mantella_npc_follow"})
    assert isinstance(events[0], ActionKeyword) and events[0].identifier == "mantella_npc_follow"
    assert texts(events) == ["我跟你走。"]


def test_lines_without_a_name_in_a_group_go_to_the_last_speaker():
    events, _ = parse("小红：快点。\n跟上。", player(), xiaopa(), xiaohong())
    assert lines(events) == [("傲达威英", "快点。"), ("傲达威英", "跟上。")]
