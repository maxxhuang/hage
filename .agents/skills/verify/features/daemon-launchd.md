# Daemon LaunchAgent

`hage daemon install` (macOS) writes a LaunchAgent plist into `HAGE_LAUNCH_AGENTS_DIR` and loads it, so launchd keeps the daemon up (#764). `hage daemon uninstall` unloads the job first and removes the plist after. Both serve the default home only (#920). Both run `launchctl`, so this feature puts a fake `launchctl` first on the instance's PATH and points `HAGE_LAUNCH_AGENTS_DIR` at a scratch folder: no real job is loaded and no real folder is written.

## Sub-features

- `launchd-install-refused`: `hage daemon install` in a verify instance exits 1 with "hage daemon install: a LaunchAgent serves the default home (~/.hage) only" (the CLI refuses before it asks the daemon); no plist is written and `launchctl` is not called.
- `launchd-install-refused-keeps-stop`: after `hage daemon stop`, a refused `hage daemon install` leaves `daemon.stopped` in place and starts no daemon: `hage daemon status` still says "not running; stopped on purpose" (#1271).
- `launchd-uninstall-refused`: `hage daemon uninstall` in a verify instance exits 1 with "hage daemon uninstall: a LaunchAgent serves the default home (~/.hage) only"; `launchctl` is not called and the plist stays (#920).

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

- `launchd-install-refused`: `"$VH" record launchd-install-refused "$VH" hage daemon install`. The evidence ends with `[exit 1]` (`vh record` itself exits 0). Then `ls "$LA"` is empty and `$HV_ROOT/launchctl.calls` does not exist.
- `launchd-install-refused-keeps-stop`: `"$VH" hage daemon stop`, then `"$VH" record launchd-install-refused-keeps-stop "$VH" hage daemon install` (exit 1, the message above). Then `ls "$HV_ROOT/h/daemon.stopped"` exists, `lsof -t "$HV_ROOT/h/daemon.lock"` prints nothing, and `"$VH" hage daemon status` says "daemon: not running; stopped on purpose". The doctor then fails on the daemon lines (see `SKILL.md`), so run this last or `down` and `up` after it.
- `launchd-uninstall-refused`: write a placeholder plist to `$LA/com.hage.daemon.plist`, then `"$VH" record launchd-uninstall-refused "$VH" hage daemon uninstall`. The evidence ends with `[exit 1]`, after "hage daemon uninstall: a LaunchAgent serves the default home (~/.hage) only". `$HV_ROOT/launchctl.calls` does not exist and the plist is still in `$LA`.

## Gotchas

- The instance is not the default home, so `daemon install` and `daemon uninstall` are refused here by design (`serves()` in `app/src/hage/launch_agent.py`). The uninstall of the default home (`bootout` while the plist exists, then the plist removed; the plist kept when `bootout` fails and launchd still lists the job, or still lists it after 25 s) is proven by `app/tests/test_launch_agent.py`. The plist content (`Label`, `ProgramArguments` with `-m hage daemon`, the `PATH`, agent paths and agent home folders, `KeepAlive`, `RunAtLoad`, the log paths) and the `bootstrap` call are proven by `app/tests/test_launch_agent.py`, not by this feature. A success path through `vh` would need a default home, which `vh` does not make.
- Default-home uninstall: a failed `bootout` still counts as unloaded when `launchctl print` exits 113, and the plist is removed (#696). Default-home install runs `bootout`, then `enable`, then `bootstrap`. `install --force` keeps a plist that differs as `<name>.bak`. `app/tests/test_launch_agent.py` proves the install order and `--force`; the failed-`bootout` uninstall is proven by `test_a_run_removes_a_launch_agent_that_launchd_no_longer_has` in `app/tests/test_uninstall.py`.
- The uninstall placeholder plist is not the one `install` writes. It exists only to show that uninstall leaves it alone.
- Never run `hage daemon install` or `uninstall` without the fake `launchctl` first on PATH. The real `launchctl` loads a real job for the live `~/.hage` daemon.
- Keep the `HAGE_LAUNCH_AGENTS_DIR` line in `$HV_ROOT/extra.env`: each `"$VH" hage` call reads its environment from that file. Without the line, the CLI looks for the plist in the scratch home's LaunchAgents folder, not in `$LA`.
- `$LA` is a scratch folder: remove it after the run (`rm -rf "$LA"`), as `down` does not.
