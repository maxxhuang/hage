# Update restart

An operator runs `hage update` after a change to the code. It holds new prompts, waits for the busy sessions to finish, restarts the daemon and `hage web`, and resumes the sessions that the restart interrupted. A held prompt is sent after the resume.

## Sub-features

- `drain`: while `hage update` waits, `hage prompt` says `held: hage is updating`, and the prompt is not sent.
- `soft restart`: the update waits for the running turns, then restarts at once.
- `hard restart`: `hage update --now --yes` cuts the running turns and restarts; the cut prompt is not sent again.
- `resume`: the sessions the restart interrupted resume, a cut turn too; `--no-resume` leaves them interrupted.
- `held prompts`: a prompt held during the drain is sent after the restart and the resume.
- `web`: a `hage web` started by hand runs itself again on the new code at the same port; the page shows **hage is updating** in Needs you while the drain runs.
- `check`: `hage update --check` makes a fresh check and prints the target, a skipped pull and why, the companions off their pin, the busy sessions, the restart method and a version mismatch. It changes nothing and starts no daemon. Exit 0: nothing to do; 1: something to do; 2: the check could not run.
- `check-json`: `hage update --check --json` prints the same plan as fields (`result`, `target`, `pullSkipped`, `mismatch`, `daemon`).
- `up-to-date`: `hage update` with nothing to do prints `hage is up to date` and exits 0, with no drain, install or restart.
- `stale-dependencies`: `hage update --check` names `dependencies out of date: <name> missing` for a dependency the checkout declares and the tool venv lacks, and exits 1. A `hage update` with nothing to pull reinstalls it.
- `mismatch-restart`: a daemon whose code on disk changed after it loaded (a local edit, or an earlier `--no-restart`) is restarted by `hage update`, even when nothing new is installed.

## How to get to it (user POV)

- CLI: `hage update`, `hage update --now`, `hage update --now --yes`, `hage update --no-resume`.
- CLI check: `hage update --check`, `hage update --check --json`. A script updates only on exit 1: `hage update --check; [ $? -eq 1 ] && hage update`.
- A prompt during the drain: `hage prompt <session> "…"` prints `held: hage is updating`.
- Page: the Needs you list shows **hage is updating: new prompts are held and sent after the update** while the drain runs.

## Driving it with vh

Preconditions: the baseline in `README.md`. Use fake codex (`slow` runs until it is cancelled; `echo:<text>` replies with the text).

1. Create and start a busy session:
   `"$VH" record up-new "$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name up-demo` (keep the id as `S`), then
   `"$VH" hage prompt "$S" slow > "$HV_ROOT/slow.out" 2>&1 &`.
2. Start a soft update in the background and keep its output:
   `"$VH" hage update > "$HV_ROOT/update.out" 2>&1 &`. The output says `Waiting for 1 session to finish: up-demo (turn running)`. Save its PID to stop it later.
3. Hold a prompt: `"$VH" record up-held "$VH" hage prompt "$S" "echo:held one"`. The output says `held: hage is updating`, and `"$VH" hage watch "$S" --no-follow` shows no `held one` yet.
4. End the busy turn: `"$VH" hage cancel "$S"`. The update prints `hage restarted with the new code`, and its exit code is 0 (`wait` on its PID).
5. Check the restart: `"$VH" record up-after "$VH" hage ls --temp`. The row for `$S` is `live` again. Then `"$VH" record up-watch "$VH" hage watch "$S" --no-follow`: it shows `held one` and the echo reply after the restart.
6. Check the web: `grep -c "hage web" "$HV_ROOT/web.out"` shows two URL lines (the web ran itself again). `"$VH" shot up-page / 6000`, then read the PNG.
7. Hard restart: start `"$VH" hage prompt "$S" slow` again, then `"$VH" record up-now "$VH" hage update --now --yes`. The output says `Stopping now: 1 turn will be cut and not sent again`, the restart completes, and `"$VH" hage ls --temp` shows `$S` live with no second `slow` turn in `hage watch`.
8. Check on the vh instance: `"$VH" record update-check-unmanaged "$VH" hage update --check`. The instance is unmanaged, so the output says `not installed by uv` on stderr and the exit code is 2.
9. Check and up-to-date in the scratch source install (the source steps of [Upgrade install](./upgrade.md), with its env): the scratch checkout is a clean `main` at its origin's commit. `hage update --check` exits 0 and prints `nothing to do`. Make a tracked change in the scratch checkout (`echo x >> app/README.md`), then `hage update --check`: it exits 0 and prints `pull: skipped, the checkout has tracked changes` although the checkout is not behind. `hage update --check --json` has `"pullSkipped": "the checkout has tracked changes"`. Undo the change with `git -C <checkout> checkout -- app/README.md`.
10. Mismatch restart in the same scratch install: after the daemon starts, `touch app/src/hage/version_check.py` in the scratch checkout. `hage ls` prints `hage is running <version>, but its code changed on disk since it started.` on stderr. `hage update --check` exits 1 and prints `version: the daemon runs <version>, but its code changed on disk since it started: restarting to load the installed code`. Then `hage update` prints `hage restarted with the new code`, its daemon PID changes, and `hage ls` prints no mismatch line.
11. Up to date after the restart: `hage update` exits 0 and prints `hage is up to date: <version> (source, main@<sha>)`. Its daemon PID does not change.

## Gotchas

- An update changes the daemon PID. After step 4, `"$VH" doctor` reports the old daemon as FAIL, and `"$VH" down` names the new daemon PID. Stop that PID exactly (`kill <pid>`, once you have read `ps -o command= -p <pid>` and it is this instance's daemon), then run `"$VH" down` again. Do not use `pkill`.
- A driven session's `hage update` (a session runs the command in its own shell) runs in a separate process that logs to `$HAGE_HOME/update.log`. The fake agents cannot run hage commands, so this path is proven by `app/tests/test_update.py` only. Say so in the evidence.
- The supervisor restart (launchd or systemd) is not proven by this recipe: `vh` starts the daemon by hand. Say so in the evidence.
- `hage update` refuses an unmanaged copy (#688). A `vh` instance runs one (the worktree's `uv sync` venv), so steps 2 to 7 do not run on `vh up` alone. Run them on a source install in a scratch folder, as [Upgrade install](./upgrade.md) sets up; the drain and restart behaviour is the same.
- `--check` for a release asks PyPI, and no release is published yet, so a release `target` is not provable offline; the source steps 9 to 11 are. `--check` ignores `HAGE_NO_UPDATE_CHECK` and prints `auto check: off` when that is set.
