from __future__ import annotations

import asyncio
from typing import Any

from animacy.core.clock import FakeClock
from animacy.core.secrets import KeyStore
from animacy.core.settings import Settings
from animacy.engine import config as _config  # noqa: F401
from animacy.engine.characters import Character, Roster
from animacy.engine.context import Context
from animacy.engine.conversation import EngineDeps
from animacy.engine.memory_base import ConversationRecord
from animacy.engine.tts import AudioClip, SilentTTS, silent_wav
from animacy.llm.chain import ChainState, ModelChain
from animacy.llm.client import LLMClient


def player() -> Character:
    return Character("碧落琉琴", ref_id="00000014", base_id="00000007", is_player=True, gender=1)


def xiaopa() -> Character:
    return Character("小帕", ref_id="FE183810", base_id="FE18380E", gender=1, relationship_rank=4, bio="一条小龙。")


def xiaohong() -> Character:
    return Character("傲达威英", ref_id="FE183811", base_id="FE18380F", gender=1, relationship_rank=3, bio="红色的龙。")


def roster(*characters: Character, nicknames: dict | None = None) -> Roster:
    return Roster(characters, nicknames=nicknames or {"傲达威英": ["小红"]})


def make_settings(fake, **overrides: Any) -> Settings:
    values = {
        "llm_api_url": fake.base_url, "llm_model": "npc-model", "llm_backup_models": "", "llm_backup_after": 0,
        "llm_give_up_after": 5.0, "llm_first_token_timeout": 10, "llm_idle_timeout": 2, "llm_total_timeout": 20,
        "llm_connect_timeout": 5, "min_sentence_chars": 0, "automatic_greeting": False, "language": "zh",
        "group_silence_seconds": 0, "tts_timeout": 2.0,
    }
    values.update(overrides)
    return Settings(values=values)


class RecordingMemory:
    def __init__(self, memories=None):
        self.saved: list[ConversationRecord] = []
        self.memories = memories or []

    def memories_for(self, world_id, characters):
        return list(self.memories)

    async def save(self, record):
        self.saved.append(record)


class ScriptedTTS:
    """Per text: a delay (seconds), an Exception, or a list of those used one per call (the last repeats); None
    or anything else answers at once with a 0.5 s clip."""

    def __init__(self, script: dict[str, Any] | None = None):
        self.script = script or {}
        self.calls: list[str] = []

    async def synthesize(self, text, speaker, language):
        self.calls.append(text)
        behaviour = self.script.get(text)
        if isinstance(behaviour, list):
            behaviour = behaviour.pop(0) if len(behaviour) > 1 else (behaviour[0] if behaviour else None)
        if isinstance(behaviour, BaseException):
            raise behaviour
        if isinstance(behaviour, (int, float)):
            await asyncio.sleep(behaviour)
        return AudioClip(silent_wav(0.5), 22050, 0.5)


def make_deps(fake, *, tts=None, memory=None, clock=None, **overrides) -> EngineDeps:
    settings = make_settings(fake, **overrides)
    chain = ModelChain(settings, KeyStore(None), LLMClient(), ChainState(FakeClock()))
    return EngineDeps(settings=settings, chain=chain, tts=tts or SilentTTS(), memory=memory or RecordingMemory(),
                      clock=clock or FakeClock())


def context(**values) -> Context:
    ctx = Context(language="zh")
    ctx.update(**({"location": "幽窟地穴", "hour": 15, "game_days": 41.6} | values))
    return ctx


async def drain(conversation, timeout: float = 5.0, until=None):
    """next_item() until a PlayerTurn or End (or `until` returns True). Returns the items."""
    from animacy.engine.pipeline import End, KeepAlive, PlayerTurn
    items = []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        item = await conversation.next_item(timeout=max(0.05, deadline - loop.time()))
        if isinstance(item, KeepAlive):
            continue
        items.append(item)
        if until is not None and until(item):
            break
        if isinstance(item, (PlayerTurn, End)):
            break
    return items
