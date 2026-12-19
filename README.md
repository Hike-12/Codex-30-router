# t3-router

Route T3 Code tasks across your authorized provider instances. Choose the parent and executor models, compare quota windows and resume long tasks from a checkpoint. With other factors equal, a seat with 60% left wins over one with 40%.

![t3-router status showing five-hour and weekly quota bars, a cooldown, and top picks for three task levels](docs/status.png)

*Colorized CLI output with sample accounts. The table shows medium-task quotas. Each pick uses its own model's limits. Narrow terminals keep percentages and drop the bars.*

## Install

In [T3 Code](https://github.com/pingdotgg/t3code/blob/main/docs/user/install.md), open **Settings > Providers** and set up each authorized instance. Five Claude seats need five configured instances, each with its own [Claude config directory](https://github.com/pingdotgg/t3code/blob/main/docs/user/providers-claude.md). T3 also supports [separate Codex homes](https://github.com/pingdotgg/t3code/blob/main/docs/user/providers-codex.md). Check that T3 shows the usage windows you expect.

Run the installer on the machine that runs your T3 agents. Check that `git --version` works or [install Git](https://git-scm.com/downloads). [uv](https://docs.astral.sh/uv/getting-started/installation/) handles Python and the isolated environment. Save any pending T3 settings edits first.

### macOS

If needed, install uv with `brew install uv` or use the [standalone installer](https://docs.astral.sh/uv/getting-started/installation/#standalone-installer). Run these commands in Terminal.

```sh
uv tool install --python 3.13 git+https://github.com/Hike-12/Codex-30-router.git
export PATH="$(uv tool dir --bin):$PATH"
uv tool update-shell
t3-router install
t3-router doctor
```

### Windows

In PowerShell, install uv if needed, then reopen PowerShell.

```powershell
winget install --id astral-sh.uv --exact
```

If `winget` is unavailable, run `python -m pip install -U uv` with an existing Python installation. Without Python, use the [Astral installer](https://docs.astral.sh/uv/getting-started/installation/) in PowerShell.

```powershell
irm https://astral.sh/uv/install.ps1 | iex
```

Install the router. The first PATH line covers Astral's default directory and the second handles custom uv tool locations.

```powershell
$env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
uv tool install --python 3.13 git+https://github.com/Hike-12/Codex-30-router.git
$env:Path = "$(uv tool dir --bin);$env:Path"
uv tool update-shell
t3-router install
t3-router doctor
```

### Register the server

On either OS, review the paths shown by `t3-router install`. It verifies all 11 MCP tools, creates missing rules and updates only `mcpServers.t3-router` in T3 settings. Set `T3_HOME` first for a custom data directory. Reopen your terminal after `uv tool update-shell` and start a **new T3 Code thread**.

The installer links **existing** [Claude](https://code.claude.com/docs/en/memory) `~/.claude/CLAUDE.md`, [Codex](https://developers.openai.com/codex/guides/agents-md/) `~/.codex/AGENTS.md` and [Gemini](https://geminicli.com/docs/cli/gemini-md/) `~/.gemini/GEMINI.md` files to one generated guide at `~/.t3-router/T3_ROUTER_RULES.md`. Linked sessions also receive the guide through [MCP initialization](https://modelcontextprotocol.io/specification/2025-11-25/schema). No prompt pasting is needed when your client loads these instructions.

If no agent file exists, create the empty file for your parent and run `t3-router install` again. Custom provider homes or higher-priority instructions can change what the host loads. Check **Setup & help** or see [agent setup](ORCHESTRATOR_PROMPT.md).

- `t3-router install --dry-run` previews the change and checks stdio without writing files.
- `t3-router install --yes` skips the confirmation prompt for unattended setup.
- `t3-router install --no-rules-link` leaves global agent files untouched. `t3-router uninstall-rules` removes just the fenced pointers. Both preserve your routing configuration.
- Each changed file gets a timestamped backup beside it before setup writes anything. **Keep backups private.** A `settings.json.bak-<timestamp>` can contain tokens. Malformed JSON or ambiguous markers stop installation.

### Update

On Windows, close T3 Code and stop every running router panel and MCP server. Then run this directly in PowerShell to update or repair an installation that fails with `ModuleNotFoundError`.

~~~powershell
uv tool install --force --reinstall --refresh git+https://github.com/Hike-12/Codex-30-router.git
t3-router install --dry-run
~~~

Windows can lock the running launcher or its Python environment. As of 0.5.1, `t3-router update` prints the external update command for Windows instead of replacing its own installation. If the installer still reports access denied, check that T3 Code has fully exited and no router process is running before retrying.

- On macOS, run `t3-router update`. It reports the old and new versions and available Git revisions. With uv it runs `uv tool upgrade t3-router`, with a Git reinstall fallback if needed.
- For pipx installs, use `pipx upgrade t3-router` directly on Windows or `t3-router update` on macOS.
- Editable installs stay under your control. Check `git status` and run `git pull --ff-only` from a clean checkout when ready.

Start a **new T3 Code thread** after a successful upgrade. If upgrading from 0.3, run `t3-router install` once to add the guide and links.

**Upgrading from the earlier ZIP installer or a version without these commands?** Run this once on either OS, then use `t3-router update` for future releases.

```sh
uv tool install --force --reinstall --python 3.13 git+https://github.com/Hike-12/Codex-30-router.git
t3-router install
```

### Terminal command reference

Run `t3-router list` to see every command with its description, flags and accepted values. For one command, use `t3-router install --help` or `t3-router pick --help`. To try the command without updating your installed router, run it from the v0.5.3 tag.

```powershell
uvx --from "git+https://github.com/Hike-12/Codex-30-router.git@v0.5.3" t3-router list
```

### Local control panel

`t3-router ui` opens your browser on a free port at `127.0.0.1`. Use `t3-router ui --no-open` to print the URL only, or add `--port 8765` to choose a port. Use the exact printed address. Keep the terminal running and press Ctrl+C to stop. The page includes a temporary API token, so keep the page source private.

- **Provider pool** refreshes every 15 seconds. Inspect quota, reset timers, recent work, and cooldowns. **Clear cooldown** removes only the local hold. It does not reset provider limits.
- **Rules editor** lets you pick a preferred parent, lock a model across a family, set handoff thresholds and tune quota scoring. Parent dropdowns use T3's cached model list and show the thought levels available for the selected model. If a parent has no cached catalog, refresh the provider in T3 after signing in. Executor fields accept manual model IDs and thought levels when no catalog is available. Saving validates `rules.json` and regenerates the guide.
- **Route tester** previews the exact target, score components and fallbacks. Try tags or a family, model or reasoning override without taking a reservation.
- **Setup & help** explains each setting, links or unlinks the guide, runs diagnostics and copies the current MCP configuration.

<details>
<summary>View the rules editor with sample providers</summary>

![Rules editor with a Codex parent and a Claude lock for medium tasks](docs/routing.png)

</details>

### Manual connection (optional)

Skip these setup steps if `t3-router install` succeeded.

1. `t3-router init` verifies 11 tools over stdio, creates missing rules, refreshes the guide and prints JSON. Use `init --dry-run` to skip file creation. The **Setup & help** drawer provides the same JSON.
2. In T3 Code, search Settings for **MCP**. Under [Settings > Tools](https://github.com/pingdotgg/t3code/blob/main/docs/user/tools.md), add a local server named `t3-router` using the absolute command, arguments and environment from the snippet.
3. If **Tools** is missing, open the settings file on the machine running T3. On Windows, paste `%USERPROFILE%\.t3\userdata\settings.json` into File Explorer. On macOS, use Finder's **Go to Folder** with `~/.t3/userdata/settings.json`. For a custom T3 home, use its `userdata/settings.json`.
4. In that file, find the **top-level** `mcpServers` object. If present, add just its new `"t3-router": {...}` member, separated from other entries by a comma. If missing, add the `mcpServers` property at the top level. Keep all other settings and servers intact. Leave `sourceControlHosts` and its tokens untouched. Never paste your full settings file into chat.

   This example shows the shape only. Use the actual command and environment from your snippet. Windows JSON paths need doubled backslashes.

   ```json
   {
     "mcpServers": {
       "existing-server": { "command": "existing-tool" },
       "t3-router": {
         "command": "C:\\Users\\YOU\\.local\\bin\\t3-router.exe",
         "args": ["serve"],
         "env": { "T3_HOME": "C:\\Users\\YOU\\.t3" }
       }
     }
   }
   ```

5. Save, use **Setup & help > Link rules** if desired, and start a **new thread** in T3 Code. Trivial questions stay in the parent. Other tasks use the selected `target` with T3's native `delegate_task`.

For a read-only [inline view](https://github.com/pingdotgg/t3code/blob/main/docs/user/html-renders.md), ask **“Call get_dashboard_html and show the result inline.”** Compatible hosts display the MCP App. Otherwise the parent can pass the returned HTML to `html_preview` and `html_render`. Call again to refresh. The local web server can be stopped.

## Check provider health

Run `t3-router doctor` to check Python, the launcher, T3 home, MCP registration, guide links, executor locks, enabled and disabled instances, installation and sign-in flags, quota freshness and cooldowns. It reports next steps without changing settings or reserving seats. Refresh **Settings > Providers** in T3 if the snapshots are out of date.

The doctor flags possible shared limits when instances in one family point to the same profile directory. It compares path hints in memory and prints only instance IDs. It cannot detect every shared subscription or Keychain login. It never opens those directories or the Keychain.

**Live comparison** requires a T3 parent thread. Ask the parent to run the following check.

> Pipe a JSON object containing `providers`, `inheritedProviderInstanceId` and `inheritedModel` from `orchestrator_capabilities` to `t3-router doctor --capabilities-stdin`. For providers include only `providerInstanceId`, `driverKind`, `canRunChildTask`, `models` (IDs and option choices) and `omittedModels`. Report any mismatches.

The standalone CLI cannot call T3's parent-only tool. It marks the comparison skipped without that input and accounts for shortened model lists. Errors return exit code 1. Warnings alone return 0.

## Routing and handoffs

```sh
t3-router status
t3-router pick --complexity high --tag architecture
t3-router pick --complexity medium --family claude
```

`status` and `get_quota_status` show medium-profile quotas and three dry-run picks. Each `pick` reserves a seat for 120 seconds. A cancellation or crash stops affecting the score when the reservation expires.

**Routing order** is explicit user choice, first matching tag rule, executor lock, complexity defaults, then quota score. A preferred parent is advisory. A different running parent gets a warning when the caller supplies its details. Switching the parent takes a new thread.

- Pass explicit user choices to `pick_best_route` in `prompt_override`, for example `{"family":"codex","model":"your-model-id","thought_level":"high"}`. It can also specify `instance_id` and `complexity`. An explicit family or advertised model overrides saved family filters. Only an explicit instance overrides saved instance filters. Per-call exclusions, cooldowns, unavailable providers and exhaustion still apply. Exact requests cannot silently downgrade.
- Use `locked_executors.global` for all levels or set a level-specific lock. A lock still ranks eligible seats within that family. Choose supported thought levels from the catalog or leave them blank. Tag matches are case-insensitive, with exact tags and substring keywords.
- Weights default to 60% five-hour quota, 30% weekly quota and 10% reset urgency. Each recent dispatch costs up to 8 points, fading over 30 minutes. Below-reserve seats are a last resort. Missing or expired windows and snapshots older than 30 minutes count as unknown. Reservations, local history and rotation still spread the load.

Use the UI or `update_rules` for changes. A patch merges nested objects and replaces lists. Set a lock to `null` to clear it. Use your actual instance and model IDs in place of the examples.

```json
{
  "preferred_orchestrator": {"family": "codex", "instance_id": "desk", "model": "auto", "thought_level": "low"},
  "locked_executors": {"medium": {"family": "claude", "model": "claude-sonnet", "thought_level": "medium"}},
  "reserve_floor_pct": {"five_hour": 10, "weekly": 5},
  "handoff_threshold_pct": {"five_hour": 5, "weekly": 5},
  "handoff_dir": "handoffs",
  "custom_rules": [{"tags": ["architecture"], "complexity": "high", "preferred_families": ["codex"]}]
}
```

### Continue a long task

1. The parent gives each unit of work a unique `task_id` and passes it to `pick_best_route` and the child. It calls T3's native `delegate_task` with the returned `target`, including provider-specific `options`.
2. Between steps the child calls `check_run_health(instance_id, task_id)`. Unknown quota without a cooldown is `ok`. At or below either threshold the child gets `wrap_up`. Exhaustion, unavailability or cooldown returns `stop`.
3. The child calls `save_handoff` with progress, modified files, tests and the exact next step. Notes live at `~/.t3-router/handoffs/<task_id>.md` by default. Use a single portable folder name under the router home. Keep secrets out of checkpoints.
4. After the child stops, the parent records its outcome with `record_dispatch` or `report_rate_limit`, reads `read_handoff` and requests a new pick with `resume=true` and attempted instances excluded. It clears the note with `clear_handoff` after verifying completion.

This is a cooperative handoff between children. An agent needs access to the tools and a chance to checkpoint. Stale quota or an abrupt limit can interrupt work first. The router never swaps logins or migrates a running process.

## Local data and development

The router reads provider metadata and usage windows from `~/.t3/userdata/settings.json` and `~/.t3/caches/<instanceId>.json`. It also checks Windows AppData and macOS Application Support. Set `T3_HOME` to the T3 data directory before `init` for a custom location. It never opens provider credential files or calls provider APIs. Rules and a bounded, locked `state.json` live under `~/.t3-router` (override with `T3_ROUTER_HOME`).

Manual edits to `rules.json` refresh the existing guide while the UI or server runs. If both are stopped, `t3-router init` refreshes it. Named tasks keep limited model and routing context in `state.json` after reservation expiry. Reporting their result with the same `task_id` removes it.

[GitHub Actions](https://github.com/Hike-12/Codex-30-router/actions/workflows/ci.yml) runs pytest and smoke-tests `install`, `init`, `doctor`, link removal and the local UI on macOS and Windows with Python 3.11 and 3.13.

From a checkout with Python 3.11+, use `pipx install .` for a persistent install or `uvx --from . t3-router status` for a preview. For development, run these commands in a virtual environment.

```sh
python -m pip install -e ".[dev]"
python -m pytest
python -m mypy
python -m ruff check src tests
```
