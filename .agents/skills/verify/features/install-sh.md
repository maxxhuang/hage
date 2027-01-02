# Install script

`install.sh` installs the hage release of its copy with uv: `uv tool install --python 3.14 hage==<version>`. Its version is stamped by the release, and `HAGE_VERSION` overrides it (#697). It uses the uv on `PATH` when that is 0.9.13 or later, stops on an older one, and runs the pinned uv installer after a SHA-256 check when uv is missing. A rerun repairs a release install with `--force`; a source install is refused, and the script says to run `hage update`. It does no setup itself: it prints `hage <version> is installed.` and ends with `hage setup` ([Setup](./setup.md)), run as `hage` from `PATH`, else as `hage` in `uv tool dir --bin`, with stdin on `/dev/null` (under `curl | sh` stdin holds the rest of the script; setup asks on `/dev/tty`). `HAGE_NO_SETUP=1` skips the setup and prints `To set it up, run: hage setup`; `HAGE_YES=1` and `HAGE_TTY` reach it through the environment; a non-zero setup prints `see above, then run: hage setup` and the install still exits 0. It prints `uv tool update-shell` when `hage` is not on `PATH`.

## Sub-features

- `install-sh-fresh`: no hage yet; with uv 0.9.13 or later on `PATH`, the script installs `hage==<stamped version>`, and `HAGE_VERSION` replaces the stamped version.
- `install-sh-uv-old`: a uv older than 0.9.13 stops the script and prints `brew upgrade uv` or `uv self update`; nothing is installed.
- `install-sh-uv-missing`: no uv on `PATH` downloads the pinned installer, and runs it only when its SHA-256 matches the pin; a mismatch stops the script.
- `install-sh-rerun`: over a release install, the script runs `uv tool install --force` (the repair); over a source install, it stops with `hage is a source install (a checkout); run: hage update`.
- `install-sh-path`: when `hage` is not on `PATH` after the install, the script still runs `hage setup` by its path in `uv tool dir --bin`, then prints `uv tool update-shell`.
- `install-sh-setup`: after the install, the script runs `hage setup` once, with stdin on `/dev/null`; `HAGE_NO_SETUP=1` skips it and names it; when no `hage` is found, or the found path is not executable, it prints `The installer could not find hage. When hage is on PATH, run: hage setup` or `hage is not at <path>. When hage is on PATH, run: hage setup` and runs no setup; `HAGE_YES=1` and `HAGE_TTY` reach it; a setup that exits non-zero does not fail the install.
- `install-sh-prereqs`: before the uv lookup, the script checks `git` and `python3`. When one is missing (on macOS, also a `/usr/bin` stub while `xcode-select -p` fails or its folder has no executable `usr/bin/<tool>`), it prints `install.sh: warning: missing <tools>; ...` and the one install command (`xcode-select --install` on macOS, `sudo apt install <missing>` where `apt-get` is, else a line naming the package manager of the system) on stderr, and goes on: exit code and install call are unchanged. It never runs a stub.
- `install-sh-no-version`: a copy with no stamped version and no `HAGE_VERSION` stops with `install.sh: this install.sh has no version; use a release copy, or set HAGE_VERSION`, and hage is not installed. The stop comes after the uv check: with no uv on `PATH`, the pinned uv installer runs first.

## How to get to it (user POV)

- The release one-liner: `curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh`.
- A fixed version: `HAGE_VERSION=<version> sh install.sh`, or the `releases/download/vX.Y.Z/install.sh` copy.
- Verify first: download `install.sh` and `SHA256SUMS`, run `shasum -a 256 --check --ignore-missing SHA256SUMS`, then `sh install.sh`.

## Driving it with vh

Preconditions: a vh instance (`"$VH" up`) for `"$VH" record`; the baseline in `README.md` is not needed. No GitHub release is published yet, so the run uses a stamped copy of the script and a local wheel. Every uv call runs with `env -i`, a scratch `HOME`, `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR`, `UV_CACHE_DIR` and `PATH` (the vh pattern of [Upgrade install](./upgrade.md)); the live uv tools are not touched.

- Build a wheel at a version that PyPI does not have, so that uv takes the local wheel: `rsync -aL --exclude .venv <worktree>/app/ "$HV_ROOT/src9/"`, set `version = "9.0.0"` in `$HV_ROOT/src9/pyproject.toml`, then `uv build --wheel -o "$HV_ROOT/dist"` in `$HV_ROOT/src9`. With a version that PyPI has, `hage==<version>` can install PyPI's wheel.
- Stamp a copy of the worktree's script in its own new folder: `mkdir -p "$HV_ROOT/install-copy" && sed 's/^STAMPED_VERSION=""/STAMPED_VERSION="9.0.0"/' install.sh > "$HV_ROOT/install-copy/install.sh"`.
- Make `$HV_ROOT/fake` with the shared fake `launchctl` (linked as in [Setup](./setup.md)), `npm` and `brew`. After a `setup-service` run in the same instance, first run `rm -rf "$HV_ROOT/fake/launchctl.jobs" "$HV_ROOT/fake/launchctl.calls" "$HV_ROOT/LaunchAgents"`, because the fake keeps its jobs next to the link. The fakes are needed because `install.sh` runs `hage setup`, and under a scratch `HOME` a real `/bin/launchctl` would boot out the live `com.hage.daemon` and `com.hage.web` jobs, and a real `npm` would install globally. `HAGE_TTY` names a file that does not exist, so setup asks nothing and leaves each outside install as a `Left for you:` line.
- Put the `env -i` call in a small script file, because `"$VH" record` cannot run a shell function. Its first argument goes first on `PATH`; its second names the scratch tool dir:

  ```sh
  UVDIR="$(dirname "$(command -v uv)")"
  cat > "$HV_ROOT/e.sh" <<EOF
  exec env -i HOME="$HV_ROOT/home" PATH="\$1:$HV_ROOT/fake:$UVDIR:/usr/bin:/bin" HAGE_TTY="$HV_ROOT/no-tty/x" HAGE_BREW_PATHS=/nonexistent HAGE_LAUNCH_AGENTS_DIR="$HV_ROOT/LaunchAgents" UV_TOOL_DIR="$HV_ROOT/\$2" UV_TOOL_BIN_DIR="$HV_ROOT/\$2-bin" UV_CACHE_DIR="$HV_ROOT/cache" UV_FIND_LINKS="$HV_ROOT/dist" sh "$HV_ROOT/install-copy/install.sh"
  EOF
  ```

- `install-sh-fresh`: `"$VH" record install-sh-fresh sh "$HV_ROOT/e.sh" "$HV_ROOT/t1-bin" t1`. Expect exit 0, uv's ` + hage==9.0.0` line, `hage 9.0.0 is installed.`, then the `hage setup` output (its `Set up:` and `Left for you:` lists, and the last line `To check everything, run: hage doctor`). Put `HAGE_NO_SETUP=1` inside the `env -i` list of a copy of `e.sh` (`sed 's/ UV_FIND_LINKS=/ HAGE_NO_SETUP=1 UV_FIND_LINKS=/' "$HV_ROOT/e.sh" > "$HV_ROOT/e-noset.sh"`, then run it with a new tool dir) to see `Setup skipped (HAGE_NO_SETUP=1). To set it up, run: hage setup` instead; in the environment of `e.sh` it does not reach the script, because `env -i` drops it. The exit code is 0 even when the setup leaves steps. Then `"$HV_ROOT/t1-bin/hage" --version` says `hage 9.0.0 (release)`.
- `install-sh-rerun`: run the same install again: `"$VH" record install-sh-rerun sh "$HV_ROOT/e.sh" "$HV_ROOT/t1-bin" t1`. The script does not print the `uv tool install --force` command. Prove the repair by uv's ` ~ hage==9.0.0` line (a reinstall), a `$HV_ROOT/t1/hage/uv-receipt.toml` with no `editable`, and the same `--version`.
- `install-sh-uv-old`: put a fake `uv` first on `PATH` (a script in its own folder, `$HV_ROOT/fake-uv/uv`, that prints `uv 0.9.12` for `--version`): `"$VH" record install-sh-uv-old sh "$HV_ROOT/e.sh" "$HV_ROOT/fake-uv" t3`. Expect exit 1, `install.sh: uv 0.9.12 is older than 0.9.13; run: brew upgrade uv, or uv self update` on stderr, and no `$HV_ROOT/t3`.
- `install-sh-path`: run a fresh install into its own tool dir, with a `PATH` that lacks its bin dir: `"$VH" record install-sh-path sh "$HV_ROOT/e.sh" /nonexistent t2`. Expect `hage is not on PATH. Run: uv tool update-shell, then open a new shell.` Run it before the source case, or in a tool dir that the source case does not use.
- `install-sh-rerun`, source case: `uv tool install --force --editable <worktree>/app` with the same `env -i` variables and `UV_TOOL_DIR="$HV_ROOT/t1"`, `UV_TOOL_BIN_DIR="$HV_ROOT/t1-bin"`. Then `"$VH" record install-sh-source sh "$HV_ROOT/e.sh" "$HV_ROOT/t1-bin" t1`. Expect exit 1 and `hage is a source install (a checkout); run: hage update`.

## Gotchas

- The release-style proof is a local wheel and a stamped copy, not the GitHub release asset. The one-liner itself is proven only after the first release is published.
- `install-sh-no-version` is proven by `app/tests/test_install_sh.py` (`test_copy_without_a_version_stops_before_installing`); an unstamped worktree copy run with no `HAGE_VERSION` shows it.
- `install-sh-prereqs` is proven by `app/tests/test_install_sh.py` with fake tools and a fake `uname`; a real clean macOS is not driven.
- `install-sh-uv-missing` downloads from `astral.sh`, so it needs network. Without it, the script stops with `could not download`. The SHA-256 mismatch branch is proven by `app/tests/test_install_sh.py` with a fake installer.
- The fresh, rerun and source runs need network to PyPI: `UV_FIND_LINKS` holds only the hage wheel, and uv resolves its dependencies from PyPI.
- `$UVDIR` on `PATH` can be `/opt/homebrew/bin`, which also holds real agents and `node`. The setup then installs their hooks and skills into the scratch `HOME` (`installed hage's pi hook and skill`, `installed hage's codex hook`); nothing outside `$HV_ROOT` changes.
- `uv tool install` with `--python 3.14` downloads Python when the machine does not have it; the run is slower then.
- The receipt keeps the find-links folder of the first install, as in [Upgrade install](./upgrade.md): a rerun that needs a newer wheel must change `UV_FIND_LINKS`.
