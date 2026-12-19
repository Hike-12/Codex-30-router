"""Verify the stdio launch and register just the router in T3 Code settings."""

import asyncio
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path

import msgspec

from . import RouterError
from .discovery import discover
from .router import Router
from .server import TOOLS, launch_parameters, mcp_config, verify_server
from .storage import locked, write_bytes


def initialize(router: Router, dry_run: bool, *, fresh: bool = False) -> None:
    instances = [] if fresh else discover(router.paths)
    router.get_rules()
    asyncio.run(verify_server(launch_parameters(router)))
    if not dry_run:
        router.update_rules({})
    print(
        f"Found {len(instances)} enabled T3 instances. Verified {len(TOOLS)} MCP tools over stdio."
    )
    print(f"Rules{' (dry run)' if dry_run else ''}  {router.paths.router / 'rules.json'}")


def _read(path: Path) -> bytes | None:
    if path.resolve() != path.absolute():
        raise RouterError("Refusing to install through a linked settings path.")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 32 * 1024 * 1024:
        raise RouterError("Expected a regular settings.json file up to 32 MiB.")
    return path.read_bytes()


# msgspec validates the object and gives us exact lengths for opaque values.
# Walk only member names so unrelated settings keep their original bytes.
_MEMBER = re.compile(rb'\s*,?\s*("(?:[^"\\]|\\.)*")\s*:\s*')


def _put(data: bytes, key: str, value: bytes) -> bytes:
    members = msgspec.json.decode(data, type=dict[str, msgspec.Raw])
    pos = data.index(b"{") + 1
    span = None
    for name, raw in members.items():
        match = _MEMBER.match(data, pos)
        if not match or msgspec.json.decode(match[1]) != name:
            raise ValueError
        pos = match.end() + len(raw)
        if memoryview(data)[match.end() : pos] != memoryview(raw):
            raise ValueError
        if name == key:
            span = (match.end(), pos)
    if data[pos:].strip() != b"}":
        raise ValueError  # Duplicate keys would make the edit ambiguous.
    if span:
        start, end = span
        return data[:start] + value + data[end:]
    separator = b", " if members else b""
    return data[:pos] + separator + msgspec.json.encode(key) + b": " + value + data[pos:]


def _merge(data: bytes, registration: object) -> bytes:
    try:
        data.decode("utf-8", errors="strict")
        root = msgspec.json.decode(data, type=dict[str, msgspec.Raw])
        servers = bytes(root["mcpServers"]) if "mcpServers" in root else b"{}"
        servers = _put(servers, "t3-router", msgspec.json.encode(registration))
        merged = _put(data, "mcpServers", servers)
        msgspec.json.decode(merged, type=dict[str, msgspec.Raw])
        return merged
    except (ValueError, msgspec.DecodeError, RecursionError):
        raise RouterError(
            "Invalid settings.json. Fix malformed JSON, duplicate keys or a non-object "
            "mcpServers before installing. No settings were changed."
        ) from None


def _backup(path: Path, original: bytes) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(original)
        file.flush()
        os.fsync(file.fileno())
    return backup


def install(router: Router, dry_run: bool, yes: bool) -> None:
    path = router.paths.settings
    try:
        original = _read(path)
        entry = mcp_config(router)["mcpServers"]["t3-router"]
        merged = _merge(original if original is not None else b"{}\n", entry)
        print(f"T3 settings  {path}")
        if dry_run:
            initialize(router, True, fresh=original is None)
            print("Dry run. No files written.")
            if merged != original:
                print(
                    "Would register t3-router"
                    + (" after making a backup." if original is not None else ".")
                )
            else:
                print("Already registered.")
            return
        if not yes:
            try:
                answer = input("Initialize rules and register t3-router in T3 Code? [y/N] ")
            except EOFError:
                raise RouterError(
                    "No confirmation received. Use --yes for unattended setup."
                ) from None
            if answer.strip().lower() not in {"y", "yes"}:
                print("Cancelled. No files written.")
                return

        initialize(router, False, fresh=original is None)
        with locked(router.paths.router):
            if router.paths.settings != path or _read(path) != original:
                raise RouterError(
                    "T3 settings changed during installation. Retry t3-router install."
                )
            if merged == original:
                print("Already registered.")
            else:
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if original is not None:
                    print(f"Backup  {_backup(path, original)}")
                write_bytes(path, merged)
                print("Registered t3-router.")
    except OSError:
        raise RouterError(
            "Cannot install into T3 settings.json. Check permissions and free space."
        ) from None
    print("Start a new thread in T3 Code to load the server.")
