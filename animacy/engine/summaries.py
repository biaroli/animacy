"""Summary prompts and summary extraction, shared by compaction (during a conversation) and memory (at its end).

The model is asked to put the summary between <summary> tags. extract_summary() still copes when it does not:
reasoning blocks are removed, an unclosed tag is accepted, and without tags a leading preamble line ("好的，以下是
摘要：", "Here is the summary:") and a trailing offer ("需要我……吗") are cut.
"""
from __future__ import annotations

import re
from typing import Any

from animacy.engine.markup import extract_tag, strip_markup

_ZH_RULES = """- 只写已经发生的事实：谁说了什么、答应了什么、做了什么、去了哪里、结果怎样。
- 用第三人称，写全名。按时间顺序。
- 已经结束的事写明结束了，例如熊已经被打死、架已经吵完。换了地点就写明之后到了哪里。
- 留下还没兑现的承诺、没回答的问题、彼此态度的变化。
- 玩家的话来自语音识别，人名可能听错，按在场的人去理解。
- <game> 里是游戏报告的情况，只取和对话有关的部分。
- 不评价，不推测，不写对话里没有的东西。"""

_EN_RULES = """- Write only facts that happened: who said what, what was promised, what was done, where they went, how it ended.
- Third person, full names, in the order things happened.
- Say when something is over, for example that the bear is dead or the quarrel ended. When the place changed, say where they went.
- Keep promises not yet kept, questions not yet answered, and changes in how they feel about each other.
- The player's words come from speech recognition; names may be misheard, read them as the people present.
- <game> holds what the game reported; keep only what matters to the conversation.
- No judgements, no guesses, nothing that is not in the conversation."""

PROMPTS = {
    "zh": {
        "running": "你在为一段游戏对话写前情摘要。角色扮演会接着进行，摘要替代下面这段已经说过的对话。\n\n# 要求\n"
                   + _ZH_RULES + "\n- 三到六句。如果给了之前的摘要，把它和新内容合成一份，旧内容可以压短。\n\n"
                   "# 输出\n摘要放在 <summary> 和 </summary> 之间，标签外面不写任何内容。",
        "memory": "你在为游戏角色写记忆。下面是一场已经结束的对话，写成以后还会记得的经历。\n\n# 要求\n"
                  + _ZH_RULES + "\n- 两到四句。对话再短也要写。\n\n"
                  "# 输出\n记忆放在 <summary> 和 </summary> 之间，标签外面不写任何内容。",
        "merge": "下面是同一个角色的几段旧记忆，按时间先后排列。把它们合成一段，留下以后还用得上的事："
                 "人物关系、承诺、去过的重要地方、发生过的大事。不超过八句。\n\n"
                 "# 输出\n合并后的记忆放在 <summary> 和 </summary> 之间，标签外面不写任何内容。",
    },
    "en": {
        "running": "You are writing a summary of the earlier part of a game conversation. The role-play goes on, and "
                   "the summary replaces the talk below.\n\n# Rules\n" + _EN_RULES +
                   "\n- Three to six sentences. If an earlier summary is given, merge it with the new part; the old "
                   "part may get shorter.\n\n# Output\nPut the summary between <summary> and </summary> and write "
                   "nothing outside the tags.",
        "memory": "You are writing a memory for game characters. Below is a conversation that has ended; write it "
                  "as an experience they will remember.\n\n# Rules\n" + _EN_RULES +
                  "\n- Two to four sentences, even for a short conversation.\n\n# Output\nPut the memory between "
                  "<summary> and </summary> and write nothing outside the tags.",
        "merge": "Below are several old memories of the same character, oldest first. Merge them into one, keeping "
                 "what will still matter: relationships, promises, important places, major events. At most eight "
                 "sentences.\n\n# Output\nPut the merged memory between <summary> and </summary> and write nothing "
                 "outside the tags.",
    },
}

_PREAMBLE = re.compile(r"^\s*(?:好的|好|当然|以下是|下面是|这是|summary|here is|here's|sure|okay|ok)[^\n]{0,30}[:：]\s*\n?",
                       re.IGNORECASE)
_OFFER = re.compile(r"\n?[^\n]*(?:需要我|要不要我|如果需要|希望这|let me know|if you (?:want|need)|hope this)[^\n]*$",
                    re.IGNORECASE)
_LABEL = re.compile(r"^\s*(?:\*\*)?(?:摘要|总结|记忆|前情摘要|summary|memory)(?:\*\*)?\s*[:：]\s*", re.IGNORECASE)


def extract_summary(text: str) -> str:
    """The summary inside a model answer, or "" when there is none."""
    if not text:
        return ""
    tagged = extract_tag(text, "summary")
    if tagged is None:
        tagged = extract_tag(text, "memory")
    if tagged is not None:
        body, _ = strip_markup(tagged)
    else:
        body, _ = strip_markup(text)
        body = _PREAMBLE.sub("", body.strip(), count=1)
        body = _OFFER.sub("", body.strip())
    body = _LABEL.sub("", body.strip())
    body = re.sub(r"^\s*(?:[-*•]|\d+[.)、])\s+", "", body, flags=re.MULTILINE)
    body = body.replace("**", "")
    return re.sub(r"\n{2,}", "\n", body).strip()


def summary_request(kind: str, language: str, conversation: str, previous: str = "") -> list[dict[str, Any]]:
    table = PROMPTS.get(language, PROMPTS["en"])
    parts = []
    if previous.strip():
        parts.append(f"<previous_summary>\n{previous.strip()}\n</previous_summary>")
    parts.append(f"<conversation>\n{conversation.strip()}\n</conversation>")
    return [{"role": "system", "content": table[kind]}, {"role": "user", "content": "\n\n".join(parts)}]


SUMMARY_PARAMS = {"temperature": 0.3, "max_tokens": 700}
