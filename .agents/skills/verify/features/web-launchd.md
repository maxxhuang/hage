# Web LaunchAgent

`hage web install` (macOS) writes `com.hage.web.plist` into `HAGE_LAUNCH_AGENTS_DIR` and loads it, so launchd keeps `hage web` up (#908). `hage web uninstall` unloads the job first and removes the plist after. Both run `launchctl`, so this feature uses the same fake `launchctl` and scratch folder as `daemon-launchd.md`: no real job is loaded and no real folder is written.

## Sub-features

- `web-launchd-install-refused`: `hage web install` in a verify instance exits 1 with "a LaunchAgent serves the default home (~/.hage) only"; no plist is written and `launchctl` is not called.
- `web-launchd-uninstall-order`: `hage web uninstall` calls `bootout` for `com.hage.web` while the plist still exists, then removes it, prints `removed <plist>` and "launchd no longer starts or keeps up hage web."; the daemon stays up.
- `web-launchd-uninstall-kept`: when the fake `launchctl` fails the `bootout`, uninstall exits 1 with "launchctl did not unload the job" and keeps the plist.
- `web-launchd-uninstall-still-listed`: when `launchctl print` still lists the job after a good `bootout`, uninstall waits 25 s, then exits 1 with "launchd still lists com.hage.web 25 s after bootout" and keeps the plist (0675c62).

## How to get to it (user POV)

- CLI only: `hage web install` and `hage web uninstall` in a shell. On Linux both refuse and name a systemd user unit.
- The plist is what launchd reads at login. A person runs `install` once; `uninstall` is the reverse.

## Driving it with vh

Preconditions: the baseline in `README.md`, and the instance with a scratch `$LA` folder, as in `daemon-launchd.md`. Its fake `launchctl` checks only `com.hage.daemon.plist` for the `plist=` state. For this feature, write the same fake with `com.hage.web.plist` in its `if` line, so the `calls` file shows the web plist's state. Keep its `print` line: uninstall waits until `print` exits 113.

- `web-launchd-install-refused`: `"$VH" record web-launchd-install-refused "$VH" hage web install`. Exit 1. Then `ls "$LA"` is empty and `$HV_ROOT/launchctl.calls` does not exist.
- `web-launchd-uninstall-order`: write a placeholder plist to `$LA/com.hage.web.plist` (the file is what uninstall removes), then `"$VH" record web-launchd-uninstall-order "$VH" hage web uninstall`. Exit 0. `launchctl.calls` holds `bootout gui/<uid>/com.hage.web plist=present`, then `print gui/<uid>/com.hage.web plist=present` (uninstall waits until `print` says the job is not loaded), and `ls "$LA"` is empty afterwards. Then `"$VH" hage ls` still answers: uninstall does not stop the daemon.
- `web-launchd-uninstall-kept`: write the placeholder plist again, `echo 5 > "$HV_ROOT/launchctl.exit"`, then `"$VH" record web-launchd-uninstall-kept "$VH" hage web uninstall`. Exit 1 with "launchctl did not unload the job". The plist is still in `$LA`. Reset with `echo 0 > "$HV_ROOT/launchctl.exit"`.
- `web-launchd-uninstall-still-listed`: write the placeholder plist again, remove the `print` line from the fake (`sed -i '' '/= print/d' "$HV_ROOT/bin/launchctl"`), then `"$VH" record web-launchd-uninstall-still-listed "$VH" hage web uninstall`. After about 25 s it exits 1 with "launchd still lists com.hage.web 25 s after bootout". The plist is still in `$LA`, and `launchctl.calls` has many `print` lines. Run this step last, or write the fake again after it.

## Gotchas

- The instance is not the default home, so `web install` is refused here by design (`serves()` in `app/src/hage/launch_agent.py`). The plist content (`Label`, `ProgramArguments` with `-m hage web --port`, the `PATH` and agent paths, `KeepAlive`, `RunAtLoad`, `ProcessType` `Interactive`, the log path in `$HAGE_HOME`) and the install order (unload, stop a hand-started `hage web` on the port, load, wait for it) are proven by `app/tests/test_web_launch_agent.py`, not by this feature. A success path through `vh` would need a default home, which `vh` does not make.
- The uninstall placeholder plist is not the one `install` writes. It exists only so that uninstall has something to unload and remove.
- Never run `hage web install` or `uninstall` without the fake `launchctl` first on PATH. The real `launchctl` loads a real job for the live `~/.hage` `web`.
- Keep the `HAGE_LAUNCH_AGENTS_DIR` line in `$HV_ROOT/extra.env`: each `"$VH" hage` call reads its environment from that file. Without the line, the CLI looks for the plist in the scratch home's LaunchAgents folder, not in `$LA`.
- `$LA` is a scratch folder: remove it after the run (`rm -rf "$LA"`), as `down` does not.
