import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from t3_router.discovery import Paths

NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Paths:
    tmp_path = tmp_path.resolve()
    home = tmp_path / "Private Home"
    home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    paths = Paths(tmp_path / "T3 Home", tmp_path / "Router Home")
    paths.settings.parent.mkdir(parents=True)
    (paths.t3 / "caches").mkdir()
    monkeypatch.setenv("T3_HOME", str(paths.t3))
    monkeypatch.setenv("T3_ROUTER_HOME", str(paths.router))
    return paths


def settings(paths: Paths, **providers: str | dict) -> None:
    entries = {
        key: {"driver": entry, "enabled": True} if isinstance(entry, str) else entry
        for key, entry in providers.items()
    }
    paths.settings.write_text(json.dumps({"providerInstances": entries}), encoding="utf-8")


def window(kind: str, remaining: float, hours: float = 2, **extra: object) -> dict:
    return {
        "kind": kind,
        "usedPercent": 100 - remaining,
        "resetsAt": (NOW + timedelta(hours=hours)).isoformat(),
        **extra,
    }


def cache(
    paths: Paths, key: str, *windows: dict, driver: str = "claudeAgent", **fields: object
) -> Path:
    snapshot = {
        "driver": driver,
        "instanceId": key,
        "enabled": True,
        "usageLimits": {"checkedAt": NOW.isoformat(), "windows": windows},
        **fields,
    }
    path = paths.t3 / "caches" / f"{key}.json"
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    return path
