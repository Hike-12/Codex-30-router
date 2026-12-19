import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import NOW, cache, settings, window

from t3_router import RouterError
from t3_router.router import Router


@pytest.fixture
def router(paths):
    settings(paths, a="claudeAgent", b="claudeAgent", c="codex")
    return Router(paths, NOW.timestamp)


def test_health_unknown_stale_and_exact_thresholds(router, paths):
    assert router.check_run_health("a").status == "ok"
    assert router.check_run_health("missing").status == "stop"
    assert not paths.router.exists()
    cache(paths, "a", window("session", 5.01), window("weekly", 6))
    assert router.check_run_health("a").status == "ok"
    cache(paths, "a", window("session", 5, 1), window("weekly", 60))
    health = router.check_run_health("a", "t1")
    assert health.status == "wrap_up" and health.five_hour_remaining_pct == 5
    assert health.reset_at == (NOW + timedelta(hours=1)).isoformat()
    assert health.weekly_remaining_pct == 60
    assert health.suggested_fallback.providerInstanceId == "b"
    assert Path(health.handoff_path) == paths.router / "handoffs" / "t1.md"
    assert not paths.router.exists()
    router.update_rules({"handoff_threshold_pct": {"weekly": 8, "five_hour": 3}})
    cache(paths, "a", window("session", 4), window("weekly", 8, 10))
    result = router.check_run_health("a")
    assert result.status == "wrap_up" and "weekly" in result.reason
    assert result.reset_at == (NOW + timedelta(hours=10)).isoformat()
    assert result.handoff_path is None
    router.clock = lambda: NOW.timestamp() + 1900
    result = router.check_run_health("a")
    assert result.status == "ok" and result.weekly_remaining_pct is None
    assert not (paths.router / "state.json").exists()


def test_health_blocks_cooldowns_and_exhaustion_and_skips_unhealthy_fallbacks(router, paths):
    cache(paths, "a", window("session", 0, 1))
    cache(paths, "b", window("weekly", 3))
    router.report_rate_limit("a", 4000)
    result = router.check_run_health("a")
    assert result.status == "stop"
    assert result.reset_at == (NOW + timedelta(seconds=4000)).isoformat()
    assert result.suggested_fallback.providerInstanceId == "c"
    router.clear_cooldown("a")
    assert router.check_run_health("a").status == "stop"
    router.report_rate_limit("c", 45)
    assert router.check_run_health("a").suggested_fallback is None
    assert router.check_run_health("c").status == "stop"
    router.clock = lambda: NOW.timestamp() + 46
    assert router.check_run_health("c").status == "ok"


def test_named_run_monitors_its_model_after_reservation_expires(router, paths):
    cache(
        paths,
        "a",
        window("session", 80),
        models=[{"slug": "claude-sonnet"}, {"slug": "claude-opus"}],
    )
    router.pick_best_route("high", task_id="job1", only_families=["claude"])
    assert router.get_quota_status().instances[0].active_reservations == 1
    router.clock = lambda: NOW.timestamp() + 121
    cache(
        paths,
        "a",
        window("weekly", 4, id="seven_day_opus"),
        models=[{"slug": "claude-sonnet"}, {"slug": "claude-opus"}],
    )
    assert router.get_quota_status().instances[0].active_reservations == 0
    original = (paths.router / "state.json").read_bytes()
    result = router.check_run_health("a", "job1")
    assert result.status == "wrap_up" and result.suggested_fallback.providerInstanceId == "b"
    assert (paths.router / "state.json").read_bytes() == original
    with pytest.raises(RouterError, match="another instance"):
        router.check_run_health("b", "job1")
    router.record_dispatch("a", "claude-opus", "high", "ok", "job1")
    assert json.loads((paths.router / "state.json").read_bytes())["runs"] == {}


def save(router, key):
    return Path(
        router.save_handoff(
            key,
            "Started <a>",
            ["Docs fixed"],
            ["main_file.py"],
            ["Run pytest before commit"],
            "a",
            test_status="3 tests passed",
        )
    )


def test_save_read_and_clear_router_owned_markdown(router, paths):
    router.update_rules({"handoff_dir": "checkpoints"})
    path = save(router, "test-42")
    assert path == paths.router / "checkpoints" / "test-42.md"
    content = router.read_handoff("test-42")
    for part in [
        "## Done",
        "## Modified files",
        "main_file.py",
        "## Test status",
        "3 tests passed",
        "## Next steps",
        "Run pytest before commit",
        "&lt;a&gt;",
    ]:
        assert part in content
    assert router.clear_handoff("test-42")
    assert not path.exists() and not router.clear_handoff("test-42")
    with pytest.raises(RouterError, match="No handoff"):
        router.read_handoff("test-42")


@pytest.mark.parametrize(
    "key",
    [
        "",
        ".",
        "..",
        "../outside",
        "folder/task",
        r"..\windows",
        r"C:\escape",
        "a:b",
        "NUL",
        "CoM1",
        "user.md",
        "a" * 129,
    ],
)
def test_bad_id_is_rejected_for_every_operation(router, key):
    for action in (
        router.read_handoff,
        router.clear_handoff,
        lambda k: save(router, k),
        lambda k: router.check_run_health("a", k),
    ):
        with pytest.raises(RouterError):
            action(key)


def test_unrelated_and_linked_handoffs_remain_untouched(router, paths, tmp_path):
    folder = paths.router / "handoffs"
    folder.mkdir(parents=True)
    original = tmp_path / "private.md"
    original.write_text("unrelated fixture")
    (folder / "link.md").hardlink_to(original)
    (folder / "other.md").write_text("unrelated fixture")
    for key in ("link", "other"):
        for action in (router.read_handoff, router.clear_handoff, lambda k: save(router, k)):
            with pytest.raises(RouterError):
                action(key)
        assert (folder / f"{key}.md").read_text() == "unrelated fixture"


def test_linked_handoff_folder_is_never_followed(router, paths, tmp_path):
    outside = tmp_path / "sensitive"
    outside.mkdir()
    paths.router.mkdir()
    link = paths.router / "handoffs"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    for action in (router.read_handoff, router.clear_handoff, lambda k: save(router, k)):
        with pytest.raises(RouterError):
            action("t1")
    assert not list(outside.iterdir())


def test_health_without_task_id_follows_latest_reserved_model(router, paths):
    cache(
        paths,
        "a",
        window("session", 75),
        window("weekly", 4, id="seven_day_opus"),
        models=[{"slug": "claude-sonnet"}, {"slug": "claude-opus"}],
    )
    pick = router.pick_best_route("high", exclude_instances=["b", "c"])
    assert pick.model == "claude-opus"
    assert router.check_run_health("a").status == "wrap_up"


def test_parallel_units_require_distinct_ids_and_resume_once_finished(router, paths):
    cache(paths, "a", window("session", 90))
    cache(paths, "b", window("session", 80))
    cache(paths, "c", window("session", 70), driver="codex")
    router.pick_best_route("medium", task_id="part-1")
    with pytest.raises(RouterError, match="active reservation"):
        router.pick_best_route("medium", task_id="part-1")
    cache(paths, "a", window("weekly", 1))
    cache(paths, "b", window("weekly", 5))
    expected = router.check_run_health("a").suggested_fallback
    assert expected.providerInstanceId == "c"
    router.record_dispatch("a", "actual", "medium", "ok", task_id="part-1")
    resumed = router.pick_best_route(
        "medium", task_id="part-1", exclude_instances=["a"], resume=True
    )
    assert resumed.target == expected.target
