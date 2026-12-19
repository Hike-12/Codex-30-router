# T3 Code agent setup

Run `t3-router install` once and start a new T3 Code thread. The parent and children share the generated `~/.t3-router/T3_ROUTER_RULES.md`. Use `t3-router ui` to change preferences. Keep the generated guide as the single copy of your routing instructions.

## Check automatic loading

1. Run `t3-router doctor`. Look for a current guide, a registered MCP server and a linked file for the parent. Only existing global files are edited. Create the relevant file if missing, then use **Setup & help > Link rules**.
2. Start a new thread. Ask which routing preferences it loaded. A trivial question should stay in the parent. A nontrivial delegated task should use `pick_best_route` and pass the selected `target` to T3's native `delegate_task`.
3. If a custom provider home skips the global file, check whether the client honors MCP initialization instructions. The server supplies the validated guide when at least one file is linked. Each child also needs access to t3-router and the same router home to exchange checkpoints.

For a host that ignores both mechanisms, add this single pointer once to the instructions it actually reads. Substitute your configured directory if you set `T3_ROUTER_HOME`.

> When T3 Code routing tools are available, read and follow `~/.t3-router/T3_ROUTER_RULES.md`.

Remove installed pointers with `t3-router uninstall-rules` and open a new thread. It leaves the MCP registration, routing settings, checkpoints and other agent text intact.
