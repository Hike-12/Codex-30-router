"""Validate routing policy and apply partial updates without losing other preferences."""

from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, StringConstraints, ValidationError, model_validator

from .discovery import SLUG, family_name
from .storage import Document, invalid_document, locked, read_document, write_document

Complexity = Literal["low", "medium", "high"]
LEVELS: tuple[Complexity, ...] = ("low", "medium", "high")
InstanceId = Annotated[str, StringConstraints(pattern=f"^{SLUG.pattern}$")]
Family = Annotated[InstanceId, AfterValidator(family_name)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
Percent = Annotated[float, Field(ge=0, le=100)]
Weight = Annotated[float, Field(ge=0, le=1000)]


class Reserve(Document):
    five_hour: Percent = 10
    weekly: Percent = 5


class Weights(Document):
    five_hour: Weight = 0.6
    weekly: Weight = 0.3
    reset_urgency: Weight = 0.1
    recent_dispatch_penalty: Weight = 8


class Profile(Document):
    model: Name = "auto"
    thought_level: Name | None = None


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
    weights: Weights = Field(default_factory=Weights)
    cooldown_minutes_on_limit: int = Field(default=30, ge=1, le=525600)
    quota_max_age_minutes: int = Field(default=30, ge=1, le=10080)
    complexity_profiles: Profiles = Field(default_factory=Profiles)
    custom_rules: list[CustomRule] = Field(default_factory=list)

    def allows(self, instance_id: str, family: str) -> bool:
        return (
            family not in self.denied_families
            and instance_id not in self.denied_instances
            and (not self.allowed_families or family in self.allowed_families)
            and (not self.allowed_instances or instance_id in self.allowed_instances)
        )

    def match(self, level: Complexity, task_tags: Sequence[str]) -> tuple[Complexity, list[str]]:
        tags = {tag.strip().casefold() for tag in task_tags}
        for rule in self.custom_rules:
            if rule.matches(tags):
                return rule.complexity or level, rule.preferred_families
        return level, []


def _merge(current: dict[str, object], patch: dict[str, object]) -> None:
    for key, value in patch.items():
        previous = current.get(key)
        if isinstance(previous, dict) and isinstance(value, dict):
            _merge(previous, value)
        else:
            current[key] = value


def read_rules(directory: Path) -> Rules:
    return read_document(directory / "rules.json", Rules)


def update_rules(directory: Path, patch: dict[str, object]) -> Rules:
    path = directory / "rules.json"
    with locked(directory):
        rules = read_rules(directory)
        if path.exists() and not patch:
            return rules
        merged = rules.model_dump()
        _merge(merged, patch)
        try:
            updated = Rules.model_validate(merged)
        except ValidationError as exc:
            raise invalid_document(path.name, exc) from None
        write_document(path, updated)
        return updated
