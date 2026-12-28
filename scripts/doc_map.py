"""The doc map (docs/agents/doc-map.md): the code each tracked doc describes, and what checks it.

An entry is a `###` heading with bold fields (`headed_list.py`), as in the concern list. The heading is a doc path, a
record glob, or `<path> § <## heading>` for one section of a doc whose entry has `Sections: yes`.
`Describes` holds code globs, matched as the concern `Paths` are.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import headed_list
from headed_list import ENFORCED_BY, TICK, glob_matches

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "docs" / "agents" / "doc-map.md"
SECTION = " § "
KINDS = ("living", "record")
FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")


@dataclass
class Entry:
    heading: str
    fields: dict[str, list[str]] = field(default_factory=dict)

    @property
    def doc(self) -> str:
        return self.heading.partition(SECTION)[0]

    @property
    def section(self) -> str | None:
        return self.heading.partition(SECTION)[2] or None

    @property
    def is_glob(self) -> bool:
        return any(c in self.doc for c in "*?")

    @property
    def kind(self) -> str | None:
        kinds = self.fields.get("Kind", [])
        return kinds[0] if len(kinds) == 1 else None

    @property
    def split(self) -> bool:
        return self.fields.get("Sections") == ["yes"]

    @property
    def describes(self) -> list[str]:
        return TICK.findall(" ".join(self.fields.get("Describes", [])))

    @property
    def checked_by(self) -> str:
        return " ".join(self.fields.get("Checked by", []))

    def covers(self, path: str) -> bool:
        return glob_matches(self.doc, path) if self.is_glob else self.doc == path


def load(text: str) -> list[Entry]:
    return [Entry(item.title, item.fields) for item in headed_list.load(text)]


def is_doc(path: str) -> bool:
    return path.endswith((".md", ".html"))


def headings(text: str) -> list[str]:
    """The `##` headings, outside code fences. A fence closes on its own marker, at least as long."""
    found: list[str] = []
    fence = ""
    for line in text.splitlines():
        if match := FENCE.match(line):
            marker, rest = match.groups()
            if not fence:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence) and not rest.strip():
                fence = ""
        elif not fence and line.startswith("## "):
            found.append(line[len("## ") :].strip())
    return found


def _entry_problems(entry: Entry, tracked: Collection[str]) -> list[str]:
    name = f"### {entry.heading}"
    found: list[str] = []
    if entry.kind not in KINDS:
        found.append(f"{name}: want one Kind line, living or record")
    if entry.is_glob and (entry.section or entry.kind != "record"):
        found.append(f"{name}: a glob entry must be a whole-doc record")
    if "Sections" in entry.fields and (entry.is_glob or entry.section or not entry.split):
        found.append(f"{name}: Sections is `yes`, and only on the entry of one doc")
    if entry.kind == "living" and not entry.describes and not entry.split:
        found.append(f"{name}: a living entry needs a Describes line with globs")
    if entry.kind == "record" and "Describes" in entry.fields:
        found.append(f"{name}: a record has no Describes line")
    found += [
        f"{name}: Describes glob {glob!r} matches no tracked path"
        for glob in entry.describes
        if not any(glob_matches(glob, p) for p in tracked)
    ]
    checked = entry.fields.get("Checked by", [])
    if len(checked) != 1 or not ENFORCED_BY.fullmatch(checked[0]):
        found.append(f"{name}: want one Checked by line, manual or backticked paths")
    else:
        found += [
            f"{name}: Checked by names an untracked path: {path}"
            for path in TICK.findall(checked[0])
            if path not in tracked
        ]
    return found


def problems(text: str, docs: Mapping[str, str], tracked: Collection[str]) -> list[str]:
    """What is wrong with the map, for the tracked docs (path to text) and all tracked paths."""
    entries = load(text)
    found: list[str] = []
    for entry in entries:
        found += _entry_problems(entry, tracked)
        if not any(entry.covers(p) for p in docs):
            found.append(f"### {entry.heading}: names no tracked doc")
    for path, doc_text in sorted(docs.items()):
        whole = [e for e in entries if e.covers(path) and not e.section]
        sections = [e for e in entries if e.doc == path and e.section]
        count = len(whole)
        if count != 1:
            found.append(f"{path}: in {count} entries, want 1" if count else f"{path}: no entry")
        if any(e.split for e in whole):
            found += _section_problems(path, headings(doc_text), [e.section for e in sections])
        elif sections:
            found.append(f"{path}: has section entries, but its entry has no Sections: yes")
    return found


def _section_problems(path: str, have: list[str], named: list[str | None]) -> list[str]:
    found = [f"### {path}{SECTION}{s}: the doc has no '## {s}'" for s in named if s not in have]
    found += [f"{path}: '## {h}' has no entry" for h in have if h not in named]
    found += [f"{path}: '## {s}' has more than one entry" for s in set(named) if named.count(s) > 1]
    return found


def recheck(entries: list[Entry], paths: list[str]) -> list[Entry]:
    """The entries whose Describes globs the changed paths touch."""
    return [e for e in entries if any(glob_matches(g, p) for g in e.describes for p in paths)]


def render(entries: list[Entry], paths: list[str]) -> str:
    title = "Docs to recheck (docs/agents/doc-map.md):"
    hits = recheck(entries, paths)
    if not hits:
        return f"{title} none\n"
    return "\n".join([title, *(f"  {e.heading} (checked by: {e.checked_by})" for e in hits)]) + "\n"


def report(paths: list[str]) -> str:
    """The "Docs to recheck" block for the changed paths, read from the map on disk."""
    if not MAP.exists():
        return "Docs to recheck: no docs/agents/doc-map.md, skipped\n"
    return render(load(MAP.read_text()), paths)
