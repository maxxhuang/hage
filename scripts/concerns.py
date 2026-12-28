"""List the concerns and the docs to recheck that a change touches (`just concerns [BASE]`).

A concern's `Paths` bullet holds git pathspec globs (`:(glob)` rules: `*` and `?` stay in one
directory, `**` crosses directories). A concern with no `Paths` is printed as "check by hand".
"""

from __future__ import annotations

import argparse
import re
import sys
import textwrap
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

import concern_lint
import doc_map
import headed_list
from concern_diff import added_lines, changed_paths, header, no_base, resolve_base
from headed_list import ENFORCED_BY, TICK, glob_matches

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "docs" / "agents" / "cross-cutting-concerns.md"

HEADING = re.compile(r"^(\d+)\. (.+)$")


@dataclass
class Concern:
    number: int | None
    title: str
    fields: dict[str, list[str]] = field(default_factory=dict)

    @property
    def paths(self) -> list[str]:
        return TICK.findall(" ".join(self.fields.get("Paths", [])))


def load(text: str) -> list[Concern]:
    """The concerns, with the bold fields of each."""
    concerns: list[Concern] = []
    for item in headed_list.load(text):
        if heading := HEADING.match(item.title):
            concerns.append(Concern(int(heading.group(1)), heading.group(2).strip(), item.fields))
        else:
            concerns.append(Concern(None, item.title, item.fields))
    return concerns


def problems(text: str, tracked: Collection[str]) -> list[str]:
    """What is wrong with the concern list's shape: each concern's lines, and its numbers."""
    found: list[str] = []
    numbers: list[int] = []
    for concern in load(text):
        if concern.number is None:
            found.append(f"heading has no concern number: {concern.title!r}")
            continue
        number = concern.number
        numbers.append(number)
        for label in ("Trigger", "Action"):
            if not any(concern.fields.get(label, [])):
                found.append(f"concern {number}: no {label} line with text")
        enforced = concern.fields.get("Enforced by", [])
        if len(enforced) != 1:
            found.append(f"concern {number}: {len(enforced)} Enforced by lines, want 1")
        elif not enforced[0]:
            found.append(f"concern {number}: Enforced by line is empty")
        elif not ENFORCED_BY.fullmatch(enforced[0]):
            found.append(f"concern {number}: Enforced by is not manual or backticked paths")
        else:
            found += [
                f"concern {number}: Enforced by names an untracked path: {path}"
                for path in TICK.findall(enforced[0])
                if path not in tracked
            ]
    if not numbers:
        found.append("no concerns found")
    elif numbers != list(range(1, len(numbers) + 1)):
        found.append(f"concern numbers are {numbers}, want 1..{len(numbers)} in order")
    return found


def matching(concerns: list[Concern], paths: list[str]) -> list[Concern]:
    return [c for c in concerns if any(glob_matches(glob, p) for glob in c.paths for p in paths)]


def render(concerns: list[Concern], paths: list[str], base: str) -> str:
    if paths:
        lines = [f"{len(paths)} changed path(s) against {base}.", ""]
    else:
        lines = [f"No changed paths against {base}.", ""]
    for concern in matching(concerns, paths):
        lines.append(f"### {concern.number}. {concern.title}")
        for label in ("Trigger", "Action"):
            for text in concern.fields.get(label, []):
                lines.append(textwrap.fill(f"{label}: {text}", width=100, subsequent_indent="    "))
        lines.append("")
    lines.append("Check by hand:")
    for concern in concerns:
        if not concern.paths:
            lines.append(f"  {concern.number}. {concern.title}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "base", nargs="?", default="main", help="ref to diff against (default: main)"
    )
    args = parser.parse_args(argv)
    ref = resolve_base(args.base)
    if ref is None:
        sys.stdout.write(no_base(args.base))
        return 0
    concerns = load(LIST.read_text())
    paths = changed_paths(ref)
    sys.stdout.write(header(ref))
    sys.stdout.write(render(concerns, paths, ref))
    sys.stdout.write("\n" + doc_map.report(paths))
    sys.stdout.write("\nAdvisory lint (scripts/concern_lint.py):\n")
    sys.stdout.write(concern_lint.report(added_lines(ref)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
