# Update restart

An operator runs `hage update` after a change to the code. It holds new prompts, waits for the busy sessions to finish, restarts the daemon and `hage web`, and resumes the sessions that the restart interrupted. A held prompt is sent after the resume.

## Sub-features

- `drain`: while `hage update` waits, `hage prompt` says `<id> held: hage is updating; it is sent after the update`, and the prompt is not sent. Any CLI command prints `hage is updating. New prompts are held and sent after the update.` on stderr.
- `soft restart`: the update waits for the running turns, then restarts at once.
- `hard restart`: `hage update --now --yes` cuts the running turns and restarts; the cut prompt is not sent again.
- `now-needs-yes`: `hage update --now` with a running turn and no terminal on stdin changes nothing: `hage update: stopping now cuts 1 turn. Add --yes to cut them. Nothing changed.`, exit 1.
- `resume`: the sessions the restart interrupted resume, a cut turn too; `--no-resume` leaves them interrupted.
- `held prompts`: a prompt held during the drain is sent after the restart and the resume.
- `web`: a `hage web` started by hand runs itself again on the new code at the same port; the page shows **hage is updating** in Needs you while the drain runs.
- `check`: `hage update --check` makes a fresh check and prints the target, a skipped pull and why, the companions off their pin, the busy sessions, the restart method and a version mismatch. It changes nothing and starts no daemon. Exit 0: nothing to do; 1: something to do; 2: the check could not run.
- `check-json`: `hage update --check --json` prints the same plan as fields: `autoCheck`, `behind`, `channel`, `companions`, `daemon` (`{version, busy, restart}` or null), `dependencies`, `installed`, `mismatch` (a boolean), `pullSkipped`, `result`, `target`.
- `no-restart`: `hage update --no-restart` installs only and prints ``Not restarted (--no-restart). The running hage keeps its code until `hage update`.``; with no daemon, the command starts one first and prints the same line, unless the checkout's dependencies would refuse a daemon start: then it prints `Not restarted (--no-restart). No daemon runs; the next command starts it.`
- `up-to-date`: `hage update` with nothing to do prints `hage is up to date` and exits 0, with no drain, install or restart.
- `web-launchagent`: a `hage web` under its LaunchAgent (`hage web install`) is restarted with `launchctl kickstart` after the daemon restart (#908), and does not run itself again. It kickstarts only a web job that serves this home: an update of another home leaves the default home's job alone. When the kickstart fails, the update prints `hage web did not restart: … Run \`hage web uninstall\`, then \`hage web install\`.`
- `stale-dependencies`: `hage update --check` names `dependencies out of date: <name> missing` for a dependency the checkout declares and the tool venv lacks, and exits 1. A `hage update` with nothing to pull reinstalls it. When no daemon runs, the update installs first, then starts the daemon and prints `hage started the daemon with the new code.` (#910).
- `mismatch-restart`: a daemon whose code on disk changed after it loaded (a local edit, or an earlier `--no-restart`) is restarted by `hage update`, even when nothing new is installed.

## How to get to it (user POV)

- CLI: `hage update`, `hage update --now`, `hage update --now --yes`, `hage update --no-resume`, `hage update --no-restart`.
- CLI check: `hage update --check`, `hage update --check --json`. A script updates only on exit 1: `hage update --check; [ $? -eq 1 ] && hage update`.
- A prompt during the drain: `hage prompt <session> "…"` prints `held: hage is updating`.
- Page: the Needs you list shows **hage is updating: new prompts are held and sent after the update** while the drain runs.

## Driving it with vh

Preconditions: the baseline in `README.md`. The vh instance is not uv-installed, so `"$VH" hage update` exits 1 there (step 8). Steps 1 to 7 run on the scratch source install of [Upgrade install](./upgrade.md) ("Source"), with its env and `HAGE_CODEX="$HV_ROOT/bin/codex"` (the vh fake codex: `slow` runs until it is cancelled; `echo:<text>` replies with the text). Put that env and the scratch `hage` in a small script, because `"$VH" record` cannot run a shell function: `$HV_ROOT/h.sh` runs `exec env -i … "<scratch bin dir>/hage" "$@"`. Set `H="$HV_ROOT/h.sh"`. `scripts/upgrade_source_walk.sh <outdir> Source UpdateDrain` runs steps 1 to 7 and the main checks of 9 to 11
(measured 2026-12-31: all pass).

A clean, up-to-date install prints `hage is up to date` and stops before the drain. Before steps 2 and 7, `touch app/src/hage/version_check.py` in the scratch checkout, so the update has a restart to do.

1. Start the scratch daemon with `"$H" ls`, and a web with `"$H" web --port <free port> > "$HV_ROOT/web.out" 2>&1 &`. Create and start a busy session:
   `"$VH" record up-new "$H" new --agent codex --cwd "$HV_ROOT/work" --name up-demo` (keep the id as `S`), then
   `"$H" prompt "$S" slow > "$HV_ROOT/slow.out" 2>&1 &`.
2. Touch the `.py` file, then start a soft update in the background and keep its output:
   `"$H" update > "$HV_ROOT/update.out" 2>&1 &`. The output says `Waiting for 1 session to finish: up-demo (turn running)`. Save its PID to stop it later.
3. Hold a prompt: `"$VH" record up-held "$H" prompt "$S" "echo:held one"`. The output says `held: hage is updating`, and `"$H" watch "$S" --no-follow` shows no `held one` yet.
4. End the busy turn: `"$H" cancel "$S"`. The update prints `hage restarted with the new code`, and its exit code is 0 (`wait` on its PID).
5. Check the restart: `"$VH" record up-after "$H" ls --temp`. The row for `$S` is `live` again. Then `"$VH" record up-watch "$H" watch "$S" --no-follow`: it shows `held one` and the echo reply after the restart.
6. Check the web: `grep -c '^http://127.0.0.1:' "$HV_ROOT/web.out"` shows two URL lines (the web ran itself again). `"$VH" shot` takes only the vh instance's port, so its shots do not show the scratch web's page.
7. Hard restart: start `"$H" prompt "$S" slow > "$HV_ROOT/slow2.out" 2>&1 &` again and touch the `.py` file. First `"$VH" record up-now-noterm "$H" update --now < /dev/null`: exit 1 with `Add --yes to cut them. Nothing changed.` Then `"$VH" record up-now "$H" update --now --yes`. The output says `hage update: stopping now: 1 turn will be cut and not sent again. They resume after it.`, the restart completes, and `"$H" ls --temp` shows `$S` live with no second `slow` turn in `hage watch`.
8. Check on the vh instance: `"$VH" record update-check-unmanaged "$VH" hage update --check`. The instance is unmanaged, so the output says `hage update: could not check: this hage was not installed by uv …` on stderr and the exit code is 2. `"$VH" hage update` exits 1 with `not installed by uv`.
9. Check and up-to-date in the scratch source install (the source steps of [Upgrade install](./upgrade.md), with its env): the scratch checkout is a clean `main` at its origin's commit. `hage update --check` exits 0 and prints `nothing to do`. Make a tracked change in the scratch checkout (`echo x >> app/README.md`), then `hage update --check`: it exits 0 and prints `pull: skipped, the checkout has tracked changes` although the checkout is not behind. `hage update --check --json` has `"pullSkipped": "the checkout has tracked changes"`. Undo the change with `git -C <checkout> checkout -- app/README.md`. A checkout on another branch prints `target: up to date, <version> (source, …)`, `pull: skipped, the checkout is on <branch>, not main` and `nothing to do`; with no daemon, `daemon: not running; nothing waits and nothing restarts`.
10. Mismatch restart in the same scratch install: after the daemon starts, `touch app/src/hage/version_check.py` in the scratch checkout. `hage ls` prints `hage is running <version>, but its code changed on disk since it started.` on stderr. `hage update --check` exits 1 and prints `version: the daemon runs <version>, but its code changed on disk since it started: restarting to load the installed code`. Then `hage update` prints `hage restarted with the new code`, its daemon PID changes, and `hage ls` prints no mismatch line.
11. Up to date after the restart: `hage update` exits 0 and prints `hage is up to date: <version> (source, main@<sha>)`. Its daemon PID does not change.

## Gotchas

- A driven session's `hage update` (a session runs the command in its own shell) runs in a separate process that logs to `$HAGE_HOME/update.log`. The fake agents cannot run hage commands, so this path is proven by `app/tests/test_update.py` only. Say so in the evidence.
- The supervisor restart (launchd or systemd) is not proven by this recipe: `vh` starts the daemon by hand. Say so in the evidence.
- `hage update` refuses an unmanaged copy (#688). A `vh` instance runs one (the worktree's `uv sync` venv), so steps 1 to 7 run on the scratch source install. Its daemon PID and web PID are not vh's: stop them by their exact PIDs (`lsof -t <HAGE_HOME>/daemon.lock`).
- `--check` and `update` for a release ask PyPI for the target: it is PyPI's latest version, so it needs network. The release step of [Upgrade install](./upgrade.md) proves a release target. `--check` ignores `HAGE_NO_UPDATE_CHECK` and prints `auto check: off` when that is set.
