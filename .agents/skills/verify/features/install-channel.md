# Install channel

`hage --version` prints the version and the install channel of the copy that runs (#683):
`release` for a PyPI install, `source, <branch>@<commit>[, dirty]` for an `--editable` checkout,
and `unmanaged` for any other copy. It reads the uv receipt and `direct_url.json` of its own
environment, and needs no daemon.

## Sub-features

- `install-channel-unmanaged`: a copy with no uv receipt (the dev venv) says `unmanaged`.
- `install-channel-release`: a copy from a registry install (no `direct_url.json`) says `release`. Only an install by name from a registry or find-links is `release`; a uv tool install by path or git URL (a non-editable `direct_url.json`) is `unmanaged`.
- `install-channel-source`: a `uv tool install --editable` of a checkout says `source`, its branch and commit, and `dirty` when tracked files changed. A HEAD with no branch shows `detached@<commit>`.
- `install-channel-doctor`: `hage doctor` shows the same label on the ok line of its `Update this install with` row: `install: ok; looked for the install channel, found <version> (release)`. A copy that uv did not install is broken: "hage was not installed by uv, so `hage update` cannot update it".
- `install-channel-doctor-pull`: a source install off `main`, or with tracked changes, is broken in the same row: `install: broken (hage update will not pull this checkout: the checkout is on <branch>, not main); looked for the install channel, found <version> (source, <branch>@<sha>)`. With tracked changes on `main` the reason is `the checkout has tracked changes`; off `main` the branch reason comes first (`pull_skip` in `install.py`), and a detached HEAD gives `the checkout is on no branch, not main`. Both broken cases print one combined fix line: `` fix: for a checkout: commit or stash the tracked changes, then `git switch main`; for another copy: install a release with `curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh` `` (see [Install script](./install-sh.md)).

## How to get to it (user POV)

- CLI only: `hage --version`, run from any folder.

## Driving it with vh

Preconditions: the baseline in `README.md`. The scratch uv tool dirs live under `$HV_ROOT`, so
no live tool is touched.

- Record `install-channel-unmanaged` with `"$VH" record install-channel-unmanaged "$VH" hage --version`.
- Build a wheel of the worktree's `app/` into `$HV_ROOT/dist`: run `uv build --wheel -o "$HV_ROOT/dist"` in `<worktree>/app`.
- Install it as a release-style tool: `UV_TOOL_DIR=$HV_ROOT/tools UV_TOOL_BIN_DIR=$HV_ROOT/bin-rel
  UV_CACHE_DIR=$HV_ROOT/cache uv tool install --python 3.14 --find-links
  $HV_ROOT/dist hage==<version>`, with `<version>` from `app/pyproject.toml` (the wheel's version). Record it with `"$VH" record install-channel-release "$HV_ROOT/bin-rel/hage" --version`.
- Install the checkout into its own tool dirs: `UV_TOOL_DIR=$HV_ROOT/tools-src
  UV_TOOL_BIN_DIR=$HV_ROOT/bin-src UV_CACHE_DIR=$HV_ROOT/cache uv tool install --python 3.14
  --editable <worktree>/app`. Record it with `"$VH" record install-channel-source "$HV_ROOT/bin-src/hage" --version`.
  It says `dirty` while the worktree has uncommitted tracked changes.

## Gotchas

- PyPI has releases of hage (0.1.0 to 0.1.3 on 2026-12-30). A pin to a version on PyPI can install PyPI's wheel and not the local one: `hage==0.1.0` with a 0.1.3 wheel in `--find-links` installs PyPI's 0.1.0. The label proof holds for either wheel. To prove the worktree's code, build the wheel at a version that PyPI does not have (see [Install script](./install-sh.md)).
- Use separate `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` for the release and the source install. uv replaces a tool of the same name in the same tool dir, so a shared dir loses the release install.
- Never use `$HV_ROOT/bin` as `UV_TOOL_BIN_DIR`. It is vh's own folder (the fake agents), first on the `PATH` of every instance process.
- `dirty` counts tracked changes only; untracked files do not set it.
- For `install-channel-doctor`, run `$HV_ROOT/bin-rel/hage doctor` with a scratch `HOME` and `HAGE_HOME`, not the vh instance (which is unmanaged).
- The source install of a worktree on a branch reads broken in `hage doctor` (`install-channel-doctor-pull`). That is expected off `main`.
