# Upgrade install

`hage update` installs the new code for the install channel, upgrades the Toad and pi-acp pins that are installed, restarts hage, and rolls back when the new hage does not answer with its version within 30 s (#688). `--no-restart` only installs. The run ends with `hage doctor --problems`.

## Sub-features

- `release`: `uv tool upgrade hage`. After a rollback, the receipt pins the old version, so the update installs `hage@latest` instead.
- `source`: `git pull --ff-only` on a clean `main`; a reinstall when `app/pyproject.toml` changed; a skipped pull prints its reason.
- `source-dependencies`: a reinstall when the checkout declares a dependency that the tool venv lacks, with nothing to pull. The reinstall keeps the install's extras (`hage/app[search]`).
- `unmanaged`: a copy that uv did not install is refused before the drain, and nothing changes.
- `rollback-release`: a new hage that does not start is replaced by the old version; the store backup is restored when that start migrated the store.
- `rollback-source`: no automatic rollback. hage stays stopped, and the update prints the old commit and the commands to go back.
- `no-restart`: the new code is installed, and the running hage keeps its code until `hage update`.

## How to get to it (user POV)

- CLI: `hage update`, `hage update --no-restart`, `hage --version` (the channel and version).
- A version mismatch after `--no-restart`: any hage command prints `hage is running X, installed is Y. Run \`hage update\` to finish.`

## Driving it with vh

Preconditions: the baseline in `README.md` is not needed. Run each install in a scratch folder with `env -i`, a scratch `HOME`, `HAGE_HOME`, `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR` and `npm_config_prefix` (the vh pattern). No live `~/.hage`, uv tool or npm prefix is touched.

- Release: build wheels of the worktree's `app/` at 0.1.0 and 0.1.1 with `uv build --wheel`. A 0.1.2 build adds a store migration and stops after it (for the rollback). A 0.1.3 build is the fixed one. Put the wheels in separate folders for each phase.
- Install 0.1.0 with `UV_FIND_LINKS=<folder of 0.1.0>`, start the daemon with `hage ls`, then run `hage update` with `UV_FIND_LINKS=<folder with 0.1.1>`. Expect `hage 0.1.0 -> 0.1.1 (release)` and `hage --version` = 0.1.1.
- Rollback: run `hage update` with `UV_FIND_LINKS` on a folder whose newest wheel is 0.1.2. Expect exit 1, `hage is back on 0.1.1`, the store `PRAGMA user_version` as before (`sqlite3 <HAGE_HOME>/hage.db`), and a file in `<HAGE_HOME>/backups/`.
- Source: a scratch repo with a copy of the worktree on `main`, a bare origin, and a clone as the checkout. Install with `uv tool install --editable <checkout>/app` into the scratch tool dir. Push a version bump from a peer clone, then `hage update`: expect `pulled main`, the reinstall, and `hage --version` = `source, main@<sha>`.
- Source failure: push a commit whose `app/src/hage/__main__.py` stops at import. `hage update` exits 1 with `hage stays stopped`, and the printed `git reset --hard` restores the checkout.
- Unmanaged: run `hage update` from the worktree's `app/.venv/bin/hage`. Expect exit 1 and the `not installed by uv` message.
- Source dependencies: on the scratch source install of `Source` (nothing to pull), remove a declared dependency from the scratch tool venv, for example `uv pip uninstall --python <scratch tool venv>/bin/python websockets`. Expect `hage update --check` to exit 1 with `dependencies out of date: websockets missing`, and `hage web` to print one line with `run \`hage update\`` and no traceback. Then `hage update` exits 0 and reinstalls (`reinstalled for dependencies out of date`); `hage update --check` exits 0 and `websockets` is installed again.

## Gotchas

- uv caches a local wheel by its file name. After a rebuild under the same name, run `uv cache clean hage` in the scratch cache, or the install keeps the old code.
- The receipt keeps the find-links folder of the first install. The update needs `UV_FIND_LINKS` to see newer wheels.
- `uv tool install hage==<old>` pins the receipt. `uv tool upgrade` then says "Nothing to upgrade". This is why the update uses `hage@latest` after a rollback.
- Find a scratch daemon with `lsof -t <HAGE_HOME>/daemon.lock`, check it with `lsof -p <pid>` (its files are under the scratch folder), then stop it by its exact pid.
- A scratch daemon reads the process table, so it lists the user's live agent processes as unmatched (read only, as in vh).
- The supervisor restart (launchd or systemd) is not proven here. Toad and pi-acp upgrades are not proven by a run either (the scratch install has none); `app/tests/test_upgrade.py` covers them.
