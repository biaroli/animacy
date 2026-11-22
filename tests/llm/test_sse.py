from __future__ import annotations

import json

import pytest

from animacy.llm.sse import DONE, SSEDecoder, SSEFormatError


def chunk(text):
    return {"choices": [{"index": 0, "delta": {"content": text}}]}


def feed_all(pieces):
    decoder = SSEDecoder()
    out = []
    for piece in pieces:
        out.extend(decoder.feed(piece))
    out.extend(decoder.finish())
    return out, decoder


def event(obj, sep=b"\n"):
    return b"data: " + json.dumps(obj, ensure_ascii=False).encode() + sep + sep


def test_lf_and_done():
    out, _ = feed_all([event(chunk("a")) + event(chunk("b")) + b"data: [DONE]\n\n"])
    assert out == [chunk("a"), chunk("b"), DONE]


def test_crlf_split_between_cr_and_lf():
    data = event(chunk("你好"), b"\r\n")
    cut = data.index(b"\r") + 1
    out, _ = feed_all([data[:cut], data[cut:]])
    assert out == [chunk("你好")]


def test_cr_only_line_ends():
    out, _ = feed_all([event(chunk("x"), b"\r")])
    assert out == [chunk("x")]


def test_comments_keepalives_and_other_fields_are_ignored():
    raw = b": keep-alive\n\nevent: message\nid: 7\nretry: 100\n" + event(chunk("ok"))
    out, _ = feed_all([raw])
    assert out == [chunk("ok")]


def test_data_without_space():
    out, _ = feed_all([b"data:" + json.dumps(chunk("x")).encode() + b"\n\n"])
    assert out == [chunk("x")]


def test_multi_line_data_is_joined():
    text = json.dumps(chunk("多行"), ensure_ascii=False)
    first, second = text[:10], text[10:]
    raw = f"data: {first}\ndata: {second}\n\n".encode()
    out, _ = feed_all([raw])
    assert out == [chunk("多行")]


def test_events_without_blank_lines_between_them():
    raw = (b"data: " + json.dumps(chunk("a")).encode() + b"\n" + b"data: " + json.dumps(chunk("b")).encode()
           + b"\n\n")
    out, _ = feed_all([raw])
    assert out == [chunk("a"), chunk("b")]


def test_utf8_split_inside_a_character():
    data = event(chunk("龙裔"))
    cut = data.index("龙".encode()) + 1
    out, _ = feed_all([data[:cut], data[cut:]])
    assert out == [chunk("龙裔")]


def test_byte_by_byte():
    data = event(chunk("一字一字")) + b"data: [DONE]\n\n"
    out, _ = feed_all([data[i:i + 1] for i in range(len(data))])
    assert out == [chunk("一字一字"), DONE]


def test_unreadable_pieces_are_counted_and_skipped():
    out, decoder = feed_all([b"data: {broken\n\n" + event(chunk("ok"))])
    assert out == [chunk("ok")]
    assert decoder.bad_pieces == 1


def test_last_event_without_trailing_blank_line():
    out, _ = feed_all([b"data: " + json.dumps(chunk("tail")).encode()])
    assert out == [chunk("tail")]


def test_plain_json_completion_becomes_one_chunk():
    body = {"id": "x", "object": "chat.completion", "model": "m",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "整段回答。",
                                                  "tool_calls": [{"id": "c1", "type": "function",
                                                                  "function": {"name": "Follow", "arguments": "{}"}}]},
                         "finish_reason": "stop"}],
            "usage": {"total_tokens": 3}}
    raw = json.dumps(body, ensure_ascii=False).encode()
    out, decoder = feed_all([raw[:7], raw[7:]])
    assert decoder.mode == "json"
    assert len(out) == 1
    delta = out[0]["choices"][0]["delta"]
    assert delta["content"] == "整段回答。"
    assert delta["tool_calls"][0]["function"]["name"] == "Follow" and delta["tool_calls"][0]["index"] == 0
    assert out[0]["choices"][0]["finish_reason"] == "stop"
    assert out[0]["usage"] == {"total_tokens": 3}


def test_json_error_body_is_passed_through():
    out, _ = feed_all([b'  {"error": {"message": "quota"}}'])
    assert out == [{"error": {"message": "quota"}}]


def test_broken_json_body_raises():
    decoder = SSEDecoder()
    decoder.feed(b"{nope")
    with pytest.raises(SSEFormatError):
        decoder.finish()
