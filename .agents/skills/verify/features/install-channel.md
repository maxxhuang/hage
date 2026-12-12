# Install channel

`hage --version` prints the version and the install channel of the copy that runs (#683):
`release` for a PyPI install, `source, <branch>@<commit>[, dirty]` for an `--editable` checkout,
and `unmanaged` for any other copy. It reads the uv receipt and `direct_url.json` of its own
environment, and needs no daemon.

## Sub-features

- `install-channel-unmanaged`: a copy with no uv receipt (the dev venv) says `unmanaged`.
- `install-channel-release`: a copy from a registry install (no `direct_url.json`) says `release`.
- `install-channel-source`: a `uv tool install --editable` of a checkout says `source`, its branch and commit, and `dirty` when tracked files changed.
- `install-channel-doctor`: `hage doctor` shows the same label on the ok line of its `Update this install with` row: `install: ok; looked for the install channel, found <version> (release)`. Its fix for a copy that uv did not install is the `install.sh` one-liner (see [Install script](./install-sh.md)).

## How to get to it (user POV)

- CLI only: `hage --version`, run from any folder.

## Driving it with vh

Preconditions: the baseline in `README.md`. The scratch uv tool dirs live under `$HV_ROOT`, so
no live tool is touched.

- Record `install-channel-unmanaged` with `"$VH" record install-channel-unmanaged "$VH" hage --version`.
- Build a wheel of the worktree's `app/` into `$HV_ROOT/dist` (`uv build --wheel`).
- Install it as a release-style tool: `UV_TOOL_DIR=$HV_ROOT/tools UV_TOOL_BIN_DIR=$HV_ROOT/bin
  UV_CACHE_DIR=$HV_ROOT/cache uv tool install --python 3.14 --prerelease=allow --find-links
  $HV_ROOT/dist hage==0.1.0`. Record `$HV_ROOT/bin/hage --version` as `install-channel-release`.
- Install the checkout: the same `UV_TOOL_*` variables with `--editable <worktree>/app` and
  `UV_TOOL_BIN_DIR=$HV_ROOT/bin-src`. Record `$HV_ROOT/bin-src/hage --version` as
  `install-channel-source`. It says `dirty` while the worktree has uncommitted tracked changes.

## Gotchas

- The release-style proof is a local wheel, not PyPI: no release is published yet.
- `--prerelease=allow` is needed because hage pins `agent-client-protocol` to a release candidate.
- `dirty` counts tracked changes only; untracked files do not set it.
- For `install-channel-doctor`, run `hage doctor` with the scratch `HAGE_HOME` and tool dirs of the release install, not the vh instance (which is unmanaged).
