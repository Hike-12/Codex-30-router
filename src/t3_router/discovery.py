"""Read only T3's provider metadata and per-instance status snapshots."""

import mmap
import os
import re
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeVar

import msgspec

from . import RouterError

SLUG = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
# Mirror resolveProviderInstanceEnabled in T3's packages/contracts/src/settings.ts.
_OPT_IN_DRIVERS = {"antigravity", "opencode", "cursor", "fx", "kiro", "muse", "pi"}


def family_name(driver: str) -> str:
    name = driver.strip().lower()
    if name in {"claudeagent", "anthropic"}:
        return "claude"
    if name in {"gpt", "openai"}:
        return "codex"
    return name


@dataclass(frozen=True)
class Paths:
    t3: Path
    router: Path

    @property
    def settings(self) -> Path:
        return settings_path(self.t3)

    @classmethod
    def discover(cls) -> "Paths":
        home = Path.home()
        router = Path(os.environ.get("T3_ROUTER_HOME") or home / ".t3-router").expanduser()
        override = os.environ.get("T3_HOME") or os.environ.get("T3CODE_HOME")
        if override:
            return cls(Path(override).expanduser().resolve(), router.resolve())

        roots = [home / ".t3"]
        support = None
        if sys.platform == "win32" and os.environ.get("APPDATA"):
            support = Path(os.environ["APPDATA"])
        elif sys.platform == "darwin":
            support = home / "Library" / "Application Support"
        if support:
            roots.extend(support / name for name in ("T3 Code", "T3Code", "t3code", "t3", ".t3"))
        root = next((p for p in roots if settings_path(p).is_file()), roots[0])
        return cls(root.resolve(), router.resolve())


def settings_path(root: Path) -> Path:
    primary = root / "userdata" / "settings.json"
    direct = root / "settings.json"
    return direct if not primary.exists() and direct.is_file() else primary


# Only the public status flag is needed for sign-in. The decoder skips identity,
# environment, messages and all unrelated fields. Provider homes are never opened.
class _Settings(msgspec.Struct, rename="camel"):
    provider_instances: dict[str, msgspec.Raw] = {}


class _Registration(msgspec.Struct, rename="camel"):
    mcp_servers: dict[str, msgspec.Raw] = {}


class _Server(msgspec.Struct):
    enabled: bool = True
    command: str = ""


class _Config(msgspec.Struct):
    enabled: bool | None = None


def _clean_display_name(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = " ".join(value.split())
    return cleaned[:80] if cleaned else None


class _Entry(msgspec.Struct, rename="camel"):
    driver: str
    display_name: str | None = None
    enabled: bool | None = None
    config: _Config | None = None
    usage_access: str | None = None

    def is_enabled(self) -> bool:
        nested = self.config.enabled if self.config else None
        if self.enabled is False or nested is False:
            return False
        return self.enabled or nested or self.driver not in _OPT_IN_DRIVERS


class Choice(msgspec.Struct):
    id: str


class Option(msgspec.Struct):
    id: str
    role: str | None = None
    options: tuple[Choice, ...] = ()


class Capabilities(msgspec.Struct, rename="camel"):
    option_descriptors: tuple[Option, ...] = ()


class Model(msgspec.Struct, rename="camel"):
    slug: str
    is_default: bool = False
    aliases: tuple[str, ...] = ()
    capabilities: Capabilities | None = None


class Window(msgspec.Struct, rename="camel"):
    used_percent: float
    id: str = ""
    kind: str = ""
    resets_at: str | None = None
    window_duration_mins: int | None = None
    model_ids: tuple[str, ...] | None = None
    provider_ids: tuple[str, ...] | None = None


class _Unavailable(msgspec.Struct):
    pass


class _Limits(msgspec.Struct, rename="camel"):
    checked_at: str | None = None
    windows: tuple[msgspec.Raw, ...] = ()
    needs_usage_access: bool = False
    zero_spend_cap: bool = False
    unavailable: _Unavailable | None = None


class _SignIn(msgspec.Struct):
    status: str | None = None


class _Snapshot(msgspec.Struct, rename="camel"):
    instance_id: str | None = None
    driver: str | None = None
    display_name: str | None = None
    enabled: bool | None = None
    installed: bool | None = None
    status: str | None = None
    availability: str | None = None
    auth: _SignIn | None = None
    models: tuple[msgspec.Raw, ...] = ()
    usage_limits: msgspec.Raw = msgspec.Raw(b"null")

    def problem(self) -> str | None:
        # Never pass through free-form driver messages, account labels or sign-in data.
        if self.installed is False:
            return "not installed. Use Set up or check the binary path in T3."
        if self.auth and self.auth.status == "unauthenticated":
            return "signed out. Sign in again in T3."
        if self.enabled is False or self.status == "disabled":
            return "disabled in the snapshot. Refresh the instance in T3."
        if self.availability == "unavailable" or self.status == "error":
            return "driver unavailable or in error. Check Settings > Providers."
        return None


@dataclass(frozen=True)
class Instance:
    id: str
    driver: str
    models: tuple[Model, ...] = ()
    windows: tuple[Window, ...] = ()
    checked_at: str | None = None
    problem: str | None = None
    zero_spend_cap: bool = False
    quota_issue: str | None = None
    display_name: str | None = None

    @property
    def family(self) -> str:
        return family_name(self.driver)


T = TypeVar("T")


def _read_metadata(path: Path, project: Callable[[mmap.mmap], T]) -> T:
    # Both inputs are single regular files directly below the resolved T3 root.
    # Map them read-only so the application never copies their full text.
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != path.absolute():
        raise OSError("Expected an ordinary T3 metadata file")
    if not 0 < info.st_size <= 32 * 1024 * 1024:
        raise OSError("Invalid T3 metadata size")
    with path.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
        return project(data)


def _decode(raw: msgspec.Raw, schema: type[T]) -> T | None:
    try:
        return msgspec.json.decode(raw, type=schema)
    except msgspec.DecodeError:
        return None


def read_settings(paths: Paths, project: Callable[[dict[str, msgspec.Raw]], T]) -> T:
    """Keep raw provider entries inside the read-only mapping."""

    def extract(data: mmap.mmap) -> T:
        return project(msgspec.json.decode(data, type=_Settings).provider_instances)

    try:
        return _read_metadata(paths.settings, extract)
    except (OSError, ValueError, msgspec.DecodeError):
        raise RouterError(
            "Could not read T3 settings.json. Open T3 Code or set T3_HOME to its data directory."
        ) from None


def _entries(raw: dict[str, msgspec.Raw]) -> dict[str, _Entry | None]:
    # Keep the ID of a malformed entry so it cannot fall back to a stale built-in cache.
    return {key: _decode(value, _Entry) for key, value in raw.items() if SLUG.fullmatch(key)}


def installation(paths: Paths) -> tuple[str, list[str]]:
    """Inspect just the router registration and disabled provider IDs."""

    def registration(data: mmap.mmap) -> str:
        servers = msgspec.json.decode(data, type=_Registration).mcp_servers
        if "t3-router" not in servers:
            return "missing"
        server = _decode(servers["t3-router"], _Server)
        if not server or not server.command.strip():
            return "invalid"
        return "registered" if server.enabled else "disabled"

    entries = read_settings(paths, _entries)
    disabled = sorted(key for key, entry in entries.items() if entry and not entry.is_enabled())
    try:
        return _read_metadata(paths.settings, registration), disabled
    except (OSError, ValueError, msgspec.DecodeError):
        return "invalid", disabled


def _snapshot(data: mmap.mmap, key: str, entry: _Entry) -> Instance | None:
    cached = msgspec.json.decode(data, type=_Snapshot)
    if cached.instance_id != key or cached.driver != entry.driver:
        return None
    if entry.enabled is None and cached.enabled is False:
        return None
    models = tuple(m for raw in cached.models if (m := _decode(raw, Model)) and m.slug.strip())
    label = _clean_display_name(entry.display_name) or _clean_display_name(cached.display_name)
    instance = Instance(key, entry.driver, models, problem=cached.problem(), display_name=label)
    if entry.usage_access == "denied":
        return replace(instance, quota_issue="usage access denied in T3")
    limits = _decode(cached.usage_limits, _Limits)
    if limits is None or limits.unavailable is not None:
        return replace(instance, quota_issue="quota data unavailable")
    if limits.needs_usage_access:
        return replace(instance, quota_issue="usage access required in T3")
    windows = tuple(w for raw in limits.windows if (w := _decode(raw, Window)) is not None)
    return replace(
        instance,
        windows=windows,
        checked_at=limits.checked_at,
        zero_spend_cap=limits.zero_spend_cap,
    )


def _read_cache(root: Path, key: str, entry: _Entry) -> Instance | None:
    if key.lower() in {"auth", "credentials", "cookies", "secrets", "tokens"}:
        return None
    try:
        return _read_metadata(
            root / "caches" / f"{key}.json", lambda data: _snapshot(data, key, entry)
        )
    except (OSError, ValueError, msgspec.DecodeError):
        return None


def discover(paths: Paths) -> list[Instance]:
    entries = read_settings(paths, _entries)

    result = []
    for key, entry in entries.items():
        if entry is None or not SLUG.fullmatch(entry.driver) or not entry.is_enabled():
            continue
        cached = _read_cache(paths.t3, key, entry)
        result.append(
            cached
            or Instance(
                key,
                entry.driver,
                quota_issue="missing or invalid cache",
                display_name=_clean_display_name(entry.display_name),
            )
        )

    # T3 can omit the two built-in enabled instances from its sparse settings.
    for driver in ("codex", "claudeAgent"):
        if driver not in entries:
            cached = _read_cache(paths.t3, driver, _Entry(driver))
            if cached:
                result.append(cached)
    return sorted(result, key=lambda instance: instance.id)
