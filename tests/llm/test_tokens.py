from __future__ import annotations

from animacy.llm.tokens import count_messages, estimate


def test_cjk_counts_one_token_per_character():
    assert estimate("你好世界") == 4
    assert estimate("abcdefgh") == 2
    assert estimate("你好 abcd") == 2 + 2


def test_message_overhead_and_images():
    plain = count_messages([{"role": "user", "content": "你好"}])
    with_image = count_messages([{"role": "user", "content": [{"type": "text", "text": "你好"},
                                                               {"type": "image_url", "image_url": {"url": "x"}}]}])
    assert with_image - plain == 85
