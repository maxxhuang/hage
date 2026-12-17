# Daemon LaunchAgent

`hage daemon install` (macOS) writes a LaunchAgent plist into `HAGE_LAUNCH_AGENTS_DIR` and loads it, so launchd keeps the daemon up (#764). `hage daemon uninstall` unloads the job first and removes the plist after. Both run `launchctl`, so this feature puts a fake `launchctl` first on the instance's PATH and points `HAGE_LAUNCH_AGENTS_DIR` at a scratch folder: no real job is loaded and no real folder is written.

## Sub-features

- `launchd-install-refused`: `hage daemon install` in a verify instance exits 1 with "a LaunchAgent serves the default home (~/.hage) only"; no plist is written and `launchctl` is not called.
- `launchd-uninstall-order`: `hage daemon uninstall` calls `bootout` while the plist still exists, then removes it, prints `removed <plist>` and "launchd no longer starts or keeps up the daemon."; the daemon stays up.
- `launchd-uninstall-kept`: when the fake `launchctl` fails the `bootout`, uninstall exits 1 with "launchctl did not unload the job" and keeps the plist.
- `launchd-uninstall-still-listed`: when `launchctl print` still lists the job after a good `bootout`, uninstall waits 25 s, then exits 1 with "launchd still lists com.hage.daemon 25 s after bootout" and keeps the plist (0675c62).

## How to get to it (user POV)

- CLI only: `hage daemon install` and `hage daemon uninstall` in a shell. On Linux both refuse and name the systemd user unit.
- The plist is what launchd reads at login. A person runs `install` once; `uninstall` is the reverse.

## Driving it with vh

Preconditions: the baseline in `README.md`. Start the instance with a scratch LaunchAgent folder, then put the fake `launchctl` in its bin folder (the first entry of PATH):

- `LA=$(mktemp -d /tmp/hv-la.XXXXXX)`, then `eval "$("$VH" up --env HAGE_LAUNCH_AGENTS_DIR=$LA)"`.
- The fake logs its arguments and whether the plist exists when it is called. It exits 113 on `print` (launchd's code for a job that is not loaded), and with the code in `$HV_ROOT/launchctl.exit` for each other call (0 when the file is absent):

  ```sh
  cat > "$HV_ROOT/bin/launchctl" <<EOF
  #!/bin/sh
  if [ -f "$LA/com.hage.daemon.plist" ]; then state=present; else state=absent; fi
  echo "\$* plist=\$state" >> "$HV_ROOT/launchctl.calls"
  [ "\$1" = print ] && exit 113
  exit "\$(cat "$HV_ROOT/launchctl.exit" 2>/dev/null || echo 0)"
  EOF
  chmod +x "$HV_ROOT/bin/launchctl"
  ```

- `launchd-install-refused`: `"$VH" record launchd-install-refused "$VH" hage daemon install`. Exit 1. Then `ls "$LA"` is empty and `$HV_ROOT/launchctl.calls` does not exist.
- `launchd-uninstall-order`: write a plist to `$LA/com.hage.daemon.plist` (a placeholder is enough: the file is what uninstall removes), then `"$VH" record launchd-uninstall-order "$VH" hage daemon uninstall`. Exit 0. `launchctl.calls` holds `bootout gui/<uid>/com.hage.daemon plist=present`, then `print gui/<uid>/com.hage.daemon plist=present` (uninstall waits until `print` says the job is not loaded), and `ls "$LA"` is empty afterwards. Then `"$VH" hage ls` still answers: uninstall does not stop the daemon.
- `launchd-uninstall-kept`: write the placeholder plist again, `echo 5 > "$HV_ROOT/launchctl.exit"`, then `"$VH" record launchd-uninstall-kept "$VH" hage daemon uninstall`. Exit 1 with "launchctl did not unload the job". The plist is still in `$LA`. Reset with `echo 0 > "$HV_ROOT/launchctl.exit"`.
- `launchd-uninstall-still-listed`: write the placeholder plist again, remove the `print` line from the fake (`sed -i '' '/= print/d' "$HV_ROOT/bin/launchctl"`), then `"$VH" record launchd-uninstall-still-listed "$VH" hage daemon uninstall`. After about 25 s it exits 1 with "launchd still lists com.hage.daemon 25 s after bootout". The plist is still in `$LA`, and `launchctl.calls` has many `print` lines. Run this step last, or write the fake again after it.

## Gotchas

- The instance is not the default home, so `daemon install` is refused here by design (`serves()` in `app/src/hage/launch_agent.py`). The plist content (`Label`, `ProgramArguments` with `-m hage daemon`, the `PATH`, `KeepAlive`, `RunAtLoad`, the log paths) and the `bootstrap` call are proven by `app/tests/test_launch_agent.py`, not by this feature. A success path through `vh` would need a default home, which `vh` does not make.
- The uninstall placeholder plist is not the one `install` writes. It exists only so that uninstall has something to unload and remove.
- Never run `hage daemon install` or `uninstall` without the fake `launchctl` first on PATH. The real `launchctl` loads a real job for the live `~/.hage` daemon.
- Keep the `HAGE_LAUNCH_AGENTS_DIR` line in `$HV_ROOT/extra.env`: each `"$VH" hage` call reads its environment from that file. Without the line, the CLI looks for the plist in the scratch home's LaunchAgents folder, not in `$LA`.
- `$LA` is a scratch folder: remove it after the run (`rm -rf "$LA"`), as `down` does not.
