"""Verify the stdio launch and register just the router in T3 Code settings."""

import asyncio
import re

import msgspec

from . import RouterError
from .discovery import discover
from .instructions import GUIDE
from .links import plan_links
from .router import Router
from .rules import plan_rules
from .server import TOOLS, launch_parameters, mcp_config, verify_server
from .storage import Edit, apply_edits, locked, read_regular


def _verify(router: Router, *, fresh: bool = False) -> None:
    instances = [] if fresh else discover(router.paths)
    router.get_rules()
    asyncio.run(verify_server(launch_parameters(router)))
    print(
        f"Found {len(instances)} enabled T3 instances. Verified {len(TOOLS)} MCP tools over stdio."
    )


def initialize(router: Router, dry_run: bool) -> None:
    _verify(router)
    if not dry_run:
        router.update_rules({})
    print(f"Rules{' (dry run)' if dry_run else ''}  {router.paths.router / 'rules.json'}")
    print(f"Guide  {router.paths.router / GUIDE}")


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


def install(router: Router, dry_run: bool, yes: bool, *, link: bool = True) -> None:
    path = router.paths.settings
    try:
        original = read_regular(path)
        entry = mcp_config(router)["mcpServers"]["t3-router"]
        merged = _merge(original if original is not None else b"{}\n", entry)
        _, managed = plan_rules(router.paths.router, {})
        links = plan_links(router.paths.router, True) if link else []
        edits = [*managed, Edit(path, original, merged), *links]
        print(f"T3 settings  {path}")
        print(f"Guide  {router.paths.router / GUIDE}")
        if link and not links:
            print(
                "No existing global agent files. Create the desired agent Markdown file and rerun install to link it."
            )
        for edit in edits:
            action = (
                "Unchanged"
                if edit.original == edit.updated
                else ("Create" if edit.original is None else "Back up and update")
            )
            print(f"  {action}  {edit.path}")
        if dry_run:
            _verify(router, fresh=original is None)
            print("Dry run. No files written.")
            return
        if not yes:
            try:
                answer = input("Apply these t3-router installation changes? [y/N] ")
            except EOFError:
                raise RouterError(
                    "No confirmation received. Use --yes for unattended setup."
                ) from None
            if answer.strip().lower() not in {"y", "yes"}:
                print("Cancelled. No files written.")
                return

        _verify(router, fresh=original is None)
        with locked(router.paths.router):
            if router.paths.settings != path:
                raise RouterError(
                    "T3 settings changed during installation. Retry t3-router install."
                )
            for backup in apply_edits(edits):
                print(f"Backup  {backup}")
            print("Already registered." if merged == original else "Registered t3-router.")
    except OSError:
        raise RouterError(
            "Cannot install into T3 settings.json. Check permissions and free space."
        ) from None
    print("Start a new thread in T3 Code to load the server.")
