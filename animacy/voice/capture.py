"""A bounded microphone turn. Keep full audio locally until streaming STT commits."""
from __future__ import annotations

import asyncio
import logging
import math
from array import array
from collections import deque
from contextlib import asynccontextmanager, suppress
from typing import Callable

from animacy.core.log import say
from animacy.core.secrets import redact
from animacy.engine.conversation import Conversation
from animacy.voice.audio import pcm_wav
from animacy.voice.http import VoiceError
from animacy.voice.stt_providers import Recognition
from animacy.vision.window import key_source

log = logging.getLogger("animacy.voice")
RATE = 16000
FRAME_MS = 20
FRAME_SIZE = RATE * FRAME_MS // 1000
_HOTKEYS = {"SPACE": 0x20, "CAPSLOCK": 0x14, "SHIFT": 0x10, "CTRL": 0x11, "ALT": 0x12, "BACKQUOTE": 0xC0,
            "MOUSE4": 0x05, "MOUSE5": 0x06, **{f"F{i}": 0x6F + i for i in range(1, 25)},
            **{f"NUMPAD{i}": 0x60 + i for i in range(10)}}


def hotkey_code(name: str) -> int:
    key = name.strip().upper()
    if len(key) == 1 and key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        return ord(key)
    if key not in _HOTKEYS:
        raise VoiceError("Unknown push-to-talk key")
    return _HOTKEYS[key]


def _device(value: str):
    return int(value) if value.strip().isdigit() else value or None


@asynccontextmanager
async def microphone(device: str):
    try:
        import sounddevice
    except (ImportError, OSError) as error:
        raise VoiceError("Install animacy[audio] to use the microphone") from error
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=200)

    def enqueue(pcm: bytes) -> None:
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(pcm)

    def callback(data, _frames, _time, _status):
        loop.call_soon_threadsafe(enqueue, bytes(data))

    def start():
        stream = sounddevice.RawInputStream(samplerate=RATE, blocksize=FRAME_SIZE, device=_device(device),
                                            channels=1, dtype="int16", callback=callback)
        try:
            stream.start()
            return stream
        except BaseException:
            stream.close()
            raise

    try:
        stream = await asyncio.to_thread(start)
    except (sounddevice.PortAudioError, ValueError) as error:
        raise VoiceError(f"Cannot open the microphone ({type(error).__name__})") from error
    try:
        yield queue
    finally:
        await asyncio.to_thread(stream.close)


def _dbfs(pcm: bytes) -> float:
    samples = array("h", pcm)
    if not samples:
        return -100
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
    return 20 * math.log10(max(1, rms) / 32768)


def _normalized(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


class Listener:
    def __init__(self, settings, recognition: Recognition, source=microphone, keys: Callable = key_source):
        self.settings = settings
        self.recognition = recognition
        self.source = source
        self.keys = keys

    async def listen(self, conversation: Conversation, title: str) -> str:
        mode = conversation.input_mode
        ptt = mode == "ptt"
        key = hotkey_code(self.settings["ptt_hotkey"]) if ptt else 0
        pressed = self.keys(title) if ptt else None
        language = conversation.language
        names = conversation.roster.names()
        previous = next((line.text for line in reversed(conversation.transcript) if not line.is_player), "")
        deadline = self.settings["vad_no_speech_timeout"] or 60.0
        max_seconds = self.settings["vad_max_utterance_seconds"]
        preroll: deque[bytes] = deque(maxlen=15 if ptt else 50)
        recorded: list[bytes] = []
        transmit: asyncio.Queue[bytes | None] = asyncio.Queue()
        realtime = None
        start = None
        first_sound = last_sound = None
        environment_db = -58.0
        loop = asyncio.get_running_loop()
        waiting_since = loop.time()
        try:
            async with self.source(self.settings["mic_device"]) as queue:
                while not conversation.ended and self.settings["ai_enabled"]:
                    now = loop.time()
                    if start is None and now - waiting_since >= deadline:
                        return ""
                    if start is not None and now - start >= max_seconds:
                        break
                    held = pressed(key) if pressed else False
                    if ptt and start is not None and not held:
                        if now - start < self.settings["ptt_min_press_seconds"]:
                            return ""
                        break
                    try:
                        pcm = await asyncio.wait_for(queue.get(), 0.05)
                    except asyncio.TimeoutError:
                        continue
                    if not ptt:
                        level = _dbfs(pcm)
                        audible = level > max(-52.0, environment_db + self.settings["vad_threshold"])
                        if audible:
                            if first_sound is None:
                                first_sound = now
                            last_sound = now
                        elif start is None:
                            environment_db += (level - environment_db) * (0.08 if level < environment_db else 0.01)
                            first_sound = None
                        if start is not None and last_sound is not None and (
                                now - last_sound > self.settings["vad_silence_seconds"]):
                            break
                        held = first_sound is not None and (now - first_sound) * 1000 >= self.settings["barge_in_min_speech_ms"]
                    if start is None:
                        if not held:
                            preroll.append(pcm)
                            continue
                        start = now
                        conversation.player_activity(True)
                        recorded.extend(preroll)
                        if ptt and self.settings["stt_service"] == "elevenlabs" and self.settings["stt_realtime"]:
                            for frame in preroll:
                                transmit.put_nowait(frame)
                            realtime = asyncio.create_task(self.stream_transcript(transmit, language, names, previous))
                    recorded.append(pcm)
                    if realtime is not None and not realtime.done():
                        transmit.put_nowait(pcm)
            if not recorded or conversation.ended or not self.settings["ai_enabled"]:
                return ""
            if realtime is not None:
                transmit.put_nowait(None)
            text = await self.final_text(recorded, realtime, language, names)
            return self.filter_transcript(text, conversation.state.value == "npc_turn")
        finally:
            conversation.player_activity(False)
            if realtime is not None and not realtime.done():
                realtime.cancel()
                await asyncio.gather(realtime, return_exceptions=True)

    async def final_text(self, frames, realtime, language: str, names: list[str]) -> str:
        if realtime is not None:
            try:
                text = await asyncio.wait_for(realtime, self.settings["stt_final_timeout"])
            except asyncio.TimeoutError:
                log.info(say("实时转写未及时确认，改用整段录音。", "Final transcript timed out. Using the full recording."))
            else:
                if text:
                    return text
        return await self.recognition.transcribe(pcm_wav(b"".join(frames), RATE), language, names)

    async def stream_transcript(self, queue, language: str, names: list[str], previous: str) -> str:
        live = None
        try:
            live = await self.recognition.realtime(language, names, previous)
            if live is None:
                return ""
            chunk = bytearray()
            while True:
                pcm = await queue.get()
                if pcm is None:
                    return await live.commit(bytes(chunk))
                chunk.extend(pcm)
                if len(chunk) >= RATE * 2 // 10:  # 100 ms of mono PCM16
                    await live.send(bytes(chunk))
                    chunk.clear()
        except (VoiceError, OSError, ValueError, RuntimeError, asyncio.TimeoutError) as error:
            reason = redact(str(error))[:160] or type(error).__name__
            log.warning(say(f"实时识别失败，改用录音上传（{reason}）",
                            f"Live recognition failed; uploading the recording instead ({reason})"))
            return ""
        finally:
            if live is not None:
                # A slow WebSocket close handshake must not hold up the player's turn.
                with suppress(asyncio.TimeoutError, OSError):
                    await asyncio.wait_for(live.close(), 0.25)

    def filter_transcript(self, text: str, npc_turn: bool) -> str:
        text = text.strip()
        normalized = _normalized(text)
        if not normalized:
            return ""
        for phrase in self.settings["cancel_phrases"]:
            word = _normalized(str(phrase))
            if word and (normalized == word or (normalized.endswith(word) and text.rstrip(".。！？!? ").casefold()
                                                .endswith((" " + str(phrase).casefold(), "，" + str(phrase))))):
                return ""
        if npc_turn:
            remainder = normalized
            for word in sorted((_normalized(str(p)) for p in self.settings["barge_in_backchannels"]), key=len,
                               reverse=True):
                if word:
                    remainder = remainder.replace(word, "")
            if not remainder:
                return ""
        return text
