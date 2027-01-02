# Uninstall

`hage uninstall` (#679) stops hage's daemon and `hage web`, removes the hook entries, shims and skill files that hage wrote into each agent, and removes the tool. A dry run lists that plan and changes nothing. `--purge` also removes the hage home.

## Sub-features

- `uninstall-dry-run`: the plan lists the claude hook entry, the shim and the claude skill file; all stay on disk and the daemon still answers.
- `uninstall-dry-run-purge`: `hage uninstall --dry-run --purge` prints `remove  <HAGE_HOME> (--purge)` in place of `kept    <HAGE_HOME> (sessions and the store; --purge removes it)`.
- `uninstall-unmanaged`: a real run of a hage that uv did not install refuses before it changes anything.
- `uninstall-run`: a real run stops `hage web` and the daemon, removes the listed entries, and keeps the hage home. It needs a uv tool install (see Gotchas).
- `uninstall-tool`: in the default home, the tool is removed with `uv tool uninstall hage`. It needs a uv tool install in a home that is the default.

## How to get to it (user POV)

- CLI only: `hage uninstall --dry-run`, then `hage uninstall --yes`. Without a terminal, a real run needs `--yes`.

## Driving it with vh

Preconditions: the baseline in `README.md`.

- Install the claude hook: `"$VH" hage hook install --agent claude`. It writes into the scratch `HOME`.
- Record the plan: `"$VH" record uninstall-dry-run "$VH" hage uninstall --dry-run`. The output names the claude settings file, the shim under `$HV_ROOT/h` and the claude skill file, and it says that the tool is kept. The lines are `stop    hage web (pid N)`, `stop    the daemon (pid N)`, an `agent   claude` header, then, indented by two spaces, `entry    <home>/.claude/settings.json`, `remove   <h>/claude-permission-request.py` and `remove   <home>/.claude/skills/hage/SKILL.md`; then `kept    the hage tool: only the default home (~/.hage) removes it`, `kept    <HAGE_HOME> (sessions and the store; --purge removes it)`, `kept    <home>/.local/state/hage (the cost ledger, shared by every home)` and `dry run: nothing changed`.
- Record `"$VH" record uninstall-dry-run-purge "$VH" hage uninstall --dry-run --purge`: the home line is `remove  <HAGE_HOME> (--purge)`. The home stays. `"$VH" hage hook status` must still say `claude: available — …`: check for `available` (the removed state says `not installed`, which also holds the word `installed`).
- LaunchAgents in the plan: with a scratch `$LA` folder and the fake `launchctl` (see `daemon-launchd.md`), and placeholders `$LA/com.hage.web.plist` and `$LA/com.hage.daemon.plist`, `"$VH" record uninstall-dry-run-launchd "$VH" hage uninstall --dry-run` names neither `com.hage.web` nor `com.hage.daemon`: a LaunchAgent serves the default home only, and the instance is another home (#920). Both placeholders stay and `$HV_ROOT/bin/launchctl.calls` does not exist. The plan lines of the default home (`unload  launchd job com.hage.web (the web LaunchAgent)`, then `remove  <plist>`) are proven by `app/tests/test_uninstall.py`.
- Record the refusal: `"$VH" record uninstall-refused-unmanaged "$VH" hage uninstall --yes`. The instance runs from a `uv sync` venv with no uv receipt, so stderr says `hage uninstall: this hage was not installed by uv, so hage cannot remove it. Remove it with the tool that installed it.`, the exit code is 1, and the claude settings file still holds the hage entry. The refusal comes before the `--yes` gate.

## Gotchas

- `vh` runs from a venv with no uv receipt. Its real run therefore refuses, and nothing changes. The real run and the tool step need hage installed as a uv tool, in a home that is the default (a scratch `HOME` with no `HAGE_HOME`). `vh` cannot make that home. The run in that home is proven by `app/tests/test_uninstall.py`, which stubs the stop and the `uv` call.
- The uninstall stops only the PIDs it verifies with `ps`: the daemon pid from its `daemon.ping` reply, and each `hage web` named by a `web-<port>.pid` file in the home. It never stops a process by name.
- A LaunchAgent that restarts the daemon is not in the instance. Do not add one.
