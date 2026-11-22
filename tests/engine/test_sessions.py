from __future__ import annotations

import pytest

from animacy.engine.sessions import SessionError, SessionManager
from tests.engine.helpers import RecordingMemory, context, make_deps, player, roster, xiaohong, xiaopa
from tests.helpers import run


def test_starting_again_ends_the_running_conversation_and_saves_it_once(fake_llm):
    memory = RecordingMemory()
    deps = make_deps(fake_llm, memory=memory)

    async def go():
        sessions = SessionManager(deps)
        first = await sessions.start(roster(player(), xiaopa()), context(), world_id="w")
        second = await sessions.start(roster(player(), xiaohong()), context(), world_id="w")
        await sessions.close()
        await deps.chain.client.close()
        return first, second

    first, second = run(go())
    assert first.ended and first.end_reason == "replaced"
    assert second.ended and second.end_reason == "shutdown"
    assert [r.conversation_id for r in memory.saved] == [first.id, second.id]


def test_sessions_are_separate(fake_llm):
    deps = make_deps(fake_llm)

    async def go():
        sessions = SessionManager(deps)
        a = await sessions.start(roster(player(), xiaopa()), context(), session_id="a")
        b = await sessions.start(roster(player(), xiaohong()), context(), session_id="b")
        await a.player_input("只对小帕说。")
        result = (sessions.get("a") is a, sessions.get("b") is b, len(b.history))
        await sessions.close()
        await deps.chain.client.close()
        return result

    assert run(go()) == (True, True, 0)


def test_missing_session_is_a_typed_error(fake_llm):
    deps = make_deps(fake_llm)
    with pytest.raises(SessionError) as info:
        SessionManager(deps).get("default")
    assert info.value.code == "no_conversation" and info.value.zh and info.value.en


def test_a_conversation_needs_an_npc(fake_llm):
    deps = make_deps(fake_llm)

    async def go():
        await SessionManager(deps).start(roster(player()), context())

    with pytest.raises(SessionError) as info:
        run(go())
    assert info.value.code == "no_npc"
