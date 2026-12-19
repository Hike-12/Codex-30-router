import json
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from t3_router import update
from t3_router.cli import main


def package(version="0.2.0", **origin):
    origin["url"] = "https://secret-fixture@example.invalid"
    return SimpleNamespace(version=version, read_text=lambda name: json.dumps(origin))


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(update.sys, "prefix", str(tmp_path))
    monkeypatch.setattr(update.shutil, "which", lambda name: f"/tools folder/{name}")
    distribution = Mock(return_value=package())
    monkeypatch.setattr(update.metadata, "distribution", distribution)
    run = Mock(return_value=subprocess.CompletedProcess([], 0, b"", b""))
    monkeypatch.setattr(update.subprocess, "run", run)
    return distribution, run


@pytest.mark.parametrize(
    "receipt,command",
    [
        ("uv-receipt.toml", ["/tools folder/uv", "tool", "upgrade", "t3-router"]),
        ("pipx_metadata.json", ["/tools folder/pipx", "upgrade", "t3-router"]),
    ],
)
def test_upgrade_with_active_manager(tmp_path, manager, capsys, receipt, command, monkeypatch):
    monkeypatch.setattr(update.sys, "platform", "darwin")
    (tmp_path / receipt).touch()
    distribution, run = manager
    distribution.side_effect = [
        package(vcs_info={"commit_id": "a" * 40}),
        package("0.3.0", vcs_info={"commit_id": "b" * 40}),
    ]
    assert main(["update"]) == 0
    run.assert_called_once_with(command, cwd=None, check=False, capture_output=True)
    output = capsys.readouterr()
    assert "Before  0.2.0 (aaaaaaaaaaaa)" in output.out
    assert "After   0.3.0 (bbbbbbbbbbbb)" in output.out
    assert "new thread" in output.out
    assert "secret-fixture" not in output.out + output.err


@pytest.mark.parametrize("code", [0, 1])
def test_uv_fixed_fallback(tmp_path, manager, capsys, code, monkeypatch):
    monkeypatch.setattr(update.sys, "platform", "darwin")
    (tmp_path / "uv-receipt.toml").touch()
    _, run = manager
    run.side_effect = [
        subprocess.CompletedProcess([], 1, b"", b"secret-fixture"),
        subprocess.CompletedProcess([], code, b"secret-fixture", b"secret-fixture"),
    ]
    assert main(["update"]) == code
    assert run.call_count == 2
    assert run.call_args.args[0] == [
        "/tools folder/uv",
        "tool",
        "install",
        "--force",
        "--reinstall",
        "--refresh",
        "git+https://github.com/Hike-12/Codex-30-router.git",
    ]
    output = capsys.readouterr()
    assert "secret-fixture" not in output.out + output.err
    if code:
        assert "Close T3 Code" in output.err


@pytest.mark.parametrize(
    "receipt, command",
    [
        ("uv-receipt.toml", f"uv tool install --force --reinstall --refresh {update.SOURCE}"),
        ("pipx_metadata.json", "pipx upgrade t3-router"),
    ],
)
def test_windows_prints_external_update_without_touching_running_tool(
    tmp_path, manager, capsys, receipt, command, monkeypatch
):
    monkeypatch.setattr(update.sys, "platform", "win32")
    (tmp_path / receipt).touch()
    distribution, run = manager
    assert main(["update"]) == 0
    run.assert_not_called()
    distribution.assert_called_once_with("t3-router")
    output = capsys.readouterr().out
    assert command in output
    assert "After" not in output


def test_no_change_does_not_report_update(tmp_path, manager, capsys, monkeypatch):
    monkeypatch.setattr(update.sys, "platform", "darwin")
    (tmp_path / "uv-receipt.toml").touch()
    assert main(["update"]) == 0
    output = capsys.readouterr().out
    assert "version and revision are unchanged" in output
    assert "new thread" not in output


def test_editable_never_pulls(tmp_path, manager, monkeypatch, capsys):
    (tmp_path / "uv-receipt.toml").touch()
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(update, "__file__", str(tmp_path / "src/t3_router/update.py"))
    distribution, run = manager
    distribution.return_value = package(dir_info={"editable": True})
    run.return_value = subprocess.CompletedProcess([], 0, b"cafebabe\n", b"")
    assert main(["update"]) == 0
    assert run.call_count == 2
    assert all(call.args[0][1:] == ["rev-parse", "HEAD"] for call in run.call_args_list)
    output = capsys.readouterr().out
    assert "Editable" in output and output.count("cafebabe") == 2


def test_unknown_installer_and_missing_executable(tmp_path, manager, monkeypatch, capsys):
    _, run = manager
    assert main(["update"]) == 1
    assert "Unmanaged" in capsys.readouterr().err
    (tmp_path / "pipx_metadata.json").touch()
    monkeypatch.setattr(update.shutil, "which", lambda _: None)
    assert main(["update"]) == 1
    assert "Cannot find pipx" in capsys.readouterr().err
    run.assert_not_called()
