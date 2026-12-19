# t3-router

Pick a T3 Code provider, model, and reasoning level for each delegated task. With otherwise equal quotas, a seat with 60% left beats one with 40%. Weekly headroom, upcoming resets, and recent work also affect the choice.

![t3-router status showing five-hour and weekly quota bars, a cooldown, and top picks for three task levels](docs/status.png)

*Colorized CLI output with sample accounts. The table shows medium-task quotas. Each pick uses its own model's limits. Narrow terminals keep percentages and drop the bars.*

## Install

In [T3 Code](https://github.com/pingdotgg/t3code/blob/main/docs/user/install.md), open **Settings > Providers** and set up each authorized instance. Five Claude seats need five configured instances, each with its own [Claude config directory](https://github.com/pingdotgg/t3code/blob/main/docs/user/providers-claude.md). T3 also supports [separate Codex homes](https://github.com/pingdotgg/t3code/blob/main/docs/user/providers-codex.md). Check that T3 shows the usage windows you expect.

Run the installer on the machine that runs your T3 agents. [uv](https://docs.astral.sh/uv/getting-started/installation/) handles Python and the isolated environment.

### macOS

If needed, install uv with `brew install uv` or use the [standalone installer](https://docs.astral.sh/uv/getting-started/installation/#standalone-installer). Run these commands in Terminal.

```sh
uv tool install --python 3.13 https://github.com/Hike-12/Codex-30-router/archive/refs/heads/main.zip
export PATH="$(uv tool dir --bin):$PATH"
t3-router init
t3-router status
```

### Windows

In PowerShell, install uv if needed, then reopen PowerShell.

```powershell
winget install --id astral-sh.uv --exact
```

```powershell
uv tool install --python 3.13 https://github.com/Hike-12/Codex-30-router/archive/refs/heads/main.zip
$env:Path = "$(uv tool dir --bin);$env:Path"
t3-router init
t3-router status
```

If a future terminal cannot find `t3-router`, run `uv tool update-shell` and reopen it.

### Connect to T3 Code

1. `init` discovers providers, checks all six tools over stdio, creates missing rules, and prints JSON. Use `init --dry-run` to skip file creation.
2. Add **t3-router** as a local MCP server under [Settings > Tools](https://github.com/pingdotgg/t3code/blob/main/docs/user/tools.md). Enter the absolute command, `serve` argument, and environment variables from the printed JSON. If editing T3 settings directly, merge the entry under `mcpServers` and keep existing servers.
3. Start a new parent thread and paste the [orchestrator prompt](ORCHESTRATOR_PROMPT.md). The parent handles trivial questions and typo fixes inline. For delegated work it calls `pick_best_route` and passes the returned `target` to T3's native `delegate_task`. T3 handles logins and dispatch. Supported reasoning levels go in the provider's own `target.options`.

## Check provider health

Run `t3-router doctor` to check installations, sign-in flags, model preferences, stale or missing quotas, and cooldowns. It reads the latest local T3 snapshots without reserving seats. Refresh **Settings > Providers** in T3 if the snapshots are out of date.

The doctor flags possible shared limits when instances in one family point to the same profile directory. It compares path hints in memory and prints only instance IDs. It cannot detect every shared subscription or Keychain login. It never opens those directories or the Keychain.

**Live comparison** requires a T3 parent thread. Ask the parent to run the following check.

> Run `t3-router doctor --capabilities-stdin` and pipe in the `providers` array from `orchestrator_capabilities` as a JSON object with a `providers` key. Include only `providerInstanceId`, `driverKind`, `canRunChildTask`, `models` (IDs and option choices), and `omittedModels`. Report any mismatches.

The standalone CLI cannot call T3's parent-only tool. It marks the comparison skipped without that input and accounts for shortened model lists. Errors return exit code 1. Warnings alone return 0.

## Check or customize a route

```sh
t3-router status
t3-router pick --complexity high --only-family claude --tag architecture
```

`status` and `get_quota_status` preview all three levels without reserving. The table uses the medium profile for model-specific quotas. Each pick reserves a seat for 120 seconds, including CLI picks. After a cancellation or crash, an expired reservation stops affecting scores immediately and is pruned on the next state write. The parent calls `record_dispatch` on completion or `report_rate_limit` for a known limit. A fresh pick can then reserve a fallback. A running child stays on its original provider.

Edit `~/.t3-router/rules.json` or use `get_rules` and `update_rules`. Changes apply on the next call. Nested objects merge and lists replace. This example patch restricts all picks to Claude and changes complexity for two tags.

```json
{
  "allowed_families": ["claude"],
  "reserve_floor_pct": {"five_hour": 10, "weekly": 5},
  "complexity_profiles": {"high": {"claude": {"model": "auto", "thought_level": "high"}}},
  "custom_rules": [
    {"tags": ["architecture"], "complexity": "high"},
    {"tags": ["quick-edit"], "complexity": "low"}
  ]
}
```

- Set `allowed_families` to `[]` to allow every family. Instance and family deny lists win. The first matching custom rule can also set `preferred_families`. Tags match exactly and keywords match substrings of tags, ignoring case.
- `auto` uses T3's cached catalog. You can pin a model ID per family and complexity. Missing catalog or reasoning metadata leaves the corresponding field to T3's defaults.
- Default weights give 60% to five-hour remaining, 30% to weekly remaining, and 10% to healthy quota resetting soon. Recent dispatches cost up to 8 points each, fading over 30 minutes. Picks spread across unreserved instances first. Below-reserve seats are a last resort. Known exhaustion, unavailable providers, and active cooldowns block routing.
- Missing or expired windows and snapshots older than 30 minutes show as `unknown` and add no quota points. Dispatch history and round-robin ties still work. A provider reset delay overrides the default 30-minute cooldown. Cached usage can lag, so a pick cannot guarantee that a long task will finish within quota.

## Local data and development

The router reads provider metadata and usage windows from `~/.t3/userdata/settings.json` and `~/.t3/caches/<instanceId>.json`. It also checks Windows AppData and macOS Application Support. Set `T3_HOME` to the T3 data directory before `init` for a custom location. It never opens provider credential files or calls provider APIs. Rules and a bounded, locked `state.json` live under `~/.t3-router` (override with `T3_ROUTER_HOME`).

[GitHub Actions](https://github.com/Hike-12/Codex-30-router/actions/workflows/test.yml) runs pytest and the installed `init` and `doctor` commands on macOS and Windows with Python 3.11 and 3.13.

From a checkout with Python 3.11+, use `pipx install .` for a persistent install or `uvx --from . t3-router status` for a preview. For development, run these commands in a virtual environment.

```sh
python -m pip install -e ".[dev]"
python -m pytest
python -m mypy
python -m ruff check src tests
```
