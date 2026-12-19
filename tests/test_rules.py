from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from t3_router import RouterError
from t3_router.rules import Rules, read_rules, update_rules


def test_partial_patch_round_trip_and_unchanged_init(paths):
    directory = paths.router
    assert read_rules(directory) == Rules()
    assert not directory.exists()
    updated = update_rules(
        directory,
        {
            "allowed_families": ["ClaudeAgent"],
            "denied_instances": ["work_2"],
            "complexity_profiles": {"high": {"claude": {"model": "example-1"}}},
            "weights": {"five_hour": 0.75},
        },
    )
    assert read_rules(directory) == updated
    assert updated.allows("work", "claude")
    assert not updated.allows("work_2", "claude")
    assert not updated.allows("other", "codex")
    assert updated.complexity_profiles.high["claude"].thought_level == "high"
    assert updated.weights.weekly == 0.3
    assert update_rules(directory, {}) == updated


@pytest.mark.parametrize(
    "patch, field",
    [
        ({"weights": {"five_hour": -2}}, "weights.five_hour"),
        ({"cooldown_minutes_on_limit": False}, "cooldown_minutes_on_limit"),
        ({"reserve_floor_pct": {"weekly": 101}}, "reserve_floor_pct.weekly"),
        ({"allowed_families": "claude"}, "allowed_families"),
        ({"allowed_instances": ["../secret"]}, "allowed_instances"),
        ({"complexity_profiles": {"high": {"claude": {"model": ""}}}}, "model"),
        ({"custom_rules": [{"tags": ["x"]}]}, "custom_rules"),
        ({"unknown": "ignored-private-fixture"}, "unknown"),
    ],
)
def test_invalid_patch_does_not_overwrite_previous_rules(paths, patch, field):
    saved = update_rules(paths.router, {"allowed_families": ["claude"]})
    with pytest.raises(RouterError) as error:
        update_rules(paths.router, patch)
    assert field in str(error.value)
    assert "ignored-private-fixture" not in str(error.value)
    assert read_rules(paths.router) == saved


def test_concurrent_patches_keep_both_updates(paths):
    with ThreadPoolExecutor(2) as pool:
        list(
            pool.map(
                lambda p: update_rules(paths.router, p),
                [
                    {"weights": {"five_hour": 2}},
                    {"weights": {"weekly": 3}},
                ],
            )
        )
    rules = read_rules(paths.router)
    assert (rules.weights.five_hour, rules.weights.weekly) == (2, 3)


def test_failed_replace_leaves_complete_previous_rules(paths, monkeypatch):
    previous = update_rules(paths.router, {"denied_instances": ["work"]})

    def fail_replace(self, target):
        raise PermissionError

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(RouterError, match="permissions"):
        update_rules(paths.router, {"denied_instances": []})
    assert read_rules(paths.router) == previous
    assert not list(paths.router.glob(".router-*"))


def test_transient_windows_sharing_violation_keeps_the_update(paths, monkeypatch):
    old = update_rules(paths.router, {"allowed_families": ["codex"]})
    replace = Path.replace
    attempts = []

    def busy_once(source, target):
        if target.name != "rules.json":
            return replace(source, target)
        attempts.append(source)
        if len(attempts) == 1:
            assert read_rules(paths.router) == old
            busy = PermissionError()
            busy.winerror = 32
            raise busy
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", busy_once)
    updated = update_rules(paths.router, {"weights": {"weekly": 0.75}})
    assert len(attempts) == 2
    assert read_rules(paths.router) == updated
    assert updated.weights.weekly == 0.75 and updated.allowed_families == ["codex"]
