"""Find possible shared profiles by comparing path hints without accessing those paths."""

import os
from collections import defaultdict
from pathlib import Path

import msgspec

from .discovery import Instance, Paths, read_settings

_PATH_KEYS = {
    "claude": "CLAUDE_CONFIG_DIR",
    "codex": "CODEX_HOME",
    "antigravity": "ANTIGRAVITY_DATA_DIR",
    "opencode": "OPENCODE_DATA_DIR",
}


class _Config(msgspec.Struct, rename="camel"):
    home_path: str = ""
    config_dir: str = ""
    profile_directory: str = ""
    state_dir: str = ""
    state_directory: str = ""
    data_dir: str = ""
    setup_mode: str = ""


class _Profile(msgspec.Struct):
    config: _Config = msgspec.field(default_factory=_Config)
    environment: tuple[msgspec.Raw, ...] = ()


class _Variable(msgspec.Struct, rename="camel"):
    name: str
    sensitive: bool = False
    value_redacted: bool = False
    secret: msgspec.Raw = msgspec.Raw(b"")


class _Directory(msgspec.Struct):
    value: str


def _hint(entry: _Profile, family: str) -> str | None:
    config = entry.config
    if any((config.home_path, config.config_dir, config.profile_directory)):
        return None
    for item in entry.environment:
        variable = msgspec.json.decode(item, type=_Variable)
        if variable.name != _PATH_KEYS[family]:
            continue
        if variable.sensitive or variable.value_redacted or variable.secret:
            return None
        return msgspec.json.decode(item, type=_Directory).value.strip() or None
    # Managed profiles and Antigravity's per-instance defaults are isolated by T3.
    if config.setup_mode != "managed" and family in {"claude", "codex"}:
        return str(Path.home() / f".{family}")
    return None


def shared_profiles(paths: Paths, instances: list[Instance]) -> list[list[str]]:
    def groups(entries: dict[str, msgspec.Raw]) -> list[list[str]]:
        matches: dict[tuple[str, str], list[str]] = defaultdict(list)
        for instance in instances:
            family = instance.family
            try:
                entry = msgspec.json.decode(
                    entries.get(instance.id, msgspec.Raw(b"{}")), type=_Profile
                )
                hint = _hint(entry, family) if family in _PATH_KEYS else None
            except msgspec.DecodeError:
                continue
            config = entry.config
            paths = (
                config.home_path,
                config.config_dir,
                config.profile_directory,
                config.state_dir,
                config.state_directory,
                config.data_dir,
                hint,
            )
            for path in paths:
                if not path or not path.strip():
                    continue
                path = path.strip()
                # Lexical comparison only. Never follow profile links, expand variables or
                # consult the Keychain. Only the instance IDs leave this function.
                parts = Path(path).parts
                if parts and parts[0] == "~":
                    path = str(Path.home().joinpath(*parts[1:]))
                ids = matches[family, os.path.normcase(os.path.normpath(path))]
                if instance.id not in ids:
                    ids.append(instance.id)
        return [
            list(ids) for ids in dict.fromkeys(tuple(v) for v in matches.values() if len(v) > 1)
        ]

    return read_settings(paths, groups)
