import asyncio
import builtins
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from conftest import NOW, cache, settings, window
from mcp import ClientSession
from mcp.client.stdio import stdio_client

from t3_router.cli import _status, main
from t3_router.dashboard import dashboard_html
from t3_router.discovery import Paths
from t3_router.router import Router
from t3_router.server import build_server, launch_parameters


def test_snapshot_escapes_data_and_has_no_active_content(paths):
    settings(paths, seat="claudeAgent", alt="codex")
    cache(
        paths,
        "seat",
        window("weekly", 90),
        models=[{"slug": "<script>alert(1)</script>"}],
        auth={"token": "private-fixture"},
        message="private-fixture",
    )
    router = Router(paths, NOW.timestamp)
    router.update_rules(
        {
            "locked_executors": {"high": {"family": "claude", "model": "<script>lock</script>"}},
            "handoff_threshold_pct": {"weekly": 8},
        }
    )
    router.report_rate_limit("alt", 32)
    html = dashboard_html(router.get_quota_status())
    assert "weekly at 8%" in html and "&lt;script&gt;lock&lt;/script&gt;" in html
    assert "90%" in html and "cooldown 32s" in html and "&lt;script&gt;" in html
    for forbidden in (
        "<script",
        "private-fixture",
        "http:",
        "https:",
        "src=",
        "fetch(",
        "127.0.0.1",
    ):
        assert forbidden not in html


def test_status_keeps_long_ids_and_timers_on_one_line(paths, monkeypatch, capsys):
    key = "codex-" + "a" * 36
    settings(paths, **{key: "codex", "second": "antigravity"})
    cache(paths, key, window("session", 78), driver="codex")
    cache(paths, "second", driver="antigravity", status="error")
    monkeypatch.setenv("COLUMNS", "120")
    _status(Router(paths, NOW.timestamp).get_quota_status())
    table = capsys.readouterr().out.partition("Top picks")[0].strip().splitlines()
    assert len(table) == 3 and max(map(len, table)) <= 120
    assert "5h (reset)" in table[0] and "Cooldown" in table[0]
    assert table[1].startswith(key) and "78% (2h00m)" in table[1] and table[1].endswith("eligible")
    assert "provider unavailable" in table[2]


def test_status_bars_fit_and_preserve_unknown_quotas(paths, monkeypatch, capsys):
    settings(paths, team="claudeAgent", other="codex")
    cache(paths, "team", window("session", 60), window("weekly", 100))
    status = Router(paths, NOW.timestamp).get_quota_status()
    monkeypatch.setenv("COLUMNS", "120")
    _status(status)
    wide = capsys.readouterr().out
    assert "[######....]  60%" in wide and "[##########] 100%" in wide
    assert "unknown" in wide and "[..........]" not in wide
    monkeypatch.setenv("COLUMNS", "80")
    _status(status)
    compact = capsys.readouterr().out
    assert "#" not in compact and "60% (2h00m)" in compact
    assert all(len(line) <= 80 for line in compact.splitlines())


def test_init_and_status(paths, capsys):
    settings(paths, team="claudeAgent")
    assert main(["init", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "Verified 11 MCP tools" in output
    config = json.loads(output[output.index("{") :])["mcpServers"]["t3-router"]
    assert Path(config["command"]).is_absolute()
    assert config["args"][-1] == "serve"
    assert config["env"]["T3_HOME"] == str(paths.t3.resolve())
    assert not paths.router.exists()
    assert main(["init"]) == 0
    assert (paths.router / "rules.json").exists()
    assert main(["status"]) == 0
    output = capsys.readouterr().out
    assert all(label in output for label in ("team", "unknown", "low", "medium", "high"))
    assert not (paths.router / "state.json").exists()
    assert main(["pick", "--complexity", "high", "--only-family", "other"]) == 1
    assert "No eligible" in capsys.readouterr().err


def test_list_prints_command_help_without_discovering_t3(monkeypatch, capsys):
    def unexpected_discovery():
        raise AssertionError("Listing help should not inspect T3 settings.")

    monkeypatch.setattr(Paths, "discover", unexpected_discovery)
    assert main(["list"]) == 0
    output = capsys.readouterr().out
    sections = {section.split()[1]: section for section in output.split("\n\nusage: ")[1:]}
    assert set(sections) == {
        "list",
        "init",
        "install",
        "uninstall-rules",
        "update",
        "status",
        "ui",
        "doctor",
        "pick",
        "serve",
    }
    assert "Verify MCP and register it in T3 Code" in sections["install"]
    assert all(
        flag in sections["install"] for flag in ("--dry-run", "--yes", "-y", "--no-rules-link")
    )
    assert all(flag in sections["ui"] for flag in ("--port", "--no-open"))
    assert "--complexity {low,medium,high}" in sections["pick"]
    assert "--thought-level" in sections["pick"]
    assert "--capabilities-stdin" in sections["doctor"]
    assert all("--help" in section for section in sections.values())


def test_parallel_cli_processes(paths):
    instances = {f"seat_{i}": "claudeAgent" for i in range(5)}
    settings(paths, **instances)
    command = [sys.executable, "-m", "t3_router", "pick", "--complexity", "high"]

    def pick():
        response = subprocess.run(command, check=True, capture_output=True, text=True, timeout=45)
        return json.loads(response.stdout)["providerInstanceId"]

    with ThreadPoolExecutor(5) as executor:
        jobs = [executor.submit(pick) for _ in instances]
    assert {job.result() for job in jobs} == set(instances)
    assert {row.active_reservations for row in Router(paths).get_quota_status().instances} == {1}


def test_fastmcp_skips_project_dotenv(paths, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("PRIVATE=fixture")
    original = builtins.open

    def guard(path, *args, **kwargs):
        assert Path(path).name != ".env"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guard)
    build_server(Router(paths))


def test_all_eleven_tools_through_stdio(paths):
    settings(paths, team="claudeAgent", alternate="codex")
    cache(
        paths,
        "team",
        auth={"token": "private-fixture"},
        models=[
            {
                "slug": "claude-opus-test",
                "capabilities": {
                    "optionDescriptors": [{"id": "effort", "options": [{"id": "high"}]}]
                },
            }
        ],
    )

    async def exercise():
        params = launch_parameters(Router(paths))
        async with (
            asyncio.timeout(60),
            stdio_client(params) as streams,
            ClientSession(*streams) as session,
        ):
            await session.initialize()
            listing = await session.list_tools()
            assert {tool.name for tool in listing.tools} == {
                "get_quota_status",
                "get_dashboard_html",
                "get_rules",
                "update_rules",
                "pick_best_route",
                "record_dispatch",
                "report_rate_limit",
                "check_run_health",
                "save_handoff",
                "read_handoff",
                "clear_handoff",
            }
            assert all(tool.outputSchema for tool in listing.tools)
            app = next(t for t in listing.tools if t.name == "get_dashboard_html")
            assert app.annotations.readOnlyHint
            uri = app.meta["ui"]["resourceUri"]
            resource = (await session.read_resource(uri)).contents[0]
            assert resource.mimeType == "text/html;profile=mcp-app"
            assert "Provider pool" in resource.text and "private-fixture" not in resource.text

            async def call(name, **arguments):
                result = await session.call_tool(name, arguments)
                assert "private-fixture" not in result.model_dump_json()
                assert not result.isError, result.content
                return result.structuredContent

            snapshot = await call("get_dashboard_html")
            assert "Provider pool" in snapshot["result"]
            assert not paths.router.exists()
            rules = await call("get_rules")
            assert rules["allowed_families"] == []
            await call("update_rules", patch={"allowed_families": ["claude"]})
            invalid = await session.call_tool(
                "update_rules", {"patch": {"weights": {"weekly": -2}}}
            )
            assert invalid.isError and "weights.weekly" in invalid.content[0].text
            status = await call("get_quota_status")
            assert len(status["instances"]) == 2
            pick = await call(
                "pick_best_route",
                complexity="high",
                task_tags=["architecture"],
                task_id="issue-27",
                prompt_override={"family": "claude"},
            )
            assert pick["target"] == {
                "providerInstanceId": "team",
                "model": "claude-opus-test",
                "options": {"effort": "high"},
            }
            health = await call("check_run_health", instance_id="team", task_id="issue-27")
            assert health["status"] == "ok"
            saved = await call(
                "save_handoff",
                task_id="issue-27",
                summary="Started",
                completed=["Found issue"],
                modified_files=["a.py"],
                next_steps=["Add test"],
                from_instance="team",
                test_status="pending",
            )
            assert saved["result"] == health["handoff_path"]
            assert "Add test" in (await call("read_handoff", task_id="issue-27"))["result"]
            assert (await call("clear_handoff", task_id="issue-27"))["result"] is True
            assert (await session.call_tool("clear_handoff", {"task_id": "../escape"})).isError
            report = await call(
                "record_dispatch",
                instance_id="team",
                complexity=pick["complexity"],
                model=pick["model"],
                outcome="ok",
                task_id="issue-27",
            )
            assert report["recent_dispatch_count"] == 1 and report["active_reservations"] == 0
            limited = await call("report_rate_limit", instance_id="team", reset_after_seconds=90)
            assert limited["cooldown_seconds"] == 90
            blocked = await session.call_tool("pick_best_route", {"complexity": "low"})
            assert blocked.isError and "cooldown" in blocked.content[0].text

    asyncio.run(exercise())
    assert "private-fixture" not in (paths.router / "state.json").read_text()
    assert "private-fixture" not in (paths.router / "rules.json").read_text()
