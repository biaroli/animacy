"""The model chain: a main model plus backup models, raced so that one stuck service costs seconds, not minutes.

The main model gets the request first. If it fails before saying anything (quota used up, service busy, network
error), the next model in the chain is asked at once. If it has not started answering after `llm_backup_after`
seconds, the next model is asked too and whichever starts answering first is used; each later backup gets at most
5 seconds before the one after it is asked. Requests already sent keep running while the next model is asked,
because a hanging service stalls all of its requests together and a model on another service must not wait for
them. When no model has started answering `llm_give_up_after` seconds after the last request, the line is dropped
(NoModelAnswered) and the turn goes back to the player.

A model that ran out of quota (until the quota resets when the error says when), is busy, or lost to a later model
twice in a row (10 minutes) is left out and the call starts with the next one. The left-out state lives in a
ChainState shared by every call, so conversation calls and summary calls skip the same models.

Once an answer has started, a gap longer than `llm_idle_timeout` ends it with the text received so far: the
AnswerStream yields a last Delta with finish_reason "stalled" instead of waiting.

Ported from Parley 1.3.1 (custom_api/llm_backup.py) onto Animacy's own client.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable

from animacy.core.clock import SYSTEM_CLOCK, Clock
from animacy.core.log import say
from animacy.core.secrets import KeyStore, resolve
from animacy.core.settings import Settings
from animacy.llm import config as _config  # noqa: F401  (registers the llm settings)
from animacy.llm.client import ChatStream, Completion, Deadlines, Delta, LLMClient
from animacy.llm.errors import (LLMError, LLMTimeout, NoAnswer, NoModelAnswered, is_quota_or_busy,
                                quota_reset_seconds, short_error)

log = logging.getLogger("animacy.llm")

STICKY_SECONDS = 600.0
MAX_LEFT_OUT_SECONDS = 12 * 3600.0
BACKUP_FIRST_SECOND_AFTER = 5.0
BACKUP_WINS_IN_A_ROW = 2
GIVE_UP_AFTER = 60.0
NO_RETRY_KINDS = ("quota_busy", "auth", "bad_request", "config")


# ---- chain entries ----

def split_entry(entry: str) -> tuple[str, str | None]:
    """'model@https://host/v1' -> ('model', 'https://host/v1'); 'model' -> ('model', None) (the main service)."""
    model, sep, url = entry.partition("@")
    if sep and url.strip():
        return model.strip(), url.strip()
    return entry.strip(), None


def parse_backup_models(text: str | None, main_model: str = "") -> list[str]:
    """'a, b，c@https://host/v1' -> ['a', 'b', 'c@https://host/v1'] (in order, without repeats or the main model)."""
    text = re.sub(r"\s*@\s*", "@", text or "")
    models: list[str] = []
    for part in re.split(r"[,，;；、\s]+", text):
        part = part.strip()
        if part and part != (main_model or "").strip() and part not in models:
            models.append(part)
    return models


def _norm_url(url: str) -> str:
    return url.strip().rstrip("/").lower()


def _host(url: str) -> str:
    return re.sub(r"^\w+://", "", url).split("/", 1)[0]


@dataclass(frozen=True)
class ModelEntry:
    model: str
    base_url: str
    on_main_service: bool = True

    @property
    def key(self) -> str:
        return f"{self.model}@{_norm_url(self.base_url)}"

    @property
    def label(self) -> str:
        return self.model if self.on_main_service else f"{self.model}（{_host(self.base_url)}）"


def build_entries(main_url: str, main_model: str, backups: str | list[str] | None) -> list[ModelEntry]:
    specs = parse_backup_models(backups, main_model) if not isinstance(backups, list) else list(backups)
    entries = [ModelEntry(main_model, main_url, True)]
    for spec in specs:
        model, url = split_entry(spec)
        if not model:
            continue
        same = url is None or _norm_url(url) == _norm_url(main_url)
        entries.append(ModelEntry(model, main_url if same else url, same))
    seen, unique = set(), []
    for entry in entries:
        if entry.key not in seen:
            seen.add(entry.key)
            unique.append(entry)
    return unique


def describe_wait(seconds: float) -> str:
    if seconds >= 3600:
        hours, minutes = int(seconds // 3600), int(seconds % 3600 // 60)
        return say(f"{hours} 小时" + (f" {minutes} 分钟" if minutes else ""),
                   f"{hours} h" + (f" {minutes} min" if minutes else ""))
    minutes = max(1, round(seconds / 60))
    return say(f"{minutes} 分钟", f"{minutes} min")


# ---- which model goes first ----

class ChainState:
    """Which models are left out and until when, and how often each lost to a later model in a row."""

    def __init__(self, clock: Clock = SYSTEM_CLOCK):
        self.clock = clock
        self.left_out_until: dict[str, float] = {}
        self.wins_over: dict[str, int] = {}
        self.reasons: dict[str, str] = {}

    def leave_out(self, key: str, seconds: float, reason: str) -> None:
        self.left_out_until[key] = self.clock() + seconds
        self.wins_over[key] = 0
        self.reasons[key] = reason

    def seconds_left(self, key: str) -> float:
        return max(0.0, self.left_out_until.get(key, 0.0) - self.clock())

    def snapshot(self) -> list[dict[str, Any]]:
        now = self.clock()
        return [{"model": k, "seconds_left": round(until - now), "reason": self.reasons.get(k, "")}
                for k, until in sorted(self.left_out_until.items()) if until > now]


class BackupModel:
    """Decides which models one call asks and when. `chain` holds model keys, main model first."""

    def __init__(self, chain: list[str], second_after: float, state: ChainState | None = None,
                 sticky_seconds: float = STICKY_SECONDS):
        self.chain = list(dict.fromkeys(chain))
        self.main_model = self.chain[0]
        self.second_after = max(0.0, float(second_after or 0))
        self.sticky_seconds = sticky_seconds
        self.state = state or ChainState()
        self.last_wait = sticky_seconds

    def _usable(self) -> list[str]:
        now = self.state.clock()
        usable = [m for m in self.chain if self.state.left_out_until.get(m, 0.0) <= now]
        if usable:
            return usable
        return sorted(self.chain, key=lambda m: self.state.left_out_until.get(m, 0.0))[:1]

    def second_after_for(self, first_model: str, second_model: str) -> float:
        """Seconds before the second request goes out (0: only if the first fails). No second request for slowness
        when it would go to the same model; a backup asked first gets at most 5 s."""
        if second_model == first_model:
            return 0.0
        if first_model != self.main_model and self.second_after > 0:
            return min(self.second_after, BACKUP_FIRST_SECOND_AFTER)
        return self.second_after

    def models_for_call(self) -> tuple[str, str]:
        usable = self._usable()
        return usable[0], (usable[1] if len(usable) > 1 else usable[0])

    def models_in_order(self) -> list[str]:
        """Models to try one after another (calls without streaming)."""
        usable = self._usable()
        return usable + [m for m in self.chain if m not in usable]

    def race_plan(self) -> tuple[list[str], list[float]]:
        """(models, waits) for race_chain. waits[i] = seconds before models[i + 1] is asked because models[i] has not
        started answering (0 = only if it fails). One usable model: the same model once more, only on failure."""
        usable = self._usable()
        if len(usable) == 1:
            return [usable[0], usable[0]], [0.0]
        waits = [self.second_after_for(usable[0], usable[1])]
        later = min(self.second_after, BACKUP_FIRST_SECOND_AFTER) if self.second_after > 0 else 0.0
        waits += [later] * (len(usable) - 2)
        return usable, waits

    def answered_chain(self, models: list[str], winner: int, failed: set[str]) -> list[str]:
        """Note who answered. Returns the models now left out because a later model answered first twice in a row
        while they stayed silent (a cancelled request never reports its error)."""
        left_out = []
        for model in dict.fromkeys(models[:winner]):
            if model in failed or model == models[winner] or model not in self.chain[:-1]:
                continue
            self.state.wins_over[model] = self.state.wins_over.get(model, 0) + 1
            if self.state.wins_over[model] >= BACKUP_WINS_IN_A_ROW:
                self.last_wait = self.sticky_seconds
                self.state.leave_out(model, self.sticky_seconds, "slow")
                left_out.append(model)
        if models[winner] in self.chain:
            self.state.wins_over[models[winner]] = 0
        return left_out

    def failed(self, model: str, error: BaseException | str) -> bool:
        """Note an error. True if `model` is now left out (quota used up or busy). The last model of the chain is
        never left out: nothing comes after it."""
        if model not in self.chain[:-1] or not is_quota_or_busy(error):
            return False
        reset = quota_reset_seconds(error)
        wait = self.sticky_seconds if reset is None else min(max(reset, self.sticky_seconds), MAX_LEFT_OUT_SECONDS)
        self.last_wait = wait
        self.state.leave_out(model, wait, "quota_busy")
        return True


# ---- the race ----

@dataclass
class StartedStream:
    """A request that produced its first output: what was read so far and the open stream."""
    key: str
    first: list[Delta]
    stream: ChatStream
    asked_at: float
    started_at: float


async def start_stream(key: str, stream: ChatStream) -> StartedStream:
    """Read until the first text or tool call. The stream is closed on failure or cancellation."""
    loop = asyncio.get_running_loop()
    asked = loop.time()
    first: list[Delta] = []
    try:
        async for delta in stream:
            first.append(delta)
            if delta.has_output:
                return StartedStream(key, first, stream, asked, loop.time())
        raise NoAnswer(stream.model)
    except BaseException:
        await stream.aclose()
        raise


async def race_chain(keys: list[str], waits: list[float], start: Callable[[int], Awaitable[StartedStream]],
                     on_event: Callable[[str, str, Any], None], give_up_after: float | None = None,
                     may_retry: Callable[[int, BaseException], bool] | None = None) -> tuple[StartedStream, int]:
    """Ask keys[0]. keys[i + 1] is asked too when the newest running request has not started answering after waits[i]
    seconds (0: only on failure), or at once when every request so far has failed (unless may_retry says no).
    Requests already sent keep running. When nothing has started answering `give_up_after` seconds after the last
    request (None: GIVE_UP_AFTER, 0: no limit), the next model is asked if it has not been asked yet, otherwise
    NoModelAnswered is raised. Returns (the first stream that starts answering, its index); every other request is
    cancelled and closed. on_event(kind, key, detail): 'slow' (key asked now; detail (silent key, seconds)),
    'second_started' (key asked now because everything failed; detail: last error), 'failed' (detail: error)."""
    loop = asyncio.get_running_loop()
    tasks: dict[asyncio.Task, int] = {}
    sent_at: dict[asyncio.Task, float] = {}
    winner: asyncio.Task | None = None
    last_error: BaseException | None = None
    give_up = GIVE_UP_AFTER if give_up_after is None else give_up_after

    def launch(index: int) -> None:
        task = asyncio.ensure_future(start(index))
        tasks[task] = index
        sent_at[task] = loop.time()

    launch(0)
    try:
        while True:
            pending = [t for t in tasks if not t.done()]
            next_index = len(tasks)
            if not pending:
                if next_index >= len(keys) or (may_retry is not None and last_error is not None
                                               and not may_retry(next_index, last_error)):
                    raise last_error if last_error is not None else NoAnswer()
                on_event("second_started", keys[next_index], last_error)
                launch(next_index)
                continue
            now = loop.time()
            newest = max(pending, key=lambda t: sent_at[t])
            wait = waits[next_index - 1] if next_index < len(keys) and next_index - 1 < len(waits) else 0.0
            if wait > 0:
                timeout, slow = max(0.0, sent_at[newest] + wait - now), True
            elif give_up > 0:
                timeout, slow = max(0.0, max(sent_at.values()) + give_up - now), False
            else:
                timeout, slow = None, False
            done, _ = await asyncio.wait(pending, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                asked = [keys[i] for i in tasks.values()]
                if not slow and (next_index >= len(keys) or keys[next_index] in asked):
                    raise NoModelAnswered(asked, give_up)
                on_event("slow", keys[next_index], (keys[tasks[newest]], loop.time() - sent_at[newest]))
                launch(next_index)
                continue
            for task in sorted(done, key=lambda t: tasks[t]):
                error = asyncio.CancelledError() if task.cancelled() else task.exception()
                if error is None:
                    winner = task
                    return task.result(), tasks[task]
                last_error = error
                on_event("failed", keys[tasks[task]], error)
    finally:
        running = [t for t in tasks if not t.done()]
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        for task in tasks:
            if task is winner or task.cancelled() or task.exception() is not None:
                continue
            try:
                await task.result().stream.aclose()  # answered too, but after the winner
            except Exception:
                pass


# ---- the answer ----

class AnswerStream:
    """The winning model's answer as Delta objects. A stall or a broken stream after the answer started ends it with
    a last Delta whose finish_reason is 'stalled' or 'error' (the text received so far stays valid)."""

    def __init__(self, started: StartedStream, label: str):
        self.model = label
        self.first_output_after = started.started_at - started.asked_at
        self.stalled = False
        self.error: LLMError | None = None
        self._started = started
        self._gen = self._iterate()

    async def _iterate(self) -> AsyncIterator[Delta]:
        try:
            for delta in self._started.first:
                yield delta
            try:
                async for delta in self._started.stream:
                    yield delta
            except LLMTimeout as error:
                self.stalled, self.error = True, error
                log.warning(say(f"LLM: {self.model} 说到一半停了 {error.seconds:g} 秒，用已经收到的部分结束这一句",
                                f"LLM: {self.model} stopped for {error.seconds:g} s mid-answer; ending the line "
                                f"with what arrived"))
                yield Delta(finish_reason="stalled")
            except LLMError as error:
                self.error = error
                log.warning(say(f"LLM: {self.model} 的回答中途断了（{short_error(error)}），用已经收到的部分结束这一句",
                                f"LLM: {self.model} broke off mid-answer ({short_error(error)}); ending the line "
                                f"with what arrived"))
                yield Delta(finish_reason="error")
        finally:
            await self._started.stream.aclose()

    def __aiter__(self) -> "AnswerStream":
        return self

    async def __anext__(self) -> Delta:
        return await self._gen.__anext__()

    async def aclose(self) -> None:
        await self._gen.aclose()

    async def __aenter__(self) -> "AnswerStream":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    async def text(self) -> str:
        parts = []
        try:
            async for delta in self:
                parts.append(delta.text)
        finally:
            await self.aclose()
        return "".join(parts)


# ---- the chain itself ----

class ModelChain:
    """Builds the chain from settings and runs calls through it."""

    def __init__(self, settings: Settings, keys: KeyStore, client: LLMClient, state: ChainState | None = None):
        self.settings = settings
        self.keys = keys
        self.client = client
        self.state = state or ChainState()
        self._first_model: dict[str, str] = {}

    def deadlines(self) -> Deadlines:
        s = self.settings
        return Deadlines(connect=s["llm_connect_timeout"], first_output=s["llm_first_token_timeout"],
                         idle=s["llm_idle_timeout"], total=s["llm_total_timeout"])

    def _proxy(self) -> str | None:
        return self.settings["http_proxy"].strip() or None

    def api_key_for(self, entry: ModelEntry, main_key_spec: str | None = None) -> str | None:
        if entry.on_main_service:
            spec = self.settings["llm_api_key"] if main_key_spec is None else main_key_spec
            return resolve(spec, self.keys.data_dir)
        return self.keys.key_for(entry.base_url)

    async def entries(self, url: str | None = None, model: str | None = None, backups: str | None = None,
                      key_spec: str | None = None) -> list[ModelEntry]:
        url = (url or self.settings["llm_api_url"]).strip()
        model = (model if model is not None else self.settings["llm_model"]).strip()
        if not model:
            model = await self._service_first_model(url, key_spec)
        backups = self.settings["llm_backup_models"] if backups is None else backups
        return build_entries(url, model, backups)

    async def _service_first_model(self, url: str, key_spec: str | None) -> str:
        cached = self._first_model.get(_norm_url(url))
        if cached:
            return cached
        key = resolve(self.settings["llm_api_key"] if key_spec is None else key_spec, self.keys.data_dir)
        try:
            models = await self.client.list_models(url, key, proxy=self._proxy())
        except LLMError as error:
            raise LLMError("config", say(f"没有设置模型，也没能从 {url} 读到模型列表：{short_error(error)}",
                                         f"no model set and the model list of {url} could not be read: "
                                         f"{short_error(error)}")) from error
        if not models:
            raise LLMError("config", say(f"没有设置模型，{url} 也没有列出模型", f"no model set and {url} lists none"))
        self._first_model[_norm_url(url)] = models[0]
        log.info(say(f"LLM: 没有设置模型，用服务列出的第一个：{models[0]}",
                     f"LLM: no model set, using the first one the service lists: {models[0]}"))
        return models[0]

    def _open(self, entry: ModelEntry, messages: list[dict], tools: list[dict] | None, tool_choice: Any,
              key_spec: str | None) -> ChatStream:
        return self.client.stream(entry.base_url, entry.model, messages, api_key=self.api_key_for(entry, key_spec),
                                  tools=tools, tool_choice=tool_choice, params=self.settings["llm_params"],
                                  headers=self.settings["llm_extra_headers"], deadlines=self.deadlines(),
                                  proxy=self._proxy())

    async def stream(self, messages: list[dict], tools: list[dict] | None = None, tool_choice: Any = None, *,
                     entries: list[ModelEntry] | None = None, key_spec: str | None = None,
                     give_up_after: float | None = None) -> AnswerStream:
        """Race the chain for one answer. Raises NoModelAnswered on give-up and the last LLMError when every request
        failed."""
        entries = entries or await self.entries(key_spec=key_spec)
        by_key = {e.key: e for e in entries}
        backup = BackupModel([e.key for e in entries], self.settings["llm_backup_after"], self.state)
        keys, waits = backup.race_plan()
        failed: set[str] = set()
        give_up = self.settings["llm_give_up_after"] if give_up_after is None else give_up_after
        loop = asyncio.get_running_loop()
        began = loop.time()

        def label(key: str) -> str:
            return by_key[key].label

        def on_event(kind: str, key: str, detail: Any) -> None:
            if kind == "slow":
                silent, seconds = detail
                log.info(say(f"LLM: {label(silent)} {round(seconds)} 秒还没开口，同时问 {label(key)}，谁先开口用谁",
                             f"LLM: {label(silent)} silent for {round(seconds)} s, also asking {label(key)}; "
                             f"the first to answer is used"))
            elif kind == "second_started":
                log.info(say(f"LLM: 改问 {label(key)}", f"LLM: asking {label(key)} instead"))
            elif kind == "failed":
                failed.add(key)
                if backup.failed(key, detail):
                    log.warning(say(f"LLM: {label(key)} 额度用完或繁忙（{short_error(detail)}），"
                                    f"{describe_wait(backup.last_wait)}内先不用它",
                                    f"LLM: {label(key)} is out of quota or busy ({short_error(detail)}); "
                                    f"left out for {describe_wait(backup.last_wait)}"))
                else:
                    log.warning(say(f"LLM: {label(key)} 出错：{short_error(detail)}",
                                    f"LLM: {label(key)} failed: {short_error(detail)}"))

        def may_retry(index: int, error: BaseException) -> bool:
            # the same model again only helps for network trouble, not for quota, auth or a bad request
            same = keys[index] in keys[:index]
            return not (same and getattr(error, "kind", "") in NO_RETRY_KINDS)

        def start(index: int) -> Awaitable[StartedStream]:
            entry = by_key[keys[index]]
            return start_stream(entry.key, self._open(entry, messages, tools, tool_choice, key_spec))

        try:
            started, index = await race_chain(keys, waits, start, on_event, give_up, may_retry)
        except NoModelAnswered as error:
            names = list(dict.fromkeys(label(k) for k in error.models))
            both = "都" if len(names) > 1 else ""
            log.warning(say(f"LLM: {'、'.join(names)} {both}没开口，最后一个请求发出 {error.seconds:g} 秒后放弃这一句，"
                            f"可以接着说话",
                            f"LLM: {', '.join(names)} did not start answering; gave up on this line "
                            f"{error.seconds:g} s after the last request. You can speak again"))
            raise NoModelAnswered(names, error.seconds) from None
        for key in backup.answered_chain(keys, index, failed):
            log.info(say(f"LLM: {label(key)} 连续两次比后面的模型慢，{describe_wait(backup.last_wait)}内先不用它",
                         f"LLM: {label(key)} was slower than a later model twice in a row; left out for "
                         f"{describe_wait(backup.last_wait)}"))
        if index > 0 or len(entries) > 1:
            log.info(say(f"LLM: 这一句由 {label(keys[index])} 回答，{loop.time() - began:.1f} 秒开口",
                         f"LLM: {label(keys[index])} answered this line, first output after "
                         f"{loop.time() - began:.1f} s"))
        return AnswerStream(started, label(keys[index]))

    async def complete(self, messages: list[dict], tools: list[dict] | None = None, tool_choice: Any = None, *,
                       entries: list[ModelEntry] | None = None, key_spec: str | None = None,
                       params: dict | None = None) -> Completion:
        """One answer without streaming (summaries): the models in order, each with the request time limit."""
        entries = entries or await self.entries(key_spec=key_spec)
        by_key = {e.key: e for e in entries}
        backup = BackupModel([e.key for e in entries], self.settings["llm_backup_after"], self.state)
        merged = dict(self.settings["llm_params"])
        merged.update(params or {})
        last: LLMError | None = None
        for key in backup.models_in_order():
            entry = by_key[key]
            try:
                result = await self.client.complete(entry.base_url, entry.model, messages,
                                                    api_key=self.api_key_for(entry, key_spec), tools=tools,
                                                    tool_choice=tool_choice, params=merged,
                                                    headers=self.settings["llm_extra_headers"],
                                                    deadlines=self.deadlines(), proxy=self._proxy())
                if not result.text.strip() and not result.tool_calls:
                    raise NoAnswer(entry.label)
                result.model = entry.label
                return result
            except LLMError as error:
                last = error
                left_out = backup.failed(key, error)
                log.warning(say(f"LLM: {entry.label} 出错：{short_error(error)}" + ("，先不用它" if left_out else ""),
                                f"LLM: {entry.label} failed: {short_error(error)}" + ("; left out" if left_out else "")))
        raise last if last is not None else NoAnswer()

    def status(self) -> list[dict[str, Any]]:
        return self.state.snapshot()
