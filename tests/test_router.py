import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import NOW, cache, settings, window

from t3_router import RouterError
from t3_router.router import Router


@pytest.fixture
def router(paths):
    return Router(paths, NOW.timestamp)


def test_best_rolling_window_and_weekly_pressure(router, paths):
    settings(paths, a="claudeAgent", b="claudeAgent")
    cache(paths, "a", window("session", 40), window("weekly", 80))
    cache(paths, "b", window("session", 60), window("weekly", 80))
    status = router.get_quota_status()
    assert status.top_picks["low"].providerInstanceId == "b"
    assert not paths.router.exists()
    cache(paths, "b", window("session", 60), window("weekly", 10))
    assert router.get_quota_status().top_picks["medium"].providerInstanceId == "a"
    router.update_rules({"weights": {"weekly": 0, "reset_urgency": 0}})
    choice = router.pick_best_route("high")
    assert choice.providerInstanceId == "b"
    assert choice.score == pytest.approx(36)
    assert [c.providerInstanceId for c in choice.fallback_candidates] == ["a"]


def test_earlier_reset_wins_with_equal_headroom(router, paths):
    settings(paths, a="claudeAgent", b="claudeAgent")
    cache(paths, "a", window("session", 60, 4))
    cache(paths, "b", window("session", 60, 1))
    assert router.pick_best_route("medium").providerInstanceId == "b"


def test_preview_matches_dispatch_and_does_not_reserve(router, paths):
    settings(paths, a="claudeAgent", b="claudeAgent", c="codex")
    cache(paths, "a", window("session", 70), window("weekly", 60))
    assert router.preview_route("medium").providerInstanceId == "a"
    assert not paths.router.exists()
    router.update_rules({"custom_rules": [{"tags": ["audit"], "complexity": "high"}]})
    router.record_dispatch("a", "example", "medium", "ok")
    state = paths.router / "state.json"
    before = state.read_bytes()
    choice = router.preview_route("low", ["audit"], ["claude"])
    assert choice.complexity == "high"
    assert sum(choice.score_breakdown.values()) == pytest.approx(choice.score)
    assert choice.score_breakdown["recent_dispatch_penalty"] == -8
    assert [p.providerInstanceId for p in choice.fallback_candidates] == ["b"]
    assert state.read_bytes() == before
    assert router.pick_best_route("low", ["audit"], ["claude"]) == choice


@pytest.mark.parametrize(
    "flags",
    [
        {"availability": "unavailable"},
        {"installed": False},
        {"enabled": False},
        {"auth": {"status": "unauthenticated", "email": "private-fixture"}},
    ],
)
def test_unavailable_providers_are_visible_but_cannot_win(router, paths, flags):
    settings(paths, a="claudeAgent", b="codex")
    cache(paths, "a", window("session", 100), **flags)
    status = router.get_quota_status()
    assert status.instances[0].blocked_reason == "provider unavailable"
    assert "private-fixture" not in status.model_dump_json()
    assert router.pick_best_route("low").providerInstanceId == "b"


def test_floors_relax_only_for_available_nonempty_instances(router, paths):
    settings(paths, a="claudeAgent", b="claudeAgent", c="claudeAgent", d="claudeAgent")
    cache(paths, "a", window("session", 99), window("weekly", 4))
    cache(paths, "b", window("session", 20), window("weekly", 5))
    cache(paths, "c", window("session", 0), window("weekly", 100))
    cache(paths, "d", window("session", 100), status="error")
    choice = router.pick_best_route("high")
    assert choice.providerInstanceId == "b" and not choice.fallback_candidates
    router.report_rate_limit("b", 120)
    fallback = router.pick_best_route("high")
    assert fallback.providerInstanceId == "a" and "below reserve" in fallback.reason
    router.report_rate_limit("a", 60)
    with pytest.raises(RouterError, match="60s"):
        router.pick_best_route("high")


def test_preference_cannot_escape_family_or_instance_filters(router, paths):
    settings(paths, x="claudeAgent", y="claudeAgent", z="codex")
    router.update_rules(
        {
            "allowed_families": ["claude"],
            "allowed_instances": ["x", "y", "z"],
            "denied_instances": ["x"],
            "custom_rules": [
                {"tags": ["architecture"], "complexity": "high", "preferred_families": ["codex"]}
            ],
            "complexity_profiles": {"high": {"claude": {"model": "opus-test"}}},
        }
    )
    result = router.pick_best_route("low", task_tags=["Architecture"])
    assert result.complexity == "high"
    assert result.target == {"providerInstanceId": "y", "model": "opus-test"}
    assert not result.fallback_candidates
    with pytest.raises(RouterError, match="No eligible"):
        router.pick_best_route("low", only_families=["codex"])
    with pytest.raises(RouterError, match="No eligible"):
        router.pick_best_route("high", exclude_instances=["y"])
    assert len(router.get_quota_status().instances) == 3


def test_tag_preferences_choose_the_profile_before_selecting_the_model(router, paths):
    settings(paths, a="codex", b="claudeAgent")
    cache(
        paths,
        "b",
        models=[
            {"slug": "claude-opus-test", "isDefault": True},
            {"slug": "claude-haiku-test"},
        ],
    )
    router.update_rules(
        {
            "custom_rules": [
                {"keywords": ["quick-edit"], "complexity": "low", "preferred_families": ["claude"]},
                {"tags": ["quick-edit-css"], "complexity": "medium"},
            ]
        }
    )
    choice = router.pick_best_route("high", ["Quick-Edit-CSS"])
    assert (choice.family, choice.model, choice.complexity) == (
        "claude",
        "claude-haiku-test",
        "low",
    )
    assert choice.fallback_candidates[0].family == "codex"


def test_unknown_quota_rotates_even_after_history_expires(router, paths):
    settings(paths, a="claudeAgent", b="other", c="codex")
    for index, expected in enumerate("abca"):
        router.clock = lambda i=index: NOW.timestamp() + 3600 * i
        picked = router.pick_best_route("medium")
        assert picked.providerInstanceId == expected
        assert "unknown" in picked.reason


def test_report_replaces_reservation_and_pressure_decays(router, paths):
    settings(paths, a="claudeAgent", b="claudeAgent")
    choice = router.pick_best_route("medium")
    assert choice.providerInstanceId == "a"
    result = router.record_dispatch("a", "actual-model", "medium", "ok")
    assert result.active_reservations == 0
    assert result.recent_dispatch_count == 1
    assert router.get_quota_status().instances[0].score == -8
    router.clock = lambda: NOW.timestamp() + 900
    status = router.get_quota_status()
    assert status.instances[0].score == -4
    assert status.top_picks["medium"].providerInstanceId == "b"
    router.clock = lambda: NOW.timestamp() + 1800
    assert router.get_quota_status().instances[0].score == 0


def test_explicit_and_default_cooldowns_survive_restarts(router, paths):
    settings(paths, a="claudeAgent", b="codex")
    router.update_rules({"cooldown_minutes_on_limit": 10})
    assert router.record_dispatch("a", "opus", "high", "rate_limited").cooldown_seconds == 600
    assert router.report_rate_limit("b", 15).cooldown_seconds == 15
    assert not router.get_quota_status().top_picks["low"]
    fresh = Router(paths, lambda: NOW.timestamp() + 15)
    assert fresh.pick_best_route("low").providerInstanceId == "b"
    assert fresh.record_dispatch("b", "model", "low", "error").cooldown_seconds == 0
    assert fresh.get_quota_status().instances[0].cooldown_seconds == 585


def test_retry_time_respects_all_limits_and_ignores_filtered_seats(router, paths):
    settings(paths, a="claudeAgent", b="claudeAgent", c="claudeAgent")
    cache(paths, "a", window("session", 0, 1), window("weekly", 0, 4))
    cache(paths, "b", window("session", 0, 2))
    cache(paths, "c", window("session", 0, 0.5))
    router.report_rate_limit("b", 3 * 3600)
    with pytest.raises(RouterError, match="10800s"):
        router.pick_best_route("high", exclude_instances=["c"])
    cache(paths, "b", window("session", 0, resetsAt=None))
    with pytest.raises(RouterError, match="14400s"):
        router.pick_best_route("high", exclude_instances=["c"])


def test_parallel_reservations_spread_before_reusing_an_instance(router, paths):
    ids = {f"team_{i}" for i in range(5)}
    settings(paths, **dict.fromkeys(ids, "claudeAgent"))
    for i, key in enumerate(sorted(ids)):
        cache(paths, key, window("session", 20 + i * 15))
    with ThreadPoolExecutor(5) as pool:
        picks = list(pool.map(router.pick_best_route, ["medium"] * 5))
    assert {p.providerInstanceId for p in picks} == ids
    assert all(r.active_reservations == 1 for r in router.get_quota_status().instances)
    assert len(json.loads((paths.router / "state.json").read_text())["events"]) == 5
    router.clock = lambda: NOW.timestamp() + 120
    assert all(r.active_reservations == 0 for r in router.get_quota_status().instances)


def test_abandoned_reservation_loses_all_pressure_after_restart(router, paths):
    settings(paths, a="claudeAgent", b="claudeAgent")
    cache(paths, "a", window("session", 60))
    cache(paths, "b", window("session", 40))
    assert router.pick_best_route("medium").providerInstanceId == "a"

    before = Router(paths, lambda: NOW.timestamp() + 119).get_quota_status()
    assert before.top_picks["medium"].providerInstanceId == "b"
    restarted = Router(paths, lambda: NOW.timestamp() + 120)
    after = restarted.get_quota_status()
    assert after.instances[0].active_reservations == after.instances[0].recent_dispatch_count == 0
    assert restarted.pick_best_route("medium").providerInstanceId == "a"
    assert len(json.loads((paths.router / "state.json").read_text())["events"]) == 1


def test_unknown_instance_and_broken_state_do_not_reset_cooldowns(router, paths):
    settings(paths, a="claudeAgent")
    with pytest.raises(RouterError, match="Unknown provider"):
        router.report_rate_limit("typo")
    state = paths.router / "state.json"
    state.write_text("{broken")
    with pytest.raises(RouterError, match="state.json"):
        router.pick_best_route("low")
    assert state.read_text() == "{broken"
