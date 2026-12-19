"""Update the active tool with its own installer. Never pull into a checkout."""

import importlib
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

import msgspec

from . import RouterError

SOURCE = "git+https://github.com/Hike-12/Codex-30-router.git"
UV_REINSTALL = ["tool", "install", "--force", "--reinstall", "--refresh", SOURCE]


class _Directory(msgspec.Struct, frozen=True):
    editable: bool = False


class _VCS(msgspec.Struct, frozen=True):
    commit_id: str = ""


class _Origin(msgspec.Struct):
    # Only project the install type and revision. A repository URL may contain credentials.
    dir_info: _Directory = _Directory()
    vcs_info: _VCS = _VCS()


@dataclass(frozen=True)
class Installation:
    version: str
    commit: str
    manager: str

    def describe(self) -> str:
        return f"{self.version} ({self.commit or 'commit unavailable'})"


def _run(command: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[bytes]:
    # Package managers can echo private URLs, including in error messages.
    try:
        return subprocess.run(command, cwd=cwd, check=False, capture_output=True)
    except OSError:
        raise RouterError("Cannot start the installer. Check your PATH and permissions.") from None


def _installation() -> Installation:
    importlib.invalidate_caches()
    try:
        package = metadata.distribution("t3-router")
        origin = msgspec.json.decode(package.read_text("direct_url.json") or "{}", type=_Origin)
        version = package.version
    except (metadata.PackageNotFoundError, OSError, ValueError, msgspec.DecodeError):
        raise RouterError("Cannot verify t3-router metadata. Reinstall from the README.") from None

    prefix = Path(sys.prefix)
    revision = origin.vcs_info.commit_id
    manager = "unmanaged"
    if origin.dir_info.editable:
        manager = "editable"
        repo = Path(__file__).resolve().parents[2]
        git = shutil.which("git")
        if git and (repo / ".git").exists():
            result = _run([git, "rev-parse", "HEAD"], cwd=repo)
            if result.returncode == 0:
                revision = result.stdout.decode("ascii", "ignore").strip()
    elif (prefix / "uv-receipt.toml").is_file():
        manager = "uv"
    elif (prefix / "pipx_metadata.json").is_file():
        manager = "pipx"
    commit = revision[:12] if re.fullmatch(r"[0-9a-fA-F]{7,64}", revision) else ""
    return Installation(version, commit, manager)


def _upgrade(manager: str) -> None:
    if manager == "editable":
        print(
            "Editable checkout left untouched. Review git status, then run git pull --ff-only when clean."
        )
        return
    if manager not in {"uv", "pipx"}:
        raise RouterError("Unmanaged install. Use the original installer or follow the README.")
    binary = shutil.which(manager)
    if not binary:
        raise RouterError(f"Cannot find {manager} on PATH. Restore it and retry t3-router update.")
    if sys.platform == "win32":
        # The active launcher or interpreter can block the installer mid-upgrade.
        command = f"uv {' '.join(UV_REINSTALL)}" if manager == "uv" else "pipx upgrade t3-router"
        print("Close T3 Code and router panels to release the Windows launcher.")
        print(f"Run this in PowerShell after this command exits:\n  {command}")
        return
    args = ["tool", "upgrade", "t3-router"] if manager == "uv" else ["upgrade", "t3-router"]
    result = _run([binary, *args])
    if result.returncode and manager == "uv":
        print("uv upgrade failed. Retrying from the project Git repository.")
        result = _run([binary, *UV_REINSTALL])
    if result.returncode:
        raise RouterError(
            f"{manager} update failed. Close T3 Code and router panels, check Git and "
            "network access, then retry from a separate terminal."
        )


def update() -> None:
    before = _installation()
    print(f"Before  {before.describe()} via {before.manager}", flush=True)
    if sys.platform == "win32" and before.manager in {"uv", "pipx"}:
        _upgrade(before.manager)
        return
    try:
        _upgrade(before.manager)
    finally:
        after = _installation()
        print(f"After   {after.describe()}")
    if before == after:
        print("The installed version and revision are unchanged.")
    elif before.manager != "editable":
        print("Start a new thread in T3 Code to load the server.")
