"""One NPC turn: the model's stream goes through the parser, every finished line goes to speech synthesis at once
(up to `tts_parallel` at a time), and the results come out strictly in order.

The first line can be handed to the game while the model is still writing the rest. Cancelling the turn closes the
model's stream and drops every line not yet handed out.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from animacy.core.log import say
from animacy.engine.characters import Character
from animacy.engine.parser import ActionKeyword, ResponseParser, SentenceEvent
from animacy.engine.tts import TTS, AudioClip, SilentTTS
from animacy.llm.client import ToolCall
from animacy.llm.errors import LLMError, NoModelAnswered, short_error
from animacy.llm.tokens import count_messages

log = logging.getLogger("animacy.engine")


@dataclass
class Line:
    speaker: Character
    text: str
    clip: AudioClip
    gen: int
    index: int
    is_narration: bool = False
    actions: list[dict] = field(default_factory=list)
    tts_failed: bool = False
    ends_conversation: bool = False

    @property
    def duration(self) -> float:
        return self.clip.duration

    @property
    def playback_id(self) -> str:
        return f"{self.gen}:{self.index}"


@dataclass
class ActionItem:
    actions: list[dict]
    gen: int
    requires_response: bool = False
    speaker: Character | None = None


@dataclass
class PlayerTurn:
    error: str | None = None  # "gave_up" or "failed" when the NPC could not answer


@dataclass
class End:
    reason: str = ""


@dataclass
class KeepAlive:
    pass


@dataclass
class TurnDone:
    outcome: str  # ok, stalled, gave_up, failed, refusal, cancelled
    gen: int
    error: BaseException | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass
class TurnTimings:
    started: float
    model: str = ""
    first_output: float | None = None
    first_line: float | None = None
    first_audio: float | None = None
    first_audio_byte: float | None = None
    first_delivery: float | None = None
    voice_released: float | None = None
    voice_recognized: float | None = None
    voice_segments: int = 0
    first_action: float | None = None
    finished: float | None = None
    prompt_tokens: int = 0
    usage: dict | None = None
    lines: int = 0
    outcome: str = ""

    @property
    def stage(self) -> str:
        if self.first_delivery is not None:
            return "delivering"
        if self.first_audio is not None:
            return "waiting_game"
        if self.first_audio_byte is not None:
            return "streaming_audio"
        if self.first_line is not None:
            return "waiting_tts"
        if self.first_output is not None:
            return "reading_model"
        return "waiting_model"

    def as_dict(self) -> dict[str, Any]:
        def rel(t: float | None) -> float | None:
            return None if t is None else round(t - self.started, 3)
        def since_release(t: float | None) -> float | None:
            return None if self.voice_released is None or t is None else round(t - self.voice_released, 3)
        return {"model": self.model, "first_output_s": rel(self.first_output), "first_line_s": rel(self.first_line),
                "first_audio_s": rel(self.first_audio), "finished_s": rel(self.finished),
                "first_audio_byte_s": rel(self.first_audio_byte), "first_delivery_s": rel(self.first_delivery),
                "voice_segments": self.voice_segments, "stt_from_release_s": since_release(self.voice_recognized),
                "delivery_from_release_s": since_release(self.first_delivery),
                "action_from_release_s": since_release(self.first_action),
                "prompt_tokens": self.prompt_tokens, "usage": self.usage, "lines": self.lines, "outcome": self.outcome}


KeywordHandler = Callable[[ActionKeyword], list[dict]]
FinishHandler = Callable[[list[ToolCall]], Awaitable[list[Any]]]
CLOSED = object()  # returned by TurnOutput.next() once the turn was cancelled or replaced


class TurnOutput:
    """Items and pending line futures in the order they must reach the game."""

    def __init__(self) -> None:
        self._items: deque = deque()
        self._changed = asyncio.Event()
        self._closed = False

    def push(self, item: Any) -> None:
        if self._closed:
            return
        self._items.append(item)
        self._changed.set()

    def push_front(self, item: Any) -> None:
        """Put `item` ahead of everything not yet handed out (actions should start while the NPC talks)."""
        if self._closed:
            return
        self._items.appendleft(item)
        self._changed.set()

    def close(self) -> None:
        """Wake every waiter; later next() calls return CLOSED."""
        self._closed = True
        self._items.clear()
        self._changed.set()

    def pending(self) -> list[Any]:
        return list(self._items)

    def wake(self) -> None:
        self._changed.set()

    async def next(self, timeout: float | None, blocked: Callable[[], bool] | None = None) -> Any | None:
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + max(0.0, timeout)
        while True:
            if self._closed:
                return CLOSED
            if blocked is not None and blocked():
                return None
            remaining = None if deadline is None else max(0.0, deadline - loop.time())
            if self._items:
                head = self._items[0]
                if isinstance(head, asyncio.Future):
                    if not head.done():
                        self._changed.clear()
                        waiter = asyncio.ensure_future(self._changed.wait())
                        try:
                            await asyncio.wait([head, waiter], timeout=remaining,
                                               return_when=asyncio.FIRST_COMPLETED)
                        finally:
                            waiter.cancel()
                        if self._closed:
                            return CLOSED
                        if blocked is not None and blocked():
                            return None
                        if not head.done():
                            if deadline is not None and loop.time() >= deadline:
                                return None
                            continue
                    if not self._items or self._items[0] is not head:
                        continue
                    self._items.popleft()
                    if head.cancelled():
                        continue
                    if head.exception() is not None:
                        log.error("a line could not be prepared: %r", head.exception())
                        continue
                    return head.result()
                self._items.popleft()
                return head
            if remaining is not None and remaining <= 0:
                return None
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), remaining)
            except asyncio.TimeoutError:
                return None


class TurnRun:
    def __init__(self, gen: int, chain: Any, messages: list[dict], parser: ResponseParser, tts: TTS, language: str, *,
                 tools: list[dict] | None = None, tts_parallel: int = 2, tts_timeout: float = 20.0,
                 tts_retries: int = 2, on_keyword: KeywordHandler | None = None,
                 on_finish: FinishHandler | None = None,
                 on_tools_rejected: Callable[[], tuple[dict[str, str], str]] | None = None,
                 on_text: Callable[[int, int, SentenceEvent], None] | None = None,
                 on_pcm: Callable[[int, int, bytes, int], bool] | None = None,
                 first_line_grace: float = 0.060):
        self.gen = gen
        self.chain = chain
        self.messages = messages
        self.parser = parser
        self.tts = tts
        self.language = language
        self.tools = tools
        self.tts_timeout = tts_timeout
        self.tts_retries = tts_retries
        self.on_keyword = on_keyword
        self.on_finish = on_finish
        self.on_tools_rejected = on_tools_rejected
        self.on_text = on_text
        self.on_pcm = on_pcm
        self.first_line_grace = first_line_grace
        self.output = TurnOutput()
        self.tool_calls: list[ToolCall] = []
        self.text = ""
        self.outcome = ""
        self.action_count = 0
        self._sem = asyncio.Semaphore(max(1, tts_parallel))
        self._line_tasks: list[asyncio.Future] = []
        self._streamed: dict[int, tuple[SentenceEvent, float]] = {}
        self._pending_actions: list[dict] = []
        self._index = 0
        self._task: asyncio.Task | None = None
        loop = asyncio.get_running_loop()
        self._loop = loop
        self.timings = TurnTimings(started=loop.time(), prompt_tokens=count_messages(messages))

    def start(self) -> "TurnRun":
        self._task = asyncio.ensure_future(self._produce())
        return self

    @property
    def producing(self) -> bool:
        return self._task is not None and not self._task.done()

    async def next(self, timeout: float | None, blocked: Callable[[], bool] | None = None) -> Any | None:
        return await self.output.next(timeout, blocked)

    def streamed_line(self, line_id: str) -> Line | None:
        generation, _, index = line_id.partition(":")
        if generation != str(self.gen) or not index.isdecimal() or len(index) > 4:
            return None
        streamed = self._streamed.get(int(index))
        if streamed is None:
            return None
        event, seconds = streamed
        # The complete duration is unknown. A partial transcript still needs a conservative prefix.
        from animacy.engine.tts import speaking_seconds

        duration = max(seconds, speaking_seconds(event.text))
        return Line(event.speaker, event.text, AudioClip(b"", 0, duration), self.gen, int(index), event.is_narration)

    async def cancel(self) -> None:
        self.output.close()
        tasks = [t for t in [self._task, *self._line_tasks] if t is not None and not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.outcome = self.outcome or "cancelled"

    async def _open_answer(self) -> Any:
        try:
            return await self.chain.stream(self.messages, tools=self.tools)
        except LLMError as error:
            if not (self.tools and self.on_tools_rejected is not None and error.kind == "bad_request"):
                raise
            keywords, instructions = self.on_tools_rejected()
            self.tools = None
            self.parser.action_keywords = {k.strip().lower(): v for k, v in keywords.items() if k.strip()}
            if instructions:
                for message in reversed(self.messages):
                    if message.get("role") == "user" and isinstance(message.get("content"), str):
                        message["content"] = message["content"] + "\n" + instructions
                        break
            return await self.chain.stream(self.messages, tools=None)

    async def _produce(self) -> None:
        outcome, error = "ok", None
        try:
            answer = await self._open_answer()
            self.timings.model = answer.model
            self.timings.first_output = self._loop.time()
            timer: asyncio.TimerHandle | None = None
            try:
                async for delta in answer:
                    if delta.text:
                        if timer is not None:
                            timer.cancel()
                        self.text += delta.text
                        self._handle(self.parser.feed(delta.text))
                        if self.first_line_grace and not self._index and self.parser.has_plain_sentence_boundary:
                            timer = self._loop.call_later(self.first_line_grace, self._flush_first_sentence)
                    if delta.tool_calls:
                        self.tool_calls.extend(delta.tool_calls)
                    if delta.usage:
                        self.timings.usage = delta.usage
                    if delta.finish_reason in ("stalled", "error"):
                        outcome = "stalled"
                    if self.parser.stopped:
                        break
            finally:
                if timer is not None:
                    timer.cancel()
                await answer.aclose()
            self._handle(self.parser.finish())
            if self.parser.stop_reason == "refusal" and not self._index:
                outcome = "refusal"
            if self.on_finish is not None:
                for item in await self.on_finish(self.tool_calls):
                    if isinstance(item, ActionItem):
                        self.action_count += len(item.actions)
                        self.output.push_front(item)
                    else:
                        self.output.push(item)
            if self._pending_actions:
                self.output.push(ActionItem(self._pending_actions, self.gen))
                self._pending_actions = []
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except NoModelAnswered as caught:
            outcome, error = "gave_up", caught
        except LLMError as caught:
            outcome, error = "failed", caught
        except Exception as caught:  # a bug must end the turn, not hang it
            log.exception("NPC turn failed")
            outcome, error = "failed", caught
        finally:
            self.outcome = outcome
            self.timings.outcome = outcome
            self.timings.finished = self._loop.time()
            self.timings.lines = self._index
            self.output.push(TurnDone(outcome, self.gen, error, list(self.tool_calls)))

    def _flush_first_sentence(self) -> None:
        self._handle(self.parser.flush_sentence_boundary())

    def _handle(self, events: list[Any]) -> None:
        for event in events:
            if isinstance(event, ActionKeyword):
                if self.on_keyword is not None:
                    found = self.on_keyword(event)
                    self.action_count += len(found)
                    self._pending_actions.extend(found)
                continue
            if isinstance(event, SentenceEvent):
                if self.timings.first_line is None:
                    self.timings.first_line = self._loop.time()
                actions, self._pending_actions = self._pending_actions, []
                if self.on_text is not None:
                    self.on_text(self.gen, self._index, event)
                task = asyncio.ensure_future(self._synthesize(event, self._index, actions))
                self._line_tasks.append(task)
                self.output.push(task)
                self._index += 1

    async def _synthesize(self, event: SentenceEvent, index: int, actions: list[dict]) -> Line:
        """Speech for one line. A request that times out or fails is sent again (voice matters more than a second
        of delay); only when every attempt failed does the line go out as a subtitle with silence."""
        failed = False
        clip = None
        emitted = False
        streaming = getattr(self.tts, "synthesize_streaming", None)

        def forward(pcm: bytes, rate: int) -> bool:
            nonlocal emitted
            if self.timings.first_audio_byte is None:
                self.timings.first_audio_byte = self._loop.time()
            if self.on_pcm is not None:
                delivered = self.on_pcm(self.gen, index, pcm, rate)
                emitted = emitted or delivered
                if delivered:
                    _, seconds = self._streamed.get(index, (event, 0.0))
                    self._streamed[index] = event, seconds + len(pcm) / (2 * rate)
                return delivered
            return False

        async with self._sem:
            attempts = 1 + max(0, self.tts_retries)
            for attempt in range(attempts):
                try:
                    speech = (streaming(event.text, event.speaker, self.language, forward) if streaming else
                              self.tts.synthesize(event.text, event.speaker, self.language))
                    clip = await asyncio.wait_for(speech, self.tts_timeout)
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    reason = say("超时", "timed out") if isinstance(error, asyncio.TimeoutError) else short_error(error)
                    last = emitted or attempt == attempts - 1 or getattr(error, "retryable", True) is False
                    if not last:
                        log.warning(say(f"语音：「{event.text[:30]}」没合成出来（{reason}），重试第 {attempt + 1} 次",
                                        f"TTS: no speech for \"{event.text[:30]}\" ({reason}); retry {attempt + 1}"))
                        continue
                    failed = True
                    log.error(say(f"语音：「{event.text[:30]}」试了 {attempt + 1} 次都没合成出来（{reason}），只显示字幕",
                                  f"TTS: no speech for \"{event.text[:30]}\" after {attempt + 1} tries ({reason}); "
                                  "showing the subtitle only"))
                    break
            if clip is None:
                clip = await SilentTTS(getattr(self.tts, "sample_rate", 22050)).synthesize(
                    event.text, event.speaker, self.language)
        if self.timings.first_audio is None:
            self.timings.first_audio = self._loop.time()
        return Line(event.speaker, event.text, clip, self.gen, index, event.is_narration, actions, failed)


class ScriptedRun:
    """A turn with fixed items (the goodbye line, for example)."""

    def __init__(self, gen: int, items: list[Any]):
        self.gen = gen
        self.output = TurnOutput()
        self.outcome = "ok"
        self.parser = None
        self.timings = None
        self.text = ""
        for item in items:
            self.output.push(item)

    @property
    def producing(self) -> bool:
        return False

    async def next(self, timeout: float | None, blocked: Callable[[], bool] | None = None) -> Any | None:
        return await self.output.next(timeout, blocked)

    async def cancel(self) -> None:
        self.output.close()
        return None
