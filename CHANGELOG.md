# Changelog

## v0.1.3

`hage setup` sets hage up for the agents you have, and the installer runs it.

- `hage setup` (new) runs the automatic fixes of the `hage doctor` checks that fail: the ACP
  adapters, the hooks and skills of each agent on the machine (claude, codex, omp, pi), Toad, the
  update check, and on macOS the daemon and `hage web` at login. A second run prints "nothing to
  set up".
- Each install outside hage (`npm install -g ...`, `brew install node`, the Homebrew installer,
  `xcode-select --install`) asks [Y/n] on the terminal first. `--yes` or `HAGE_YES=1` answers yes.
  With no terminal, or after a no, setup names the command. On Linux it prints the apt command and
  never runs sudo.
- `install.sh` ends with `hage setup`. `HAGE_NO_SETUP=1` skips it.
- `hage doctor`: an agent that is not on the machine is one "not installed" line, not a FAIL row.
  A version newer than the tested range is "untested", not "broken". The Herdr row says how to
  start Herdr.
- Toad installs on the Python that hage runs on, also in `hage upgrade` (Toad 0.6.20 needs 3.14).

## v0.1.2

A guided setup in the installer.

- After the install, `install.sh` sets hage up and asks first, on the terminal. It offers to
  install what hage needs for the agents you have: the Xcode Command Line Tools, Homebrew and
  Node.js on macOS, the Claude adapter (`claude-agent-acp`), the hage hooks for `claude` and
  `codex`, Toad, and on macOS the daemon and `hage web` at login. It ends with what it set up and
  the steps left for you. `HAGE_YES=1` answers yes; `HAGE_NO_SETUP=1` skips the setup.

## v0.1.1

Fixes and checks after the first release.

- `install.sh` and `hage doctor` name a missing `git` or `python3`, and the command to install
  it (`xcode-select --install` on macOS, `sudo apt install` where `apt-get` is found). A macOS stub
  that only opens the install dialog counts as missing.
- On macOS, the LaunchAgents of the daemon and `hage web` now carry the agent home folders that
  your shell sets (`CODEX_HOME`, `CLAUDE_CONFIG_DIR`, the cursor and XDG folders, `OPENCODE_DB`).
  A daemon under launchd now uses the same codex, cursor and opencode homes as one that you start
  by hand. Run `hage daemon install --force` and `hage web install --force` to write them.
- `hage doctor` checks the on-disk format of claude, omp, pi, agy, codex and cursor, and warns when
  an agent writes a format that hage does not read.
- `hage doctor` tells you when macOS does not let `terminal-notifier` show notifications.
- `hage web` shows the skills that a session used as beads on its node, with a card for each and a
  Settings tab for the icons.
- `hage web` fits its layout to the window, also with a scrollbar, and shows a failed schedules
  read in the Table, Agenda and Cards views.
- A cursor stop cancels a running turn first. A codex steer into a turn that just ended reports the
  session as idle; any other failed steer is refused with its error. An ask wait ends when the turn
  ends with no ask.

## v0.1.0

The first release of hage on PyPI.

hage is a daemon that owns your coding-agent sessions, a CLI that talks to it, and a browser page
(`hage web`) that shows the fleet. It runs on macOS and Linux.

- Create, prompt, steer, cancel, stop and resume sessions of claude, omp, pi, agy, codex, cursor
  and opencode, from one CLI or from `hage web`.
- Answer the permission requests and the questions of your agents in one list: `hage pending` and
  `hage allow`, or `hage web`.
- See and answer the sessions that you start in a terminal: `hage hook install --agent <agent>`.
- Group sessions by task, across repos and worktrees.
- Continue the sessions that a daemon stop ended: `hage resume --interrupted`.
- Run a prompt, a new session, a message or a command on a clock with schedules.
- Install with `install.sh`, see what is missing with `hage doctor`, move to a newer release with
  `hage update`, and remove hage with `hage uninstall`.

Install:

```sh
curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh
```
