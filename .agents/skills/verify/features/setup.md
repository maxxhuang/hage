# Setup

`hage setup` sets hage up for the coding agents the machine has: it runs the automatic fix (`Fix.auto`) of each unmet `hage doctor` check once, asks first for a change outside hage's folders, and prints `Set up:` and `Left for you:` (#672). An agent that hage cannot find is "not installed" in `hage doctor`, not a failure.

## Sub-features

- `setup-hooks`: for each present agent, hage's hook and skill are installed as `hage hook install --agent <agent>` does; a rerun changes nothing. In a home that is not the default, with no `HAGE_<AGENT>_SKILLS`, setup installs only the hook (`installed hage's claude hook`), the doctor's `<agent>-hage-skill` row is `n/a`, and a rerun prints `nothing to set up` (#1270).
- `setup-npm`: with claude present and no `claude-agent-acp`, setup asks `Install the Claude adapter (claude-agent-acp) now with: npm install -g @agentclientprotocol/claude-agent-acp? [Y/n]` and runs it; pi gets `pi-acp@0.0.34` the same way.
- `setup-node`: with no npm and Homebrew there (`brew` on `PATH`, else `/opt/homebrew/bin/brew` or `/usr/local/bin/brew`; `HAGE_BREW_PATHS` replaces the two), setup asks to run `brew install node` first, once for all adapters. With no Homebrew on macOS, it asks to install Homebrew first. On Linux it never runs `sudo`; the step is a `Left for you:` line.
- `setup-xcode`: on macOS, a missing `git` or `python3`, or a `/usr/bin` stub, offers `xcode-select --install`, and says to run `hage setup` again.
- `setup-toad`: Toad at its pin with `uv tool install`, when uv is on `PATH`.
- `setup-update-check`: the first update check runs unless it is off.
- `setup-service`: on macOS and the default home, the daemon and web LaunchAgents are installed and loaded; a rerun does not restart them; `--no-service` skips them.
- `setup-consent`: the start line `hage will set up: ... Go on? [Y/n]` (empty is yes; `n` skips the fixes inside hage's folders), one question for each outside fix, `--yes` and `HAGE_YES=1` for no question, and with no terminal each outside fix is a `Left for you:` line with its command.
- `setup-refuse-agent`: an agent session that runs `hage setup` gets `never allowed for agent sessions` and nothing changes.
- `setup-absent`: an agent with no binary and no data folder is listed as `not installed: ...`, with no fix asked.

## How to get to it (user POV)

- `install.sh` only calls it: `hage setup` with stdin on `/dev/null`, as its last step (see [Install script](./install-sh.md)); `HAGE_NO_SETUP=1` skips it, and `HAGE_YES` and `HAGE_TTY` reach it.
- By hand: `hage setup`, `hage setup --yes`, `hage setup --no-service`.
- `hage doctor` rows whose fix hage can do say `hage setup`.

## Driving it with vh

Preconditions: a vh instance (`"$VH" up`) and the baseline in `README.md`. Never run `hage setup` against the real `HOME`: it writes hooks, runs `npm install -g`, and a real `launchctl` under a scratch `HOME` boots out the live `com.hage.daemon` and `com.hage.web` jobs.

- Make a scratch `HOME` and a folder of fakes that goes first on `PATH`: `fake/claude` (a script that prints a version), `fake/npm` and `fake/brew` (scripts that append their arguments to `$HV_ROOT/tools.log`; the fake `brew install node` copies the fake `npm` into `fake/`), `fake/uv`, and `fake/launchctl` (a script that appends its arguments to `$HV_ROOT/launchctl.log` and exits 0). Point `HAGE_LAUNCH_AGENTS_DIR` at `$HV_ROOT/LaunchAgents`.
- Put the call in a small script file, because `"$VH" record` cannot run a shell function. It runs `env -i HOME="$HV_ROOT/home" PATH="$HV_ROOT/fake:/usr/bin:/bin" HAGE_LAUNCH_AGENTS_DIR=... HAGE_BREW_PATHS=/nonexistent "$HV_REPO/app/.venv/bin/hage" --home "$HV_ROOT/hage-home" setup "$@"`, so that no real Homebrew or `npm` is found. Do not use `hage-home` as the default home: a LaunchAgent serves the default home only, so pass `--no-service` unless the run is about `setup-service`.
- `setup-npm` and `setup-node`: `"$VH" record setup-npm sh "$HV_ROOT/setup.sh" --yes`. Expect `installed claude-agent-acp with npm` under `Set up:`, `$HV_ROOT/tools.log` holding `brew install node` once and then each `npm install -g`, and a second run that prints `nothing to set up`.
- `setup-consent`: answer from a file with `HAGE_TTY="$HV_ROOT/answers"` (one `y` or `n` for each question). Expect the question text with the exact command, and `Left for you:` with the command after an `n`. With `HAGE_TTY=/nonexistent` and no `--yes`: the outside fixes are `Left for you:` lines that say `no terminal`.
- `setup-hooks`: after the run, `"$VH" hage hook status` (or the settings file under the scratch `HOME`) lists hage's entry; a second run adds no backup file.
- `setup-service`: run without `--no-service` with `HAGE_LAUNCH_AGENTS_DIR` set and the fake `launchctl` first on `PATH`. Expect both plists in the folder, the fake's log with a bootstrap for each label, and a second run with no new bootout.
- `setup-refuse-agent`: from an agent session (see [Agent CLI](./agent-cli.md)) run `hage setup --yes`; expect exit 1 and no change.

## Gotchas

- The output of each outside fix goes to the fake only if the fake is first on `PATH`; with a real `brew` on `PATH`, `hage setup` runs it. Use `env -i`.
- `HAGE_YES=1` in the environment answers every question, also from the installer.
- A real macOS run (the Homebrew installer, `xcode-select --install`) is not driven here; `app/tests/test_setup.py` proves those paths with fake binaries.
- The Linux systemd unit is not set up by `hage setup` (not measured).
