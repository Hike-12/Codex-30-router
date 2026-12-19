# Codex 30 Router

A planned Python MCP server for choosing a T3 Code delegation target based on the task, available models, and cached quota. T3 Code still launches the delegated task through its native `delegate_task` tool.

## Installation status

The router is in pre-implementation. You can prepare T3 Code and clone this repository now. The router install commands below are planned for when the Python package is available.

### Prepare on Windows or macOS

1. [Install T3 Code](https://github.com/pingdotgg/t3code/blob/main/docs/user/install.md). Enable and sign in to the providers you want to use under **Settings → Providers**.
2. Install either [uv](https://docs.astral.sh/uv/getting-started/installation/) or [pipx](https://pipx.pypa.io/stable/). Confirm that `uvx --version` or `pipx --version` runs in a new terminal.
3. Clone the repository:

   ```sh
   git clone https://github.com/Hike-12/Codex-30-router.git
   cd Codex-30-router
   ```

### Planned install from a checkout

Once the checkout contains `pyproject.toml` and the router package, run either command from the repository root:

```sh
uvx --from . codex-30-router --help
```

```sh
pipx install .
codex-30-router --help
```

The uvx command runs the package in an isolated environment. The pipx command installs an executable you can reuse from any directory.

### Planned T3 Code setup

After installation, open **Settings → Tools** and add a local MCP server on the environment that runs your agents. For a pipx installation, use `codex-30-router` as the command. For uvx, use `uvx` as the command, with `--from`, the absolute path to your checkout, and `codex-30-router` as three separate arguments. If the T3 Code process cannot find the executable on PATH, use the executable's absolute path. Start a new agent session to pick up the server. [T3 Code MCP server setup](https://github.com/pingdotgg/t3code/blob/main/docs/user/tools.md)

The planned defaults read T3 Code's `.t3/userdata/settings.json` and `.t3/caches/` under the home directory of the account running the MCP server. For a remote T3 environment, install the router on that machine so it can see the correct settings and caches.
