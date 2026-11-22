"""What the conversation engine needs from a memory store, plus the fair-share trimming of memories (from Parley)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

from animacy.engine.characters import Character


@dataclass
class TranscriptLine:
    speaker: str
    text: str
    is_player: bool = False
    is_narration: bool = False


@dataclass
class ConversationRecord:
    conversation_id: str
    world_id: str
    participants: list[Character]
    lines: list[TranscriptLine]
    started_at: float = field(default_factory=time.time)
    ended_at: float = field(default_factory=time.time)
    game_days: float | None = None
    hour: int | None = None
    location: str = ""
    language: str = "zh"
    summary: str = ""          # running summary written during the conversation (compaction)
    summary_covers: int = 0    # transcript lines that summary stands for

    @property
    def is_empty(self) -> bool:
        return not any(line.text.strip() for line in self.lines)


class MemoryProvider(Protocol):
    def memories_for(self, world_id: str, characters: list[Character]) -> list[tuple[str, list[str]]]:
        """(character name, memory entries oldest first) for each NPC."""

    async def save(self, record: ConversationRecord) -> None:
        """Store a finished conversation. Must not raise for ordinary failures."""


class NullMemory:
    """Remembers nothing. Used until a real store is configured, and in tests."""

    def memories_for(self, world_id: str, characters: list[Character]) -> list[tuple[str, list[str]]]:
        return []

    async def save(self, record: ConversationRecord) -> None:
        return None


def trim_memories(memories: list[tuple[str, list[str]]], max_tokens: int,
                  count: Callable[[str], int]) -> list[tuple[str, list[str], bool]]:
    """Keep each NPC's newest entries within a fair share of `max_tokens`: an NPC that needs less than its share keeps
    everything and leaves the rest to the others. Returns (name, kept entries, whether older ones were left out)."""
    costs = [[count(e) + 1 for e in entries] for _, entries in memories]
    budgets = [0] * len(memories)
    open_ = list(range(len(memories)))
    left = max(0, int(max_tokens))
    while open_:
        share = left // len(open_)
        satisfied = [i for i in open_ if sum(costs[i]) <= share]
        if not satisfied:
            for i in open_:
                budgets[i] = share
            break
        for i in satisfied:
            budgets[i] = sum(costs[i])
            left -= budgets[i]
            open_.remove(i)
    kept = []
    for (name, entries), cost, budget in zip(memories, costs, budgets):
        n, used = 0, 0
        for c in reversed(cost):
            if used + c > budget:
                break
            used += c
            n += 1
        kept.append((name, entries[len(entries) - n:] if n else [], n < len(entries)))
    return kept
