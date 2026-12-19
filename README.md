# t3-router

Pick a T3 Code provider, model, and reasoning level for each delegated task. With otherwise equal quotas, a seat with 60% left beats one with 40%. Weekly headroom, upcoming resets, and recent work also affect the choice.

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

On either OS, confirm the path shown by `t3-router install`. It verifies the seven MCP tools, creates missing rules, and adds or replaces only `mcpServers.t3-router`. Set `T3_HOME` first if you use a custom T3 data directory. Start a **new thread** in T3 Code and paste the [orchestrator prompt](ORCHESTRATOR_PROMPT.md).

- `t3-router install --dry-run` previews the change and checks stdio without writing files.
- `t3-router install --yes` skips the confirmation prompt for unattended setup.
- Before changing existing settings, the router saves a timestamped `settings.json.bak-<timestamp>` beside the file. **Keep backups private** because they contain the original settings, including any tokens. The router refuses malformed JSON. An unchanged registration needs no backup.

### Update

Close T3 Code and running router panels first, especially on Windows where running executables can be locked. In a separate terminal, run `t3-router update`, then open a **new T3 Code thread**. The command reports the version and available Git revision before and after.

- With uv, it runs `uv tool upgrade t3-router`. On macOS a failed upgrade triggers a forced reinstall from Git. Windows locks the running launcher, so the router retries the upgrade once. If that fails, run the printed reinstall command after the router exits.
- If you installed with `pipx install git+https://github.com/Hike-12/Codex-30-router.git`, it runs `pipx upgrade t3-router`.
- Editable installs stay under your control. Check `git status` and run `git pull --ff-only` from a clean checkout when ready.

**Upgrading from the earlier ZIP installer or a version without these commands?** Run this once on either OS, then use `t3-router update` for future releases.

```sh
uv tool install --force --reinstall --python 3.13 git+https://github.com/Hike-12/Codex-30-router.git
t3-router install
```

### Local control panel

`t3-router ui` opens your browser on a free port at `127.0.0.1`. Use `t3-router ui --no-open` to print the URL only, or add `--port 8765` to choose a port. Use the exact printed address. Keep the terminal running and press Ctrl+C to stop. The page includes a temporary API token, so keep the page source private.

- **Provider pool** refreshes every 15 seconds. Inspect quota, reset timers, recent work, and cooldowns. **Clear cooldown** removes only the local hold. It does not reset provider limits.
- **Rules editor** lets you restrict families, exclude instances, adjust scoring, set model and thought-level preferences, and define keyword or tag overrides. **Save changes** validates the edit before writing `~/.t3-router/rules.json`.
- **Route tester** previews the exact delegation target, score components, and fallbacks for saved rules. It leaves reservations and dispatch history untouched.
- **Setup** shows diagnostics and copies the configuration for the current installation. No web build or extra packages are needed.

### Manual connection (optional)

Skip these setup steps if `t3-router install` succeeded.

1. `t3-router init` verifies seven tools over stdio, creates missing rules, and prints JSON. Use `init --dry-run` to skip file creation. The panel's **Setup** tab provides the same JSON.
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

5. Save and start a **new thread** in T3 Code so the MCP server loads. Paste the [orchestrator prompt](ORCHESTRATOR_PROMPT.md) for delegation. Trivial questions stay in the parent. Other tasks use the selected `target` with T3's native `delegate_task`.

For a read-only [inline view](https://github.com/pingdotgg/t3code/blob/main/docs/user/html-renders.md), ask **“Call get_dashboard_html and show the result inline.”** Compatible hosts display the MCP App. Otherwise the parent can pass the returned HTML to `html_preview` and `html_render`. Call again to refresh. The local web server can be stopped.

## Check provider health

Run `t3-router doctor` to check Python, the launcher, T3 home, MCP registration, enabled and disabled instances, installation and sign-in flags, model preferences, quota freshness, and cooldowns. It reports next steps without changing settings or reserving seats. Refresh **Settings > Providers** in T3 if the snapshots are out of date.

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

[GitHub Actions](https://github.com/Hike-12/Codex-30-router/actions/workflows/ci.yml) runs pytest and smoke-tests `install`, `init`, `doctor` and the local UI on macOS and Windows with Python 3.11 and 3.13.

From a checkout with Python 3.11+, use `pipx install .` for a persistent install or `uvx --from . t3-router status` for a preview. For development, run these commands in a virtual environment.

```sh
python -m pip install -e ".[dev]"
python -m pytest
python -m mypy
python -m ruff check src tests
```
