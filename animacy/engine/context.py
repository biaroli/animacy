"""What the NPCs know about their surroundings: place, time, weather, people nearby, recent game events.

Event selection is ported from Parley's scene.py. During a fight the game sends dozens of "X cast the spell" lines;
keeping only the newest few used to cut off the "The location is now ..." event, and NPCs kept talking about the
previous place. compact_events() merges repeats, drops combat spam first, and always keeps the newest location; a
location change also updates the place named in the system prompt and adds a plain note for the NPCs.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

LOCATION_PREFIX = "The location is now "

_LOW_VALUE = re.compile(
    r" cast the spell| consumed | (?:un)?equipped(?: |$)| is searching for | is no longer in combat"
    r"| has entered combat with | picked up ?/ ?took | dropped ?/ ?gave |^Characters nearby"
)
# never worth a token: gear swaps (outfit mods send dozens per cell change) and the spell names the game scripts report
_DROP = re.compile(r" (?:un)?equipped(?: |$)|\(Add to Mantella conversation\)|\(Start Mantella conversation\)"
                   r"|\(Remove from Mantella conversation\)|^\S+ took damage\.?$|TG01Hellos", re.IGNORECASE)
_PICKUP = re.compile(r"^(?P<who>.+?) picked up ?/ ?took (?P<item>.+?)(?: from (?P<src>.+?))?\.?$")
_HIT = re.compile(r"^(?P<who>.+?) (?:hit|punched) (?P<target>.+?)(?: with (?P<what>.+?))?\.?$")


def _merge_pickups(events: list[str]) -> list[str]:
    """'X picked up / took A', 'X picked up / took B from Y'... -> one line per picker, placed at the last one."""
    groups: dict[str, list[str]] = {}
    last: dict[str, int] = {}
    keep: list[tuple[int, str]] = []
    for i, event in enumerate(events):
        match = _PICKUP.match(event)
        if not match or not match.group("item").strip():
            keep.append((i, event))
            continue
        who = match.group("who").strip()
        groups.setdefault(who, [])
        item = match.group("item").strip()
        if item not in groups[who]:
            groups[who].append(item)
        last[who] = i
    for who, items in groups.items():
        shown = "、".join(items[:5]) + (f" 等 {len(items)} 件" if len(items) > 5 else "")
        keep.append((last[who], f"{who} picked up / took {shown}"))
    return [e for _, e in sorted(keep)]


def _merge_hits(events: list[str], party: set[str]) -> list[str]:
    """Hits between party members stay one by one (NPCs react to friendly fire); other hits on the same target
    become one line with a count."""
    counts: dict[str, list[str]] = {}
    last: dict[str, int] = {}
    keep: list[tuple[int, str]] = []
    for i, event in enumerate(events):
        match = _HIT.match(event)
        if not match:
            keep.append((i, event))
            continue
        who, target = match.group("who").strip(), match.group("target").strip()
        if who in party and target in party:
            keep.append((i, event))
            continue
        counts.setdefault(target, []).append(who)
        last[target] = i
    for target, attackers in counts.items():
        names = list(dict.fromkeys(attackers))
        who = "、".join(names[:3]) + ("等" if len(names) > 3 else "")
        text = f"{who} hit {target}" + (f" (x{len(attackers)})" if len(attackers) > 1 else "")
        keep.append((last[target], text))
    return [e for _, e in sorted(keep)]


def clean_events(events: list[str], party: set[str] | None = None) -> list[str]:
    """Drop gear swaps and boilerplate, merge pick-ups and hits. Location events pass through unchanged."""
    kept = [e.strip() for e in events if isinstance(e, str) and e.strip() and not _DROP.search(e)]
    kept = _merge_pickups(kept)
    return _merge_hits(kept, party or set())


_COMBAT = re.compile(r" cast the spell| has entered combat with | hit | punched |\(x\d+\)$| took damage")
_COMBAT_OVER = re.compile(r" is no longer in combat|^Combat (?:has )?ended")


def drop_stale(events: list[str], times: list[float], now: float, max_age: float) -> list[str]:
    """Events the NPCs should still react to: not older than `max_age` seconds (0 keeps all), nothing from before
    the newest change of location, and no fighting from before the fight ended."""
    pairs = list(zip(events, times))
    if max_age > 0:
        pairs = [(e, t) for e, t in pairs if now - t <= max_age]
    last_place = max((i for i, (e, _) in enumerate(pairs) if parse_location_event(e) is not None), default=-1)
    if last_place > 0:
        pairs = pairs[last_place:]
    over = max((i for i, (e, _) in enumerate(pairs) if _COMBAT_OVER.search(e)), default=-1)
    if over > 0:
        pairs = [(e, t) for i, (e, t) in enumerate(pairs) if i >= over or not _COMBAT.search(e)]
    return [e for e, _ in pairs]


def parse_location_event(event: str) -> str | None:
    text = str(event or "").strip()
    if text.startswith(LOCATION_PREFIX):
        place = text[len(LOCATION_PREFIX):].strip()
        if place.endswith("."):
            place = place[:-1].rstrip()
        return place or None
    return None


def _merge_repeats(events: list[str]) -> list[str]:
    counts: dict[str, int] = {}
    last_index: dict[str, int] = {}
    for i, event in enumerate(events):
        counts[event] = counts.get(event, 0) + 1
        last_index[event] = i
    ordered = sorted(counts, key=lambda e: last_index[e])
    return [e if counts[e] == 1 else f"{e} (x{counts[e]})" for e in ordered]


def compact_events(events: list[str], max_events: int) -> tuple[list[str], str | None]:
    """(events for the model, newest location or None). Location events are taken out; the newest goes last."""
    limit = max(1, int(max_events or 1))
    newest_location: str | None = None
    others: list[str] = []
    for event in events or []:
        if not isinstance(event, str) or not event.strip():
            continue
        place = parse_location_event(event)
        if place is not None:
            newest_location = place
        else:
            others.append(event.strip())
    others = _merge_repeats(others)
    room = limit - (1 if newest_location else 0)
    if len(others) > room:
        excess = len(others) - room
        kept: list[str] = []
        for event in others:
            if excess > 0 and _LOW_VALUE.search(event):
                excess -= 1
                continue
            kept.append(event)
        others = [] if room <= 0 else kept[-room:]
    if newest_location:
        others.append(f"{LOCATION_PREFIX}{newest_location}.")
    return others, newest_location


def scene_change_note(previous: str, new: str, player_name: str, language: str) -> str:
    if language == "zh":
        return f"你们已经离开{previous}，现在在{new}。{previous}的事已经过去，玩家不提就不再说。"
    return (f"You have left {previous} and are now in {new}. What happened in {previous} is over; leave it unless "
            "the player brings it up.")


def time_phrase(hour: int | None, language: str) -> str:
    if hour is None:
        return ""
    hour = int(hour) % 24
    if language == "zh":
        if hour < 5:
            part = "深夜"
        elif hour < 8:
            part = "清晨"
        elif hour < 12:
            part = "上午"
        elif hour < 14:
            part = "中午"
        elif hour < 18:
            part = "下午"
        elif hour < 21:
            part = "傍晚"
        else:
            part = "晚上"
        twelve = hour % 12 or 12
        return f"{part}{twelve}点"
    twelve = hour % 12 or 12
    if hour == 0:
        return "midnight"
    if hour == 12:
        return "noon"
    if hour < 12:
        part = "in the morning" if hour >= 5 else "at night"
    elif hour < 18:
        part = "in the afternoon"
    else:
        part = "in the evening" if hour < 21 else "at night"
    return f"{twelve} {part}"


@dataclass
class NearbyActor:
    name: str
    distance: float | None = None


@dataclass
class Context:
    language: str = "zh"
    location: str = ""
    hour: int | None = None
    game_days: float | None = None
    weather: str = ""
    nearby: list[NearbyActor] = field(default_factory=list)
    custom: dict[str, Any] = field(default_factory=dict)
    flags: dict[str, Any] = field(default_factory=dict)
    pending_events: list[str] = field(default_factory=list)
    pending_times: list[float] = field(default_factory=list)
    pending_keys: list[str] = field(default_factory=list)
    scene_location: str = ""  # the place the NPCs were last told about
    location_changes: int = 0  # counts changes of place, so a reply can tell it was written for an old scene
    seen_location: str = ""
    clock: Callable[[], float] = time.monotonic
    scene_id: str = ""

    def update(self, location: str | None = None, hour: int | None = None, game_days: float | None = None,
               weather: str | None = None, nearby: list[NearbyActor] | None = None,
               custom: dict[str, Any] | None = None, flags: dict[str, Any] | None = None,
               events: list[str | dict] | None = None, scene_id: str | None = None) -> None:
        if game_days is not None and self.game_days is not None and game_days + 0.00001 < self.game_days:
            return  # A delayed game packet from before the current snapshot.
        place = str(location or "").strip()
        renamed = bool(place and self.seen_location and place != self.seen_location)
        scene = str(scene_id or "").strip()
        scene_changed = bool(scene and self.scene_id and scene != self.scene_id)
        if place:
            self._set_location(place)
        if scene_changed and not renamed:
            self.location_changes += 1
        if scene or renamed:
            self.scene_id = scene
        moved = renamed or scene_changed
        if moved:
            self.pending_events.clear()
            self.pending_times.clear()
            self.pending_keys.clear()
            if weather is None:
                self.weather = ""
            if nearby is None:
                self.nearby = []
        if hour is not None:
            self.hour = int(hour)
        if game_days is not None:
            self.game_days = float(game_days)
        if weather is not None:
            self.weather = str(weather)
        if nearby is not None:
            self.nearby = list(nearby)
        if custom:
            self.custom.update(custom)
        if flags:
            self.flags.update(flags)
        if events and place:
            markers = [(index, parse_location_event(str(event.get("text") if isinstance(event, dict) else event)))
                       for index, event in enumerate(events)]
            markers = [(index, name) for index, name in markers if name]
            if markers:
                matching = [index for index, name in markers if name == place]
                if matching:
                    start = matching[-1] + 1
                    stop = next((index for index, name in markers if index >= start and name != place), len(events))
                    events = events[start:stop]
                else:
                    events = []
            elif moved:
                # The new place is explicit, but this batch has no boundary that locates its combat messages.
                events = [event for event in events if not _COMBAT.search(
                    str(event.get("text") if isinstance(event, dict) else event))]
        if events:
            now = self.clock()
            if len(self.pending_keys) != len(self.pending_events):
                self.pending_keys = [""] * len(self.pending_events)
            for event in events:
                key = str(event.get("key") or "") if isinstance(event, dict) else ""
                text = str(event.get("text") or "") if isinstance(event, dict) else str(event)
                if not text.strip():
                    continue
                if key and key in self.pending_keys:
                    index = self.pending_keys.index(key)
                    self.pending_keys.pop(index)
                    self.pending_events.pop(index)
                    if index < len(self.pending_times):
                        self.pending_times.pop(index)
                self.pending_events.append(text)
                self.pending_times.append(now)
                self.pending_keys.append(key)
                event_place = parse_location_event(text)
                if event_place:
                    if self.seen_location and event_place != self.seen_location:
                        if weather is None:
                            self.weather = ""
                        if nearby is None:
                            self.nearby = []
                    self._set_location(event_place, from_event=True)

    def _set_location(self, place: str, from_event: bool = False) -> None:
        if place == self.seen_location:
            return
        if self.seen_location:
            self.location_changes += 1
        self.seen_location = place
        if not from_event:
            self.location = place
        if not self.scene_location:
            self.scene_location = place
            self.location = place

    def add_events(self, events: list[str]) -> None:
        self.update(events=events)

    @property
    def day(self) -> int | None:
        return int(self.game_days) if self.game_days is not None else None

    def take_events(self, max_events: int, player_name: str = "", party: set[str] | None = None,
                    max_age: float = 0.0) -> tuple[list[str], str | None]:
        """Events to send with the next message, plus a scene-change note when the place changed. Clears them.
        Stale events (older than `max_age` seconds, from before the newest change of place, fighting from before
        the fight ended) are left out."""
        times = self.pending_times if len(self.pending_times) == len(self.pending_events) else \
            [self.clock()] * len(self.pending_events)
        fresh = drop_stale(self.pending_events, times, self.clock(), max_age)
        events, new_location = compact_events(clean_events(fresh, party), max_events)
        self.pending_events = []
        self.pending_times = []
        self.pending_keys = []
        note = None
        if not new_location and self.seen_location != self.scene_location:
            new_location = self.seen_location
        if new_location:
            previous = self.scene_location or self.location
            self.location = new_location
            if previous and previous != new_location:
                note = scene_change_note(previous, new_location, player_name, self.language)
            self.scene_location = new_location
            events = [e for e in events if parse_location_event(e) is None]
        return events, note

    def describe_place(self) -> str:
        """The line for the system prompt. Only the place: it changes rarely, so the prompt stays the same between
        turns and providers that cache prompt prefixes can reuse it."""
        if not self.location:
            return ""
        return f"地点：{self.location}" if self.language == "zh" else f"Location: {self.location}"

    def describe_now(self) -> str:
        """Time, weather and people nearby, for a note in the player's message when one of them changed."""
        zh = self.language == "zh"
        parts = []
        when = []
        if self.day is not None:
            when.append(f"第{self.day}天" if zh else f"day {self.day}")
        phrase = time_phrase(self.hour, self.language)
        if phrase:
            when.append(phrase)
        if when:
            parts.append("，".join(when) if zh else ", ".join(when))
        if self.weather:
            parts.append(f"天气{self.weather}" if zh else f"weather: {self.weather}")
        if self.nearby:
            names = [n.name for n in self.nearby[:12]]
            parts.append(("附近有" + "、".join(names)) if zh else ("nearby: " + ", ".join(names)))
        return ("；" if zh else "; ").join(parts)

    def describe(self) -> str:
        """Everything in one block (for user-written templates that ask for {context})."""
        zh = self.language == "zh"
        parts = []
        if self.location:
            parts.append(f"地点：{self.location}" if zh else f"Location: {self.location}")
        when = []
        if self.day is not None:
            when.append(f"第{self.day}天" if zh else f"day {self.day}")
        phrase = time_phrase(self.hour, self.language)
        if phrase:
            when.append(phrase)
        if when:
            parts.append(("时间：" + "，".join(when)) if zh else ("Time: " + ", ".join(when)))
        if self.weather:
            parts.append(f"天气：{self.weather}" if zh else f"Weather: {self.weather}")
        if self.nearby:
            people = [n.name + (f"（{n.distance:.0f} 米）" if zh and n.distance is not None else
                                f" ({n.distance:.0f} m)" if n.distance is not None else "")
                      for n in self.nearby[:12]]
            parts.append(("附近的人：" + "、".join(people)) if zh else ("People nearby: " + ", ".join(people)))
        return "\n".join(parts)
