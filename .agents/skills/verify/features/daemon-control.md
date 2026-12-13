# Daemon and web control

`hage daemon start|stop|restart|status` and `hage web start|stop|restart|status` (#909). `stop` of the daemon writes `daemon.stopped` in the home: no command, and no hook, starts the daemon until `start` removes it. `status` names the code path that the daemon runs and whether it is the installed hage.

## Sub-features

- `daemon-stop-marks`: `hage daemon stop` ends the daemon and leaves `daemon.stopped`; a later `hage ls` refuses with "the daemon was stopped with `hage daemon stop`".
- `daemon-start-clears`: `hage daemon start` removes the mark and starts the daemon again; `hage ls` answers.
- `daemon-status`: `hage daemon status` shows the pid, the code path, "matches the installed hage" and the owner (none, in a verify instance).
- `web-control`: `hage web start` runs a detached `hage web` on a port, `hage web status` lists it, and `hage web stop` ends it.

## How to get to it (user POV)

- CLI only, in a shell: `hage daemon stop`, then any hage command, then `hage daemon start`. `hage daemon status` and `hage web status` need no daemon.
- The mark is what a person sees after a stop: a command that refuses and names `hage daemon start`.

## Driving it with vh

Preconditions: the baseline in `README.md`. Use the verify instance only. No real `launchctl` or `systemctl` is run: the instance's home is not the default home, so no LaunchAgent serves it (`launch_agent.serves`), and the status shows owner "none".

- `daemon-status`: `"$VH" record daemon-status "$VH" hage daemon status`. Exit 0; the output says `daemon: running` and a pid.
- `daemon-stop-marks`: `"$VH" record daemon-stop-marks "$VH" hage daemon stop`. Exit 0 and prints "It interrupted 0 sessions" (a verify instance drives no session unless the run started one; then it names the count and `hage resume --interrupted`). Then `ls "$HV_ROOT/home/daemon.stopped"` (the instance's home, as `$VH` prints it) exists. `"$VH" record daemon-stop-marks-refused "$VH" hage ls` exits 1 and prints "stopped with `hage daemon stop`".
- `daemon-start-clears`: `"$VH" record daemon-start-clears "$VH" hage daemon start`. Exit 0, the mark is gone, and `"$VH" hage ls` answers.
- `web-control`: `"$VH" record web-control-start "$VH" hage web start --port <free port>`, then `"$VH" record web-control-status "$VH" hage web status`, then `"$VH" record web-control-stop "$VH" hage web stop`. Each exits 0; the status line names the port and the pid. The status also has `started` and `code` lines: the code line is the folder of the code that `hage web` runs, and an `installed` line says whether it matches the installed hage (a verify instance runs its own checkout, so the line may say NOT the installed hage).

## Gotchas

- A test home that is not the default home cannot install a LaunchAgent. Do not run `hage daemon install`, `hage web install` or `uninstall` here; they are proven by `app/tests/test_launch_agent.py` and `app/tests/test_web_launch_agent.py` with a fake `launchctl`.
- `stop` of the daemon ends every session the instance drives, as any stop does. The instance has only fake sessions.
- A `hage web` started by `web start` keeps running after the run. Stop it with `hage web stop` before `"$VH" down`.
