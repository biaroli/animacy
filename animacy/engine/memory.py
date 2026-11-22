"""Per-world, per-character memory on disk. Nothing said in a conversation is lost, even when summarising fails.

Layout under the data folder:
  worlds/<world>/characters/<name>__<ref id>/summaries.jsonl   one JSON object per memory, oldest first
  worlds/<world>/characters/<name>__<ref id>/transcripts/<conversation id>.json
  worlds/<world>/pending/<conversation id>.json                  conversations still waiting for their summary
Order on conversation end: the transcript is written first (with a pending marker), then the summary is asked for
off the critical path. A failed summary leaves the marker; pending conversations are summarised again before the
next conversation starts and after the next one ends. Every write goes to a temporary file that replaces the old
one, so a crash mid-write leaves the previous file intact.

A group conversation gives every NPC in it the same memory. When one character's memories outgrow
`memory_max_tokens`, the oldest half is merged into one entry. The time and place in front of each memory are
written by code ("第41天下午，在幽窟地穴："), so the model cannot get them wrong.
"""
from __future__ import annotations

import asyncio
import glob
import hashlib
import heapq
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from animacy.core.files import atomic_write_json, atomic_write_text, read_json, safe_name
from animacy.core.log import say
from animacy.core.settings import Setting, register
from animacy.engine.characters import Character
from animacy.engine.context import time_phrase
from animacy.engine.memory_base import ConversationRecord, TranscriptLine
from animacy.engine.summaries import SUMMARY_PARAMS, extract_summary, summary_request
from animacy.llm.errors import LLMError, short_error
from animacy.llm.tokens import count_tokens

log = logging.getLogger("animacy.memory")

register(
    Setting("memory_enabled", "bool", True, "memory", "记忆", "Memory",
            "对话结束后写下 NPC 记得的事，下次对话时带上。", "After a conversation, write down what the NPCs remember "
            "and bring it into the next conversation."),
    Setting("memory_max_tokens", "int", 4000, "memory", "每个 NPC 的记忆上限", "Memory per NPC (tokens)",
            "一个 NPC 的记忆超过这么多 token 时，最早的一半合并成一段。",
            "When one NPC's memories pass this many tokens, the oldest half is merged into one entry.",
            minimum=200, maximum=200000, advanced=True),
)


def character_folder(name: str, ref_id: str = "") -> str:
    return f"{safe_name(name)}__{safe_name(ref_id) if ref_id else ''}"


def memory_header(game_days: float | None, hour: int | None, location: str, language: str) -> str:
    zh = language == "zh"
    when = []
    if game_days is not None:
        when.append(f"第{int(game_days)}天" if zh else f"Day {int(game_days)}")
    phrase = time_phrase(hour, language)
    if phrase:
        when.append(phrase)
    text = ("".join(when) if zh else ", ".join(when))
    if location:
        text = (text + "，在" + location if text else "在" + location) if zh else \
            (text + ", at " + location if text else "At " + location)
    return text + ("：" if zh else ": ") if text else ""


def render_lines(lines: list[TranscriptLine], language: str) -> str:
    colon = "：" if language == "zh" else ": "
    return "\n".join(f"{l.speaker}{colon}{l.text}" for l in lines if l.text.strip() and not l.is_narration)


class MemoryStore:
    def __init__(self, data_dir: str | Path, settings: Any, chain: Any = None):
        self.root = Path(data_dir) / "worlds"
        self.settings = settings
        self.chain = chain
        self._locks: dict[str, asyncio.Lock] = {}
        self._retry_tasks: dict[str, asyncio.Task] = {}
        self._summarising: set[Path] = set()
        self._versions: dict[str, int] = {}
        self._closed = False

    def version(self, world_id: str) -> int:
        """Goes up whenever a memory of this world is written, so running conversations can reload theirs."""
        return self._versions.get(safe_name(world_id or "default"), 0)

    def _bump(self, world_id: str) -> None:
        key = safe_name(world_id or "default")
        self._versions[key] = self._versions.get(key, 0) + 1

    # ---- paths ----

    def world_dir(self, world_id: str) -> Path:
        return self.root / safe_name(world_id or "default")

    def folder(self, world_id: str, name: str, ref_id: str = "") -> Path:
        """A character's folder. Without a ref id (a name heard in talk) an existing folder with that name is used."""
        base = self.world_dir(world_id) / "characters"
        if not ref_id and base.exists():
            found = sorted(base.glob(glob.escape(safe_name(name)) + "__*"))
            if found:
                return found[0]
        return base / character_folder(name, ref_id)

    def _lock(self, path: Path) -> asyncio.Lock:
        key = str(path)
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]

    # ---- reading ----

    def entries(self, world_id: str, character: Character) -> list[dict]:
        """Every memory of a character: imported ones first, oldest first, then the ones Animacy wrote. Memories
        filed under the world name with only its ASCII letters and digits kept (the way earlier setups named a
        world such as 碧落琉琴1, as "1") are read too, so imported memories are found."""
        folder = self.folder(world_id, character.name, character.ref_id)
        names = dict.fromkeys((character.name, character.base_name))
        ref = character.ref_id
        short = ref[-3:].zfill(6) if ref.startswith("FE") else ref[-6:]
        refs = dict.fromkeys((ref, short, ""))
        imported = {}
        older: list[dict] = []
        for world in self.world_names(world_id):
            base = self.root / world / "characters"
            for name in names:
                for ident in refs:
                    path = base / character_folder(name, ident)
                    for file in sorted((path / "imported").glob("*.jsonl")):
                        for entry in self._read_entries(file):
                            imported.setdefault(str(entry["text"]), entry)
                    if world != self.world_dir(world_id).name and path != folder:
                        older.extend(self._read_entries(path / "summaries.jsonl"))
        own = self._read_entries(folder / "summaries.jsonl")
        seen = set(imported) | {str(e["text"]) for e in own}
        older = [e for e in older if str(e["text"]) not in seen]
        return (sorted(imported.values(), key=lambda e: (e.get("created_at", 0), e.get("part", 0), e.get("index", 0)))
                + older + own)

    def world_names(self, world_id: str) -> list[str]:
        """Folder names to read memories of this world from: its own, then its ASCII-only form if that exists."""
        own = self.world_dir(world_id).name
        names = [own]
        ascii_only = re.sub(r"[^A-Za-z0-9]+", "", world_id or "")
        if ascii_only and safe_name(ascii_only) != own and (self.root / safe_name(ascii_only)).is_dir():
            names.append(safe_name(ascii_only))
        return names

    def latest_world(self) -> str | None:
        """The world written to most recently, for a conversation the game continues after a server restart."""
        try:
            worlds = [p for p in self.root.iterdir() if p.is_dir()]
        except OSError:
            return None
        if not worlds:
            return None
        return max(worlds, key=lambda p: p.stat().st_mtime).name

    def summary_folders(self) -> list[dict]:
        if not self.root.is_dir():
            return []
        root = self.root.resolve()
        return [
            {"world": folder.parent.parent.name, "character": folder.name, "name": folder.name.rsplit("__", 1)[0]}
            for folder in sorted(self.root.glob("*/characters/*"))
            if folder.is_dir() and folder.resolve().is_relative_to(root)
            and ((folder / "summaries.jsonl").is_file() or any((folder / "imported").glob("*.jsonl")))
        ]

    def _summary_folder(self, world: str, character: str) -> Path:
        if world != safe_name(world) or not character or "/" in character or "\\" in character:
            raise ValueError("Invalid world or character folder")
        base = self.root / world / "characters"
        folder = base / character
        if (not folder.is_dir() or folder.resolve().parent != base.resolve()
                or not folder.resolve().is_relative_to(self.root.resolve())):
            raise FileNotFoundError("Character memory folder not found")
        return folder

    @staticmethod
    def _revision(entry: dict, index: int) -> str:
        raw = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(f"{index}\x00{raw}".encode("utf-8")).hexdigest()[:24]

    def list_summaries(self, world: str, character: str) -> list[dict]:
        folder = self._summary_folder(world, character)
        imported = [
            {"text": entry["text"], "header": entry.get("header", ""), "editable": False}
            for file in sorted((folder / "imported").glob("*.jsonl"))
            if file.resolve().is_relative_to(folder.resolve())
            for entry in self._read_entries(file)
        ]
        file = folder / "summaries.jsonl"
        if not file.resolve().is_relative_to(folder.resolve()):
            return imported
        entries = self._read_entries(file)
        return imported + [{"id": self._revision(entry, i), "text": entry["text"], "header": entry.get("header", ""),
                            "editable": True} for i, entry in enumerate(entries)]

    async def edit_summary(self, world: str, character: str, revision: str, text: str | None) -> bool:
        folder = self._summary_folder(world, character)
        path = folder / "summaries.jsonl"
        if not path.resolve().is_relative_to(folder.resolve()):
            raise ValueError("Summary file points outside the character directory")
        async with self._lock(folder):
            entries = self._read_entries(path)
            index = next((i for i, entry in enumerate(entries) if self._revision(entry, i) == revision), None)
            if index is None:
                return False
            if text is None:
                entries.pop(index)
            else:
                entries[index]["text"] = text
            self._write_entries(path, entries)
            self._bump(world)
            return True

    @staticmethod
    def _read_entries(path: Path) -> list[dict]:
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return []
        out = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue  # a damaged line costs that line only
            if isinstance(item, dict) and str(item.get("text", "")).strip():
                out.append(item)
        return out

    def memories_for(self, world_id: str, characters: list[Character]) -> list[tuple[str, list[str]]]:
        if not self.settings["memory_enabled"]:
            return []
        recent = self._recent_transcripts(world_id)
        out = []
        for character in characters:
            if character.is_player:
                continue
            saved = self.entries(world_id, character)
            summarized = {entry.get("conversation_id") for entry in saved}
            entries = [str(e.get("header", "")) + str(e["text"]).strip() for e in saved]
            entries.extend(text for ident, participants, text in recent
                           if character.key in participants and ident not in summarized)
            if entries:
                out.append((character.name, entries))
        return out

    def _recent_transcripts(self, world_id: str) -> list[tuple[str, set[str], str]]:
        """Recall a bounded excerpt while the background summary is still pending."""
        paths = []
        for file in self.pending(world_id):
            try:
                paths.append((file.stat().st_mtime_ns, file))
            except FileNotFoundError:
                continue
        result = []
        for _, path in reversed(heapq.nlargest(4, paths)):
            try:
                raw = read_json(path, None)
            except (OSError, ValueError):
                continue
            if (not isinstance(raw, dict) or not isinstance(raw.get("lines"), list)
                    or not isinstance(raw.get("participants"), list)):
                continue
            ident = str(raw.get("conversation_id") or "")
            participants = {
                str(character.get("ref_id") or f"name:{character.get('name', '')}")
                for character in raw.get("participants", []) if isinstance(character, dict) and not character.get("is_player")
            }
            language = raw.get("language") or self.settings["language"]
            spoken = [line for line in raw["lines"] if isinstance(line, dict) and not line.get("is_narration")]
            excerpt = "\n".join(
                "> " + str(line.get("speaker") or "") + ": "
                + " ".join(str(line.get("text") or "")[:180].replace("<", "‹").replace(">", "›").split())
                for line in spoken[-6:]
            )
            if ident and participants and excerpt:
                label = "近期对话摘录" if language == "zh" else "Excerpt from a recent conversation"
                header = memory_header(raw.get("game_days"), raw.get("hour"), raw.get("location") or "", language)
                result.append((ident, participants, header + label + "\n" + excerpt))
        return result

    # ---- writing ----

    async def save(self, record: ConversationRecord) -> None:
        if not self.settings["memory_enabled"] or record.is_empty:
            return
        npcs = [c for c in record.participants if not c.is_player]
        if not npcs:
            return
        data = self._record_json(record)
        world = self.world_dir(record.world_id)
        for npc in npcs:
            atomic_write_json(self.folder(record.world_id, npc.name, npc.ref_id) / "transcripts" /
                              f"{safe_name(record.conversation_id)}.json", data)
        pending = world / "pending" / f"{safe_name(record.conversation_id)}.json"
        atomic_write_json(pending, data)
        self._bump(record.world_id)
        await self._summarise_pending(pending)
        self.retry_pending_soon(record.world_id)

    @staticmethod
    def _record_json(record: ConversationRecord) -> dict:
        return {
            "conversation_id": record.conversation_id, "world_id": record.world_id,
            "participants": [{"name": c.name, "ref_id": c.ref_id, "is_player": c.is_player}
                             for c in record.participants],
            "lines": [{"speaker": l.speaker, "text": l.text, "is_player": l.is_player,
                       "is_narration": l.is_narration} for l in record.lines],
            "started_at": record.started_at, "ended_at": record.ended_at, "game_days": record.game_days,
            "hour": record.hour, "location": record.location, "language": record.language,
            "summary": record.summary, "summary_covers": record.summary_covers, "attempts": 0,
        }

    async def _summarise_pending(self, pending: Path) -> bool:
        if pending in self._summarising:
            return False
        self._summarising.add(pending)
        try:
            return await self._summarise_file(pending)
        finally:
            self._summarising.discard(pending)

    async def _summarise_file(self, pending: Path) -> bool:
        data = read_json(pending, None)
        if not isinstance(data, dict):
            return False
        language = data.get("language") or self.settings["language"]
        lines = [TranscriptLine(**{k: l.get(k, False if k.startswith("is_") else "") for k in
                                   ("speaker", "text", "is_player", "is_narration")}) for l in data.get("lines", [])]
        covers = int(data.get("summary_covers") or 0)
        rest = render_lines(lines[covers:], language)
        previous = str(data.get("summary") or "")
        if not rest.strip() and previous.strip():
            text = previous.strip()
        else:
            try:
                text = await self._ask("memory", language, rest or render_lines(lines, language), previous)
            except (LLMError, ValueError) as error:
                data["attempts"] = int(data.get("attempts") or 0) + 1
                atomic_write_json(pending, data)
                log.warning(say(f"记忆：对话 {data.get('conversation_id')} 的记忆没写成（{short_error(error)}），"
                                "对话记录已保存，下次再写", f"Memory: no memory for conversation "
                                f"{data.get('conversation_id')} yet ({short_error(error)}); the transcript is saved "
                                "and it will be tried again"))
                return False
        entry = {"text": text, "header": memory_header(data.get("game_days"), data.get("hour"),
                                                      data.get("location") or "", language),
                 "game_days": data.get("game_days"), "hour": data.get("hour"), "location": data.get("location"),
                 "created_at": time.time(), "conversation_id": data.get("conversation_id"),
                 "participants": [p["name"] for p in data.get("participants", [])]}
        world = data.get("world_id") or ""
        for p in data.get("participants", []):
            if p.get("is_player"):
                continue
            await self._append(world, p["name"], p.get("ref_id", ""), entry)
        try:
            pending.unlink()
        except FileNotFoundError:
            pass
        log.info(say(f"记忆：写下了对话 {data.get('conversation_id')} 的记忆", f"Memory: saved the memory of "
                     f"conversation {data.get('conversation_id')}"))
        return True

    async def _ask(self, kind: str, language: str, conversation: str, previous: str = "") -> str:
        if self._closed:
            raise LLMError("config", "memory service is closing")
        if self.chain is None:
            raise LLMError("config", "no model for summaries")
        entries = None
        model = str(self.settings["summary_model"]).strip()
        if model:
            entries = await self.chain.entries(model=model, backups="")
        result = await self.chain.complete(summary_request(kind, language, conversation, previous), entries=entries,
                                           params=dict(SUMMARY_PARAMS))
        text = extract_summary(result.text)
        if not text:
            raise ValueError("the model wrote no summary")
        return text

    async def _append(self, world_id: str, name: str, ref_id: str, entry: dict) -> None:
        folder = self.folder(world_id, name, ref_id)
        path = folder / "summaries.jsonl"
        async with self._lock(folder):
            entries = self._read_entries(path)
            if any(e.get("conversation_id") == entry.get("conversation_id") and entry.get("conversation_id")
                   and e.get("kind") != "shared" for e in entries):
                return  # already written (a retry after a crash between two participants)
            entries.append(entry)
            self._write_entries(path, entries)
        self._bump(world_id)
        await self._merge_if_needed(path, folder)

    @staticmethod
    def _write_entries(path: Path, entries: list[dict]) -> None:
        atomic_write_text(path, "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries))

    async def _merge_if_needed(self, path: Path, folder: Path) -> None:
        language = self.settings["language"]
        limit = self.settings["memory_max_tokens"]
        entries = self._read_entries(path)
        total = sum(count_tokens(str(e.get("header", "")) + str(e["text"])) for e in entries)
        if total <= limit or len(entries) < 3:
            return
        half = entries[:max(2, len(entries) // 2)]
        joined = "\n".join(str(e.get("header", "")) + str(e["text"]) for e in half)
        try:
            merged = await self._ask("merge", language, joined)
        except (LLMError, ValueError) as error:
            log.warning(say(f"记忆：旧记忆没能合并（{short_error(error)}），先全部保留",
                            f"Memory: old memories could not be merged ({short_error(error)}); keeping them all"))
            return
        async with self._lock(folder):
            current = self._read_entries(path)
            if current[:len(half)] != half:
                return  # changed meanwhile; the next save tries again
            first, last = half[0], half[-1]
            combined = {"text": merged, "header": "", "kind": "merged", "created_at": first.get("created_at"),
                        "game_days": first.get("game_days"), "merged_until": last.get("game_days"),
                        "conversation_id": "",
                        "participants": sorted({p for e in half for p in e.get("participants", [])})}
            self._write_entries(path, [combined] + current[len(half):])
        log.info(say(f"记忆：{folder.name} 的 {len(half)} 段旧记忆合并成了一段",
                     f"Memory: merged {len(half)} old memories of {folder.name}"))

    async def share_latest(self, world_id: str, source: Character, recipient: str, recipient_ref: str = "") -> bool:
        """shareconversation: the source's newest memory becomes the recipient's too, marked as heard from them."""
        entries = self.entries(world_id, source)
        if not entries:
            return False
        latest = dict(entries[-1])
        zh = self.settings["language"] == "zh"
        latest["text"] = (f"{source.name}讲给我听的：" if zh else f"As {source.name} told it: ") + str(latest["text"])
        latest["kind"] = "shared"
        latest["created_at"] = time.time()
        await self._append(world_id, recipient, recipient_ref, latest)
        return True

    # ---- pending ----

    def pending(self, world_id: str) -> list[Path]:
        folder = self.world_dir(world_id) / "pending"
        return sorted(folder.glob("*.json")) if folder.exists() else []

    async def retry_pending(self, world_id: str) -> int:
        done = 0
        for path in self.pending(world_id):
            if await self._summarise_pending(path):
                done += 1
        return done

    def retry_pending_soon(self, world_id: str) -> asyncio.Task | None:
        """Summarise conversations left pending by an earlier failure, in the background."""
        if self._closed:
            return None
        world = world_id or "default"
        task = self._retry_tasks.get(world)
        if task is not None and not task.done():
            return task
        if not self.pending(world_id):
            return
        task = asyncio.create_task(self.retry_pending(world))
        self._retry_tasks[world] = task
        task.add_done_callback(lambda t: self._retry_finished(world, t))
        return task

    def _retry_finished(self, world: str, task: asyncio.Task) -> None:
        if self._retry_tasks.get(world) is task:
            self._retry_tasks.pop(world)
        if not task.cancelled() and task.exception() is not None:
            log.warning("Retrying memories failed: %s", short_error(task.exception()))

    async def close(self) -> None:
        self._closed = True
        tasks = list(self._retry_tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
