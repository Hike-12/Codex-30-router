from datetime import timedelta

import pytest
from conftest import NOW, cache, settings, window

from t3_router.discovery import discover
from t3_router.models import select_target
from t3_router.quota import quota_for
from t3_router.rules import Profile, Weights


def quota(paths, model="claude-sonnet"):
    (instance,) = discover(paths)
    return quota_for(instance, model, NOW.timestamp(), 30)


def test_weighted_headroom_reset_and_penalty(paths):
    settings(paths, a="claudeAgent")
    cache(paths, "a", window("session", 60, 1), window("weekly", 80, 84))
    available = quota(paths)
    assert available.five_hour.reset_after_seconds == 3600
    assert available.weekly.reset_after_seconds == 302400
    # 36 short + 24 weekly + 4.4 urgency - 8 for one recent dispatch.
    assert available.weighted_score(Weights(), 1) == pytest.approx(56.4)
    assert available.weighted_score(Weights(reset_urgency=0), 0) == pytest.approx(60)


def test_unknown_stale_and_malformed_snapshots(paths):
    settings(paths, a="claudeAgent")
    assert quota(paths).five_hour.remaining_pct is None
    path = cache(
        paths,
        "a",
        usageLimits={
            "checkedAt": (NOW - timedelta(minutes=31)).isoformat(),
            "windows": [window("weekly", 75)],
        },
    )
    assert quota(paths).stale
    assert quota(paths).weekly.remaining_pct is None
    path.write_text('{"usageLimits":')
    assert quota(paths).weekly.remaining_pct is None
    cache(paths, "a", window("session", 50, -1), window("weekly", 52))
    assert quota(paths).five_hour.remaining_pct is None
    assert quota(paths).weekly.remaining_pct == 52
    cache(paths, "a", window("session", 20, windowDurationMins=60), window("weekly", -5))
    assert quota(paths).five_hour.remaining_pct is None
    assert quota(paths).weekly.remaining_pct is None


def test_shared_and_model_scoped_limits(paths):
    settings(paths, a="claudeAgent")
    cache(
        paths,
        "a",
        window("weekly", 80, id="seven_day"),
        window("weekly", 0, id="seven_day_opus"),
        window("weekly", 50, modelIds=["claude-sonnet"]),
        window("monthly", 0, id="monthly_spend"),
    )
    assert quota(paths, "claude-opus").exhausted
    sonnet = quota(paths, "claude-sonnet")
    assert sonnet.weekly.remaining_pct == 50
    assert not sonnet.exhausted
    assert quota(paths, "claude-haiku").weekly.remaining_pct == 80
    settings(paths, a="antigravity")
    cache(
        paths,
        "a",
        window("session", 45, id="gemini-5h"),
        window("session", 0, id="3p-5h"),
        driver="antigravity",
    )
    assert quota(paths, "gemini-pro").five_hour.remaining_pct == 45
    assert quota(paths, "gpt-example").exhausted


@pytest.mark.parametrize(
    "driver, option",
    [
        ("claudeAgent", "effort"),
        ("codex", "reasoningEffort"),
        ("opencode", "variant"),
        ("antigravity", "thought_level"),
        ("other", "customReasoning"),
    ],
)
def test_native_target_uses_advertised_options_only(paths, driver, option):
    settings(paths, work=driver)
    cache(
        paths,
        "work",
        driver=driver,
        models=[
            {
                "slug": "current-v3",
                "aliases": ["current"],
                "capabilities": {
                    "optionDescriptors": [
                        {"id": "mode", "role": "mode", "options": [{"id": "high"}]},
                        {"id": option, "role": "reasoning", "options": [{"id": "high"}]},
                    ]
                },
            }
        ],
    )
    (instance,) = discover(paths)
    selected = select_target(instance, "high", Profile(model="current", thought_level="high"))
    assert selected == {
        "providerInstanceId": "work",
        "model": "current-v3",
        "options": {option: "high"},
    }
    assert "options" not in select_target(instance, "low", Profile(thought_level="low"))
    assert select_target(instance, "high", Profile(model="missing")) is None
