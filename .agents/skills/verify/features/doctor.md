# Doctor problems

`hage doctor --problems` prints only the failing and warning rows of the diagnosis, or `all checks pass`. The rows also say what an update leaves for a person: a PARTIAL claude hook, an omp or pi process with an older extension loaded (by pid), and a Watch in Herdr view that runs the code from before the change. The Toad and pi-acp rows check the versions that hage pins.

## Sub-features

- `doctor-problems`: `--problems` lists no `ok` row, and each row it lists is `warn` or `FAIL`.
- `doctor-partial`: a claude hook without one observed event is PARTIAL: the row says so and gives `hage hook install --agent claude`.
- `doctor-watch`: a `hage watch` process that started before hage's code last changed is named by pid, with the fix to open Watch in Herdr again.
- `doctor-pins`: `Toad is the pinned version 0.6.20` and `pi-acp is the pinned version 0.0.34` are `ok` when the installed versions match the pins.
- `doctor-fresh-home`: on a `HAGE_HOME` that does not exist yet (the first command after an install), every built-in extension loads: no `failed to load` line and no `extensions` FAIL row. The search extension does not open `search.db` there.
- `doctor-dependencies`: for a source install, the required row "The checkout's dependencies are installed" is `ok` when every declared dependency is in the tool venv. When one is not, the row is `FAIL`, its check line says `dependencies: broken (<name> missing)` (or `<name> <version> installed, needs <specifier>`) with the fix `run hage update`, and `hage doctor` exits 1. A release install shows `n/a`. `hage web` and `hage daemon` print one line with the same fix when it is broken, and no traceback.
- `doctor-install`: the row "Update this install with `hage update`" has an `install:` line with the `hage --version` label. `ok` line for a release or a clean `main` checkout (`install: ok; looked for the install channel, found 0.1.0 (release)`); `warn` for a checkout with tracked changes or off `main` (the reason: `hage update will not pull this checkout`); `warn` for an unmanaged copy, with the `install.sh` one-liner as its fix.
- `doctor-cursor-rows` (#865, #860): the checks `cursor-store`, `cursor-process-files` and `cursor-login` print under the rows "Read full cursor-agent chats", "See which cursor-agent sessions are running" and "Create, prompt and resume cursor-agent sessions", and only when they fail. On Linux `cursor-process-files` is `broken` (its process files are unreadable, NOFD); `cursor-login` is `unknown` ("cannot tell") for an older cursor-agent that has no JSON status.
- `doctor-daemon-stopped` (#909): after `hage daemon stop`, the required row "The daemon is started, not stopped on purpose" is `FAIL` with `daemon-stopped: broken (hage daemon stop ran, so no command starts the daemon)` and the fix `hage daemon start`.
- `doctor-web-launchd` (#908): the macOS row "Keep hage web up at login, with its LaunchAgent" is `n/a` ("none installed") with no plist, and `warn` with the fix `hage web install` when the plist runs another python or its job is not loaded.
- `doctor-extension-off` (#431): an adapter extension switched off while the daemon runs its agents shows `off   <id>` in the full `hage doctor`, with `off at the next daemon start; until then the daemon runs its agents`. `--problems` hides `off` rows.
- `doctor-extension-broken` (#940): an adapter extension that becomes `failed` or `skipped` after a reload, while the daemon runs its agents, keeps its `FAIL` or `warn` row and its reason line, and has `not loaded at the next daemon start; until then the daemon runs its agents` as the next line. The exit code does not change. With the daemon stopped, the line is not there.

## How to get to it (user POV)

- CLI: `hage doctor --problems`, and `hage doctor` for the full list.
- Page: none; the doctor is a CLI command.

## Driving it with vh

Preconditions: the baseline in `README.md`. The instance's HOME is scratch, so the claude hook is installed and edited there and nothing live changes.

- `"$VH" record doctor-problems "$VH" hage doctor --problems`: the output has no `  ok ` row.
- `"$VH" hage hook install --agent claude`, then remove the `PreToolUse` event from `$HV_ROOT/home/.claude/settings.json`; `"$VH" record doctor-partial "$VH" hage doctor --problems` shows `Answers given at claude's own dialog reach hage` with `PARTIAL:`.
- `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name dr-one`, then start `"$VH" hage watch <id>` in the background and touch a `.py` file under `app/src/hage/` after it starts; `"$VH" record doctor-watch "$VH" hage doctor --problems` names `watch (pid <its pid>)`. Stop that pid by number.
- `"$VH" record doctor-pins "$VH" hage doctor | grep pinned`: `ok` for Toad 0.6.20 and pi-acp 0.0.34 when the installed versions are the pins.
- `"$VH" record doctor-fresh-home bash -c "env -i HOME=$HV_ROOT/home-fresh HAGE_HOME=$HV_ROOT/fresh PATH=/usr/bin:/bin TMPDIR=$HV_ROOT/tmp HAGE_INFERENCE=off <worktree>/app/.venv/bin/python -m hage doctor --problems"`: the output has no `failed to load`, and `$HV_ROOT/fresh/search.db` does not exist. `$VH hage` always uses the instance's own home, which exists, so this one runs `env -i` with a new `HAGE_HOME` under `$HV_ROOT`.
- `"$VH" record doctor-install-unmanaged "$VH" hage doctor --problems`: the vh instance is unmanaged, so the output has `warn  Update this install with` and `install: broken (hage was not installed by uv, so \`hage update\` cannot update it)`, then `fix:` with the `curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh` one-liner.
- `doctor-dependencies`: `"$VH" hage doctor` always shows this row `n/a` (the vh venv is unmanaged). Use the scratch source install of [Install channel](./install-channel.md): remove a dependency from its tool venv (`uv pip uninstall --python "$HV_ROOT/tools-src/hage/bin/python" websockets`), then `"$VH" record doctor-dependencies env -i PATH=/usr/bin:/bin HOME="$HV_ROOT/home" HAGE_HOME="$HV_ROOT/h-src" "$HV_ROOT/bin-src/hage" doctor`. The row shows `FAIL`, its check line `dependencies: broken (websockets missing)`, and `run \`hage update\``; the exit code is 1. Put the dependency back with `uv pip install --python <the same python> websockets`, not `hage update`: an update of that install acts on the worktree it was installed from.
- `doctor-extension-off`: `"$VH" hage extensions off agy`, then `"$VH" record doctor-ext-off "$VH" hage doctor` shows `off   agy` and its `off at the next daemon start` line. `"$VH" hage extensions on agy` after.
- `doctor-extension-broken`: copy a built-in adapter extension, without its `__pycache__`, to the instance's local extensions folder (`mkdir -p "$HV_ROOT/h/extensions" && cp -R app/src/hage/extensions/agy "$HV_ROOT/h/extensions/agy" && rm -rf "$HV_ROOT/h/extensions/agy/__pycache__"`; the local copy shadows the built-in). Then append `raise RuntimeError('broken')` to the copy's `daemon.py` (or add `"needs": {"nowhere": 1}` to its `extension.json`). `"$VH" hage extensions reload`; `"$VH" rpc agent.list '{}'` still lists `agy`. Then `"$VH" record doctor-ext-broken "$VH" hage doctor` shows `warn  agy` (a failed local copy is `warn`; only a failed built-in is `FAIL`), the `failed:` (or `needs nowhere`) line and the `not loaded at the next daemon start` line under it. Remove the copy and reload after.
- `doctor-install`: in the scratch release install of [Install channel](./install-channel.md), run its `hage` with a clean environment, the scratch `HOME` and its own scratch `HAGE_HOME` (not the instance's `h/`), so it reads no live `~/.hage`: `"$VH" record doctor-install-ok env -i PATH=/usr/bin:/bin HOME="$HV_ROOT/home" HAGE_HOME="$HV_ROOT/h-rel" "$HV_ROOT/bin-rel/hage" doctor`. It prints `install: ok; looked for the install channel, found 0.1.0 (release)` under `Update this install with`.
- `doctor-cursor-rows`: `"$VH" record doctor-cursor-rows "$VH" hage doctor`. A check id prints only when the check fails. A readable store shows `ok    Read full cursor-agent chats`; a synthetic broken `store.db` adds `cursor-store: broken (…)` under it. `ok    See which cursor-agent sessions are running` on macOS. With no login in the scratch HOME, `FAIL  Create, prompt and resume cursor-agent sessions` with `cursor-login: broken (not signed in)`, and the exit code is 1.

## Gotchas

- Run the CLI only through `"$VH" hage`. A bare `hage` on PATH can be the user's own install, and `"$VH" record` runs its arguments as given.
- The Watch check reads every process on the machine, not only the instance's: it also counts the `hage watch` and `acp-proxy` processes of other hage homes. Read the pids that it names, and stop only your own by its exact pid.
- The pi-acp version comes from its npm package manifest, because `pi-acp --version` prints nothing.
