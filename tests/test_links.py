import io
import json
import sys
from codecs import BOM_UTF8
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import settings

from t3_router import RouterError
from t3_router.cli import main
from t3_router.instructions import GUIDE
from t3_router.links import AGENTS, END, START, link_status, set_links
from t3_router.router import Router


@pytest.fixture
def agents(paths, monkeypatch):
    monkeypatch.setattr("t3_router.install.verify_server", AsyncMock())
    files = [Path.home() / name for name in AGENTS]
    for agent in files:
        agent.parent.mkdir()
    return files


@pytest.mark.parametrize(
    "raw",
    [b"", b"no trailing newline", b"with newline\n", b"one\n\n", BOM_UTF8 + b"private-fixture\r\n"],
)
def test_links_round_trip_unknown_agent_text_exactly(paths, agents, raw, capsys):
    agent = agents[0]
    agent.write_bytes(raw)
    assert main(["install", "--dry-run"]) == 0
    assert agent.read_bytes() == raw and not paths.router.exists()
    assert not list(agent.parent.glob("*.bak-*"))
    assert main(["install", "--yes"]) == 0
    linked = agent.read_bytes()
    assert linked.startswith(raw)
    assert linked.count(START) == linked.count(END) == 1
    assert (paths.router / GUIDE).as_posix().encode() in linked
    assert link_status(paths.router).current
    assert not agents[1].exists() and not agents[2].exists()
    assert main(["install", "--yes"]) == 0
    assert len(list(agent.parent.glob("*.bak-*"))) == 1
    assert main(["uninstall-rules"]) == 0
    assert main(["uninstall-rules"]) == 0
    assert agent.read_bytes() == raw
    assert {p.read_bytes() for p in agent.parent.glob("*.bak-*")} == {raw, linked}
    assert (paths.router / GUIDE).is_file() and paths.settings.exists()
    output = capsys.readouterr()
    assert "private-fixture" not in output.out + output.err


def test_opt_out_and_update_in_place_preserve_surrounding_text(paths, agents):
    raw = b"Before\r\n" + START + b"\r\nold pointer\r\n" + END + b"\r\nAfter\r\n"
    for agent in agents:
        agent.write_bytes(raw)
    assert main(["install", "--yes", "--no-rules-link"]) == 0
    assert all(a.read_bytes() == raw for a in agents)
    assert set(link_status(paths.router).files.values()) == {"stale"}
    assert main(["install", "--yes"]) == 0
    for agent in agents:
        content = agent.read_bytes()
        assert content.startswith(b"Before\r\n" + START + b"\r\n")
        assert content.endswith(END + b"\r\nAfter\r\n") and b"old pointer" not in content
    assert set(link_status(paths.router).files.values()) == {"linked"}
    assert main(["uninstall-rules"]) == 0
    assert all(a.read_bytes() == b"Before\r\nAfter\r\n" for a in agents)


@pytest.mark.parametrize(
    "invalid", [START, END, END + START, START + START + END, b"\xff", b"\x00"]
)
def test_broken_markers_and_non_markdown_abort_before_any_write(paths, agents, invalid):
    agents[0].write_bytes(b"good")
    agents[2].write_bytes(invalid)
    assert main(["install", "--yes"]) == 1
    assert agents[0].read_bytes() == b"good" and agents[2].read_bytes() == invalid
    assert not paths.router.exists() and not paths.settings.exists()


def test_managed_guide_updates_backups_and_repairs(paths, agents):
    router = Router(paths)
    router.update_rules({})
    guide = paths.router / GUIDE
    old = guide.read_bytes()
    router.update_rules(
        {
            "preferred_orchestrator": {
                "family": "codex",
                "instance_id": "desk",
                "model": "parent-lite",
            },
            "locked_executors": {
                "low": {"family": "claude", "model": "test", "thought_level": "low"}
            },
            "handoff_threshold_pct": {"weekly": 11},
        }
    )
    content = guide.read_text(encoding="utf-8")
    for phrase in (
        "desk",
        "parent-lite",
        "claude / test / low",
        "11% weekly",
        "pick_best_route",
        "prompt_override",
        "delegate_task",
        "save_handoff",
        "check_run_health",
        "trivial",
    ):
        assert phrase in content
    assert next(paths.router.glob(GUIDE + ".bak-*")).read_bytes() == old
    assert next(paths.router.glob("rules.json.bak-*")).exists()
    guide.write_bytes(b"out of date")
    assert main(["install", "--yes"]) == 0
    assert guide.read_text(encoding="utf-8") == content


def test_conflict_rolls_back_without_overwriting_user_file(paths, agents, monkeypatch):
    agents[0].write_text("mine")
    agents[1].write_text("mine")
    settings(paths, a="codex")
    before = paths.settings.read_bytes()
    replace = Path.replace

    def fail(source, target):
        if target == agents[1]:
            raise PermissionError
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", fail)
    assert main(["install", "--yes"]) == 1
    assert agents[0].read_text() == "mine"
    assert paths.settings.read_bytes() == before
    assert not (paths.router / GUIDE).exists()
    assert not (paths.router / "rules.json").exists()


def test_diagnostics_report_link_parent_and_lock_issues(paths, agents, capsys, monkeypatch):
    agents[1].write_bytes(b"private-fixture")
    settings(paths, a="codex")
    router = Router(paths)
    router.update_rules(
        {
            "preferred_orchestrator": {"family": "codex", "instance_id": "a", "model": "gpt"},
            "locked_executors": {"low": {"family": "other", "model": "test"}},
        }
    )
    data = {
        "inheritedProviderInstanceId": "b",
        "inheritedModel": "light",
        "providers": [{"providerInstanceId": "a", "driverKind": "codex", "canRunChildTask": True}],
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
    assert main(["doctor", "--capabilities-stdin"]) == 0
    output = capsys.readouterr().out
    assert "Running parent differs" in output and "low executor lock" in output
    assert "unlinked" in output and "private-fixture" not in output
    set_links(paths.router, True)
    assert main(["doctor"]) == 0
    assert "AGENTS.md  linked" in capsys.readouterr().out


def test_hard_link_is_rejected(paths, agents, tmp_path):
    private = tmp_path / "protected"
    private.write_bytes(b"private-fixture")
    agents[0].hardlink_to(private)
    with pytest.raises(RouterError):
        set_links(paths.router, True)
    assert private.read_bytes() == b"private-fixture"
