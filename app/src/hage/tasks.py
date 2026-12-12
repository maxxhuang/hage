"""Deriving a task's handle, and filing a session under one.

Both jobs are pure and both are deliberately dumb. The app derives a *handle* from
what a human wrote and it files sessions by a rule a human declared; it never invents
a description, never guesses a task for a session, and never scores one against the
other.
"""

from __future__ import annotations

import os
import re
import unicodedata

# Long enough to stay readable at a glance, short enough to type. The description is
# not truncated — only the handle derived from it.
SLUG_MAX = 48

_NOT_WORD = re.compile(r"[^a-z0-9]+")


def words(text: str) -> list[str]:
    """The lowercase ASCII words of `text`, as `slug` folds them."""
    folded = unicodedata.normalize("NFKD", text)
    ascii_only = folded.encode("ascii", "ignore").decode().lower()
    return [w for w in _NOT_WORD.split(ascii_only) if w]


def slug(description: str) -> str:
    """A deterministic kebab-case handle. Frozen at creation and never re-derived.

    Deterministic on purpose: a tiny model asked to name the task would put
    nondeterminism in the identity path, and a key that can come out differently for
    the same input is not a key.
    """
    handle = "-".join(words(description))
    if len(handle) <= SLUG_MAX:
        return handle
    cut = handle[: SLUG_MAX + 1]
    # Truncating mid-word reads like a typo; drop the partial word if there is one.
    return (cut.rsplit("-", 1)[0] if "-" in cut[1:] else cut[:SLUG_MAX]).strip("-")


def unique(handle: str, taken: set[str], fallback: str) -> str:
    """`-2`, `-3`, … on collision.

    A description that survives none of the folding above — punctuation, or a script
    with no ASCII form — leaves nothing to derive a handle from, and an empty name is
    not addressable. The fallback names the *handle* only; the description it belongs
    to is still the human's, stored exactly as written.
    """
    base = handle or fallback
    if base not in taken:
        return base
    for n in range(2, 10_000):
        candidate = f"{base}-{n}"
        if candidate not in taken:
            return candidate
    raise ValueError(f"cannot find a free name for {base!r}")


def normalize_root(path: str) -> str:
    """Resolved once, when a human declares it.

    Resolving matters here rather than being tidiness: the agents report real paths —
    a session in `/tmp/x` records `/private/tmp/x` on this platform — so a rule written
    as the human typed it would match nothing and fail *silently*, which is the worst
    way for a rule to be wrong.
    """
    return os.path.realpath(os.path.expanduser(path))


def file_under(cwd: str, roots: dict[str, list[str]]) -> str | None:
    """Which task's roots contain this cwd, if exactly one answer is defensible.

    **Longest root wins**: a task declared on a worktree is more specific than one
    declared on the repo above it, and the specific answer is the one a human meant.
    A genuine tie — two tasks claiming equally deep roots — is left **unfiled**,
    because picking one would be the app inventing a placement, and `Unassigned` is a
    true statement where a coin flip is not.
    """
    found = contenders(cwd, roots)
    return found[0] if len(found) == 1 else None


def contenders(cwd: str, roots: dict[str, list[str]]) -> list[str]:
    """Every task whose root is the deepest one containing this cwd. More than one is
    a tie."""
    if not cwd:
        return []
    target = os.path.realpath(cwd)
    depth_of: dict[str, int] = {}
    for task_id, task_roots in roots.items():
        for root in task_roots:
            if target == root or target.startswith(root.rstrip(os.sep) + os.sep):
                depth_of[task_id] = max(depth_of.get(task_id, 0), len(root))
    if not depth_of:
        return []
    deepest = max(depth_of.values())
    return sorted(t for t, d in depth_of.items() if d == deepest)
