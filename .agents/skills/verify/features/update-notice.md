# Update notice

The daemon checks for a newer hage at its start and once a day, and writes the result to
`$HAGE_HOME/update-check.json`. A newer version shows as one stderr line after a terminal command's
output, as a closable notice in hage web's Needs you, and as the `Newest version` row of
`hage doctor` (#692). A version mismatch replaces it. `HAGE_NO_UPDATE_CHECK=1` and the Settings
switch **Check for updates** stop the network call.

## Sub-features

- `update-notice-doctor`: `hage doctor` has the `Newest version` row: `ok` when up to date, `warn` with the newer version when one is out, `warn` with the error of a failed check, `warn` "not checked yet" when `update-check.json` is missing, `off` with `HAGE_NO_UPDATE_CHECK=1` or the setting off, `n/a` for a hage that uv did not install (a verify instance).
- `update-notice-cli`: a newer version prints one stderr line on a terminal, not with `--json`, not in an agent session (`HAGE_SESSION_ID` set), and not twice in a day.
- `update-notice-source`: a source checkout's notice says "origin/main is N commits ahead of your checkout (…). Run: hage update", or why `hage update` will not pull. It has no `url`, so no release-notes link.
- `update-notice-web`: hage web lists the notice in Needs you with a release-notes link; closing it hides it until a newer version comes out.
- `update-notice-off`: with the setting off, the daemon writes no check and shows no notice.

## How to get to it (user POV)

- CLI: `hage doctor` and `hage doctor --problems`; any terminal command such as `hage ls` once the
  check has recorded a newer version.
- Page: the Needs you list in hage web, and Settings → Daemon → Check for updates.

## Driving it with vh

Preconditions: the baseline in `README.md`. Never write into the live `~/.hage`; `vh` gives this
run its own home. A fake newer release needs no network: write the check file by hand.

- Turn the check off at start with `HAGE_NO_UPDATE_CHECK=1` in the `vh up --env` list, and record
  `"$VH" record update-notice-off "$VH" hage doctor`. The `Newest version` row says `off` and
  names `HAGE_NO_UPDATE_CHECK=1`. Use plain `hage doctor`: `--problems` hides the `off` row.
- Without the variable, the daemon runs a check at its start and writes `{"channel":"unmanaged",…}`.
  After `vh up` returns, write a release-style record over it (`installed` is not read; `latest`
  must be higher than the running version):
  `{"checkedAt": <now>, "channel": "release", "installed": "x", "latest": "99.0.0"}` into
  `$HV_ROOT/h/update-check.json` (the instance's `HAGE_HOME`). A `checkedAt` of now keeps the
  hourly check from writing over it. Wait 6 s: the daemon refreshes the notice every 5 s.
- Record `hage doctor` as `update-notice-doctor`: in a verify instance the row is
  `n/a   Newest version` (the flag is padded to 6 characters), because `vh` runs a hage that uv
  did not install. The `warn` row with `hage 99.0.0 is available` needs a uv tool install, so
  `vh` cannot show it.
- CLI: the notice is on stderr only with a terminal. Run
  `script -q "$EVIDENCE/update-notice-cli.txt" "$VH" hage ls </dev/null`: the file has the
  `hage 99.0.0 is available` line once, and `h/update-check.json` now has `notifiedAt`. A second
  run within a day prints no line. The line is
  `hage 99.0.0 is available (installed <version>). Run: hage update` (`<version>` is `version` in `app/pyproject.toml`, 0.1.3 on 2026-12-30). `hage ls --json` shows none.
  `"$VH" record … script -q /dev/null …` gives no terminal, so it prints no line.
- Page: `"$VH" rpc session.list` and check that `updateNotice` names `99.0.0` with a `url` that
  ends in `/releases/tag/v99.0.0`; take a `shot` of the Needs you list and look at it. Close the notice in the page, reload, and check
  it stays closed; then write a `latest` of `99.0.1`, wait 6 s, and check it comes back.
- Setting off: `"$VH" rpc settings.set '{"updateCheck":false}'`, wait 6 s. `updateNotice` in
  `session.list` is `null`, and `hage doctor` shows `off   Newest version` with "the update check is
  off in Settings". To match the doctor rows, grep the flag and `Newest version` apart.

## Gotchas

- A test never reaches PyPI: the variable is set for pytest. `vh` does not set it, but a verify
  instance runs a hage that uv did not install, so its check makes no network call and records only
  `{"channel":"unmanaged"}`.
- A source checkout's check runs `git fetch origin main` in the checkout. In a verify run, point
  nothing at the live checkout; keep the fake record approach.
- `hage update --check` runs a check at once and writes `update-check.json`. It ignores both off
  switches and prints `auto check: off (…); this check ran anyway`. In a vh instance (unmanaged)
  it exits 2 with `hage update: could not check: this hage was not installed by uv …` and rewrites
  the record as `"channel": "unmanaged"` with no `latest`, which drops a fake record: write the
  fake record again after it (measured 2026-12-31).
- A version mismatch replaces the notice: `hage ls` prints the mismatch line, not the notice,
  when the installed version differs from the running daemon.
