# Web LaunchAgent

`hage web install` (macOS) writes `com.hage.web.plist` into `HAGE_LAUNCH_AGENTS_DIR` and loads it, so launchd keeps `hage web` up (#908). `hage web uninstall` unloads the job first and removes the plist after. Both serve the default home only (#920). Both run `launchctl`, so this feature uses the same fake `launchctl` and scratch folder as `daemon-launchd.md`: no real job is loaded and no real folder is written.

## Sub-features

- `web-launchd-install-refused`: `hage web install` in a verify instance exits 1 with "hage web install: a LaunchAgent serves the default home (~/.hage) only" (the CLI refuses before it asks or starts the daemon, #1271); no plist is written and `launchctl` is not called.
- `web-launchd-uninstall-refused`: `hage web uninstall` in a verify instance exits 1 with "hage web uninstall: a LaunchAgent serves the default home (~/.hage) only"; `launchctl` is not called and the plist stays (#920).

## How to get to it (user POV)

- CLI only: `hage web install [--port N] [--force]` (default port 8765; N from 1 to 65535, else exit 1 with "hage web install: port is a number from 1 to 65535", nothing started) and `hage web uninstall` in a shell. On Linux both refuse and name a systemd user unit.
- An agent session cannot call either one: hage refuses both methods to it.
- The plist is what launchd reads at login. A person runs `install` once; `uninstall` is the reverse.

## Driving it with vh

Preconditions: the baseline in `README.md`, and the instance with a scratch `$LA` folder, as in `daemon-launchd.md`. Use the same fake `launchctl`: a refused uninstall calls it not at all, so its `calls` file must not exist afterwards.

- `web-launchd-install-refused`: `"$VH" record web-launchd-install-refused "$VH" hage web install`. The evidence ends with `[exit 1]` (`vh record` itself exits 0). Then `ls "$LA"` is empty and `$HV_ROOT/bin/launchctl.calls` does not exist.
- `web-launchd-uninstall-refused`: write a placeholder plist to `$LA/com.hage.web.plist`, then `"$VH" record web-launchd-uninstall-refused "$VH" hage web uninstall`. The evidence ends with `[exit 1]`, after "hage web uninstall: a LaunchAgent serves the default home (~/.hage) only". `$HV_ROOT/bin/launchctl.calls` does not exist and the plist is still in `$LA`.

## Gotchas

- The instance is not the default home, so `web install` and `web uninstall` are refused here by design (`serves()` in `app/src/hage/launch_agent.py`). A port check comes first: `"$VH" hage web install --port 70000` and `--port 0` (#1282) exit 1 with `port is a number from 1 to 65535`, and `--port 80` gets the home refusal (measured 2027-01-02). The check for a port that another process holds (#1288) comes after the home check, so a verify instance gets the home refusal there too (measured 2027-01-02); `app/tests/test_web_launch_agent.py` proves that install refuses a held port before it writes a plist, calls `launchctl` or starts the daemon. The uninstall of the default home (`bootout` while the plist exists, then the plist removed; the plist kept when `bootout` fails and launchd still lists the job, or still lists it after 25 s) is proven by `app/tests/test_web_launch_agent.py`. The plist content (`Label`, `ProgramArguments` with `-m hage web --port`, the `PATH`, agent paths and agent home folders, `KeepAlive`, `RunAtLoad`, `ProcessType` `Interactive`, the log path in `$HAGE_HOME`) and the install order (unload, stop a hand-started `hage web` on the port, load, wait for it) are proven by `app/tests/test_web_launch_agent.py`, not by this feature. A success path through `vh` would need a default home, which `vh` does not make.
- `install --force` keeps a plist that differs as `com.hage.web.plist.bak`, proven by `app/tests/test_web_launch_agent.py`.
- The uninstall placeholder plist is not the one `install` writes. It exists only to show that uninstall leaves it alone.
- Never run `hage web install` or `uninstall` without the fake `launchctl` first on PATH. The real `launchctl` loads a real job for the live `~/.hage` `web`.
- Keep the `HAGE_LAUNCH_AGENTS_DIR` line in `$HV_ROOT/extra.env`: each `"$VH" hage` call reads its environment from that file. Without the line, the CLI looks for the plist in the scratch home's LaunchAgents folder, not in `$LA`.
- The `hage doctor` row `web-launch-agent` ("Keep hage web up at login, with its LaunchAgent") is `n/a` in a verify instance, also after `hage web stop` writes `web.stopped`: the row checks the default home only. See `doctor-web-launchd` in [Doctor problems](./doctor.md).
- `$LA` is a scratch folder: remove it after the run (`rm -rf "$LA"`), as `down` does not.
