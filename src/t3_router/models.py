"""Resolve profile preferences to native T3 target fields from a cached catalog."""

from typing import NotRequired

from typing_extensions import TypedDict

from .discovery import Instance, Model
from .rules import Complexity, Profile


class Target(TypedDict):
    providerInstanceId: str
    model: NotRequired[str]
    options: NotRequired[dict[str, str]]


def _automatic(instance: Instance, level: Complexity) -> Model | None:
    # Hints select among advertised slugs. The provider owns version numbers and order.
    hints: dict[str, dict[str, tuple[str, ...]]] = {
        "claude": {"low": ("haiku",), "medium": ("sonnet",), "high": ("opus",)},
        "codex": {"low": ("-luna", "-mini", "-nano"), "medium": ("-sol",)},
        "antigravity": {"low": ("flash",), "high": ("pro",)},
    }
    for hint in hints.get(instance.family, {}).get(level, ()):
        for model in instance.models:
            if hint in model.slug.lower():
                return model
    if not instance.models:
        return None
    return next((m for m in instance.models if m.is_default), instance.models[0])


def _reasoning(model: Model, level: str) -> dict[str, str]:
    if model.capabilities is None:
        return {}
    for descriptor in model.capabilities.option_descriptors:
        if descriptor.role == "mode":
            continue
        if descriptor.role != "reasoning" and descriptor.id not in {
            "reasoningEffort",
            "effort",
            "variant",
            "thought_level",
            "thinkingLevel",
        }:
            continue
        for choice in descriptor.options:
            if choice.id.casefold() == level.casefold():
                return {descriptor.id: choice.id}
    return {}


def select_target(instance: Instance, level: Complexity, profile: Profile) -> Target | None:
    if profile.model == "auto":
        model = _automatic(instance, level)
    elif instance.models:
        model = next(
            (m for m in instance.models if profile.model == m.slug or profile.model in m.aliases),
            None,
        )
        if model is None:
            return None
    else:
        model = Model(profile.model)

    target: Target = {"providerInstanceId": instance.id}
    if model:
        target["model"] = model.slug
        if profile.thought_level:
            options = _reasoning(model, profile.thought_level)
            if options:
                target["options"] = options
    return target
