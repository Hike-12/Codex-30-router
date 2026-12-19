"""Command-line entry point. Only the MCP transport writes to stdout in serve mode."""

import argparse
import json
import os
import shutil
import sys
from collections.abc import Sequence
from contextlib import nullcontext

from . import RouterError
from .discovery import Paths
from .quota import Allowance
from .router import QuotaStatus, Router
from .rules import LEVELS, PromptOverride, maintain_guide


def _duration(seconds: int | None) -> str:
    if seconds is None:
        return "unknown"
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h{minutes:02}m"
    days, hours = divmod(hours, 24)
    return f"{days}d{hours:02}h"


def _allowance(window: Allowance, bars: bool) -> str:
    remaining = window.remaining_pct
    if remaining is None:
        return "unknown"
    label = f"{remaining:g}%"
    if bars:
        fill = round(remaining / 10)
        label = f"[{'#' * fill:.<10}] {label:>4}"
    return f"{label} ({_duration(window.reset_after_seconds)})"


def _rows(status: QuotaStatus, bars: bool) -> list[tuple[str, ...]]:
    rows: list[tuple[str, ...]] = [
        (
            "Instance",
            "Family",
            "5h (reset)",
            "Week (reset)",
            "Cooldown",
            "Recent",
            "Held",
            "Score",
            "Status",
        )
    ]
    for row in status.instances:
        state = row.blocked_reason or ("reserve" if row.below_reserve else "eligible")
        if row.stale:
            state += " (stale)"
        rows.append(
            (
                row.providerInstanceId,
                row.family,
                _allowance(row.five_hour, bars),
                _allowance(row.weekly, bars),
                _duration(row.cooldown_seconds) if row.cooldown_seconds else "-",
                str(row.recent_dispatch_count),
                str(row.active_reservations),
                f"{row.score:.1f}",
                state,
            )
        )
    return rows


def _status(status: QuotaStatus) -> None:
    if not status.instances:
        print("No enabled providers found. Check Settings > Providers in T3 Code.")
        return
    columns = shutil.get_terminal_size(fallback=(120, 24)).columns
    for bars in (True, False):
        rows = _rows(status, bars)
        widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
        if sum(widths) + 2 * (len(widths) - 1) <= columns:
            break
    # Keep exact instance IDs and reset timers visible before optional statistics.
    if sum(widths) + 2 * (len(widths) - 1) > columns:
        rows = [row[:5] + row[-1:] for row in rows]
        widths = widths[:5] + widths[-1:]
    narrow = sum(widths) + 2 * (len(widths) - 1) > columns
    start = 2 if narrow else 0
    for index, fields in enumerate(rows):
        if narrow and index:
            print(f"{fields[0]}  [{fields[1]}]")
        cells = zip(fields[start:], widths[start:], strict=True)
        print("  ".join(value.ljust(width) for value, width in cells).rstrip())
    print("\nTop picks")
    picks = [p for p in status.top_picks.values() if p]
    id_width = max((len(p.providerInstanceId) for p in picks), default=0)
    model_width = max((len(p.model or "T3 default") for p in picks), default=0)
    for level, pick in status.top_picks.items():
        if pick:
            model = pick.model or "T3 default"
            detail = f"{pick.providerInstanceId:<{id_width}}  {model:<{model_width}}"
            if pick.thought_level:
                detail += f"  ({pick.thought_level})"
        else:
            detail = "No eligible instance"
        print(f"  {level:<7} {detail}".rstrip())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="t3-router", description="Select T3 Code delegation targets."
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, description: str) -> argparse.ArgumentParser:
        return subcommands.add_parser(name, help=description, description=description)

    command("list", "List every command and its flags")
    init = command("init", "Discover providers, verify MCP, and print setup JSON")
    init.add_argument("--dry-run", action="store_true", help="Verify without writing router files")
    setup = command("install", "Verify MCP and register it in T3 Code")
    setup.add_argument("--dry-run", action="store_true", help="Preview without writing files")
    setup.add_argument("--yes", "-y", action="store_true", help="Skip confirmation")
    setup.add_argument(
        "--no-rules-link", action="store_true", help="Leave global agent instructions untouched"
    )
    command("uninstall-rules", "Remove the managed pointers from global agent files")
    command("update", "Update the router or show instructions for your installation")
    command("status", "Show quota and preview all three complexity levels")
    ui = command("ui", "Open the local routing control panel")
    ui.add_argument("--port", type=int, default=0, help="Loopback port (default: auto)")
    ui.add_argument(
        "--no-open", action="store_true", help="Print the URL without opening a browser"
    )
    check = command("doctor", "Check provider health and router setup without changing state")
    check.add_argument(
        "--capabilities-stdin",
        action="store_true",
        help="Compare against the JSON result of T3 orchestrator_capabilities on stdin",
    )
    pick = command("pick", "Reserve a route and print JSON")
    pick.add_argument(
        "--complexity", choices=LEVELS, required=True, help="Task complexity (required)"
    )
    pick.add_argument("--tag", action="append", default=[], help="Task tag, repeatable")
    pick.add_argument(
        "--only-family", action="append", help="Restrict eligible families, repeatable"
    )
    pick.add_argument(
        "--exclude-instance", action="append", default=[], help="Skip an instance, repeatable"
    )
    pick.add_argument("--family", help="Explicit family override for this pick")
    pick.add_argument("--instance", help="Explicit provider instance ID")
    pick.add_argument("--model", help="Explicit model slug")
    pick.add_argument("--thought-level", help="Required reasoning choice for this pick")
    command("serve", "Start the MCP server on stdin/stdout")
    args = parser.parse_args(argv)
    if args.command == "list":
        print("T3 Router command reference\n")
        print("\n\n".join(item.format_help().rstrip() for item in subcommands.choices.values()))
        return 0

    try:
        if args.command == "update":
            from .update import update

            update()
            return 0
        router = Router(Paths.discover())
        if args.command == "serve":
            from .server import build_server

            verify_only = os.environ.get("T3_ROUTER_VERIFY_ONLY") == "1"
            with nullcontext() if verify_only else maintain_guide(router.paths.router):
                build_server(router).run(transport="stdio")
        elif args.command == "init":
            from .install import initialize
            from .server import mcp_config

            initialize(router, args.dry_run)
            print("Add this server under Settings > Tools in T3 Code, then start a new thread.")
            print(json.dumps(mcp_config(router), indent=2))
        elif args.command == "install":
            from .install import install

            install(router, args.dry_run, args.yes, link=not args.no_rules_link)
        elif args.command == "uninstall-rules":
            from .links import set_links

            backups = set_links(router.paths.router, False)
            for backup in backups:
                print(f"Backup  {backup}")
            print(f"Removed {len(backups)} rules links. Start a new thread in T3 Code.")
        elif args.command == "status":
            _status(router.get_quota_status())
        elif args.command == "ui":
            from .ui import serve_ui

            with maintain_guide(router.paths.router):
                serve_ui(router, args.port, args.no_open)
        elif args.command == "doctor":
            from .doctor import doctor

            return doctor(router, capabilities_stdin=args.capabilities_stdin)
        elif args.command == "pick":
            from pydantic import ValidationError

            from .storage import invalid_document

            try:
                override = PromptOverride(
                    family=args.family,
                    instance_id=args.instance,
                    model=args.model,
                    thought_level=args.thought_level,
                )
            except ValidationError as exc:
                raise invalid_document("prompt override", exc) from None
            result = router.pick_best_route(
                args.complexity, args.tag, args.only_family, args.exclude_instance, override
            )
            print(result.model_dump_json(indent=2))
    except RouterError as exc:
        print(f"t3-router: {exc}", file=sys.stderr)
        return 1
    return 0
