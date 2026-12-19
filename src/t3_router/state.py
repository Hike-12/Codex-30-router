"""Short-lived reservations, rolling dispatch pressure, and account cooldowns."""

import math
from pathlib import Path
from typing import Literal

from pydantic import Field

from .rules import Complexity, InstanceId
from .storage import Document, read_document

Outcome = Literal["ok", "rate_limited", "error"]
RESERVATION_SECONDS = 120
RECENT_SECONDS = 30 * 60
HISTORY_LIMIT = 1024


class Event(Document):
    instance_id: InstanceId
    at: float
    complexity: Complexity | None
    outcome: Outcome | Literal["reserved"]
    model: str | None = None


class Activity(Document):
    recent_dispatch_count: int = 0
    active_reservations: int = 0
    cooldown_seconds: int = 0
    pressure: float = 0


class State(Document):
    events: list[Event] = Field(default_factory=list)
    cooldowns: dict[InstanceId, float] = Field(default_factory=dict)
    # Most recently used first, retained after the short dispatch log expires.
    order: list[InstanceId] = Field(default_factory=list)

    @classmethod
    def load(cls, directory: Path, now: float) -> "State":
        state = read_document(directory / "state.json", cls)
        state.cooldowns = {key: end for key, end in state.cooldowns.items() if end > now}
        state.events = [
            event
            for event in state.events
            if 0
            <= now - event.at
            < (RESERVATION_SECONDS if event.outcome == "reserved" else RECENT_SECONDS)
        ]
        return state

    def activity(self, key: str, now: float) -> Activity:
        result = Activity(cooldown_seconds=math.ceil(self.cooldowns.get(key, now) - now))
        for event in self.events:
            if event.instance_id != key:
                continue
            if event.outcome == "reserved":
                result.active_reservations += 1
                result.pressure += 1
            else:
                result.recent_dispatch_count += 1
                result.pressure += 1 - (now - event.at) / RECENT_SECONDS
        return result

    def append(self, event: Event) -> None:
        self.events.append(event)
        self.events = self.events[-HISTORY_LIMIT:]
        if event.instance_id in self.order:
            self.order.remove(event.instance_id)
        self.order.insert(0, event.instance_id)
        del self.order[HISTORY_LIMIT:]

    def report(
        self,
        key: str,
        now: float,
        outcome: Outcome,
        cooldown_seconds: int,
        model: str | None = None,
        complexity: Complexity | None = None,
    ) -> Activity:
        # Replace one matching reservation. A completion after its TTL still counts.
        matched = next(
            (
                event
                for event in self.events
                if event.outcome == "reserved"
                and event.instance_id == key
                and (complexity is None or complexity == event.complexity)
                and (model is None or event.model is None or model == event.model)
            ),
            None,
        )
        if matched:
            self.events.remove(matched)
            complexity = matched.complexity
        self.append(
            Event(
                instance_id=key,
                at=now,
                outcome=outcome,
                complexity=complexity,
                model=matched.model if matched else None,
            )
        )
        if outcome == "rate_limited":
            self.cooldowns[key] = max(self.cooldowns.get(key, 0), now + cooldown_seconds)
        return self.activity(key, now)
