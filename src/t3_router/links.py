"""Manage only fenced pointers in existing global agent instruction files."""

from codecs import BOM_UTF8
from pathlib import Path

from . import RouterError
from .instructions import GUIDE, render
from .rules import plan_rules, read_rules
from .storage import Document, Edit, apply_edits, locked, read_regular

START = b"<!-- t3-router:start -->"
END = b"<!-- t3-router:end -->"
AGENTS = (".claude/CLAUDE.md", ".codex/AGENTS.md", ".gemini/GEMINI.md")


class LinkStatus(Document):
    guide: str
    current: bool
    files: dict[str, str]


def guide_path(directory: Path) -> str:
    if directory == Path.home().resolve() / ".t3-router":
        return f"~/.t3-router/{GUIDE}"
    path = (directory / GUIDE).as_posix()
    if any(c in path for c in "\r\n\x60<>"):
        raise RouterError("Use a simple T3_ROUTER_HOME path for agent instructions.")
    return path


def _edit(raw: bytes, target: str, enabled: bool) -> bytes:
    try:
        raw.decode("utf-8")
    except UnicodeError:
        raise RouterError("Agent instructions must use UTF-8.") from None
    if b"\x00" in raw:
        raise RouterError("Expected a UTF-8 Markdown agent file.")
    bom = BOM_UTF8 if raw.startswith(BOM_UTF8) else b""
    data = raw.removeprefix(bom)
    nl = b"\r\n" if b"\r\n" in data else b"\n"
    pointer = nl.join(
        (b"When T3 Code routing tools are available, read and follow", f"`{target}`.".encode())
    )
    block = nl.join((START, pointer, END))
    if START not in data and END not in data:
        if not enabled:
            return raw
        # Encode whether we had to supply the final newline, so unlink is reversible.
        if data and not data.endswith(b"\n"):
            return raw + nl + block
        return raw + block + nl

    before, _, tail = data.partition(START)
    _, _, after = tail.partition(END)
    if (
        data.count(START) != 1
        or data.count(END) != 1
        or END not in tail
        or (before and not before.endswith(b"\n"))
        or (after and not after.startswith((b"\n", b"\r\n")))
    ):
        raise RouterError("Ambiguous t3-router markers. Repair the fenced block before retrying.")
    if enabled:
        return bom + before + block + after
    if after:
        after = after.removeprefix(b"\r\n" if after.startswith(b"\r\n") else b"\n")
    else:
        before = before.removesuffix(nl)
    return bom + before + after


def plan_links(directory: Path, enabled: bool) -> list[Edit]:
    target = guide_path(directory)
    edits = []
    for name in AGENTS:
        path = Path.home().resolve() / name
        data = read_regular(path, 4 * 1024 * 1024)
        if data is None:
            continue
        try:
            updated = _edit(data, target, enabled)
        except RouterError as exc:
            raise RouterError(f"Cannot edit ~/{name}. {exc}") from None
        edits.append(Edit(path, data, updated))
    return edits


def link_status(directory: Path) -> LinkStatus:
    target = guide_path(directory)
    guide = read_regular(directory / GUIDE)
    states = {}
    for name in AGENTS:
        try:
            data = read_regular(Path.home().resolve() / name, 4 * 1024 * 1024)
            if data is None:
                state = "missing"
            elif data == _edit(data, target, True):
                state = "linked"
            else:
                state = "stale" if START in data else "unlinked"
        except RouterError:
            state = "unsafe"
        states[f"~/{name}"] = state
    return LinkStatus(guide=target, current=guide == render(read_rules(directory)), files=states)


def set_links(directory: Path, enabled: bool) -> list[Path]:
    with locked(directory):
        edits = plan_links(directory, enabled)
        if enabled:
            _, managed = plan_rules(directory, {})
            edits = managed + edits
        return apply_edits(edits)
