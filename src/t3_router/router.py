"""Rank providers and reserve the winner in one transaction shared by CLI and MCP."""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, Field

from . import RouterError
from .discovery import Instance, Paths, discover, family_name
from .models import Target, model_catalog, policy_target
from .quota import Quota, quota_for
from .rules import (
    LEVELS,
    Complexity,
    InstanceId,
    Name,
    Orchestrator,
    Policy,
    PromptOverride,
    Rules,
    read_rules,
    update_rules,
)
from .state import Activity, Event, Outcome, State
from .storage import locked, write_document


class Candidate(BaseModel):
    providerInstanceId: str
    family: str
    model: str | None
    thought_level: str | None
    target: Target
    score: float
    reason: str
    score_breakdown: dict[str, float]


class Pick(Candidate):
    complexity: Complexity
    fallback_candidates: list[Candidate]
    parent_warning: str | None = None


Ranked = tuple[tuple[int, int, float, int, str], Candidate]


class Status(Quota):
    providerInstanceId: str
    driver: str
    family: str
    enabled: bool = True
    cooldown_seconds: int
    recent_dispatch_count: int
    active_reservations: int
    score: float
    below_reserve: bool
    blocked_reason: str | None

    def retry_delay(self) -> int | None:
        if self.blocked_reason not in {"cooldown", "quota exhausted"}:
            return None
        if self.exhausted and self.retry_after_seconds is None:
            return None
        return max(self.cooldown_seconds, self.retry_after_seconds or 0)


class QuotaStatus(BaseModel):
    instances: list[Status]
    top_picks: dict[Complexity, Candidate | None]


class CatalogEntry(BaseModel):
    instance_id: str
    family: str
    models: dict[str, list[str]]


def _percent(value: float | None) -> str:
    return "unknown" if value is None else f"{value:g}%"


def _reason(row: Status, target: Target, preferred: list[str]) -> str:
    facts = [
        f"5h {_percent(row.five_hour.remaining_pct)} remaining",
        f"weekly {_percent(row.weekly.remaining_pct)} remaining",
        f"{row.recent_dispatch_count} recent dispatches",
        f"{row.active_reservations} pending",
        f"score {row.score:g}",
    ]
    if row.below_reserve:
        facts.append("all available candidates below reserve")
    if row.family in preferred:
        facts.append("preferred family")
    if "model" not in target:
        facts.append("using T3's default model")
    return ", ".join(facts)


@dataclass
class _Ranking:
    instances: list[Instance]
    rules: Rules
    state: State
    now: float

    def evaluate(
        self,
        policy: Policy,
        only: set[str] | None = None,
        exclude: Sequence[str] = (),
    ) -> tuple[list[Status], list[Candidate]]:
        rows = []
        healthy: list[Ranked] = []
        reserve: list[Ranked] = []
        preferred = policy.preferred
        for instance in self.instances:
            key, family = instance.id, instance.family
            target = policy_target(instance, self.rules, policy)
            model = target.get("model") if target else None
            quota = quota_for(instance, model, self.now, self.rules.quota_max_age_minutes)
            activity = self.state.activity(key, self.now)
            blocked = None
            if (
                not self.rules.allows(key, family, policy.prompt)
                or (policy.lock and policy.lock.family != family)
                or key in exclude
                or (only is not None and family not in only)
            ):
                blocked = "filtered"
            elif instance.problem:
                blocked = "provider unavailable"
            elif activity.cooldown_seconds:
                blocked = "cooldown"
            elif quota.exhausted:
                blocked = "quota exhausted"
            elif not target:
                blocked = "model or reasoning unavailable"

            row = Status(
                providerInstanceId=key,
                family=family,
                driver=instance.driver,
                **quota.model_dump(),
                cooldown_seconds=activity.cooldown_seconds,
                recent_dispatch_count=activity.recent_dispatch_count,
                active_reservations=activity.active_reservations,
                score=round(quota.weighted_score(self.rules.weights, activity.pressure), 6),
                below_reserve=quota.is_below_reserve(self.rules.reserve_floor_pct),
                blocked_reason=blocked,
            )
            rows.append(row)
            if blocked or target is None:
                continue
            # Reservations beat score so a parallel burst uses distinct healthy instances.
            order = self.state.order
            priority = (
                preferred.index(family) if family in preferred else len(preferred),
                activity.active_reservations,
                -row.score,
                -order.index(key) if key in order else -len(order),
                key,
            )
            bucket = reserve if row.below_reserve else healthy
            candidate = Candidate(
                providerInstanceId=key,
                family=family,
                model=model,
                thought_level=next(iter(target.get("options", {}).values()), None),
                target=target,
                score=row.score,
                score_breakdown=quota.breakdown(self.rules.weights, activity.pressure),
                reason=_reason(row, target, preferred),
            )
            bucket.append((priority, candidate))
        # The floor is relaxed only if there are no other eligible routes.
        ranked = healthy or reserve
        ranked.sort(key=lambda item: item[0])
        return rows, [candidate for _, candidate in ranked]

    def route(
        self,
        complexity: Complexity,
        task_tags: Sequence[str],
        only_families: list[str] | None,
        exclude_instances: Sequence[str],
        prompt_override: PromptOverride | None,
    ) -> Pick:
        only = None if only_families is None else {family_name(f) for f in only_families}
        policy = self.rules.resolve(complexity, task_tags, prompt_override)
        rows, candidates = self.evaluate(policy, only, exclude_instances)
        if not candidates:
            waits = [delay for row in rows if (delay := row.retry_delay()) is not None]
            reason = (
                f"Earliest known retry after cooldown or quota reset in {min(waits)}s."
                if waits
                else (
                    "Check provider access, executor locks, supported models and reasoning options."
                )
            )
            raise RouterError(f"No eligible T3 instance. {reason}")
        best = candidates[0]
        return Pick(
            **best.model_dump(), complexity=policy.level, fallback_candidates=candidates[1:]
        )


@dataclass
class Router:
    paths: Paths
    clock: Callable[[], float] = time.time

    def _ranking(self) -> _Ranking:
        instances = discover(self.paths)
        rules = self.get_rules()
        now = self.clock()
        return _Ranking(instances, rules, State.load(self.paths.router, now), now)

    def catalog(self) -> list[CatalogEntry]:
        return [
            CatalogEntry(instance_id=i.id, family=i.family, models=model_catalog(i))
            for i in discover(self.paths)
        ]

    def get_quota_status(self) -> QuotaStatus:
        """Show all enabled instances, medium-profile quota, and picks without reserving."""
        ranking = self._ranking()
        picks: dict[Complexity, Candidate | None] = {}
        rows = []
        for level in LEVELS:
            statuses, candidates = ranking.evaluate(ranking.rules.resolve(level))
            if level == "medium":
                rows = statuses
            picks[level] = candidates[0] if candidates else None
        return QuotaStatus(instances=rows, top_picks=picks)

    def pick_best_route(
        self,
        complexity: Complexity,
        task_tags: Sequence[str] = (),
        only_families: list[str] | None = None,
        exclude_instances: Sequence[str] = (),
        prompt_override: PromptOverride | None = None,
        current_orchestrator: Orchestrator | None = None,
    ) -> Pick:
        """Reserve a route. Set prompt_override only for explicit user choices. Delegate with target verbatim."""
        with locked(self.paths.router):
            ranking = self._ranking()
            best = ranking.route(
                complexity, task_tags, only_families, exclude_instances, prompt_override
            )
            parent = ranking.rules.preferred_orchestrator
            current = current_orchestrator
            if (
                parent
                and current
                and (
                    current.family != parent.family
                    or parent.differs(current.instance_id, current.model, current.thought_level)
                )
            ):
                best.parent_warning = "Current parent differs from the preferred orchestrator. The thread stays on its current parent."
            ranking.state.append(
                Event(
                    instance_id=best.providerInstanceId,
                    at=ranking.now,
                    complexity=best.complexity,
                    model=best.model,
                    outcome="reserved",
                )
            )
            write_document(self.paths.router / "state.json", ranking.state)
            return best

    def preview_route(
        self,
        complexity: Complexity,
        task_tags: Sequence[str] = (),
        only_families: list[str] | None = None,
        exclude_instances: Sequence[str] = (),
        prompt_override: PromptOverride | None = None,
    ) -> Pick:
        return self._ranking().route(
            complexity, task_tags, only_families, exclude_instances, prompt_override
        )

    def clear_cooldown(self, instance_id: InstanceId) -> None:
        with locked(self.paths.router):
            state = State.load(self.paths.router, self.clock())
            if instance_id not in state.cooldowns:
                raise RouterError("No active cooldown for this instance. Refresh the pool.")
            del state.cooldowns[instance_id]
            write_document(self.paths.router / "state.json", state)

    def _report(
        self,
        instance_id: str,
        outcome: Outcome,
        seconds: int | None = None,
        model: str | None = None,
        complexity: Complexity | None = None,
    ) -> Activity:
        with locked(self.paths.router):
            now = self.clock()
            state = State.load(self.paths.router, now)
            if instance_id not in state.order and not any(
                i.id == instance_id for i in discover(self.paths)
            ):
                raise RouterError("Unknown provider instance. Check get_quota_status.")
            if seconds is None:
                seconds = self.get_rules().cooldown_minutes_on_limit * 60
            result = state.report(instance_id, now, outcome, seconds, model, complexity)
            write_document(self.paths.router / "state.json", state)
            return result

    def record_dispatch(
        self,
        instance_id: InstanceId,
        model: Name,
        complexity: Complexity,
        outcome: Outcome,
    ) -> Activity:
        """Record one child result, replacing its reservation. A rate limit starts cooldown."""
        return self._report(instance_id, outcome, model=model, complexity=complexity)

    def report_rate_limit(
        self,
        instance_id: InstanceId,
        reset_after_seconds: Annotated[int, Field(gt=0, le=31536000, strict=True)] | None = None,
    ) -> Activity:
        """Record a rate limit once, using the provider's reset delay or the rules default."""
        return self._report(instance_id, "rate_limited", reset_after_seconds)

    def get_rules(self) -> Rules:
        """Read active routing rules and defaults."""
        return read_rules(self.paths.router)

    def update_rules(self, patch: dict[str, object]) -> Rules:
        """Validate and persist a rules patch. Nested objects merge and arrays replace."""
        return update_rules(self.paths.router, patch)
