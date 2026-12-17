# Update notice

The daemon checks for a newer hage at its start and once a day, and writes the result to
`$HAGE_HOME/update-check.json`. A newer version shows as one stderr line after a terminal command's
output, as a closable notice in hage web's Needs you, and as the `Newest version` row of
`hage doctor` (#692). A version mismatch replaces it. `HAGE_NO_UPDATE_CHECK=1` and the Settings
switch **Check for updates** stop the network call.

## Sub-features

- `update-notice-doctor`: `hage doctor` has the `Newest version` row: `ok` when up to date, `warn` with the newer version when one is out, `warn` with the error of a failed check, `off` with `HAGE_NO_UPDATE_CHECK=1` or the setting off, `n/a` for a hage that uv did not install (a verify instance).
- `update-notice-cli`: a newer version prints one stderr line on a terminal, not with `--json`, and not twice in a day.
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
  `n/a  Newest version`, because `vh` runs a hage that uv did not install. The `warn` row with
  `hage 99.0.0 is available` needs a uv tool install, so `vh` cannot show it.
- CLI: the notice is on stderr only with a terminal. Run
  `script -q "$EVIDENCE/update-notice-cli.txt" "$VH" hage ls </dev/null`: the file has the
  `hage 99.0.0 is available` line once, and `h/update-check.json` now has `notifiedAt`. A second
  run within a day prints no line. `hage ls --json` shows none. `"$VH" record … script -q /dev/null …`
  gives no terminal, so it prints no line.
- Page: `"$VH" rpc session.list` and check that `updateNotice` names `99.0.0` with a `url`; take a
  `shot` of the Needs you list and look at it. Close the notice in the page, reload, and check
  it stays closed; then write a `latest` of `99.0.1`, wait 6 s, and check it comes back.
- Setting off: `"$VH" rpc settings.set '{"updateCheck":false}'`, wait 6 s. `updateNotice` in
  `session.list` is `null`, and `hage doctor` shows `off  Newest version` with "the update check is
  off in Settings".

## Gotchas

- A test never reaches PyPI: the variable is set for pytest. `vh` does not set it, but a verify
  instance runs a hage that uv did not install, so its check makes no network call and records only
  `{"channel":"unmanaged"}`.
- A source checkout's check runs `git fetch origin main` in the checkout. In a verify run, point
  nothing at the live checkout; keep the fake record approach.
- A version mismatch replaces the notice: `hage ls` prints the mismatch line, not the notice,
  when the installed version differs from the running daemon.
