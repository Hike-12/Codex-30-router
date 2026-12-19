"""Match T3 windows to a model and compute remaining quota at a supplied time."""

import math
import re
from datetime import datetime

from pydantic import BaseModel, Field

from .discovery import Instance, Window
from .rules import Reserve, Threshold, Weights

FIVE_HOURS = 5 * 3600
WEEK = 7 * 24 * 3600


class Allowance(BaseModel):
    remaining_pct: float | None = None
    reset_after_seconds: int | None = None

    def urgency(self, duration: int) -> float:
        if self.remaining_pct is None or self.reset_after_seconds is None:
            return 0.0
        return self.remaining_pct * max(0, 1 - self.reset_after_seconds / duration)


class Quota(BaseModel):
    five_hour: Allowance = Field(default_factory=Allowance)
    weekly: Allowance = Field(default_factory=Allowance)
    stale: bool = False
    exhausted: bool = False
    retry_after_seconds: int | None = None

    def low_windows(self, threshold: Threshold) -> list[tuple[str, Allowance]]:
        return [
            (label, allowance)
            for label, allowance, floor in (
                ("5-hour", self.five_hour, threshold.five_hour),
                ("weekly", self.weekly, threshold.weekly),
            )
            if allowance.remaining_pct is not None and allowance.remaining_pct <= floor
        ]

    def is_below_reserve(self, reserve: Reserve) -> bool:
        short = self.five_hour.remaining_pct
        long = self.weekly.remaining_pct
        return (short is not None and short < reserve.five_hour) or (
            long is not None and long < reserve.weekly
        )

    def breakdown(self, weights: Weights, pressure: float) -> dict[str, float]:
        urgency = (self.five_hour.urgency(FIVE_HOURS) + self.weekly.urgency(WEEK)) / 2
        return {
            "five_hour": weights.five_hour * (self.five_hour.remaining_pct or 0),
            "weekly": weights.weekly * (self.weekly.remaining_pct or 0),
            "reset_urgency": weights.reset_urgency * urgency,
            "recent_dispatch_penalty": -weights.recent_dispatch_penalty * pressure,
        }

    def weighted_score(self, weights: Weights, pressure: float) -> float:
        return sum(self.breakdown(weights, pressure).values())


def timestamp(value: str | None) -> float | None:
    if not value:
        return None
    try:
        instant = datetime.fromisoformat(value)
        return instant.timestamp() if instant.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def _applies(window: Window, family: str, model: str | None) -> bool:
    if window.model_ids is not None and model not in window.model_ids:
        return False
    if (
        window.provider_ids is not None
        and (model or "").partition("/")[0] not in window.provider_ids
    ):
        return False
    # T3 also encodes some model pools in window IDs, without modelIds.
    if family == "claude" and window.id.startswith("seven_day_"):
        scope = window.id.removeprefix("seven_day_")
        return scope in re.sub("[^a-z0-9]+", "_", (model or "").lower())
    if (
        family == "antigravity"
        and window.id.startswith(("gemini-", "3p-"))
        and model
        and model.startswith(("gemini-", "claude-", "gpt-"))
    ):
        return window.id.startswith("gemini-") == model.startswith("gemini-")
    if family == "opencode" and window.id.startswith("go_"):
        return (model or "").startswith("opencode-go/")
    return True


def _duration(window: Window) -> int | None:
    if window.window_duration_mins is not None:
        return window.window_duration_mins * 60
    if window.kind in {"session", "five_hour"} or window.id == "five_hour":
        return FIVE_HOURS
    if window.kind == "weekly" or window.id == "seven_day":
        return WEEK
    return None


def quota_for(instance: Instance, model: str | None, now: float, max_age_minutes: int) -> Quota:
    checked = timestamp(instance.checked_at)
    if checked is None or not -60 <= now - checked <= max_age_minutes * 60:
        return Quota(stale=instance.checked_at is not None)

    allowances: dict[int, Allowance] = {}
    has_claude_plan = instance.family == "claude" and any(
        w.kind in {"session", "weekly"} for w in instance.windows
    )
    # Every exhausted limit must clear before this model can run again.
    blockers: list[int | None] = [None] if instance.zero_spend_cap and not has_claude_plan else []
    for window in instance.windows:
        if not _applies(window, instance.family, model) or not 0 <= window.used_percent <= 100:
            continue
        reset = timestamp(window.resets_at)
        if window.resets_at is not None and (reset is None or reset <= now):
            continue
        delay = math.ceil(reset - now) if reset is not None else None
        remaining = round(100 - window.used_percent, 6)
        if remaining == 0 and not (has_claude_plan and window.id == "monthly_spend"):
            blockers.append(delay)
        duration = _duration(window)
        if duration not in (FIVE_HOURS, WEEK):
            continue
        # When a model has both a shared and a scoped allowance, the tighter one wins.
        previous = allowances.get(duration)
        if previous and previous.remaining_pct is not None and previous.remaining_pct <= remaining:
            continue
        allowances[duration] = Allowance(remaining_pct=remaining, reset_after_seconds=delay)
    return Quota(
        five_hour=allowances.get(FIVE_HOURS, Allowance()),
        weekly=allowances.get(WEEK, Allowance()),
        exhausted=bool(blockers),
        retry_after_seconds=max((s for s in blockers if s is not None), default=None)
        if None not in blockers
        else None,
    )
