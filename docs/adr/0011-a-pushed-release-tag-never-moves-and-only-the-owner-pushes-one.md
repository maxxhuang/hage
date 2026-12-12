---
status: accepted
---

# A pushed release tag never moves, and only the owner pushes one

A release tag starts the **Release** workflow, which publishes the version to PyPI. A user may
already have installed that version, and PyPI does not let a deleted file name be uploaded again.
So a pushed `vX.Y.Z` tag is final: it is never deleted, moved or reused. The steps are in
[releasing.md](../agents/releasing.md).

A bad release is yanked on PyPI, so the update notice skips it, and a patch release ships. The
GitHub release and its tag stay as they are.

Only the owner, Max Huang, pushes a release tag. An agent may run the steps up to the local tag.
The dry run on `main` comes before the tag is pushed, and the `release` environment waits for the
owner's approval before PyPI.

## Considered options

- **Delete and re-create a bad tag.** Rejected: the old bytes stay on PyPI, and anyone who pinned
  the tag would get different files under the same name.
- **Let an agent push the tag.** Rejected: the tag push starts the publish to PyPI, and that act
  stays with the owner.

## Consequences

- A tag that is not yet pushed may move during the dry run (releasing.md, step 8).
- No CI check enforces this rule. It binds the owner's own pushes.
