# Update notice

The daemon checks for a newer hage at its start and once a day, and writes the result to
`$HAGE_HOME/update-check.json`. A newer version shows as one stderr line after a terminal command's
output, as a closable notice in hage web's Needs you, and as the `Newest version` row of
`hage doctor` (#692). A version mismatch replaces it. `HAGE_NO_UPDATE_CHECK=1` and the Settings
switch **Check for updates** stop the network call.

## Sub-features

- `update-notice-doctor`: `hage doctor` has the `Newest version` row: `ok` when up to date, `warn` with the newer version when one is out, `warn` with the error of a failed check, `off` with `HAGE_NO_UPDATE_CHECK=1`.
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
  `"$VH" record update-notice-off "$VH" hage doctor --problems`. The `Newest version` row says `off`.
- Without the variable, write a release-style record into the run's home (its `installed` must be
  the version that runs, and `latest` a higher one):
  `{"checkedAt": <now>, "channel": "release", "installed": "<running>", "latest": "99.0.0"}` into
  `$HV_ROOT/home/update-check.json` (use the home that `vh` prints). Record `hage doctor` as
  `update-notice-doctor`: the row is `warn` with `hage 99.0.0 is available`.
- Record `hage ls` with `"$VH" record update-notice-cli …`. Its output is on stdout; the notice is
  on stderr only with a terminal, so run it under `script -q /dev/null` to get one, and check that
  the line is there once and not on a second run within a day. `hage ls --json` shows none.
- Page: `"$VH" rpc session.list` and check that `updateNotice` names `99.0.0` with a `url`; take a
  `shot` of the Needs you list and look at it. Close the notice in the page, reload, and check
  it stays closed; then write a `latest` of `99.0.1` and check it comes back.

## Gotchas

- A test or a verify run never reaches PyPI: the variable is set for them, so the check is off
  unless the run writes its own record.
- A source checkout's check runs `git fetch origin main` in the checkout. In a verify run, point
  nothing at the live checkout; keep the fake record approach.
- A version mismatch replaces the notice: `hage ls` prints the mismatch line, not the notice,
  when the installed version differs from the running daemon.
