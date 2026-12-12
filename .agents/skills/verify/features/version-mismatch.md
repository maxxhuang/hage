# Version mismatch

When the installed hage differs from the running daemon (an update installed, the daemon not yet restarted), each CLI command prints one stderr line, and hage web lists a problem in Needs you. Neither restarts anything. The daemon's `daemon.ping` reply carries its `version`, and `session.list` carries `versionMismatch`.

## Sub-features

- `mismatch-cli`: a CLI command prints `hage is running X, installed is Y. Run \`hage update\` to finish.` on stderr.
- `mismatch-web`: `session.list` has `versionMismatch` with `running`, `installed` and `text`; the page's Needs you lists it as one problem.
- `mismatch-clear`: when the installed version matches the running one, both are gone.
- `mismatch-code`: the same version, but hage's code on disk changed after the daemon loaded it (an edit in a checkout, or an update installed with `--no-restart`): the line says `but its code changed on disk since it started`, and `session.list` names it too.

## How to get to it (user POV)

- CLI: any `hage` command after `uv tool upgrade` and before the daemon restarts.
- Page: the Needs you list (the header count and the strip) in `hage web`.

## Driving it with vh

Preconditions: the baseline in `README.md`. The running daemon keeps the version it loaded at its start, so change the installed version after `up`, not before.

- `"$VH" record mismatch-none "$VH" hage ls` prints no version line (both versions match).
- Move the installed version: the installed metadata is `hage-<version>.dist-info/METADATA` under `app/.venv/lib/python3.14/site-packages/` (find it with `ls`). Change its `Version:` line to `0.0.0-verify`, and restore it at the end.
- `"$VH" record mismatch-cli "$VH" hage ls`: stderr has `hage is running <daemon version>, installed is 0.0.0-verify. Run \`hage update\` to finish.` and stdout has the table.
- `"$VH" record mismatch-web "$VH" rpc session.list '{"tempCwd":"show"}'`: the reply has `versionMismatch` with the same `running` and `installed`.
- `"$VH" shot mismatch-page /` (wait 6000 ms): the Needs you count includes one problem for the version; open it from the strip and read its text.
- Restore the `Version:` line to the daemon's version, then `"$VH" record mismatch-clear "$VH" hage ls`: no version line, and `versionMismatch` is `null`.

## Gotchas

- The daemon reports the version it loaded. Changing the dist-info before `up` changes both sides, and no mismatch shows.
- A daemon started by code older than this check reports no version: the line says `an older version`.
- An editable checkout keeps the version string `0.1.0` across code changes. The check reads the file times too, so a touched source file is a mismatch (`mismatch-code`); a restart clears it.
