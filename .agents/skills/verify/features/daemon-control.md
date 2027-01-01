# Daemon and web control

`hage daemon start|stop|restart|status` and `hage web start|stop|restart|status` (#909). `stop` of the daemon writes `daemon.stopped` in the home: no command, and no hook, starts the daemon until `start` (or `restart`, which then starts it) removes it. `hage uninstall` is the exception: it starts the daemon through the mark. `status` names the code path that the daemon runs and whether it is the installed hage.

## Sub-features

- `daemon-stop-marks`: `hage daemon stop` ends the daemon and leaves `daemon.stopped`; a later `hage ls` refuses with "the daemon was stopped with `hage daemon stop`". `hage daemon status` says "not running; stopped on purpose", and hage web's `/api/rpc` answers HTTP 503 with ``{"error":"daemon-stopped","message":"the daemon was stopped with `hage daemon stop`; run `hage daemon start`"}``. While the mark exists, the `hage doctor` row "The daemon is started, not stopped on purpose" is broken.
- `daemon-start-clears`: `hage daemon start` removes the mark and starts the daemon again; `hage ls` answers.
- `daemon-stop-silent`: `hage daemon stop` of a daemon that takes connections but does not answer ends in about 1 s with exit 1, says "does not answer", names `lsof -t <home>/daemon.lock`, sends no signal and writes no `daemon.stopped` (#941).
- `daemon-stop-continued-elsewhere`: a session that the stop marked interrupted and that a person continues outside hage while the daemon is down loses its mark at the next `hage daemon start` (#912).
- `daemon-status`: `hage daemon status` shows the pid, the code path, "matches the installed hage" and the owner (none, in a verify instance). `hage daemon status --json` and `hage web status --json` print the facts as JSON.
- `web-control`: `hage web start` runs a detached `hage web` on a port, `hage web status` lists it, and `hage web stop` ends every `hage web` of the home and writes `web.stopped` in the home; `hage web start` and `hage web install` remove it.
- `control-restart`: `hage daemon restart [--now] [--yes] [--no-resume]` drains the busy sessions as `hage update` does, restarts the daemon and resumes the interrupted sessions; `hage web restart` restarts `hage web`. Not driven here.
- `control-caller-check` (#999): a daemon that does not answer the caller check within 10 s makes `start`, `stop` and `restart` (daemon and web) refuse with exit 1 and "does not answer the caller check within 10 s". Not driven here.

## How to get to it (user POV)

- CLI only, in a shell: `hage daemon stop`, then any hage command, then `hage daemon start`. `hage daemon status` and `hage web status` need no daemon.
- The mark is what a person sees after a stop: a command that refuses and names `hage daemon start`.

## Driving it with vh

Preconditions: the baseline in `README.md`. Use the verify instance only. No real `launchctl` or `systemctl` is run: the instance's home is not the default home, so no LaunchAgent serves it (`launch_agent.serves`), and the status shows owner "none".

- `daemon-stop-continued-elsewhere`: `"$VH" record daemon-stop-continued-elsewhere .agents/skills/verify/scripts/interrupted_continued_elsewhere.sh` from the repo root, with `VH` and `HV_ROOT` exported (`export VH HV_ROOT` after `up`). The script starts a fake codex session, stops the daemon, runs one turn on the same thread with the fake `codex app-server` by hand (the rollout grows from 1 to 2 lines), starts the daemon and waits one sweep (70 s). It prints `interrupted mark after the terminal run: None` and exits 0. It stops and starts the daemon: the doctor's daemon lines fail until `down` and `up`.
- `daemon-stop-silent`: `"$VH" record daemon-stop-silent .agents/skills/verify/scripts/silent_daemon_stop.sh` from the repo root, with `VH` and `HV_ROOT` exported. The script pauses the daemon that `up` recorded with SIGSTOP (the kernel still takes its connections), runs `hage daemon stop`, reads `lsof -t` of the lock, then resumes the daemon with SIGCONT and stops it. It exits 0 and prints "exit 1 after 1 s" (or 2 s) for the first stop. The daemon is gone after it: run `"$VH" down` and `up` before a step that needs the doctor.
- `daemon-status`: `"$VH" record daemon-status "$VH" hage daemon status`. Exit 0; the output says `daemon: running` and a pid.
- `daemon-stop-marks`: `"$VH" record daemon-stop-marks "$VH" hage daemon stop`. Exit 0 and prints ``hage daemon stop: the daemon stopped. It interrupted no session. No command starts the daemon until `hage daemon start`.`` (a verify instance drives no session unless the run started one; then it says "It interrupted N sessions" and names `hage resume --interrupted`). Then `ls "$HV_ROOT/h/daemon.stopped"` (the instance's `HAGE_HOME`) exists. `"$VH" record daemon-stop-marks-refused "$VH" hage ls` exits 1 and prints "stopped with `hage daemon stop`". `"$VH" record daemon-stop-marks-status "$VH" hage daemon status` says "daemon: not running; stopped on purpose". `"$VH" rpc session.list '{}'` returns the `daemon-stopped` body: check its `error` field, not the whole body.
- `daemon-start-clears`: `"$VH" record daemon-start-clears "$VH" hage daemon start`. Exit 0, the mark is gone, and `"$VH" hage ls` answers. From now on `"$VH" doctor` fails on its daemon lines: it checks the daemon pid that `up` recorded, and that daemon is gone. Run `"$VH" down` and `eval "$("$VH" up)"` before a step that needs the doctor.
- `web-control`: `"$VH" record web-control-start "$VH" hage web start --port <free port>`, then `"$VH" record web-control-status "$VH" hage web status`, then `"$VH" record web-control-stop "$VH" hage web stop`. Each exits 0; the status has one `web: running on port` row for each `hage web` of the home (the one that `up` started, and yours), with the port and the pid. The status also has `started` and `code` lines: the code line is the folder of the code that `hage web` runs, and an `installed` line says whether it matches the installed hage (in a verify instance the CLI and each web run the same worktree code, so it says `matches the installed hage`). The stop also ends the web that `up` started: run `"$VH" restart-web` before the next step.
- `web-stop-keeps-cli`: `"$VH" record web-stop-keeps-cli "$VH" hage web stop` exits 0 and prints "hage web stopped.", and `$HV_ROOT/h/web.stopped` exists until the next `hage web start`; then `"$VH" record web-stop-then-ls "$VH" hage ls` exits 0, because a hage call reads the daemon and not the web. Then `"$VH" record web-restart "$VH" restart-web` serves the same port again (the token changes; the web lines of `"$VH" doctor` say ok again).
- `daemon-stop-start-down`: `"$VH" record daemon-stop-vh "$VH" hage daemon stop` exits 0; `"$VH" record daemon-start-vh "$VH" hage daemon start` exits 0 and removes the mark; `"$VH" record daemon-ls-vh "$VH" hage ls` answers. Then `"$VH" record down "$VH" down` exits 0 and prints "vh: removed". The daemon that `daemon start` made is not the pid that `up` recorded; `down` stops it as the lock holder. Do not run `doctor` after the stop: the recorded daemon is gone, and its daemon lines fail until `down` and `up`.

## Gotchas

- A test home that is not the default home cannot install a LaunchAgent. Do not run `hage daemon install`, `hage web install` or `uninstall` here; they are proven by `app/tests/test_launch_agent.py` and `app/tests/test_web_launch_agent.py` with a fake `launchctl`.
- `stop` of the daemon ends every session the instance drives, as any stop does. The instance has only fake sessions.
- A `hage web` started by `web start` keeps running after the run. Stop it with `hage web stop` before `"$VH" down`.
- `hage web stop` stops every `hage web` of the home, also the one that `vh up` started. Until `"$VH" restart-web`, `"$VH" rpc`, `"$VH" shot` and the doctor's web lines fail, and a second `hage web stop` prints "hage web was not running."
- A second `hage daemon stop` exits 0 with ``hage daemon stop: the daemon was not running. No command starts it until `hage daemon start`.``
- `hage daemon status` on a daemon paused with SIGSTOP prints nothing and does not end (measured
  2026-12-31: killed by `timeout 30`), while `hage daemon stop` answers in 1 s. Put `timeout`
  before a status call that may meet a paused daemon.
