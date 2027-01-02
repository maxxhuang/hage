# Version mismatch

When the installed hage differs from the running daemon (an update installed, the daemon not yet restarted), each CLI command that goes through `cli.py` `_cli_client` prints one stderr line (`hage ls` and `hage pending` do; `hage daemon …`, `hage web …`, `hage doctor`, `hage setup`, `hage update --check`, `hage acp-proxy` and `hage --version` print none, measured 2027-01-01 for `doctor`, `daemon status` and `web status`; the two status commands say it in their `installed` line instead, see `daemon-status-mismatch` in [Daemon and web control](./daemon-control.md)), and hage web lists a problem in Needs you. Neither restarts anything. The daemon's `daemon.ping` reply carries its `version`, and `session.list` carries `versionMismatch`.

## Sub-features

- `mismatch-cli`: a CLI command prints `hage is running X, installed is Y. Run \`hage update\` to finish.` on stderr.
- `mismatch-web`: `session.list` has `versionMismatch` with `running`, `installed`, `text` and `why` (`installed is Y`, or `but its code changed on disk since it started`); the page's Needs you lists it as one problem. The problem can be dismissed and has the action `hage update`; its Needs you key is `version`, and a dismissal stores the fingerprint `running|installed`.
- `mismatch-clear`: when the installed version matches the running one, both are gone.
- `mismatch-code`: the same version, but hage's code on disk changed after the daemon loaded it (an edit in a checkout, or an update installed with `--no-restart`): the line says `but its code changed on disk since it started`, and `session.list` names it too.

## How to get to it (user POV)

- CLI: any `hage` command after `uv tool upgrade` and before the daemon restarts.
- Page: the Needs you badge in the header of `hage web` (the default); click it to open the list. With Settings → Look → Needs you set to Strip, the list shows as a strip instead. The Three panes layout has no badge: Needs you is in the sidebar.

## Driving it with vh

Preconditions: the baseline in `README.md`. The running daemon keeps the version it loaded at its start, so change the installed version after `up`, not before.

- `"$VH" record mismatch-none "$VH" hage ls` prints no version line (both versions match).
- Move the installed version: the installed metadata is `hage-<version>.dist-info/METADATA` under `app/.venv/lib/python3.14/site-packages/` (find it with a shell glob, not `ls`, which adds colour codes: `set -- app/.venv/lib/python3.14/site-packages/hage-*.dist-info/METADATA`, then use `$1`). Change its `Version:` line to `0.0.0-verify`, and restore it at the end.
- `"$VH" record mismatch-cli "$VH" hage ls`: stderr has `hage is running <daemon version>, installed is 0.0.0-verify. Run \`hage update\` to finish.` and stdout has the table.
- Wait 6 s: the daemon refreshes `versionMismatch` every 5 s. Then `"$VH" record mismatch-web "$VH" rpc session.list '{"tempCwd":"show"}'`: the reply has `versionMismatch` with the same `running` and `installed`, for example `"versionMismatch":{"running":"<daemon version>","installed":"0.0.0-verify","text":"hage is running <daemon version>, installed is 0.0.0-verify. …","why":"installed is 0.0.0-verify"}` (`vh rpc` prints JSON).
- Page: `. "$HV_ROOT/instance.env"` (for `PORT` and `EVIDENCE`), then from the skill folder `node scripts/page_steps.mjs "$PORT" "$HV_ROOT/chrome" "$EVIDENCE" mismatch-page nav:/ shot:badge click:.waits-badge 'read:list:document.querySelector(".waits-pop").innerText' shot:open`. The badge counts every problem of the instance (for example "10 problems"), and `mismatch-page.json` has the version line in the `list` read. `vh shot` cannot open the badge.
- Restore the `Version:` line to the daemon's version, then `"$VH" record mismatch-clear "$VH" hage ls`: no version line. Wait 6 s, then `"$VH" rpc session.list '{"tempCwd":"show"}'`: `versionMismatch` is `null`.
- `mismatch-code`: `touch app/src/hage/version_check.py` in the worktree, then `"$VH" record mismatch-code "$VH" hage ls`: stderr says `but its code changed on disk since it started`. Only a new daemon clears it: run `"$VH" down` after this step.

## Gotchas

- The daemon reports the version it loaded. Changing the dist-info before `up` changes both sides, and no mismatch shows.
- A daemon started by code older than this check reports no version: the line says `an older version`.
- An editable checkout keeps the version string of `app/pyproject.toml` across code changes. The check reads the file times too, so a touched source file is a mismatch (`mismatch-code`); a restart clears it. Any `*.py` edit under `app/src/hage/` (the package folder; `version_check.py` also reads the mtime of the dist-info `INSTALLER` file, so a second `vh up` whose `uv sync` reinstalls hage in the shared `app/.venv` is a mismatch too) while the instance runs, also by another agent, makes `mismatch-none` and `mismatch-clear` fail.
