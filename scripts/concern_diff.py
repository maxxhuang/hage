"""The git side of the concern scripts: the base ref, its header, and the paths and lines a diff adds."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE = "main"
FALLBACK_BASE = "origin/main"

HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
NEW_FILE = "+++ "


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    command = ["git", "-c", "core.quotePath=false", *args]
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)


def _git(*args: str) -> str:
    done = _run(*args)
    if done.returncode:
        raise SystemExit(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def resolve_base(base: str) -> str | None:
    """The default base is `main`, else `origin/main`. Any other base is used as it is named."""
    refs = (base, FALLBACK_BASE) if base == DEFAULT_BASE else (base,)
    for ref in refs:
        if _run("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0:
            return ref
    return None


def no_base(base: str) -> str:
    names = f"{DEFAULT_BASE} or {FALLBACK_BASE}" if base == DEFAULT_BASE else base
    return f"No base ref ({names}): nothing to lint.\n"


def header(ref: str) -> str:
    merged = _run("merge-base", ref, "HEAD")
    short = "none"
    if merged.returncode == 0:
        short = _git("rev-parse", "--short", merged.stdout.strip()).strip()
    return f"base {ref} (merge-base {short})\n"


def _ranges(ref: str) -> tuple[str, str]:
    """The committed changes since ref, then the uncommitted ones."""
    return f"{ref}...HEAD", "HEAD"


def _names(*args: str) -> list[str]:
    return [name for name in _git(*args).split("\0") if name]


def tracked_files() -> list[str]:
    return _names("ls-files", "-z")


def untracked_files() -> list[str]:
    return _names("ls-files", "-z", "--others", "--exclude-standard")


def line_count(path: str) -> int:
    try:
        return len((ROOT / path).read_text(errors="replace").splitlines())
    except OSError:
        return 0


def changed_paths(ref: str) -> list[str]:
    paths = set(untracked_files())
    for rng in _ranges(ref):
        paths.update(_names("diff", "--name-only", "-z", "--no-renames", rng))
    return sorted(paths)


def parse_added(diff: str) -> dict[str, set[int]]:
    """The new-file line numbers that each file's `-U0` diff adds."""
    added: dict[str, set[int]] = {}
    path: str | None = None
    old_left = new_left = new_line = 0
    for text in diff.splitlines():
        if text.startswith("\\"):
            continue
        if old_left or new_left:
            if text.startswith("-"):
                old_left -= 1
            elif text.startswith("+"):
                new_left -= 1
                if path is not None:
                    added.setdefault(path, set()).add(new_line)
                new_line += 1
            continue
        if text.startswith(NEW_FILE):
            name = text[len(NEW_FILE) :].split("\t")[0]
            path = None if name == "/dev/null" else name.removeprefix("b/")
        elif match := HUNK.match(text):
            old_left = int(match.group(1) or 1)
            new_line = int(match.group(2))
            new_left = int(match.group(3) or 1)
    return added


def added_lines(ref: str) -> dict[str, set[int]]:
    """The lines added since ref, uncommitted or in a new untracked file."""
    added: dict[str, set[int]] = {}
    for rng in _ranges(ref):
        diff = _git("diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", rng)
        for path, lines in parse_added(diff).items():
            added.setdefault(path, set()).update(lines)
    for path in untracked_files():
        added.setdefault(path, set()).update(range(1, line_count(path) + 1))
    return added
