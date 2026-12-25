# Releasing hage

A release is a PEP 440 version on PyPI, an annotated `vX.Y.Z` tag, and a GitHub release with the
wheel, the sdist, a stamped `install.sh`, `SHA256SUMS` and attestations. The decisions are in
[#695](https://github.com/maxxhuang/hage/issues/695).

Only Max pushes a tag. An agent may run the steps up to the local tag. The policy is in
[ADR 0011](../adr/0011-a-pushed-release-tag-never-moves-and-only-the-owner-pushes-one.md).

## Steps

1. Start from a clean, current `main`: `git switch main && git pull --ff-only`. Then run the
   real-agent tests, with each agent installed and signed in: `just test-real`. Read its log: the
   failed and skipped tests, and the `tested-with:` lines at its end. Each agent whose real-agent
   tests all passed gets the version of its binary and the date in its `tested.json`, in the
   "Tested with" table of `app/README.md` and in the support matrix. Each other agent keeps its
   earlier values, and its line says why. Commit those files on `main`.
2. Pick the version. A final release is `0.MINOR.PATCH` (MINOR for a feature or a breaking change,
   PATCH for fixes). A pre-release is `X.Y.ZaN`, `X.Y.ZbN` or `X.Y.ZrcN`. It must be above the last
   tag.
3. Draft a final release: `just release X.Y.Z`. It sets the version (`uv version`) and writes a
   `## vX.Y.Z` section at the top of `CHANGELOG.md`, one line per commit since the last final
   release.
4. Edit the section. Keep the user-facing lines, reword them for a user, and delete the draft marker
   line. A close keyword (`Fixes #N`) is refused: write `(#N)`.
5. Commit and tag: `just release X.Y.Z` again. It commits "Release vX.Y.Z" and makes the annotated
   tag. Nothing is pushed. A pre-release skips steps 3 and 4 and commits and tags in one run.
6. Push `main`: `git push origin main`.
7. Run the **Release dry run** workflow on `main`. It builds `X.Y.Z.devN` (N is the run number
   times 100 plus the run attempt, so a re-run gets a new version), publishes it to TestPyPI, then
   runs `install.sh` on Ubuntu and macOS. The install takes each package from PyPI when PyPI has a
   matching version, and from TestPyPI otherwise. The workflow sets uv's `UV_INDEX` to PyPI,
   `UV_DEFAULT_INDEX` to TestPyPI and `UV_INDEX_STRATEGY=unsafe-first-match`, so only
   `hage==X.Y.Z.devN` comes from TestPyPI, before and after hage is on PyPI. Each job runs `hage --version`, `hage doctor --problems`
   (exit 1 means problems, not a failure), `hage update --check` and `hage uninstall --yes`.
   `hage update --check` passes with exit 0 or 1. Exit 2 (the check could not run) passes only when
   PyPI has no `hage` project (HTTP 404), which is the case before the first release. The job then
   prints a note. Any other exit fails the job. The job also fails when the output of these
   commands (and of `install.sh`) has a line with `failed to load`.
8. If the dry run fails, fix the cause on `main` with a new commit, re-point the local tag
   (`git tag -f -a vX.Y.Z -m "Release vX.Y.Z"`), and run the dry run again. A tag that is
   **not yet pushed** may move. `git tag -f` is not permission to re-tag a pushed tag.
9. Push the tag: `git push origin vX.Y.Z`. The Release workflow runs in order: check (the tag, the
   package version, the changelog section, no pre-release pin in `[project].dependencies`,
   `just check`), build (the stamped `install.sh`),
   publish to PyPI (the `release` environment waits for Max's approval), then the GitHub release.

## When an agent prepares a final release

The `main` ruleset requires the CI checks, and only the admin role can push to `main` past them.
`just release` refuses a branch that is not `main`. So an agent prepares the release on a branch,
and Max pushes only the tag:

1. On a branch off `origin/main`, set the version: `uv version --directory app --no-sync X.Y.Z`.
2. Write the `## vX.Y.Z` section at the top of `CHANGELOG.md` (steps 3 and 4 above).
3. Check the gate: `python3 scripts/release.py check vX.Y.Z` must print `final`.
4. Open a pull request and merge it after CI passes.
5. Run the **Release dry run** on `main` (step 7). Its head commit is the commit to tag:
   `gh run view <run-id> -R maxxhuang/hage --json headSha -q .headSha`.
6. Max tags that commit and pushes the tag:

   ```sh
   git fetch origin
   git tag -a vX.Y.Z -m "Release vX.Y.Z" <head-sha>
   git push origin vX.Y.Z
   ```

## Pre-releases

A pre-release publishes to PyPI as a pre-release. Its GitHub release is marked pre-release and is
never the latest, so the README one-liner never installs it. Install one with
`HAGE_VERSION=X.Y.ZaN sh install.sh` (or the fixed URL). Its body is "Pre-release of X.Y.Z" and a
link to the commits since the last tag. `hage update` moves only to a higher final release.

## A bad release

Never delete a release or move a pushed tag. Yank the version on PyPI (the update notice skips
yanked versions), then ship a patch release.

## The release smoke test

After a release is on GitHub and PyPI, run the **Release smoke** workflow
(`.github/workflows/release-smoke.yml`) by hand. On a clean `macos-latest` and `ubuntu-latest`
runner it:

1. Installs hage with the one-line `install.sh` (input `install-version`: empty takes the latest
   release, `X.Y.Z` with no leading `v` takes the fixed URL of that release).
2. Checks `hage --version` (`(release)`). Runs `hage doctor`: exit 1 passes, because the runner
   has no agents; exit 2 or a `failed to load` line fails.
3. Runs the daemon and `hage web` under launchd (`hage daemon install`, `hage web install`) or two
   systemd user units.
4. Drives a session through the fake codex (`app/tests/fake_codex.py`).

With the input `update`, it also needs a release on PyPI that is newer than the installed one. It
checks `hage update --check` (exit 1), the update notice in `hage doctor`, the CLI and `hage web`,
then runs `hage update --yes` while the session is busy. It checks the new version, a new daemon
PID under the supervisor, and an answer from the same session.

To prove an update, install the older release: for example `install-version: 0.1.0` and
`update: true` after `0.1.1` is on PyPI. The workflow cannot prove a real agent session: the
driven session uses the fake codex, with no agent login.

The script, its expected messages and the fake codex come from the ref that you dispatch, not
from the installed release. Dispatch from a ref whose script matches the installed versions. When a
message that the script checks changes, change the script too. At the end the workflow runs
`hage uninstall --yes`. The logs are in the `smoke-logs-<os>` artifact.

## One-time setup

- GitHub environment `release`, with Max as a required reviewer, and a PyPI trusted publisher for
  `release.yml`.
- GitHub environment `testpypi` (no reviewer), and a TestPyPI trusted publisher for
  `release-dry-run.yml`.
- Tracked in [#709](https://github.com/maxxhuang/hage/issues/709).
