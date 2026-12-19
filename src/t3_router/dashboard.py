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
</style><h1>Provider pool</h1><section>"""
    ]
    for level, pick in status.top_picks.items():
        detail = "No eligible route"
        if pick:
            detail = (
                escape(pick.providerInstanceId)
                + "<small>"
                + escape(pick.model or "T3 default")
                + "</small>"
            )
        parts.append(f"<div><strong>{escape(level.title())}</strong><br>{detail}</div>")
    parts.append(
        "<table><tr><th>Instance</th><th>5h left</th><th>Week left</th><th>Status</th></tr>"
    )
    for row in status.instances:
        state = row.blocked_reason or ("reserve" if row.below_reserve else "eligible")
        if row.cooldown_seconds:
            state = f"cooldown {row.cooldown_seconds}s"
        if row.stale:
            state += " (stale)"
        parts.append(
            f"<tr><td>{escape(row.providerInstanceId)}<small>{escape(row.family)}</small></td>"
            f"<td>{_window(row.five_hour)}</td><td>{_window(row.weekly)}</td>"
            f"<td>{escape(state)}</td></tr>"
        )
    parts.append(
        "</table><small>Snapshot · medium profile quotas · remaining at capture</small></html>"
    )
    return "".join(parts)
