"""Cut a hage release (`just release X.Y.Z`), or gate and describe a release tag (`check`, `notes`).

A final release takes two runs: the first sets the version and drafts the CHANGELOG.md section;
after the section is edited (its draft marker line deleted) the second commits "Release vX.Y.Z"
and makes an annotated tag. A pre-release commits and tags in one run. Nothing is pushed.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

PYPROJECT = "app/pyproject.toml"
LOCK = "app/uv.lock"
CHANGELOG = "CHANGELOG.md"
RELEASE_FILES = (PYPROJECT, LOCK, CHANGELOG)
DRAFT_MARKER = "<!-- draft: edit the lines, then delete this line -->"

VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?")
CLOSE_KEYWORD = re.compile(r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+#(\d+)")
PRE_RANK = {"a": 0, "b": 1, "rc": 2, None: 3}
REQUIREMENT = re.compile(r"\s*[A-Za-z0-9][A-Za-z0-9._-]*\s*(?:\[[^\]]*\])?\s*([^;@]*)")
PRE_RELEASE_PIN = re.compile(r"\d(?:a|b|rc)\d|\.dev\d")


class ReleaseError(Exception):
    pass


def parse(version: str) -> tuple[int, int, int, int, int] | None:
    match = VERSION.fullmatch(version)
    if match is None:
        return None
    major, minor, patch, pre, number = match.groups()
    return (int(major), int(minor), int(patch), PRE_RANK[pre], int(number or 0))


def is_pre(version: str) -> bool:
    return VERSION.fullmatch(version).group(4) is not None


def run(root: Path, *argv: str, check: bool = True) -> str:
    done = subprocess.run(argv, cwd=root, capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        raise ReleaseError(f"{' '.join(argv)} failed: {done.stderr.strip()}")
    return done.stdout


def git(root: Path, *args: str, check: bool = True) -> str:
    return run(root, "git", *args, check=check)


def repo_root() -> Path:
    return Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip())


def package_version(root: Path) -> str:
    return tomllib.loads((root / PYPROJECT).read_text())["project"]["version"]


def released_versions(root: Path) -> list[tuple[tuple[int, ...], str]]:
    found = []
    for tag in git(root, "tag", "--list", "v*").split():
        key = parse(tag[1:])
        if key is not None:
            found.append((key, tag[1:]))
    return sorted(found)


def last_tag(root: Path) -> str | None:
    versions = released_versions(root)
    return versions[-1][1] if versions else None


def previous_tag(root: Path, version: str, final_only: bool = False) -> str | None:
    below = [
        name
        for key, name in released_versions(root)
        if key < parse(version) and (not final_only or key[3] == PRE_RANK[None])
    ]
    return below[-1] if below else None


def read_changelog(root: Path) -> str:
    path = root / CHANGELOG
    return path.read_text() if path.exists() else ""


def find_section(text: str, version: str) -> tuple[int, int] | None:
    lines = text.splitlines(keepends=True)
    heading = f"## v{version}"
    start = next(
        (
            i
            for i, line in enumerate(lines)
            if line.rstrip() == heading or line.startswith(heading + " ")
        ),
        None,
    )
    if start is None:
        return None
    end = next((j for j in range(start + 1, len(lines)) if lines[j].startswith("## ")), len(lines))
    return start, end


def section_body(text: str, version: str) -> str | None:
    span = find_section(text, version)
    if span is None:
        return None
    lines = text.splitlines(keepends=True)[span[0] + 1 : span[1]]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "".join(lines)


def validate_section(root: Path, version: str) -> str:
    body = section_body(read_changelog(root), version)
    if body is None:
        raise ReleaseError(f"CHANGELOG.md has no section for v{version}")
    if DRAFT_MARKER in body:
        raise ReleaseError(
            f"the v{version} section in CHANGELOG.md is still a draft: "
            "edit it and delete the marker line"
        )
    if CLOSE_KEYWORD.search(body):
        raise ReleaseError(f"the v{version} section has a close keyword (Fixes #N); write (#N)")
    return body


def repo_slug(root: Path) -> str:
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    url = git(root, "remote", "get-url", "origin").strip()
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    if match is None:
        raise ReleaseError(f"origin is not a GitHub remote: {url}")
    return match.group(1)


def release_version(tag: str) -> str:
    version = tag[1:]
    if not tag.startswith("v") or parse(version) is None:
        raise ReleaseError(f"{tag} is not a release tag (vX.Y.Z, vX.Y.ZaN, vX.Y.ZbN or vX.Y.ZrcN)")
    return version


def specifier(requirement: str) -> str:
    match = REQUIREMENT.match(requirement)
    return match.group(1) if match else ""


def pre_release_dependencies(root: Path) -> list[str]:
    dependencies = tomllib.loads((root / PYPROJECT).read_text())["project"].get("dependencies", [])
    return [dep for dep in dependencies if PRE_RELEASE_PIN.search(specifier(dep))]


def check_tag(root: Path, tag: str) -> str:
    version = release_version(tag)
    pins = pre_release_dependencies(root)
    if pins:
        raise ReleaseError(
            f"{PYPROJECT} pins a pre-release dependency: {', '.join(pins)}; pin a final version"
        )
    package = package_version(root)
    if package != version:
        raise ReleaseError(f"{tag} does not match the package version {package}")
    if is_pre(version):
        return "pre"
    validate_section(root, version)
    return "final"


def notes(root: Path, tag: str) -> str:
    version = release_version(tag)
    if not is_pre(version):
        return validate_section(root, version)
    match = VERSION.fullmatch(version)
    base = ".".join(match.group(1, 2, 3))
    previous = previous_tag(root, version)
    slug = repo_slug(root)
    if previous:
        link = f"https://github.com/{slug}/compare/v{previous}...{tag}"
    else:
        link = f"https://github.com/{slug}/commits/{tag}"
    return f"Pre-release of {base}\n\nChanges: {link}\n"


def set_version(root: Path, version: str) -> None:
    if package_version(root) == version:
        return
    run(root, "uv", "version", "--directory", "app", "--no-sync", version)


def draft_section(root: Path, version: str) -> str:
    previous = previous_tag(root, version, final_only=True)
    rev = f"v{previous}..HEAD" if previous else "HEAD"
    subjects = git(root, "log", "--no-merges", "--format=%s", rev).splitlines()
    bullets = ["- " + CLOSE_KEYWORD.sub(r"(#\1)", subject) for subject in subjects]
    return "\n".join([f"## v{version}", DRAFT_MARKER, "", *bullets, ""]) + "\n"


def write_draft(root: Path, version: str) -> None:
    lines = (read_changelog(root) or "# Changelog\n\n").splitlines(keepends=True)
    index = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
    updated = "".join(lines[:index]) + draft_section(root, version) + "".join(lines[index:])
    (root / CHANGELOG).write_text(updated)


def commit_and_tag(root: Path, version: str) -> str:
    git(root, "add", "--", *[p for p in RELEASE_FILES if (root / p).exists()])
    if not git(root, "diff", "--cached", "--name-only").strip():
        raise ReleaseError(f"nothing to commit for v{version}")
    message = f"Release v{version}"
    git(root, "commit", "-q", "-m", message)
    git(root, "tag", "-a", f"v{version}", "-m", message)
    head = git(root, "rev-parse", "--short", "HEAD").strip()
    return f"Tagged v{version} at {head}. Nothing is pushed."


def fetch_origin_main(root: Path) -> None:
    try:
        git(root, "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")
    except ReleaseError as error:
        raise ReleaseError(f"could not fetch origin/main: {error}") from error


def dirty_paths(root: Path) -> set[str]:
    fields = iter(git(root, "status", "--porcelain", "-z", "--untracked-files=all").split("\0"))
    paths = set()
    for entry in fields:
        if not entry:
            continue
        paths.add(entry[3:])
        if set(entry[:2]) & {"R", "C"}:
            paths.add(next(fields))
    return paths


def preflight(root: Path, version: str) -> None:
    if parse(version) is None:
        raise ReleaseError(
            f"{version} is not a release version (X.Y.Z, X.Y.ZaN, X.Y.ZbN or X.Y.ZrcN)"
        )

    changed = dirty_paths(root)
    if changed and not (changed <= set(RELEASE_FILES) and package_version(root) == version):
        raise ReleaseError(
            "the working tree has uncommitted changes: " + ", ".join(sorted(changed))
        )

    branch = git(root, "symbolic-ref", "-q", "--short", "HEAD", check=False).strip()
    if branch != "main":
        raise ReleaseError(f"HEAD is not on main ({branch or 'detached'}); switch to main")

    fetch_origin_main(root)
    behind = int(git(root, "rev-list", "--count", "HEAD..origin/main").strip())
    if behind:
        raise ReleaseError(f"main is behind origin/main by {behind} commits; pull first")

    last = last_tag(root)
    if last and not parse(version) > parse(last):
        raise ReleaseError(f"{version} is not above the last tag v{last}")


def release(root: Path, version: str) -> str:
    preflight(root, version)
    if is_pre(version):
        set_version(root, version)
        return commit_and_tag(root, version)

    if find_section(read_changelog(root), version) is None:
        set_version(root, version)
        write_draft(root, version)
        return (
            f"Drafted the v{version} section in CHANGELOG.md and set the version.\n"
            "Edit the section, delete the draft marker line, then run: "
            f"just release {version}"
        )

    validate_section(root, version)
    set_version(root, version)
    return commit_and_tag(root, version)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "release", help="set the version, draft the notes, commit and tag"
    ).add_argument("version")
    commands.add_parser("check", help="gate a release tag; prints final or pre").add_argument("tag")
    commands.add_parser("notes", help="print the GitHub release body for a tag").add_argument("tag")
    args = parser.parse_args(argv)

    try:
        root = repo_root()
        if args.command == "release":
            print(release(root, args.version))
        elif args.command == "check":
            print(check_tag(root, args.tag))
        else:
            sys.stdout.write(notes(root, args.tag))
    except ReleaseError as error:
        print(f"release: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
