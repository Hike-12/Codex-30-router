"""Command-line entry point. Only the MCP transport writes to stdout in serve mode."""

import argparse
import asyncio
import json
import shutil
import sys
from collections.abc import Sequence

from . import RouterError
from .discovery import Paths, discover
from .quota import Allowance
from .router import QuotaStatus, Router
from .rules import LEVELS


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


def _init(router: Router, dry_run: bool) -> None:
    from .server import TOOLS, launch_parameters, mcp_config, verify_server

    instances = discover(router.paths)
    router.get_rules()
    params = launch_parameters(router)
    asyncio.run(verify_server(params))
    if not dry_run:
        router.update_rules({})
    print(
        f"Found {len(instances)} enabled T3 instances. Verified {len(TOOLS)} MCP tools over stdio."
    )
    print(f"Rules{' (dry run)' if dry_run else ''}  {router.paths.router / 'rules.json'}")
    print("Add this server under Settings > Tools in T3 Code, then start a new session.")
    print(json.dumps(mcp_config(router), indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="t3-router", description="Select T3 Code delegation targets."
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    init = subcommands.add_parser(
        "init", help="Discover providers, verify MCP, and print setup JSON"
    )
    init.add_argument("--dry-run", action="store_true", help="Verify without writing router files")
    subcommands.add_parser("status", help="Show quota and preview all three complexity levels")
    ui = subcommands.add_parser("ui", help="Open the local routing control panel")
    ui.add_argument("--port", type=int, default=0, help="Loopback port (default: auto)")
    ui.add_argument(
        "--no-open", action="store_true", help="Print the URL without opening a browser"
    )
    check = subcommands.add_parser("doctor", help="Check provider health without changing state")
    check.add_argument(
        "--capabilities-stdin",
        action="store_true",
        help="Compare against the JSON result of T3 orchestrator_capabilities on stdin",
    )
    pick = subcommands.add_parser("pick", help="Reserve a route and print JSON")
    pick.add_argument("--complexity", choices=LEVELS, required=True)
    pick.add_argument("--tag", action="append", default=[], help="Task tag, repeatable")
    pick.add_argument(
        "--only-family", action="append", help="Restrict eligible families, repeatable"
    )
    pick.add_argument("--exclude-instance", action="append", default=[], help="Skip an instance")
    subcommands.add_parser("serve", help="Start FastMCP on stdin/stdout")
    args = parser.parse_args(argv)
    try:
        router = Router(Paths.discover())
        if args.command == "serve":
            from .server import build_server

            build_server(router).run(transport="stdio")
        elif args.command == "init":
            _init(router, args.dry_run)
        elif args.command == "status":
            _status(router.get_quota_status())
        elif args.command == "ui":
            from .ui import serve_ui

            serve_ui(router, args.port, args.no_open)
        elif args.command == "doctor":
            from .doctor import doctor

            return doctor(router, capabilities_stdin=args.capabilities_stdin)
        elif args.command == "pick":
            result = router.pick_best_route(
                args.complexity, args.tag, args.only_family, args.exclude_instance
            )
            print(result.model_dump_json(indent=2))
    except RouterError as exc:
        print(f"t3-router: {exc}", file=sys.stderr)
        return 1
    return 0
