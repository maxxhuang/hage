"""The git branch a chat's repo was on, from the store's root (#780).

Root field 21 repeats one `{1: repo folder, 2: branch}` per git repo the chat tracked. Measured on
cursor-agent 2026.11.22-e9042b2 in a git repo on a named branch (`docs/research/cursor-column.md`
§10). Root field 19 (`active_branch_name`) is absent in that chat.
"""

from __future__ import annotations

from .store import Store

TRACKED_REPOS, REPO_FOLDER, REPO_BRANCH = 21, 1, 2


def branch(store: Store, cwd: str | None) -> str | None:
    """The branch of the tracked repo that holds `cwd`, else of the first one tracked."""
    repos = store.root().messages(TRACKED_REPOS)
    for repo in repos:
        folder = (repo.text(REPO_FOLDER) or "").rstrip("/")
        if folder and cwd and (cwd == folder or cwd.startswith(folder + "/")):
            return repo.text(REPO_BRANCH) or None
    for repo in repos:
        if repo.text(REPO_BRANCH):
            return repo.text(REPO_BRANCH)
    return None
