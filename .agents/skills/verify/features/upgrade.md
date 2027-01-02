# Upgrade install

`hage update` installs the new code for the install channel, upgrades the Toad and pi-acp pins that are installed, restarts hage, and rolls back when the new hage does not answer with its version within 30 s (#688). `--no-restart` only installs. A run that installs new code ends with `hage doctor --problems`, a `--no-restart` run too. A failed run, a run with nothing to install, and a `--no-restart` run with no daemon and its dependencies out of date (`no-daemon` below) do not.

## Sub-features

- `release`: `uv tool upgrade hage`. After a rollback, the receipt pins the old version, so the update installs `hage@latest` instead.
- `source`: `git pull --ff-only` on a clean `main`; a reinstall when `app/pyproject.toml` changed; a skipped pull prints its reason.
- `source-dependencies`: a reinstall when the checkout declares a dependency that the tool venv lacks, with nothing to pull. The reinstall keeps the install's extras (`hage/app[search]`).
- `no-daemon`: when no daemon runs and its dependencies are out of date (a declared one missing or outside its range, or a `pyproject.toml` that cannot be read), the update installs first, then starts the daemon and prints `hage started the daemon with the new code.` (#910). With `--no-restart` it prints `Not restarted (--no-restart). No daemon runs; the next command starts it.`
- `unmanaged`: a copy that uv did not install is refused before the drain, and nothing changes.
- `uv-gate`: a uv older than 0.9.13 stops the update with exit 1 and nothing changes: `` hage update: hage update needs uv 0.9.13 or later (found X); run `uv self update`. `` No uv on `PATH` stops it too. Not driven here; `app/tests/test_upgrade.py` and `test_update.py` cover it.
- `rollback-release`: a new hage that does not start is replaced by the old version; the store backup is restored when that start migrated the store.
- `rollback-source`: no automatic rollback. hage stays stopped, and the update prints the old commit and the commands to go back.
- `no-restart`: the new code is installed, and the running hage keeps its code until `hage update`.

## How to get to it (user POV)

- CLI: `hage update`, `hage update --no-restart`, `hage --version` (the channel and version).
- A version mismatch after `--no-restart`: any hage command prints `hage is running X, installed is Y. Run \`hage update\` to finish.` When the version is the same but the daemon's code changed on disk after it started, the line reads `hage is running X, but its code changed on disk since it started. Run \`hage update\` to finish.`

## Driving it with vh

`scripts/upgrade_source_walk.sh <outdir> <step>...`, from the worktree root, runs the Source,
Source dependencies, No daemon, Source failure and Unmanaged steps below with checks (as
steps, pass the function names `Source`, `SourceDependencies`, `NoDaemon`, `SourceFailure`, `Unmanaged`), the
`hage daemon stop` cases of the Gotchas (`NoDaemonViaStop`, with a broken dependency: exit 1,
`the new code is installed, but the daemon did not start`, the stop mark stays; `StoppedHealthy`,
with healthy dependencies: exit 1 with the stop text, nothing pulled, the stop mark stays), and
the drain steps of [Update](./update.md)
(`UpdateDrain`). It starts its own `vh up` and ends with `vh down`. Measured 2026-12-31: every
check passes; `StoppedHealthy` measured 2027-01-02: every check passes.

Preconditions: a vh instance (`"$VH" up`) for its fake agents and the unmanaged step; the baseline in `README.md` is not needed. Run each install in a scratch folder with `env -i` and this scratch env (the vh pattern):

- `PATH` with the folders of `uv`, `git` and `lsof`, and `/bin` (hage runs `ps`); a scratch `HOME`, `HAGE_HOME`, `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR`, `UV_CACHE_DIR` and `npm_config_prefix`.
- `HAGE_INFERENCE=off`, `HAGE_NOTIFY=off` and `HAGE_NO_UPDATE_CHECK=1`.
- `HAGE_CODEX="$HV_ROOT/bin/codex"` and `HAGE_AGY="$HV_ROOT/bin/agy"` (the vh fakes). Without them, the scratch daemon runs the real codex, which starts a `git ls-remote` of `openai/plugins`.
- `FAKE_CODEX_HOME=<scratch HOME>/.codex`. Without it the fake codex writes no rollout, so a session cannot resume after the update restart (`codex saved no conversation`; the daemon log says `a held prompt was not sent`) and its row reads `unknown`.
- `UV_NO_INDEX=1` for each `hage update` run. The update's check asks PyPI, and a hage on PyPI would replace the find-links wheel. The first install needs PyPI for the dependencies.

The scratch `HOME` is required: it prevents a kickstart of the live `hage web` LaunchAgent job when the update restarts hage. No live `~/.hage`, uv tool, web job or npm prefix is touched.

- Release: copy the worktree's `app/` to a scratch folder with `rsync -aL --exclude .venv` (`-L`, because `app/LICENSE` is a symlink). A release update always targets PyPI's latest version (`curl -s https://pypi.org/pypi/hage/json`; 0.1.3 on 2026-12-30), never the newest wheel in `UV_FIND_LINKS`. So build the old wheel at a version below it that PyPI does not have (0.0.9), and the new one at PyPI's latest, with `uv build --wheel -o <folder>`; change `version` in the copy's `pyproject.toml` between the builds. Put the wheels in separate folders.
- Install 0.0.9 with `UV_FIND_LINKS=<folder of 0.0.9>`, start the daemon with `hage ls`, then run `hage update` with `UV_FIND_LINKS=<folder of the new wheel>` and `UV_NO_INDEX=1`. Expect `hage 0.0.9 -> <PyPI's latest> (release): installed the latest hage without the pin of the rollback` (the `hage==0.0.9` install pinned the receipt), then `hage restarted with the new code. The held prompts are sent after the resume.`, the `hage doctor --problems` output, exit 0, and `hage --version` = <PyPI's latest>. A receipt with no pin gives `upgraded hage`. An install above PyPI's latest (9.0.0) prints `hage is up to date: 9.0.0 (release).`
- Rollback (not driven: it needs a scratch build that adds a store migration and fails after it; `UV_NO_INDEX=1` keeps the update on the local wheels): the build that adds a store migration and stops after it must carry PyPI's latest version, and its folder must also hold the installed 0.0.9 wheel: the rollback reinstalls `hage==0.0.9`, or it prints `The rollback to 0.0.9 failed too`. Expect exit 1, `hage is back on 0.0.9`, the store `PRAGMA user_version` as before (`sqlite3 <HAGE_HOME>/hage.db`), and a file in `<HAGE_HOME>/backups/`.
- Source: a scratch repo with a copy of the worktree on `main`, a bare origin, and a clone as the checkout. Install with `uv tool install --editable <checkout>/app` into the scratch tool dir. Push a version bump from a peer clone, then `hage update`: expect `pulled main`, the reinstall, and `hage --version` = `source, main@<sha>`.
- Unmanaged: the vh instance runs the worktree's `app/.venv`, which uv did not install. `"$VH" record upgrade-unmanaged "$VH" hage update`: expect exit 1 and the `not installed by uv` message.
- Source dependencies: on the scratch source install of `Source` (nothing to pull), remove a declared dependency from the scratch tool venv, for example `uv pip uninstall --python <scratch tool venv>/bin/python websockets`. Expect `hage update --check` to exit 1 with `dependencies out of date: websockets missing`, and `hage web` to print one line with `run \`hage update\`` and no traceback. Then `hage update` exits 0 and reinstalls (`main is up to date; reinstalled for dependencies out of date`; `pulled main` there is a failure, #979); `hage update --check` exits 0 and `websockets` is installed again. The daemon that `Source` restarted runs, so this is the drain and restart path.
- No daemon: remove the dependency again, stop the scratch daemon with `kill <pid>` and wait until the PID is gone (see Gotchas), then `hage update`. Expect `hage started the daemon with the new code.` and a new daemon PID.
- Source failure: do this step after the other source steps: the broken commit stays on origin/main. Push a commit whose `app/src/hage/__main__.py` stops at import. `hage update` exits 1 with `hage stays stopped`, and the printed `git reset --hard` restores the checkout.

## Gotchas

- uv caches a local wheel by its file name. After a rebuild under the same name, run `uv cache clean hage` in the scratch cache, or the install keeps the old code.
- The receipt keeps the find-links folder of the first install. The update needs `UV_FIND_LINKS` to see newer wheels.
- `uv tool install hage==<old>` pins the receipt. `uv tool upgrade` then says "Nothing to upgrade". This is why the update uses `hage@latest` after a rollback.
- Find a scratch daemon with `lsof -t <HAGE_HOME>/daemon.lock`, check it with `lsof -p <pid>` (its files are under the scratch folder), then stop it with `kill <pid>`. Do not use `hage daemon stop`: it writes the stopped mark, and a later `hage update` exits 1. With healthy dependencies it prints ``hage: the daemon was stopped with `hage daemon stop`; run `hage daemon start` `` and pulls nothing; only when a dependency is broken (the stranded route) does it install and end with `the new code is installed, but the daemon did not start`.
- A scratch daemon reads the process table, so it lists the user's live agent processes as unmatched (read only, as in vh).
- PyPI has hage releases (0.1.0 to 0.1.3 on 2026-12-30). A scratch wheel at a version that PyPI has can lose to PyPI's wheel, and a scratch install at or above PyPI's latest reads "up to date". Use versions that PyPI does not have for the installed wheel, and serve the target (PyPI's latest) from a local wheel with `UV_NO_INDEX=1`.
- The supervisor restart (launchd or systemd) is not proven here. Toad and pi-acp upgrades are not proven by a run either (the scratch install has none); `app/tests/test_upgrade.py` covers them.
