from __future__ import annotations

import pytest

from animacy.core.jsonutil import iter_json_values, lenient_loads, repair_json


@pytest.mark.parametrize("text, expected", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": 1}\n```', {"a": 1}),
    ('好的，参数如下：{"source": ["小帕"]} 就这样。', {"source": ["小帕"]}),
    ("{'source': ['小帕'], 'ok': True, 'x': None}", {"source": ["小帕"], "ok": True, "x": None}),
    ('{"a": 1, "b": [1, 2,],}', {"a": 1, "b": [1, 2]}),
    ('{source: ["小帕"], target: 碧落琉琴}', {"source": ["小帕"], "target": "碧落琉琴"}),
    ('{"text": "他说"快走"然后走了"}', {"text": '他说"快走"然后走了'}),
    ('{"text": "第一行\n第二行"}', {"text": "第一行\n第二行"}),
    ('{"a": 1, // comment\n "b": 2 /* more */}', {"a": 1, "b": 2}),
    ('{"source": ["小帕", "傲达威英"', {"source": ["小帕", "傲达威英"]}),
    ('{"name": "npc_follow", "arguments": {"source": ["小', {"name": "npc_follow", "arguments": {"source": ["小"]}}),
    ('"{\\"source\\": [\\"小帕\\"]}"', {"source": ["小帕"]}),
    ("{“target”: “小帕”}", {"target": "小帕"}),
    ("{\"a\"：1，\"b\"：2}", {"a": 1, "b": 2}),
    ("It's fine: {'msg': 'it\\'s ok'}", {"msg": "it's ok"}),
])
def test_lenient_loads_repairs_model_json(text, expected):
    assert lenient_loads(text) == expected


@pytest.mark.parametrize("text", ["", "   ", "没有任何 JSON", None])
def test_nothing_usable_gives_the_default(text):
    assert lenient_loads(text, default={}) == {}


def test_several_values_in_one_text():
    text = '先跟上 {"name": "follow"} 然后 {"name": "wait"} 和 [1, 2]'
    assert list(iter_json_values(text)) == [{"name": "follow"}, {"name": "wait"}, [1, 2]]


def test_repair_keeps_string_content():
    assert repair_json("{'a': 'x, y: [z]'}") == '{"a": "x, y: [z]"}'
