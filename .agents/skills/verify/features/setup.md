# Setup

`hage setup` sets hage up for the coding agents the machine has: it runs the automatic fix (`Fix.auto`) of each unmet `hage doctor` check once, asks first for a change outside hage's folders, and prints `Set up:` and `Left for you:` (#672). An agent that hage cannot find is "not installed" in `hage doctor`, not a failure.

## Sub-features

- `setup-hooks`: for each present agent, hage's hook and skill are installed as `hage hook install --agent <agent>` does; a rerun changes nothing. In a home that is not the default, with no `HAGE_<AGENT>_SKILLS`, setup installs only the hook (`installed hage's claude hook`), the doctor row "The hage skill in <agent>" (feature `<agent>-hage-skill`, check `<agent>-skill-file`) is `n/a`, and a rerun prints `nothing to set up` (#1270).
- `setup-npm`: with claude present and no `claude-agent-acp`, setup asks `Install the Claude adapter (claude-agent-acp) now with: npm install -g @agentclientprotocol/claude-agent-acp? [Y/n]` and runs it; pi gets `pi-acp@0.0.34` the same way.
- `setup-node`: with no npm and Homebrew there (`brew` on `PATH`, else `/opt/homebrew/bin/brew` or `/usr/local/bin/brew`; `HAGE_BREW_PATHS` replaces the two), setup asks to run `brew install node` first, once for all adapters. With no Homebrew on macOS, it asks to install Homebrew first. On Linux it never runs `sudo`; the step is a `Left for you:` line.
- `setup-xcode`: on macOS, a missing `git` or `python3`, or a `/usr/bin` stub, offers `xcode-select --install`, and says to run `hage setup` again.
- `setup-toad`: Toad at its pin with `uv tool install`, when uv is on `PATH`.
- `setup-update-check`: the first update check runs unless it is off.
- `setup-service`: on macOS and the default home, the daemon and web LaunchAgents are installed and loaded; a rerun does not restart them; `--no-service` skips them.
- `setup-consent`: the start line `hage will set up: ... Go on? [Y/n]`, which names the fixes inside hage's folders, for example `claude hook, Toad` when Toad is missing (empty is yes; `n` skips the fixes inside hage's folders), one question for each outside fix, `--yes` and `HAGE_YES=1` for no question, and with no terminal each outside fix is a `Left for you:` line with its command.
- `setup-refuse-agent`: an agent session that runs `hage setup` gets `never allowed for agent sessions` and nothing changes.
- `setup-absent`: an agent with no binary and no data folder is listed as `not installed: ...`, with no fix asked.

## How to get to it (user POV)

- `install.sh` only calls it: `hage setup` with stdin on `/dev/null`, as its last step (see [Install script](./install-sh.md)); `HAGE_NO_SETUP=1` skips it, and `HAGE_YES` and `HAGE_TTY` reach it.
- By hand: `hage setup`, `hage setup --yes`, `hage setup --no-service`.
- `hage doctor` rows whose fix hage can do say `hage setup`.

## Driving it with vh

Preconditions: a vh instance (`"$VH" up`) and the baseline in `README.md`. Never run `hage setup` against the real `HOME`: it writes hooks, runs `npm install -g`, and a real `launchctl` under a scratch `HOME` boots out the live `com.hage.daemon` and `com.hage.web` jobs.

- Make a scratch `HOME` and a folder of fakes that goes first on `PATH`. `env -i` drops `HV_ROOT`, so write absolute paths into each fake. `fake/claude` prints a version. `fake/npm` and `fake/brew` append their arguments to `$HV_ROOT/tools.log`; the fake `npm install -g` also writes an executable `fake/claude-agent-acp`, and the fake `brew install node` copies the fake `npm` into `fake/` (keep the fake `npm` out of `fake/` at the start for `setup-node`). `fake/uv` logs and writes `fake/toad`, which prints `0.6.20`. `fake/launchctl` is a link to the shared fake (see `SKILL.md`), with `REPO` from `. "$HV_ROOT/instance.env"`: `ln -s "$REPO/.agents/skills/verify/fakes/launchctl" "$HV_ROOT/fake/launchctl"`, which logs each call to `$HV_ROOT/fake/launchctl.calls`. Point `HAGE_LAUNCH_AGENTS_DIR` at `$HV_ROOT/LaunchAgents`.
- Put the call in a small script file, because `"$VH" record` cannot run a shell function. Take `REPO` from `. "$HV_ROOT/instance.env"`. The script runs `env -i HOME="$1" PATH="$HV_ROOT/fake:/usr/bin:/bin:/usr/sbin" HAGE_CLAUDE_SKILLS="$1/.claude/skills" HAGE_LAUNCH_AGENTS_DIR=... HAGE_BREW_PATHS=/nonexistent HAGE_INFERENCE=off HAGE_NOTIFY=off "$REPO/app/.venv/bin/hage" "$@"` (after a `shift`), so that no real Homebrew or `npm` is found. Pass `--home <scratch hage home> setup --no-service` unless the run is about `setup-service`: a LaunchAgent serves the default home only. Without `/usr/sbin` there is a `Left for you:` line for `lsof`.
- `setup-npm` and `setup-node`: `"$VH" record setup-npm sh "$HV_ROOT/setup.sh" <scratch HOME> --home <hage home> setup --no-service --yes`. Expect `Set up:` with Node.js, `installed claude-agent-acp with npm`, `installed hage's claude hook and skill` and `installed Toad 0.6.20 with uv`; `$HV_ROOT/tools.log` holding `brew install node` once, then `npm install -g @agentclientprotocol/claude-agent-acp` and `uv tool install --python 3.14 batrachian-toad==0.6.20`; and a second run that prints `nothing to set up`. Agents that are not on `PATH` show as `not installed: …; install one you want, then run: hage setup`.
- `setup-consent`: answer from a file with `HAGE_TTY="$HV_ROOT/answers"` (one `y` or `n` for each question). Expect `Left for you:` with the command after an `n` (`install claude-agent-acp with npm: npm install -g @agentclientprotocol/claude-agent-acp`). The questions are written into the same file, after the answers. With `HAGE_TTY=/nonexistent` and no `--yes`, the inside fixes still run (`hage will set up: claude hook.`) and each outside fix is a `Left for you:` line with `(no terminal to ask on)`.
- `setup-hooks`: after the run, `<scratch HOME>/.claude/settings.json` lists hage's entry; a second run adds no backup file. `"$VH" hage hook status` reads the instance's `HOME`, not the scratch one.
- `setup-service`: use the default home under a new scratch `HOME`: no `--home`, and no `HAGE_HOME`. The fake keeps its jobs in `fake/`, not in `HOME`: first run `rm -rf "$HV_ROOT/fake/launchctl.jobs" "$HV_ROOT/fake/launchctl.calls"`. Run `setup --yes`. Expect both plists in `$HV_ROOT/LaunchAgents` and, for each label, `bootout`, `print`, `enable` and `bootstrap` in `fake/launchctl.calls`. The first run exits 1 with `launchd did not bring hage web up on port 8765` and `launchd did not bring the daemon up` under `Left for you:`, because the fake starts nothing. A second run prints `nothing to set up`, exits 0 and adds only `print` calls to the log. When another process holds port 8765 (the live `hage web`, for example), the web row instead reads `hage web install: port 8765 is in use by another process`, no web plist is written, and the second run still exits 1 with that row (measured 2027-01-02). The run starts a daemon in the scratch home: check that the pid in `<scratch HOME>/.hage/daemon.lock` is gone after it.
- `setup-refuse-agent`: copy the script with `CODEX_THREAD_ID=<agentSessionId of a fake codex session>` added after `env -i`, and pass `--home "$HAGE_HOME_DIR"` (the instance's home, from `instance.env`), so that the daemon knows the session. `setup --yes` exits 1 with `hage setup: hage setup is never allowed for agent sessions; only the human runs it`, and the scratch `HOME` stays empty. The fakes catch a refusal that does not come.

## Gotchas

- The output of each outside fix goes to the fake only if the fake is first on `PATH`; with a real `brew` on `PATH`, `hage setup` runs it. Use `env -i`.
- `HAGE_YES=1` in the environment answers every question, also from the installer.
- A real macOS run (the Homebrew installer, `xcode-select --install`) is not driven here; `app/tests/test_setup.py` proves those paths with fake binaries.
- The script sets `HAGE_CLAUDE_SKILLS` so that setup also writes the skill (`installed hage's claude hook and skill`). Without it, a home that is not the default gets only the hook, and the skill row is `n/a` (#1270).
- The Linux systemd unit is not set up by `hage setup` (not measured).
