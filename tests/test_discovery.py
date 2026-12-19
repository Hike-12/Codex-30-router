import sys
from collections import Counter
from pathlib import Path

import pytest
from conftest import cache, settings, window

from t3_router import RouterError
from t3_router.discovery import Paths, discover


def test_mixed_instances_are_refreshed_on_every_read(paths):
    entries = {
        f"{driver}_{i}": driver
        for driver, n in (("claudeAgent", 5), ("codex", 2), ("opencode", 2), ("antigravity", 2))
        for i in range(n)
    }
    settings(paths, **entries)
    assert Counter(i.family for i in discover(paths)) == {
        "claude": 5,
        "codex": 2,
        "opencode": 2,
        "antigravity": 2,
    }
    entries["claudeAgent_2"] = {"driver": "claudeAgent", "enabled": False}
    entries["codex_1"] = {"driver": "codex", "enabled": True, "config": {"enabled": False}}
    settings(paths, **entries, custom="futureDriver", extra={"driver": "claudeAgent"})
    ids = {i.id for i in discover(paths)}
    assert ids == (set(entries) - {"claudeAgent_2", "codex_1"}) | {"custom", "extra"}


def test_metadata_projection_and_independent_window_validation(paths, monkeypatch):
    sentinel = "private-fixture-must-stay-opaque"
    settings(
        paths,
        work={
            "driver": "claudeAgent",
            "environment": [{"name": "PRIVATE", "value": sentinel}],
            "config": {"homePath": str(paths.t3 / "secrets")},
        },
    )
    (paths.t3 / "secrets").mkdir()
    (paths.t3 / "secrets" / "auth.json").write_text(sentinel)
    (paths.t3 / "caches" / "other.json").write_text(sentinel)
    snapshot = cache(
        paths,
        "work",
        window("session", 60),
        {"kind": "weekly", "usedPercent": "oops"},
        auth={"token": sentinel},
        message=sentinel,
        models=[{"slug": "example"}],
    )
    original = Path.open
    opened = []

    def track(path, *args, **kwargs):
        opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    (instance,) = discover(paths)
    assert opened == [paths.settings, snapshot]
    assert sentinel not in repr(instance)
    assert instance.models[0].slug == "example"
    assert [w.used_percent for w in instance.windows] == [40]


def test_disabled_builtin_and_unrelated_caches_are_ignored(paths):
    settings(paths, codex={"driver": "codex", "enabled": False}, custom="other")
    cache(paths, "codex", driver="codex")
    cache(paths, "claudeAgent")
    cache(paths, "orphan")
    cache(paths, "custom", window("weekly", 90), driver="wrong")
    entries = discover(paths)
    assert [i.id for i in entries] == ["claudeAgent", "custom"]
    assert not entries[1].windows


def test_stale_snapshots_cannot_reenable_opt_in_or_invalid_instances(paths, monkeypatch):
    settings(
        paths,
        codex={"driver": "codex", "enabled": "broken"},
        old={"driver": "opencode"},
        active={"driver": "antigravity", "config": {"enabled": True}},
        private={"driver": "claudeAgent", "usageAccess": "denied"},
    )
    stale = cache(paths, "old", driver="opencode")
    invalid = cache(paths, "codex", driver="codex")
    cache(paths, "private", window("weekly", 75), models=[{"slug": "model"}])
    original = Path.open

    def guard(path, *args, **kwargs):
        assert path not in (stale, invalid)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    active, private = discover(paths)
    assert (active.id, private.id) == ("active", "private")
    assert not private.windows and private.models[0].slug == "model"


def test_bad_input_cannot_redirect_cache_reads(paths):
    settings(paths, **{"../secrets/auth": "codex", "safe": "claudeAgent"})
    cache(paths, "safe", window("session", 70), instanceId="wrong")
    (instance,) = discover(paths)
    assert instance.id == "safe" and not instance.windows
    paths.settings.write_text('{"providerInstances": {"work": ' + '"broken')
    with pytest.raises(RouterError, match="T3_HOME"):
        discover(paths)


def test_linked_files_and_credential_filenames_are_never_opened(paths, monkeypatch):
    settings(paths, work="codex", credentials="codex", tokens="codex")
    private = paths.t3 / "private-fixture"
    private.write_text("unrelated fixture")
    (paths.t3 / "caches" / "work.json").hardlink_to(private)
    for name in ("credentials", "tokens"):
        cache(paths, name, driver="codex")
    original = Path.open

    def guard(path, *args, **kwargs):
        assert path == paths.settings
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    instances = discover(paths)
    assert len(instances) == 3 and all(not i.windows for i in instances)


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_home_app_support_and_override(tmp_path, monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("T3_HOME", raising=False)
    monkeypatch.delenv("T3CODE_HOME", raising=False)
    appdata = tmp_path / "Roaming"
    monkeypatch.setenv("APPDATA", str(appdata))
    support = appdata if platform == "win32" else tmp_path / "Library" / "Application Support"
    for root in (support / "T3 Code", tmp_path / ".t3"):
        (root / "userdata").mkdir(parents=True)
        (root / "userdata" / "settings.json").write_text("{}")
        assert Paths.discover().t3 == root.resolve()
    monkeypatch.setenv("T3_HOME", str(tmp_path / "custom T3"))
    assert Paths.discover().t3 == (tmp_path / "custom T3").resolve()
