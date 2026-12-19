"""Read-only provider diagnostics. Never echo upstream messages or configuration."""

import sys
from pathlib import Path
from typing import TextIO

import msgspec
from pydantic import BaseModel

from . import RouterError
from .discovery import SLUG, Instance, discover, installation
from .models import Target, select_target
from .profiles import shared_profiles
from .quota import quota_for, timestamp
from .router import Router
from .rules import LEVELS, Rules
from .state import State


class _Option(msgspec.Struct):
    id: str
    values: tuple[str | bool, ...]


class _Model(msgspec.Struct):
    id: str
    options: tuple[_Option, ...] | None = None


class _Provider(msgspec.Struct, rename="camel"):
    provider_instance_id: str
    driver_kind: str
    can_run_child_task: bool
    models: tuple[_Model, ...] = ()
    omitted_models: int | None = None

    def mismatch(self, target: Target) -> str | None:
        if not self.models or "model" not in target:
            return None
        model = next((m for m in self.models if m.id == target["model"]), None)
        if not model:
            # T3 normally returns a shortlist. Omitted models may still be usable.
            return None if self.omitted_models else "model absent from T3 catalog"
        if model.options is not None:
            for key, value in target.get("options", {}).items():
                if not any(o.id == key and value in o.values for o in model.options):
                    return "reasoning option unsupported by T3"
        return None


class _Capabilities(msgspec.Struct):
    providers: tuple[_Provider, ...]


def _read_capabilities(stream: TextIO) -> dict[str, _Provider]:
    limit = 4 * 1024 * 1024
    try:
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise RouterError("Capabilities input exceeds 4 MiB.")
        data = msgspec.json.decode(raw, type=_Capabilities)
    except (msgspec.DecodeError, UnicodeError, OSError):
        raise RouterError(
            "Expected orchestrator_capabilities JSON with a providers array."
        ) from None
    providers = {p.provider_instance_id: p for p in data.providers}
    if len(providers) != len(data.providers) or not all(map(SLUG.fullmatch, providers)):
        raise RouterError("Invalid or duplicate provider IDs in orchestrator_capabilities.")
    return providers


def _quota_warning(instance: Instance, rules: Rules, now: float) -> str | None:
    if instance.quota_issue:
        return instance.quota_issue + ". Check Usage access and refresh Settings > Providers in T3."
    checked = timestamp(instance.checked_at)
    if checked is None or checked > now + 60:
        return "missing, invalid or future quota timestamp. Check the clock and refresh T3."
    profile = rules.complexity_profiles.for_task("medium", instance.family)
    target = select_target(instance, "medium", profile)
    quota = quota_for(
        instance, target.get("model") if target else None, now, rules.quota_max_age_minutes
    )
    if quota.stale:
        return f"stale quota ({int((now - checked) / 60)}m old). Refresh usage in T3."
    if quota.exhausted:
        return "medium profile quota exhausted. Wait for reset or select another model."
    if quota.five_hour.remaining_pct is None and quota.weekly.remaining_pct is None:
        return "no current 5h or weekly quota for the medium profile. Refresh usage in T3."
    return None


class Report(BaseModel):
    lines: list[str]
    errors: int
    warnings: int


def diagnose(router: Router, *, capabilities_stdin: bool = False) -> Report:
    live = _read_capabilities(sys.stdin) if capabilities_stdin else None
    launcher = Path(sys.executable).with_name(
        "t3-router.exe" if sys.platform == "win32" else "t3-router"
    )
    lines = [
        f"Python {sys.version.split()[0]}   {sys.executable}",
        f"t3-router   {launcher if launcher.is_file() else Path(__file__).parent}",
        f"T3_HOME   {router.paths.t3}",
    ]
    try:
        instances = discover(router.paths)
        registration, disabled = installation(router.paths)
        rules = router.get_rules()
        now = router.clock()
        state = State.load(router.paths.router, now)
    except RouterError as exc:
        lines.append(f"ERROR  {exc}")
        return Report(lines=lines, errors=1, warnings=0)
    errors = warnings = 0
    if registration == "registered":
        lines.append("OK     mcpServers.t3-router registered")
    else:
        lines.append(
            f"WARN   mcpServers.t3-router {registration}. Run t3-router init, merge the entry into {router.paths.settings}, then start a new thread."
        )
        warnings += 1
    for key in disabled:
        lines.append(f"INFO   {key}  disabled. Enable it in T3 Settings > Providers if needed.")
    lines.append(f"T3 router doctor   {len(instances)} enabled instances")
    if live is None:
        lines.append(
            "Live check skipped. Pipe orchestrator_capabilities JSON to doctor --capabilities-stdin."
        )
    else:
        lines.append(f"Comparing against orchestrator_capabilities ({len(live)} providers).")
    if not instances:
        lines.append("ERROR  No enabled instances. Check T3 Settings > Providers and T3_HOME.")
        errors += 1
    for instance in instances:
        key = instance.id
        problems = [instance.problem] if instance.problem else []
        remote = live.pop(key, None) if live is not None else None
        if live is not None:
            if remote is None:
                problems.append("missing from orchestrator_capabilities. Check project access.")
            elif remote.driver_kind != instance.driver:
                problems.append("driver mismatch. Check T3_HOME and the active environment.")
            elif remote.can_run_child_task and instance.problem:
                problems.append("T3 reports this instance runnable. Refresh the local cache.")
            elif not remote.can_run_child_task and not instance.problem:
                problems.append(
                    "T3 cannot launch a child on this instance. Check project permissions."
                )
        if not problems and rules.allows(key, instance.family):
            for level in LEVELS:
                profile = rules.complexity_profiles.for_task(level, instance.family)
                target = select_target(instance, level, profile)
                if target is None:
                    problems.append(f"{level} model missing from local catalog")
                elif remote and (reason := remote.mismatch(target)):
                    problems.append(f"{level} {reason}")
        if problems:
            if any("model" in p or "option" in p for p in problems):
                problems.append("Review complexity_profiles in rules.json against T3 models.")
            lines.append(f"ERROR  {key}  " + " | ".join(problems))
            errors += 1
        message = _quota_warning(instance, rules, now)
        if message:
            lines.append(f"WARN   {key}  {message}")
            warnings += 1
        if not problems and not message:
            lines.append(f"OK     {key}")
        cooldown = state.activity(key, now).cooldown_seconds
        if cooldown:
            lines.append(
                f"INFO   {key}  cooldown for {cooldown}s. Wait for reset or clear it in t3-router ui."
            )
    for key, provider in (live or {}).items():
        if provider.can_run_child_task:
            lines.append(f"WARN   {key}  runnable in T3 but missing locally. Check T3_HOME.")
            warnings += 1
    for group in shared_profiles(router.paths, instances):
        lines.append(
            f"WARN   {', '.join(group)}  possible shared limit. Use distinct profile or state directories in T3 Settings > Providers."
        )
        warnings += 1
    return Report(lines=lines, errors=errors, warnings=warnings)


def doctor(router: Router, *, capabilities_stdin: bool = False) -> int:
    report = diagnose(router, capabilities_stdin=capabilities_stdin)
    for line in report.lines:
        print(line)
    print(f"{report.errors} errors, {report.warnings} warnings")
    return int(report.errors > 0)
