"""Automatic compaction of a conversation's history, Claude Code's autocompact adapted for real-time talk.

- It runs in the background. A reply never waits for it; until the summary is ready the full history is still sent
  (fit() leaves the oldest messages out of a request only when even that would not fit).
- Triggers: the prompt passes `compact_at` of the token budget, or the scene changed. On a scene change everything
  before the new scene is folded at once, so the NPCs stop going on about a fight that is over.
- The oldest messages up to a player message are folded; the newest `compact_keep_messages` stay verbatim.
- Running summary: the new summary is written from the previous one plus the folded messages, and replaces the
  folded messages only when it is ready. Messages added meanwhile are untouched.
- Summary calls go to `summary_model` when set (a cheaper, faster model), never retry the same model, and after
  three failures in a row compaction stops for this conversation (circuit breaker, as in Claude Code).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from animacy.core.log import say
from animacy.engine.prompts import HistoryMessage, user_message
from animacy.engine.summaries import SUMMARY_PARAMS, extract_summary, summary_request
from animacy.llm.errors import LLMError, short_error

log = logging.getLogger("animacy.engine")
MAX_FAILURES = 3
MIN_SCENE_FOLD_TOKENS = 120


def render_messages(messages: list[HistoryMessage], player_name: str, language: str) -> str:
    """The folded part as plain text for the summariser: <game> notes, then '名字：台词' lines."""
    colon = "：" if language == "zh" else ": "
    out = []
    for message in messages:
        if message.role == "user":
            said = message.meta.get("said")
            notes = message.meta.get("notes")
            if said is None and notes is None:
                out.append(message.text)
            else:
                out.append(user_message(list(notes or []), list(said or []),
                                        f"{player_name}{colon}" if said else ""))
        elif message.role == "assistant":
            if message.lines:
                out.extend(f"{line.speaker}{colon}{line.text}" for line in message.lines if line.text)
            elif message.text:
                out.append(message.text)
    return "\n".join(t for t in out if t and t.strip())


class Compactor:
    def __init__(self, conv: Any):
        self.conv = conv
        self.task: asyncio.Task | None = None
        self.failures = 0
        self.folds = 0
        self.again = False          # a scene change came while a summary was being written
        self.covers_transcript = 0  # transcript lines the summary stands for (memory uses the rest)

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    @property
    def stopped(self) -> bool:
        return self.failures >= MAX_FAILURES

    def _fold_count(self, keep: int) -> int:
        history = self.conv.history
        limit = len(history) - max(1, keep)
        best = 0
        for i in range(1, limit + 1):
            if i < len(history) and history[i].role == "user":
                best = i
        return best

    def check(self, prompt_tokens: int, budget: int) -> None:
        """After a request was built: start compaction when the prompt passed the threshold."""
        settings = self.conv.settings
        if self.stopped or prompt_tokens < settings["compact_at"] * budget:
            return
        count = self._fold_count(settings["compact_keep_messages"])
        if count:
            self.start(count, "budget")

    def scene_changed(self) -> None:
        """Fold everything before the newest player message (the one that carries the scene-change note)."""
        if self.stopped:
            return
        history = self.conv.history
        last_user = max((i for i, m in enumerate(history) if m.role == "user"), default=0)
        if last_user <= 0:
            return
        if self.conv.builder.history_tokens(history[:last_user], self.conv.multi) < MIN_SCENE_FOLD_TOKENS:
            return
        if self.running:
            self.again = True
            return
        self.start(last_user, "scene")

    def start(self, count: int, reason: str) -> None:
        if self.running or count <= 0:
            return
        folded = list(self.conv.history[:count])
        self.task = asyncio.ensure_future(self._run(folded, reason))

    async def _run(self, folded: list[HistoryMessage], reason: str) -> None:
        conv = self.conv
        text = render_messages(folded, conv._player_name(), conv.language)
        if not text.strip():
            self._replace(folded, conv.summary)
            return
        messages = summary_request("running", conv.language, text, previous=conv.summary)
        try:
            entries = None
            model = str(conv.settings["summary_model"]).strip()
            if model:
                entries = await conv.deps.chain.entries(model=model, backups="")
            result = await conv.deps.chain.complete(messages, entries=entries, params=dict(SUMMARY_PARAMS))
            summary = extract_summary(result.text)
            if not summary:
                raise ValueError("empty summary")
        except asyncio.CancelledError:
            raise
        except (LLMError, ValueError) as error:
            self.failures += 1
            log.warning(say(f"压缩：早先的对话没能压成摘要（{short_error(error)}），第 {self.failures} 次",
                            f"Compaction: could not summarise the earlier talk ({short_error(error)}), failure "
                            f"{self.failures}"))
            if self.stopped:
                log.warning(say("压缩：连续失败，这次对话不再压缩，只带最新的对话",
                                "Compaction: failed repeatedly; this conversation keeps only its newest messages"))
            return
        except Exception:
            self.failures += 1
            log.exception("compaction failed")
            return
        self.failures = 0
        self._replace(folded, summary)
        self.folds += 1
        log.info(say(f"压缩：{len(folded)} 条早先的对话压成了摘要（{'换了场景' if reason == 'scene' else '快到上限'}）",
                     f"Compaction: {len(folded)} earlier messages folded into the summary "
                     f"({'scene changed' if reason == 'scene' else 'near the budget'})"))
        if self.again:
            self.again = False
            self.scene_changed()

    def _replace(self, folded: list[HistoryMessage], summary: str) -> None:
        conv = self.conv
        ids = {id(m) for m in folded}
        ends = [m.meta.get("transcript_end", 0) for m in folded]
        conv.history = [m for m in conv.history if id(m) not in ids]
        conv.summary = summary
        self.covers_transcript = max([self.covers_transcript] + ends)

    def cancel(self) -> None:
        if self.running:
            self.task.cancel()
