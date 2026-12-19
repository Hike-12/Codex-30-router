"""Validate routing policy and apply partial updates without losing other preferences."""

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, StringConstraints, ValidationError, model_validator

from . import RouterError
from .discovery import SLUG, family_name
from .instructions import GUIDE, render
from .storage import (
    Document,
    Edit,
    apply_edits,
    invalid_document,
    locked,
    read_document,
    read_regular,
)

Complexity = Literal["low", "medium", "high"]
LEVELS: tuple[Complexity, ...] = ("low", "medium", "high")
InstanceId = Annotated[str, StringConstraints(pattern=f"^{SLUG.pattern}$")]
Family = Annotated[InstanceId, AfterValidator(family_name)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
Percent = Annotated[float, Field(ge=0, le=100)]
Weight = Annotated[float, Field(ge=0, le=1000)]
LockKey = Literal["global", "low", "medium", "high"]


def _portable_name(value: str) -> str:
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9]", value, re.IGNORECASE):
        raise ValueError("use a portable name, not a Windows device name")
    return value


TaskId = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"),
    AfterValidator(_portable_name),
]


class Reserve(Document):
    five_hour: Percent = 10
    weekly: Percent = 5


class Threshold(Document):
    five_hour: Percent = 5
    weekly: Percent = 5


class Weights(Document):
    five_hour: Weight = 0.6
    weekly: Weight = 0.3
    reset_urgency: Weight = 0.1
    recent_dispatch_penalty: Weight = 8


class Profile(Document):
    model: Name = "auto"
    thought_level: Name | None = None


class Orchestrator(Profile):
    family: Family
    instance_id: InstanceId

    def differs(self, instance_id: str, model: str | None, thought: str | None) -> bool:
        return (
            self.instance_id != instance_id
            or (self.model != "auto" and model not in (None, "auto", self.model))
            or (self.thought_level is not None and thought not in (None, self.thought_level))
        )


class Executor(Profile):
    family: Family


class PromptOverride(Document):
    """Only set fields the user explicitly requested for this task."""

    family: Family | None = None
    instance_id: InstanceId | None = None
    model: Name | None = None
    thought_level: Name | None = None
    complexity: Complexity | None = None


def profiles(level: Complexity) -> dict[str, Profile]:
    return {
        family: Profile(thought_level=level)
        for family in ("claude", "codex", "antigravity", "opencode")
    }


class Profiles(Document):
    low: dict[Family, Profile] = Field(default_factory=lambda: profiles("low"))
    medium: dict[Family, Profile] = Field(default_factory=lambda: profiles("medium"))
    high: dict[Family, Profile] = Field(default_factory=lambda: profiles("high"))

    def for_task(self, level: Complexity, family: str) -> Profile:
        choices = {"low": self.low, "medium": self.medium, "high": self.high}
        return choices[level].get(family, Profile(thought_level=level))


class CustomRule(Document):
    tags: list[Name] = Field(default_factory=list)
    keywords: list[Name] = Field(default_factory=list)
    complexity: Complexity | None = None
    preferred_families: list[Family] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_rule(self) -> Self:
        if not self.tags and not self.keywords:
            raise ValueError("provide tags or keywords to match")
        if not self.complexity and not self.preferred_families:
            raise ValueError("set complexity or preferred_families")
        return self

    def matches(self, tags: set[str]) -> bool:
        return any(tag.casefold() in tags for tag in self.tags) or any(
            word.casefold() in tag for word in self.keywords for tag in tags
        )


class Rules(Document):
    allowed_families: list[Family] = Field(default_factory=list)
    denied_families: list[Family] = Field(default_factory=list)
    allowed_instances: list[InstanceId] = Field(default_factory=list)
    denied_instances: list[InstanceId] = Field(default_factory=list)
    reserve_floor_pct: Reserve = Field(default_factory=Reserve)
    handoff_threshold_pct: Threshold = Field(default_factory=Threshold)
    handoff_dir: TaskId = "handoffs"
    preferred_orchestrator: Orchestrator | None = None
    locked_executors: dict[LockKey, Executor | None] = Field(default_factory=dict)
    prompt_override_note: Literal[
        "user prompt override > custom tag rules > locked executor > complexity defaults > quota score"
    ] = "user prompt override > custom tag rules > locked executor > complexity defaults > quota score"
    weights: Weights = Field(default_factory=Weights)
    cooldown_minutes_on_limit: int = Field(default=30, ge=1, le=525600)
    quota_max_age_minutes: int = Field(default=30, ge=1, le=10080)
    complexity_profiles: Profiles = Field(default_factory=Profiles)
    custom_rules: list[CustomRule] = Field(default_factory=list)

    def allows(self, instance_id: str, family: str, override: PromptOverride | None = None) -> bool:
        if override and override.family and override.family != family:
            return False
        if override and override.instance_id:
            return override.instance_id == instance_id
        return (
            instance_id not in self.denied_instances
            and (not self.allowed_instances or instance_id in self.allowed_instances)
            and (
                bool(override and (override.family or override.model not in (None, "auto")))
                or (
                    family not in self.denied_families
                    and (not self.allowed_families or family in self.allowed_families)
                )
            )
        )

    def resolve(
        self,
        level: Complexity,
        task_tags: Sequence[str] = (),
        override: PromptOverride | None = None,
    ) -> "Policy":
        prompt = PromptOverride.model_validate(override) if override else PromptOverride()
        tags = {tag.strip().casefold() for tag in task_tags}
        rule = next((rule for rule in self.custom_rules if rule.matches(tags)), None)
        level = prompt.complexity or (rule.complexity if rule else None) or level
        preferred = rule.preferred_families if rule else []
        lock = self.locked_executors.get(level) or self.locked_executors.get("global")
        if prompt.instance_id or prompt.family or prompt.model:
            preferred = []
        if lock and (
            preferred
            or prompt.instance_id
            or prompt.model
            or (prompt.family and prompt.family != lock.family)
        ):
            lock = None
        return Policy(level=level, preferred=preferred, lock=lock, prompt=prompt)


class Policy(Document):
    level: Complexity
    preferred: list[str]
    lock: Executor | None
    prompt: PromptOverride

    def profile(self, rules: Rules, family: str) -> Profile:
        base = rules.complexity_profiles.for_task(self.level, family)
        if self.lock and self.lock.family == family:
            base = self.lock
        return Profile(
            model=self.prompt.model or base.model,
            thought_level=self.prompt.thought_level or base.thought_level,
        )

    @property
    def exact_thought(self) -> bool:
        return bool(self.prompt.thought_level or (self.lock and self.lock.thought_level))


def _merge(current: dict[str, object], patch: dict[str, object]) -> None:
    for key, value in patch.items():
        previous = current.get(key)
        if isinstance(previous, dict) and isinstance(value, dict):
            _merge(previous, value)
        else:
            current[key] = value


def read_rules(directory: Path) -> Rules:
    return read_document(directory / "rules.json", Rules)


def plan_rules(directory: Path, patch: dict[str, object]) -> tuple[Rules, list[Edit]]:
    path = directory / "rules.json"
    original = read_regular(path)
    try:
        rules = Rules.model_validate_json(original) if original is not None else Rules()
        merged = rules.model_dump()
        _merge(merged, patch)
        updated = Rules.model_validate(merged)
    except ValidationError as exc:
        raise invalid_document(path.name, exc) from None
    content = (
        original
        if original is not None and rules == updated
        else updated.model_dump_json(indent=2).encode() + b"\n"
    )
    guide = directory / GUIDE
    return updated, [
        Edit(path, original, content),
        Edit(guide, read_regular(guide), render(updated)),
    ]


def update_rules(directory: Path, patch: dict[str, object]) -> Rules:
    with locked(directory):
        updated, edits = plan_rules(directory, patch)
        apply_edits(edits)
        return updated


@contextmanager
def maintain_guide(directory: Path, *, interval: float = 3) -> Iterator[None]:
    """Also pick up manual JSON edits while a panel or stdio server is running."""
    stop = Event()
    last: tuple[int, int, int] | None = None

    def refresh() -> None:
        nonlocal last
        try:
            info = (directory / "rules.json").lstat()
            stamp = (info.st_mtime_ns, info.st_size, info.st_ino)
            if stamp == last:
                return
            guide = read_regular(directory / GUIDE)
            if guide is not None and guide != render(read_rules(directory)):
                update_rules(directory, {})
            last = stamp
        except (RouterError, OSError):
            # An editor may be mid-write. Keep the last valid guide and let doctor report it.
            return

    def watch() -> None:
        while not stop.wait(interval):
            refresh()

    refresh()
    worker = Thread(target=watch, daemon=True, name="t3-router-guide")
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()
