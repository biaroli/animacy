"""Replay the compiled Fallout client against Animacy without loading Fallout4.exe."""
import asyncio
import ctypes
import os

import pytest

from animacy.vision.window import _matches_title
from tests.engine.helpers import make_settings
from tests.fakes import fake_openai as f
from tests.fakes.fake_stt import FakeSTT
from tests.fakes.fake_tts import FakeTTS
from tests.helpers import run
from tests.test_game_protocols import server
from tests.test_voice_integration import microphone_frames


@pytest.mark.skipif(not os.getenv("ANIMACY_FALLOUT_DLL"), reason="requires the built F4SE plugin")
def test_dll_runtime_gate():
    class PluginInfo(ctypes.Structure):
        _fields_ = [("version", ctypes.c_uint32), ("name", ctypes.c_char_p), ("plugin_version", ctypes.c_uint32)]

    plugin = ctypes.CDLL(os.environ["ANIMACY_FALLOUT_DLL"])
    query = plugin.F4SEPlugin_Query
    query.restype = ctypes.c_bool
    query.argtypes = [ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(PluginInfo)]
    info = PluginInfo()
    for version, editor, expected in ((0x010A0A30, 0, True), (0x010A3D80, 0, False),
                                      (0x010B0F00, 0, False), (0x010A0A30, 1, False)):
        # Query uses only the four scalar fields at the start of the F4SE interface.
        interface = (ctypes.c_uint32 * 4)(0, version, 0, editor)
        assert query(interface, ctypes.byref(info)) is expected
        assert info.name == b"AnimacyFallout4"
        if not expected:
            plugin.F4SEPlugin_Load.restype = ctypes.c_bool
            assert not plugin.F4SEPlugin_Load(interface)


def test_fallout_ptt_window_titles():
    for title in ("Fallout 4", "Fallout4"):
        assert _matches_title("fallout4", title)
    assert _matches_title("fallout4vr", "Fallout 4 VR")
    assert not _matches_title("fallout4", "Fallout 4 VR")
    assert not _matches_title("fallout4", "Skyrim Special Edition")
    assert not _matches_title("fallout4", "Fallout 4 Mods - Browser")
    assert not _matches_title("skyrim special edition", "Skyrim Special Edition Mods - Browser")


@pytest.mark.skipif(not os.getenv("ANIMACY_FALLOUT_REPLAY"), reason="built by the Fallout 4 CTest target")
@pytest.mark.parametrize("lost_audio", [False, True])
def test_compiled_fallout_dialogue(fake_llm, tmp_path, monkeypatch, lost_audio):
    if lost_audio:
        from animacy.protocols.native_v1 import NativeAPI
        monkeypatch.setattr(NativeAPI, "_store_audio", lambda *_: "/v1/audio/missing")
    fake_llm.script("npc-model", f.answer("欢迎来到钻石城。"))
    with FakeTTS(seconds=0.25) as tts, FakeSTT("在这里等我。") as stt:
        settings = make_settings(fake_llm, game="fallout4", automatic_greeting=True,
                                 stt_service="openai", stt_url=stt.url + "/v1", ptt_min_press_seconds=0.06,
                                 tts_service="openai", tts_url=tts.url + "/v1")

        async def replay():
            pressed = False
            async with server(settings, tmp_path, native_only=True) as (client, services):
                services.voice.listener.keys = lambda _title: lambda _key: pressed
                services.voice.listener.source = microphone_frames
                async with client.get("/health") as health:
                    port = str(health.url.port)
                proc = await asyncio.create_subprocess_exec(os.environ["ANIMACY_FALLOUT_REPLAY"], port,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                try:
                    for _ in range(150):
                        conversation = next(iter(services.sessions.sessions.values()), None)
                        if conversation and any("钻石城" in row.text for row in conversation.transcript):
                            break
                        if proc.returncode is not None:
                            pytest.fail((await proc.stdout.read()).decode(errors="replace"))
                        await asyncio.sleep(0.05)
                    else:
                        pytest.fail("The compiled client did not acknowledge the spoken greeting")
                    pressed = True
                    await asyncio.sleep(0.25)
                    pressed = False
                    output, _ = await asyncio.wait_for(proc.communicate(), 10)
                    assert proc.returncode == 0 and b"WAIT " in output, output
                    assert stt.requests and tts.requests
                    assert services.sessions.find(conversation.id) is None
                finally:
                    if proc.returncode is None:
                        proc.kill()
                        await proc.wait()
        run(replay())
