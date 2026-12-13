# Doctor problems

`hage doctor --problems` prints only the failing and warning rows of the diagnosis, or `all checks pass`. The rows also say what an update leaves for a person: a PARTIAL claude hook, an omp or pi process with an older extension loaded (by pid), and a Watch in Herdr view that runs the code from before the change. The Toad and pi-acp rows check the versions that hage pins.

## Sub-features

- `doctor-problems`: `--problems` lists no `ok` row, and each row it lists is `warn` or `FAIL`.
- `doctor-partial`: a claude hook without one observed event is PARTIAL: the row says so and gives `hage hook install --agent claude`.
- `doctor-watch`: a `hage watch` process that started before hage's code last changed is named by pid, with the fix to open Watch in Herdr again.
- `doctor-pins`: `Toad is the pinned version 0.6.20` and `pi-acp is the pinned version 0.0.34` are `ok` when the installed versions match the pins.
- `doctor-fresh-home`: on a `HAGE_HOME` that does not exist yet (the first command after an install), every built-in extension loads: no `failed to load` line and no `extensions` FAIL row. The search extension does not open `search.db` there.
- `doctor-dependencies`: for a source install, the row "The checkout's dependencies are installed" is `ok` when every declared dependency is in the tool venv, and `broken` with the reason `<name> missing` (or `<name> <version> installed, needs <specifier>`) and the fix `run hage update` when one is not. A release install shows `not applicable`. `hage web` and `hage daemon` print one line with the same fix when it is broken, and no traceback.
- `doctor-install`: the row "Update this install with `hage update`" has an `install:` line with the `hage --version` label. `ok` line for a release or a clean `main` checkout (`install: ok; looked for the install channel, found 0.1.1 (release)`); `warn` for a checkout with tracked changes or off `main` (the reason: `hage update will not pull this checkout`); `warn` for an unmanaged copy, with the `install.sh` one-liner as its fix.

## How to get to it (user POV)

- CLI: `hage doctor --problems`, and `hage doctor` for the full list.
- Page: none; the doctor is a CLI command.

- `doctor-cursor-rows` (#865, #860): `cursor-store`, `cursor-process-files` and `cursor-login` rows of `hage doctor`. On Linux `cursor-process-files` is `broken` (its process files are unreadable, NOFD); `cursor-login` is `unknown` ("cannot tell") for an older cursor-agent that has no JSON status.

## Driving it with vh

Preconditions: the baseline in `README.md`. The instance's HOME is scratch, so the claude hook is installed and edited there and nothing live changes.

- `"$VH" record doctor-problems "$VH" hage doctor --problems`: the output has no `  ok ` row.
- `"$VH" hage hook install --agent claude`, then remove the `PreToolUse` event from `$HV_ROOT/home/.claude/settings.json`; `"$VH" record doctor-partial "$VH" hage doctor --problems` shows `Answers given at claude's own dialog reach hage` with `PARTIAL:`.
- `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name dr-one`, then start `"$VH" hage watch <id>` in the background and touch a file under `app/src/hage/` after it starts; `"$VH" record doctor-watch "$VH" hage doctor --problems` names `watch (pid <its pid>)`. Stop that pid by number.
- `"$VH" record doctor-pins "$VH" hage doctor | grep pinned`: `ok` for Toad 0.6.20 and pi-acp 0.0.34 when the installed versions are the pins.
- `"$VH" record doctor-fresh-home bash -c "env -i HOME=$HV_ROOT/home-fresh HAGE_HOME=$HV_ROOT/fresh PATH=/usr/bin:/bin TMPDIR=$HV_ROOT/tmp HAGE_INFERENCE=off <worktree>/app/.venv/bin/python -m hage doctor --problems"`: the output has no `failed to load`, and `$HV_ROOT/fresh/search.db` does not exist. `$VH hage` always uses the instance's own home, which exists, so this one runs `env -i` with a new `HAGE_HOME` under `$HV_ROOT`.
- `"$VH" record doctor-install-unmanaged "$VH" hage doctor --problems`: the vh instance is unmanaged, so the output has `warn  Update this install with` and `install: broken (hage was not installed by uv, so \`hage update\` cannot update it)`, then `fix:` with the `curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh` one-liner.
- `"$VH" record doctor-dependencies "$VH" hage doctor`: on the scratch source install with a dependency removed from its tool venv (see [Upgrade install](./upgrade.md), Source dependencies), the row shows `broken`, `websockets missing`, and `run \`hage update\``. Restore it with `hage update` and run the command again: the row is `ok`.
- `"$VH" record doctor-install-ok`: in the scratch release install of [Install channel](./install-channel.md), `hage doctor` prints `install: ok; looked for the install channel, found 0.1.1 (release)` under `Update this install with`.

## Gotchas

- Run the CLI only through `"$VH" hage`. A bare `hage` on PATH can be the user's own install, and `"$VH" record` runs its arguments as given.
- The Watch check reads every process on the machine, not only the instance's. Stop only the pid that it names.
- The pi-acp version comes from its npm package manifest, because `pi-acp --version` prints nothing.
- `"$VH" record doctor-cursor-rows "$VH" hage doctor | grep cursor`: the `cursor-store` row (`ok`, or `broken` with a synthetic `store.db`), `cursor-process-files` (`ok` on macOS) and `cursor-login` (`ok` when signed in, `broken` "not signed in" when the scratch HOME has no login).
