"""Keep recording across separate V presses while earlier audio is still being transcribed."""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from animacy.core.log import say
from animacy.engine.conversation import Conversation
from animacy.voice.audio import pcm_wav
from animacy.voice.capture import RATE, Listener, _dbfs, hotkey_code
from animacy.voice.http import VoiceError

log = logging.getLogger("animacy.voice")
_QUIET_DBFS = -55.0
_MIN_AUDIBLE_FRAMES = 3


@dataclass
class RecordedSpeech:
    started: float
    frames: list[bytes] = field(default_factory=list)
    stream: asyncio.Queue[bytes | None] | None = None
    realtime: asyncio.Task[str] | None = None
    deliberate: bool = False
    audible_frames: int = 0


@dataclass(frozen=True)
class TranscribedSpeech:
    text: str
    released: float
    recognized: float


class PushToTalk:
    def __init__(self, conversation: Conversation, listener: Listener, window: str, pause_audio: Callable[[bool], None]):
        self.conversation = conversation
        self.listener = listener
        self.window = window
        self.settings = listener.settings
        self.pause_audio = pause_audio
        self._changed = asyncio.Event()
        self._recording: RecordedSpeech | None = None
        self._jobs: deque[asyncio.Task[TranscribedSpeech | None]] = deque()
        self._ready: list[TranscribedSpeech] = []
        self._awaiting_input = False
        self._audio_paused = False
        self.last_release = 0.0
        self.task = asyncio.create_task(self._record())

    @property
    def active(self) -> bool:
        return self._recording is not None or self._audio_paused

    def _notify(self) -> None:
        while self._jobs and self._jobs[0].done():
            item = self._jobs.popleft()
            if not item.cancelled():
                result = item.result()
                if result is not None:
                    self._ready.append(result)
        paused = (bool(self._jobs or self._ready) or self._awaiting_input
                  or (self._recording is not None and self._recording.deliberate))
        if paused != self._audio_paused:
            self._audio_paused = paused
            self.pause_audio(paused)
        self._changed.set()
        self._changed = asyncio.Event()
        self.conversation.wake_output()
        if self.conversation.player_speaking != self.active:
            self.conversation.player_activity(self.active)

    def resume_after_handoff(self) -> None:
        self._awaiting_input = False
        self._notify()

    async def wait(self, seconds: float, playback_done: asyncio.Event | None = None) -> None:
        if seconds <= 0:
            return
        if playback_done is not None:
            tasks = (asyncio.create_task(self._changed.wait()), asyncio.create_task(playback_done.wait()))
            try:
                await asyncio.wait(tasks, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            return
        try:
            await asyncio.wait_for(self._changed.wait(), seconds)
        except asyncio.TimeoutError:
            pass

    def take(self) -> list[TranscribedSpeech]:
        if self._recording is not None or self._jobs or self._awaiting_input or not self._ready:
            return []
        ready, self._ready = self._ready, []
        self._awaiting_input = True
        return ready

    def _start(self, now: float, preroll: deque[bytes]) -> None:
        record = self._recording = RecordedSpeech(now, list(preroll))
        if self.settings["stt_service"] == "elevenlabs" and self.settings["stt_realtime"]:
            record.stream = asyncio.Queue()
            for frame in preroll:
                record.stream.put_nowait(frame)
            last = next((line.text for line in reversed(self.conversation.transcript) if not line.is_player), "")
            record.realtime = asyncio.create_task(self.listener.stream_transcript(
                record.stream, self.conversation.language, self.conversation.roster.names(), last))
        self._notify()

    def _release(self, now: float) -> None:
        record, self._recording = self._recording, None
        if record is None:
            return
        self.last_release = now
        if (now - record.started >= self.settings["ptt_min_press_seconds"]
                and record.audible_frames >= _MIN_AUDIBLE_FRAMES):
            if record.stream is not None:
                record.stream.put_nowait(None)
            task = asyncio.create_task(self._transcribe(record, now))
            self._jobs.append(task)
            task.add_done_callback(lambda _: self._notify())
        elif record.realtime is not None:
            record.realtime.cancel()
        self._notify()

    async def _transcribe(self, record: RecordedSpeech, released: float) -> TranscribedSpeech | None:
        try:
            text = await record.realtime if record.realtime is not None else ""
            if not text:
                text = await self.listener.recognition.transcribe(
                    pcm_wav(b"".join(record.frames), RATE), self.conversation.language, self.conversation.roster.names())
            text = self.listener.filter_transcript(text, npc_turn=False)
            return TranscribedSpeech(text, released, asyncio.get_running_loop().time()) if text else None
        except (VoiceError, ValueError, RuntimeError, OSError, asyncio.TimeoutError) as error:
            log.warning(say(f"按键语音识别失败（{error}）", f"Push-to-talk transcription failed ({error})"))
            return None

    async def _record(self) -> None:
        buffered: deque[bytes] = deque(maxlen=15)
        latched = False
        loop = asyncio.get_running_loop()
        try:
            code = hotkey_code(self.settings["ptt_hotkey"])
            key_down = self.listener.keys(self.window)
            async with self.listener.source(self.settings["mic_device"]) as incoming:
                while (not self.conversation.ended and self.conversation.input_mode == "ptt"
                       and self.settings["ai_enabled"] and self.settings["stt_service"] != "none"):
                    now = loop.time()
                    pressed = not self.conversation.paused and key_down(code)
                    if pressed and not latched:
                        self._start(now, buffered)
                    elif not pressed and latched:
                        self._release(now)
                    latched = pressed
                    record = self._recording
                    if record is not None:
                        seconds = now - record.started
                        if not record.deliberate and seconds >= self.settings["ptt_min_press_seconds"]:
                            record.deliberate = True
                            self._notify()
                        if seconds >= self.settings["vad_max_utterance_seconds"]:
                            self._release(now)
                            record = None
                    try:
                        frame = await asyncio.wait_for(incoming.get(), 0.03)
                    except asyncio.TimeoutError:
                        continue
                    if record is None:
                        if not pressed:
                            buffered.append(frame)
                    else:
                        record.frames.append(frame)
                        if _dbfs(frame) > _QUIET_DBFS:
                            record.audible_frames += 1
                        if record.stream is not None and not record.realtime.done():
                            record.stream.put_nowait(frame)
        except (VoiceError, OSError, ValueError) as error:
            log.warning(say(f"按键收音不可用（{error}）", f"Push-to-talk capture unavailable ({error})"))
        finally:
            record, self._recording = self._recording, None
            jobs = [*self._jobs]
            if record is not None and record.realtime is not None:
                jobs.append(record.realtime)
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            self._jobs.clear()
            self._ready.clear()
            self._awaiting_input = False
            self._notify()

    async def close(self) -> None:
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
