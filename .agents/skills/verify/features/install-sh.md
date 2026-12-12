# Install script

`install.sh` installs the hage release of its copy with uv: `uv tool install --python 3.14 hage==<version>`. Its version is stamped by the release, and `HAGE_VERSION` overrides it (#697). It uses the uv on `PATH` when that is 0.9.13 or later, stops on an older one, and runs the pinned uv installer after a SHA-256 check when uv is missing. A rerun repairs a release install with `--force`; a source install is refused, and the script says to run `hage update`. It ends with `hage doctor --problems`, or with `uv tool update-shell` when `hage` is not on `PATH`.

## Sub-features

- `install-sh-fresh`: no hage yet; with uv 0.9.13 or later on `PATH`, the script installs `hage==<stamped version>`, and `HAGE_VERSION` replaces the stamped version.
- `install-sh-uv-old`: a uv older than 0.9.13 stops the script and prints `brew upgrade uv` or `uv self update`; nothing is installed.
- `install-sh-uv-missing`: no uv on `PATH` downloads the pinned installer, and runs it only when its SHA-256 matches the pin; a mismatch stops the script.
- `install-sh-rerun`: over a release install, the script runs `uv tool install --force` (the repair); over a source install, it stops with `hage is a source install (a checkout); run: hage update`.
- `install-sh-path`: when `hage` is not on `PATH` after the install, the script prints `uv tool update-shell`.

## How to get to it (user POV)

- The release one-liner: `curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh`.
- A fixed version: `HAGE_VERSION=0.1.0 sh install.sh`, or the `releases/download/vX.Y.Z/install.sh` copy.
- Verify first: download `install.sh` and `SHA256SUMS`, run `shasum -a 256 --check --ignore-missing SHA256SUMS`, then `sh install.sh`.

## Driving it with vh

Preconditions: the baseline in `README.md` is not needed. No GitHub release is published yet, so the run uses a stamped copy of the script and a local wheel. Every uv call runs with a scratch `HOME`, `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR`, `UV_CACHE_DIR` and `PATH` (the vh pattern of [Upgrade install](./upgrade.md)); the live uv tools are not touched.

- Build the wheel as in [Install channel](./install-channel.md) into `$HV_ROOT/dist` (version 0.1.0).
- Stamp a copy of the worktree's script in its own new folder: `mkdir -p "$HV_ROOT/install-copy" && sed 's/^STAMPED_VERSION=""/STAMPED_VERSION="0.1.0"/' install.sh > "$HV_ROOT/install-copy/install.sh"`.
- `install-sh-fresh`: `record install-sh-fresh env -i HOME="$HV_ROOT/home" PATH="$HV_ROOT/bin:$(dirname "$(command -v uv)"):/usr/bin:/bin" UV_TOOL_DIR="$HV_ROOT/tools" UV_TOOL_BIN_DIR="$HV_ROOT/bin" UV_CACHE_DIR="$HV_ROOT/cache" UV_FIND_LINKS="$HV_ROOT/dist" sh "$HV_ROOT/install-copy/install.sh"`. Expect the `uv tool install` line for `hage==0.1.0`, then the doctor output. Then `"$HV_ROOT/bin/hage" --version` says `0.1.0 (release)`.
- `install-sh-rerun`: run the same command again. Expect `uv tool install --force` in the output and the same version.
- `install-sh-uv-old`: put a fake `uv` first on `PATH` (a script in its own folder, `$HV_ROOT/fake-uv/uv`, that prints `uv 0.9.12` for `--version`). Expect exit 1 and `uv 0.9.12 is older than 0.9.13; run: brew upgrade uv, or uv self update`.
- `install-sh-rerun`, source case: `uv tool install --editable` of a scratch checkout into the same `UV_TOOL_DIR`, then run the script again. Expect exit 1 and `hage is a source install (a checkout); run: hage update`.
- `install-sh-path`: run the fresh install with `PATH` that lacks `$HV_ROOT/bin`. Expect `hage is not on PATH. Run: uv tool update-shell, then open a new shell.`

## Gotchas

- The release-style proof is a local wheel and a stamped copy, not the GitHub release asset. The one-liner itself is proven only after the first release is published (#520 makes the repository public).
- `install-sh-uv-missing` downloads from `astral.sh`, so it needs network. Without it, the script stops with `could not download`. The SHA-256 mismatch branch is proven by `app/tests/test_install_sh.py` with a fake installer.
- `uv tool install` with `--python 3.14` downloads Python when the machine does not have it; the run is slower then.
- The receipt keeps the find-links folder of the first install, as in [Upgrade install](./upgrade.md): a rerun that needs a newer wheel must change `UV_FIND_LINKS`.
