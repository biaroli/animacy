from __future__ import annotations

from animacy.engine.context import Context, NearbyActor, clean_events, compact_events, drop_stale, time_phrase


def test_location_change_gives_a_note_and_updates_the_place():
    ctx = Context(language="zh")
    ctx.update(location="雪漫城")
    ctx.add_events(["The location is now 白漫城.", "小帕 picked up / took 铁剑."])
    events, note = ctx.take_events(5, "碧落琉琴")
    assert ctx.location == "白漫城"
    assert "离开雪漫城" in note and "现在在白漫城" in note
    assert events == ["小帕 picked up / took 铁剑"]
    assert ctx.take_events(5) == ([], None)
    assert ctx.location_changes == 1


def test_the_bear_is_forgotten_after_moving_on():
    """2026-11-21 complaint: the bear was dead and the party had moved on before the NPCs started on the bear."""
    events = ["碧落琉琴 hit 熊 with 铁剑.", "熊 died.", "The location is now 白漫城.", "小帕 picked up / took 苹果."]
    assert drop_stale(events, [0, 1, 2, 3], now=3, max_age=0) == events[2:]


def test_explicit_place_wins_over_late_location_and_combat_events():
    ctx = Context()
    ctx.update(location="灵魂石冢", game_days=45.1, events=["小帕 hit 石像鬼."])
    ctx.update(location="寒犁农场", game_days=45.8, events=[
        "The location is now 灵魂石冢.", "小帕 hit 石像鬼.",
        "The location is now 寒犁农场.", "小帕 picked up / took 苹果.",
        "The location is now 灵魂石冢.", "小帕 cast the spell 火球术.",
    ])
    ctx.update(location="灵魂石冢", game_days=45.2, events=["石像鬼 hit 小帕."])
    events, note = ctx.take_events(8)
    assert ctx.location == "寒犁农场"
    assert events == ["小帕 picked up / took 苹果"]
    assert "现在在寒犁农场" in note


def test_rooms_with_the_same_display_name_clear_the_old_scene():
    ctx = Context()
    ctx.update(location="旅馆", scene_id="00000010", events=["小帕 hit 熊."])
    ctx.update(location="旅馆", scene_id="00000011", events=["小帕 picked up / took 苹果."])
    ctx.update(location="旅馆", scene_id="00000011")
    assert ctx.location_changes == 1
    assert ctx.take_events(5)[0] == ["小帕 picked up / took 苹果"]


def test_old_events_expire():
    assert drop_stale(["旧事.", "新事."], [0.0, 100.0], now=130.0, max_age=60.0) == ["新事."]
    assert drop_stale(["旧事.", "新事."], [0.0, 100.0], now=130.0, max_age=0) == ["旧事.", "新事."]


def test_fighting_before_the_fight_ended_is_dropped():
    events = ["小帕 cast the spell 火球术.", "碧落琉琴 hit 熊.", "熊 is no longer in combat.", "熊 died."]
    assert drop_stale(events, [0] * 4, now=0, max_age=0) == ["熊 is no longer in combat.", "熊 died."]


def test_events_carry_their_arrival_time():
    now = [100.0]
    ctx = Context(language="zh", clock=lambda: now[0])
    ctx.add_events(["很早的事."])
    now[0] = 300.0
    ctx.add_events(["刚才的事."])
    events, _ = ctx.take_events(5, max_age=120)
    assert events == ["刚才的事."]


def test_gear_swaps_and_boilerplate_are_dropped_and_pickups_merged():
    events = ["小帕 equipped 铁剑.", "小帕 unequipped 皮甲.", "小帕 picked up / took 苹果.",
              "小帕 picked up / took 面包 from 箱子.", "(Add to Mantella conversation)"]
    assert clean_events(events) == ["小帕 picked up / took 苹果、面包"]


def test_combat_spam_is_merged_and_dropped_first_and_the_newest_location_stays():
    events = ["小帕 cast the spell 火球术."] * 6 + ["小红 consumed 治疗药水."] * 2 + [
        "The location is now 幽窟地穴.", "Nazeem died.", "The location is now 龙堡.", "碧落琉琴 said hello."]
    kept, place = compact_events(events, 3)
    assert place == "龙堡"
    assert kept[-1] == "The location is now 龙堡."
    assert "Nazeem died." in kept and "碧落琉琴 said hello." in kept
    assert len(kept) == 3


def test_repeats_are_counted():
    kept, _ = compact_events(["A hit B."] * 3, 5)
    assert kept == ["A hit B. (x3)"]


def test_time_phrases():
    assert time_phrase(15, "zh") == "下午3点"
    assert time_phrase(2, "zh") == "深夜2点"
    assert time_phrase(15, "en") == "3 in the afternoon"
    assert time_phrase(0, "en") == "midnight"
    assert time_phrase(None, "zh") == ""


def test_place_line_and_now_note_are_separate():
    ctx = Context(language="zh")
    ctx.update(location="龙堡", hour=9, game_days=41.2, weather="下雨", nearby=[NearbyActor("伊瑞雷斯", 12.0)])
    assert ctx.describe_place() == "地点：龙堡"
    assert ctx.describe_now() == "第41天，上午9点；天气下雨；附近有伊瑞雷斯"
