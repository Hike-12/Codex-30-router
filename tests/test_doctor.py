import io
import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import NOW, cache, settings, window

from t3_router.cli import main
from t3_router.doctor import doctor
from t3_router.router import Router


def test_broken_home_still_reports_detected_paths(paths, capsys):
    assert main(["doctor"]) == 1
    report = capsys.readouterr().out
    assert "Python " in report and str(paths.t3.resolve()) in report
    assert "set T3_HOME" in report and not paths.router.exists()


def test_doctor_identifies_unhealthy_providers_without_leaking_details(paths, capsys):
    settings(paths, a="codex", b="claudeAgent", c="opencode", d="other")
    cache(paths, "a", driver="codex", installed=False, message="private-fixture")
    cache(paths, "b", auth={"status": "unauthenticated", "email": "private-fixture"})
    cache(paths, "c", driver="opencode", status="error", message="private-fixture")
    assert main(["doctor"]) == 1
    output = capsys.readouterr().out
    assert "Live check skipped" in output and "3 errors" in output
    assert "not installed" in output and "signed out" in output and "driver unavailable" in output
    assert "missing or invalid cache" in output and "private-fixture" not in output
    assert not paths.router.exists()


def test_doctor_respects_freshness_rules_and_leaves_reservations_alone(paths, capsys):
    settings(paths, seat="claudeAgent")
    data = json.loads(paths.settings.read_text())
    data["mcpServers"] = {"t3-router": {"command": "t3-router", "args": ["serve"]}}
    paths.settings.write_text(json.dumps(data))
    cache(paths, "seat", window("weekly", 80))
    router = Router(paths, NOW.timestamp)
    router.update_rules({"quota_max_age_minutes": 10})
    router.pick_best_route("low")
    state = paths.router / "state.json"
    original = state.read_bytes()
    assert doctor(router) == 0
    assert "0 errors, 0 warnings" in capsys.readouterr().out
    router.clock = lambda: (NOW + timedelta(minutes=11)).timestamp()
    assert doctor(router) == 0
    assert "stale quota (11m old)" in capsys.readouterr().out
    assert original == state.read_bytes()


def test_install_diagnostics_skip_disabled_cache_and_private_settings(paths, capsys):
    config = {"driver": "other", "config": {"stateDir": "private-fixture"}}
    settings(paths, first=config, second=config, off=dict(config, enabled=False))
    data = json.loads(paths.settings.read_text())
    data["sourceControlHosts"] = {"token": "private-fixture"}
    data["mcpServers"] = {"other": {"env": {"KEY": "private-fixture"}}}
    paths.settings.write_text(json.dumps(data))
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Python " in out and "T3_HOME" in out and "t3-router init" in out
    assert "off  disabled" in out and "first, second  possible shared limit" in out
    assert "mcpServers.t3-router missing" in out and "private-fixture" not in out


def test_shared_profiles_use_only_public_directory_hints(paths, monkeypatch, capsys):
    private = paths.t3 / "private-fixture"
    private.mkdir()
    (private / "auth.json").write_text("private-fixture")
    hint = {"name": "ANTIGRAVITY_DATA_DIR", "value": str(private)}
    settings(
        paths,
        alpha={"driver": "antigravity", "enabled": True, "config": {"homePath": str(private)}},
        beta={
            "driver": "antigravity",
            "enabled": True,
            "environment": [
                {"name": "UNRELATED", "value": "private-fixture"},
                {**hint, "value": str(private / "child" / "..")},
            ],
        },
        gamma={
            "driver": "antigravity",
            "enabled": True,
            "environment": [dict(hint, sensitive=True)],
        },
        delta={"driver": "antigravity", "enabled": True, "environment": [dict(hint, secret={})]},
        off={"driver": "antigravity", "enabled": False, "environment": [hint]},
        other={"driver": "claudeAgent", "config": {"homePath": str(private)}},
    )
    original = Path.open

    def guard(path, *args, **kwargs):
        assert path == paths.settings
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    assert main(["doctor"]) == 0
    output = capsys.readouterr().out
    assert "alpha, beta  possible shared limit" in output
    assert output.count("possible shared limit") == 1
    assert "private-fixture" not in output and not paths.router.exists()


def _provider(key, **extra):
    return {"providerInstanceId": key, "driverKind": "codex", "canRunChildTask": True, **extra}


def test_capabilities_detect_project_and_target_mismatches(paths, monkeypatch, capsys):
    settings(
        paths,
        **dict.fromkeys(["absent", "blocked", "driver", "model", "shortlist", "option"], "codex"),
    )
    model = {
        "slug": "current",
        "capabilities": {"optionDescriptors": [{"id": "effort", "options": [{"id": "high"}]}]},
    }
    for key in ("model", "shortlist", "option"):
        cache(paths, key, driver="codex", models=[model])
    providers = [
        _provider("blocked", canRunChildTask=False, constraints=["private-fixture"]),
        _provider("driver", driverKind="claudeAgent"),
        _provider("model", models=[{"id": "old"}]),
        _provider("shortlist", models=[{"id": "old"}], omittedModels=12),
        _provider(
            "option", models=[{"id": "current", "options": [{"id": "effort", "values": ["low"]}]}]
        ),
        _provider("newSeat"),
        _provider("disabled", canRunChildTask=False),
    ]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"providers": providers})))
    assert main(["doctor", "--capabilities-stdin"]) == 1
    output = capsys.readouterr().out
    assert "absent  missing from orchestrator_capabilities" in output
    assert "blocked  T3 cannot launch" in output and "driver mismatch" in output
    assert (
        "model absent from T3 catalog" in output and "high reasoning option unsupported" in output
    )
    assert "newSeat  runnable in T3 but missing locally" in output
    assert "ERROR  shortlist" not in output and "disabled" not in output
    assert "private-fixture" not in output and not paths.router.exists()


@pytest.mark.parametrize("payload", ["bad-private-fixture", "{}", '{"providers":[{}]}'])
def test_bad_capabilities_are_rejected_without_echoing_input(paths, monkeypatch, capsys, payload):
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    assert main(["doctor", "--capabilities-stdin"]) == 1
    error = capsys.readouterr().err
    assert "orchestrator_capabilities" in error and "private-fixture" not in error
