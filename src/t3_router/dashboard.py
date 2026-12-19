"""Self-contained, script-free snapshot for an inline T3 render."""

from html import escape

from .quota import Allowance
from .router import QuotaStatus


def _window(value: Allowance) -> str:
    pct = value.remaining_pct
    if pct is None:
        return "Unknown"
    return f'<meter min="0" max="100" value="{pct:g}"></meter> {pct:g}%'


def dashboard_html(status: QuotaStatus) -> str:
    parts = [
        """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Router snapshot</title><style>
:root{color-scheme:light dark;font:14px/1.5 system-ui;font-variant-numeric:tabular-nums}
body{margin:16px}h1{font-size:18px}table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:8px;border-bottom:1px solid #8885;overflow-wrap:anywhere}
meter{width:min(8vw,70px)}small{display:block;opacity:.8}
section{display:flex;flex-wrap:wrap;gap:16px}section div{flex:1;min-width:100px;overflow-wrap:anywhere}
p{overflow-wrap:anywhere}table{table-layout:fixed}code{font-size:13px}
</style><h1>Provider pool</h1><section>"""
    ]
    for level, pick in status.top_picks.items():
        detail = "No eligible route"
        if pick:
            label = escape(pick.display_name or pick.providerInstanceId)
            sub_id = (
                f"<small>{escape(pick.providerInstanceId)}</small>"
                if pick.display_name and pick.display_name != pick.providerInstanceId
                else ""
            )
            detail = (
                label
                + sub_id
                + "<small>"
                + escape(pick.model or "T3 default")
                + (" / " + escape(pick.thought_level) if pick.thought_level else "")
                + "</small>"
            )
        parts.append(f"<div><strong>{escape(level.title())}</strong><br>{detail}</div>")
    parts.append(
        "<table><tr><th>Instance</th><th>5h left</th><th>Week left</th><th>Status</th></tr>"
    )
    for row in status.instances:
        state = (
            row.provider_issue
            or row.blocked_reason
            or ("reserve" if row.below_reserve else "eligible")
        )
        if row.cooldown_seconds:
            state = f"cooldown {row.cooldown_seconds}s"
        if row.stale:
            state += " (stale)"
        label = escape(row.display_name or row.providerInstanceId)
        id_line = (
            f" · {escape(row.providerInstanceId)}"
            if row.display_name and row.display_name != row.providerInstanceId
            else ""
        )
        parts.append(
            f"<tr><td>{label}<small>{escape(row.family)}{id_line}</small></td>"
            f"<td>{_window(row.five_hour)}</td><td>{_window(row.weekly)}</td>"
            f"<td>{escape(state)}</td></tr>"
        )
    thresholds = status.handoff_threshold_pct
    locks = [
        escape(
            f"{level.title()} · {lock.family} / {lock.model} / {lock.thought_level or 'default'}"
        )
        for level, lock in status.locked_executors.items()
        if lock
    ]
    parts.append(
        f"</table><p><b>Handoff</b> · 5h at {thresholds.five_hour:g}% · weekly at {thresholds.weekly:g}%</p>"
        f"<p><b>Executor locks</b><br><code>{'<br>'.join(locks) or 'Off'}</code></p>"
        "<small>Snapshot · medium profile quotas · remaining at capture</small></html>"
    )
    return "".join(parts)
