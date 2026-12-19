import json
import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from t3_router.cli import main
from t3_router.router import Router
from t3_router.server import mcp_config


@pytest.fixture(autouse=True)
def verify(monkeypatch):
    check = AsyncMock()
    monkeypatch.setattr("t3_router.install.verify_server", check)
    return check


def test_fresh_and_dry_run(paths, verify, capsys):
    paths.settings.parent.rmdir()
    assert main(["install", "--dry-run"]) == 0
    assert not paths.router.exists() and not paths.settings.parent.exists()
    assert main(["install", "--yes"]) == 0
    assert verify.await_count == 2
    assert (paths.router / "rules.json").exists()
    assert json.loads(paths.settings.read_bytes()) == mcp_config(Router(paths.discover()))
    assert not list(paths.settings.parent.glob("*.bak-*"))
    assert "new thread" in capsys.readouterr().out


def test_merge_keeps_private_values_and_exact_backup(paths, capsys):
    private = rb'"sourceControlHosts" : { "x": {"token":"secret-fixture\u00ef"} }'
    other = b'"other":{"command":"demo","env":{"X":"secret-fixture"}}'
    original = (
        b'{\r\n  "nested":{"mcpServers":{}}, "big":0.1234567890123456789,\r\n  '
        + private
        + b',\r\n  "mcpServers": {'
        + other
        + b', "t3-router":{"command":"old"}}\r\n}\r\n'
    )
    paths.settings.write_bytes(original)
    paths.router.mkdir()
    rules = paths.router / "rules.json"
    rules.write_bytes(b'{"allowed_families":["claude"]}')
    assert main(["install", "--dry-run", "--yes"]) == 0
    assert paths.settings.read_bytes() == original
    assert not list(paths.settings.parent.glob("*.bak-*"))
    assert main(["install", "--yes"]) == 0
    merged = paths.settings.read_bytes()
    expected = json.loads(original)
    expected["mcpServers"].update(mcp_config(Router(paths.discover()))["mcpServers"])
    assert json.loads(merged) == expected
    assert private in merged and other in merged and b"0.1234567890123456789" in merged
    assert rules.read_bytes() == b'{"allowed_families":["claude"]}'
    assert main(["install", "--yes"]) == 0
    (backup,) = paths.settings.parent.glob("*.bak-*")
    assert re.fullmatch(r"settings\.json\.bak-\d{8}T\d{6}\.\d{6}Z", backup.name)
    assert backup.read_bytes() == original
    result = capsys.readouterr()
    assert "secret-fixture" not in result.out + result.err


@pytest.mark.parametrize(
    "original",
    [
        b"",
        b'{"secret-fixture":',
        b"[]",
        b'{"mcpServers":null}',
        b'{"mcpServers":[]}',
        b'{"x":1,"x":2}',
        b'{"mcpServers":{"a":1,"a":2}}',
        b'{"x":"\xff"}',
    ],
)
def test_refuse_invalid_settings(paths, original, capsys):
    paths.settings.write_bytes(original)
    assert main(["install", "--yes"]) == 1
    assert paths.settings.read_bytes() == original
    assert not paths.router.exists()
    assert not list(paths.settings.parent.glob("*.bak-*"))
    output = capsys.readouterr()
    assert "Invalid settings.json" in output.err
    assert "secret-fixture" not in output.out + output.err


def test_prompt_and_concurrent_edit(paths, monkeypatch, capsys):
    paths.settings.write_bytes(b"{}")
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert main(["install"]) == 0
    assert not paths.router.exists()
    assert paths.settings.read_bytes() == b"{}"

    def edit(_):
        paths.settings.write_bytes(b'{"new":1}')
        return "yes"

    monkeypatch.setattr("builtins.input", edit)
    assert main(["install"]) == 1
    assert "changed" in capsys.readouterr().err
    assert paths.settings.read_bytes() == b'{"new":1}'


def test_backup_exists_before_failed_atomic_replace(paths, monkeypatch):
    original = b'{"theme":"dark"}'
    paths.settings.write_bytes(original)
    paths.router.mkdir()
    (paths.router / "rules.json").write_bytes(b"{}")
    replace = Path.replace

    def fail(self, destination):
        if destination.name != "settings.json":
            return replace(self, destination)
        assert destination == paths.settings.resolve()
        (backup,) = paths.settings.parent.glob("*.bak-*")
        assert backup.read_bytes() == original
        raise PermissionError

    monkeypatch.setattr(Path, "replace", fail)
    assert main(["install", "--yes"]) == 1
    assert paths.settings.read_bytes() == original
    assert not list(paths.settings.parent.glob(".router-*"))
    assert not (paths.router / "T3_ROUTER_RULES.md").exists()
