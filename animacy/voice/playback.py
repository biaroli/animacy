"""Optional PC playback while the legacy game shows subtitles using silent WAV files."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace

from animacy.core.log import say
from animacy.engine.conversation import Conversation, State
from animacy.engine.pipeline import Line
from animacy.engine.tts import AudioClip, silent_wav
from animacy.voice.audio import read_wav

log = logging.getLogger("animacy.voice")


def _open_output(rate: int, device: str):
    import sounddevice

    target = int(device) if device.isdigit() else device or None
    stream = sounddevice.RawOutputStream(samplerate=rate, channels=1, dtype="int16", device=target)
    try:
        stream.start()
        return stream
    except BaseException:
        stream.close()
        raise


def _close_output(stream, aborted: bool) -> None:
    try:
        stream.abort() if aborted else stream.stop()
    finally:
        stream.close()


@dataclass
class Playback:
    key: tuple[str, int, int]
    rate: int
    packets: asyncio.Queue[bytes | None] = field(default_factory=asyncio.Queue)
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    resumed: asyncio.Event = field(default_factory=asyncio.Event)
    opened: bool = False
    aborted: bool = False
    delivered: bool = False
    started: float | None = None

    def abort(self) -> None:
        self.aborted = True
        self.resumed.set()
        self.packets.put_nowait(None)


class LocalPlayback:
    def __init__(self, settings, open_output=_open_output):
        self.settings = settings
        self.open_output = open_output
        self._state: Playback | None = None
        self._running: set[asyncio.Task] = set()
        self._output = asyncio.Lock()
        self._seen: set[tuple[str, int, int]] = set()
        self._turn: tuple[str, int] | None = None
        self._polling: str | None = None
        self._paused_for: str | None = None
        self._warned = False

    def poll(self, conversation: Conversation) -> None:
        self._polling = conversation.id

    def unpoll(self, conversation: Conversation) -> None:
        if self._polling == conversation.id:
            self._polling = None

    def _start(self, key: tuple[str, int, int], rate: int) -> Playback:
        state = self._state = Playback(key, rate)
        if self._paused_for != key[0]:
            state.resumed.set()
        task = asyncio.create_task(self._play(state))
        self._running.add(task)
        task.add_done_callback(self._running.discard)
        return state

    def _enabled(self, index: int) -> bool:
        mode = self.settings["voice_playback"]
        return mode == "local_stream" or (mode == "first_line_local" and index == 0)

    def _busy(self) -> bool:
        return self._state is not None and not self._state.finished.is_set()

    @property
    def playing(self) -> bool:
        return self._busy()

    def samples(self, conversation: Conversation, gen: int, index: int, samples: bytes, rate: int, *,
                allow_start: bool = True) -> bool:
        if not self._enabled(index) or conversation.state is not State.NPC_TURN:
            return False
        turn = (conversation.id, gen)
        if turn != self._turn:
            self._turn, self._seen = turn, set()
        key = (*turn, index)
        if key not in self._seen:
            self._seen.add(key)
            if (allow_start and self._polling == conversation.id and conversation.waiting_line == (gen, index)
                    and not self._busy()):
                self._start(key, rate)
        state = self._state
        if state is None or state.key != key or state.aborted:
            return False
        state.packets.put_nowait(samples)
        return True

    async def for_game(self, conversation: Conversation, line: Line) -> Line:
        """Return a silent clip only when the PC output accepted the audio."""
        if not self._enabled(line.index):
            return line
        key = (conversation.id, line.gen, line.index)
        state = self._state if self._state is not None and self._state.key == key else None
        if line.clip.silent:
            if state is not None:
                state.abort()
            return line
        if state is None:
            if self._busy():
                return line
            pcm, rate = await asyncio.to_thread(read_wav, line.clip.wav)
            state = self._start(key, rate)
            state.packets.put_nowait(pcm)
        state.packets.put_nowait(None)
        try:
            await asyncio.wait_for(state.ready.wait(), 0.1)
        except asyncio.TimeoutError:
            state.abort()
        if not state.opened or state.aborted:
            return line
        state.delivered = True
        elapsed = asyncio.get_running_loop().time() - state.started if state.started is not None else 0
        remaining = max(0.3, line.duration - elapsed)
        clip = AudioClip(silent_wav(remaining, line.clip.sample_rate), line.clip.sample_rate, remaining, silent=True)
        return replace(line, clip=clip)

    def abort(self, conversation_id: str) -> None:
        if self._state is not None and self._state.key[0] == conversation_id:
            self._state.abort()

    def set_paused(self, conversation_id: str, paused: bool) -> None:
        if paused:
            self._paused_for = conversation_id
        elif self._paused_for == conversation_id:
            self._paused_for = None
        state = self._state
        if state is not None and state.key[0] == conversation_id and not state.aborted:
            if paused:
                state.resumed.clear()
            else:
                state.resumed.set()

    def delivered_line_done(self, conversation_id: str) -> asyncio.Event | None:
        state = self._state
        if state is not None and state.key[0] == conversation_id and state.delivered and not state.finished.is_set():
            return state.finished
        return None

    async def _play(self, state: Playback) -> None:
        async with self._output:
            if state.aborted:
                state.ready.set()
                state.finished.set()
                return
            stream = None
            try:
                stream = await asyncio.to_thread(self.open_output, state.rate, self.settings["playback_device"])
                if state.aborted:
                    return
                state.opened = True
                state.started = asyncio.get_running_loop().time()
                state.ready.set()
                batch_size = max(2, state.rate // 25 * 2)
                while not state.aborted:
                    samples = await state.packets.get()
                    if samples is None:
                        break
                    for start in range(0, len(samples), batch_size):
                        await state.resumed.wait()
                        if state.aborted:
                            break
                        await asyncio.to_thread(stream.write, samples[start:start + batch_size])
            except Exception as error:
                state.opened = False
                if not self._warned:
                    self._warned = True
                    log.warning(say(f"电脑播放失败（{type(error).__name__}），语音交回游戏",
                                    f"PC playback failed ({type(error).__name__}). Game audio will be used."))
            finally:
                state.ready.set()
                if stream is not None:
                    try:
                        await asyncio.to_thread(_close_output, stream, state.aborted)
                    except Exception:
                        log.debug("PC output stream could not close cleanly", exc_info=True)
                state.finished.set()

    async def close(self) -> None:
        if self._state is not None:
            self._state.abort()
        await asyncio.gather(*self._running, return_exceptions=True)
