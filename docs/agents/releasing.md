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

## Pre-releases

A pre-release publishes to PyPI as a pre-release. Its GitHub release is marked pre-release and is
never the latest, so the README one-liner never installs it. Install one with
`HAGE_VERSION=X.Y.ZaN sh install.sh` (or the fixed URL). Its body is "Pre-release of X.Y.Z" and a
link to the commits since the last tag. `hage update` moves only to a higher final release.

## A bad release

Never delete a release or move a pushed tag. Yank the version on PyPI (the update notice skips
yanked versions), then ship a patch release.

## One-time setup

- GitHub environment `release`, with Max as a required reviewer, and a PyPI trusted publisher for
  `release.yml`.
- GitHub environment `testpypi` (no reviewer), and a TestPyPI trusted publisher for
  `release-dry-run.yml`.
- Tracked in [#709](https://github.com/maxxhuang/hage/issues/709).
