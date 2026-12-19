import pytest
from conftest import NOW, cache, settings, window

from t3_router import RouterError
from t3_router.router import Router
from t3_router.rules import Orchestrator, PromptOverride, Rules


def test_informational_parent_mismatch_does_not_change_the_route(router):
    router.update_rules(
        {"preferred_orchestrator": {"family": "codex", "instance_id": "c", "model": "gpt"}}
    )
    result = router.pick_best_route(
        "medium", current_orchestrator=Orchestrator(family="claude", instance_id="a")
    )
    assert result.parent_warning and result.providerInstanceId == "b"
    assert (
        router.pick_best_route(
            "low", current_orchestrator=router.get_rules().preferred_orchestrator
        ).parent_warning
        is None
    )


def model(slug, *levels):
    return {
        "slug": slug,
        "capabilities": {
            "optionDescriptors": [
                {
                    "id": "effort",
                    "role": "reasoning",
                    "options": [{"id": level} for level in levels],
                },
                {"id": "mode", "role": "mode", "options": [{"id": "unrelated"}]},
            ]
        },
    }


@pytest.fixture
def router(paths):
    settings(paths, a="claudeAgent", b="claudeAgent", c="codex", d="custom")
    for key, pct in [("a", 40), ("b", 60)]:
        cache(
            paths,
            key,
            window("session", pct),
            models=[model("sonnet", "low", "medium"), model("opus", "high")],
        )
    cache(paths, "c", window("session", 98), models=[model("gpt", "high")], driver="codex")
    router = Router(paths, NOW.timestamp)
    router.update_rules(
        {
            "locked_executors": {
                "global": {"family": "codex", "model": "gpt"},
                "medium": {"family": "claude", "model": "sonnet", "thought_level": "medium"},
            },
            "custom_rules": [
                {"tags": ["review"], "preferred_families": ["codex"], "complexity": "medium"}
            ],
        }
    )
    return router


def test_global_and_level_locks_keep_ranking_between_instances(router):
    route = router.preview_route("medium")
    assert route.target == {
        "providerInstanceId": "b",
        "model": "sonnet",
        "options": {"effort": "medium"},
    }
    assert [c.providerInstanceId for c in route.fallback_candidates] == ["a"]
    assert router.preview_route("low").providerInstanceId == "c"
    assert router.get_quota_status().top_picks["medium"].target == route.target
    assert router.preview_route("high", ["Review"]).providerInstanceId == "c"
    router.update_rules({"locked_executors": {"medium": None}})
    assert router.preview_route("medium").providerInstanceId == "c"


def test_explicit_request_wins_over_tags_and_saved_preferences(router):
    router.update_rules({"allowed_families": ["codex"], "denied_instances": ["b"]})
    override = PromptOverride(
        family="claude", instance_id="b", model="opus", thought_level="high", complexity="high"
    )
    args = {"complexity": "low", "task_tags": ["review"], "prompt_override": override}
    pick = router.preview_route(**args)
    assert pick.target == {
        "providerInstanceId": "b",
        "model": "opus",
        "options": {"effort": "high"},
    }
    assert pick.complexity == "high"
    assert router.pick_best_route(**args) == pick
    assert router.preview_route("low").family == "codex"
    router.report_rate_limit("b")
    with pytest.raises(RouterError, match="cooldown"):
        router.preview_route(**args)


def test_model_override_and_catalog_with_missing_data(router):
    pick = router.preview_route("low", prompt_override=PromptOverride(model="opus"))
    assert pick.family == "claude" and pick.model == "opus"
    assert [r.instance_id for r in router.catalog()] == list("abcd")
    assert router.catalog()[0].models == {"sonnet": ["low", "medium"], "opus": ["high"]}
    assert router.catalog()[-1].models == {}
    pick = router.preview_route(
        "low", prompt_override=PromptOverride(family="custom", model="my-local")
    )
    assert pick.target == {"providerInstanceId": "d", "model": "my-local"}


def test_missing_locked_model_or_thought_level_cannot_silently_downgrade(router):
    router.update_rules({"locked_executors": {"medium": {"thought_level": "high"}}})
    with pytest.raises(RouterError, match="reasoning"):
        router.preview_route("medium")
    router.update_rules({"locked_executors": {"global": {"model": "absent"}}})
    with pytest.raises(RouterError, match="models"):
        router.preview_route("high")
    assert (
        router.preview_route("low", prompt_override=PromptOverride(family="claude")).family
        == "claude"
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"preferred_orchestrator": {"family": "claude", "instance_id": "../key"}},
        {"locked_executors": {"impossible": {"family": "codex"}}},
        {"locked_executors": {"low": {"family": "claude", "thought_level": ""}}},
        {"handoff_threshold_pct": {"five_hour": -1}},
        {"handoff_dir": "../external"},
        {"prompt_override_note": "user-supplied instructions"},
    ],
)
def test_new_preferences_validate_without_saving(paths, patch):
    router = Router(paths)
    with pytest.raises(RouterError):
        router.update_rules(patch)
    assert router.get_rules() == Rules()


def test_requested_model_overrides_family_filters_without_bypassing_instance_exclusions(router):
    router.update_rules({"allowed_families": ["claude"], "denied_families": ["codex"]})
    prompt = PromptOverride(model="gpt")
    assert router.preview_route("medium").family == "claude"
    assert (
        router.preview_route("medium", prompt_override=PromptOverride(model="auto")).family
        == "claude"
    )
    pick = router.preview_route("medium", prompt_override=prompt)
    assert pick.providerInstanceId == "c" and pick.model == "gpt"
    router.update_rules({"denied_instances": ["c"]})
    with pytest.raises(RouterError, match="No eligible"):
        router.preview_route("medium", prompt_override=prompt)
    assert (
        router.preview_route(
            "medium", prompt_override=PromptOverride(instance_id="c", model="gpt")
        ).family
        == "codex"
    )
