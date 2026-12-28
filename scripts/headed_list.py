"""The `###` lists that the concern scripts read (the concern list, the doc map).

Each `###` heading starts an item with bold `- **Label**: text` fields. `#` and `##` headings end
the current item, and a `####` sub-section holds no fields. Globs follow git pathspec `:(glob)`
rules: `*` and `?` stay in one directory, `**` crosses directories.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FIELD = re.compile(r"^- \*\*([^*]+)\*\*(?: \([^)]*\))?: ?(.*)$")
TICK = re.compile(r"`([^`]+)`")
ENFORCED_BY = re.compile(
    r"manual|(`[^`]+`( \(advisory\))?)(, `[^`]+`( \(advisory\))?)*(; partly manual)?"
)


@dataclass
class Item:
    title: str
    fields: dict[str, list[str]] = field(default_factory=dict)


def load(text: str) -> list[Item]:
    items: list[Item] = []
    current: Item | None = None
    label: str | None = None
    in_subsection = False
    for line in text.splitlines():
        if line.startswith("### "):
            current = Item(line[len("### ") :].strip())
            items.append(current)
            label, in_subsection = None, False
        elif line.startswith(("# ", "## ")):
            current, label = None, None
        elif line.startswith("#"):
            label, in_subsection = None, True
        elif current is None or in_subsection:
            continue
        elif match := FIELD.match(line):
            label = match.group(1).strip()
            current.fields.setdefault(label, []).append(match.group(2).strip())
        elif label and line.startswith("  ") and line.strip():
            current.fields[label][-1] += " " + line.strip()
        else:
            label = None
    return items


def glob_matches(glob: str, path: str) -> bool:
    return re.fullmatch(_glob_regex(glob), path) is not None


def _glob_regex(glob: str) -> str:
    parts: list[str] = []
    i = 0
    while i < len(glob):
        if glob.startswith("**/", i) and (i == 0 or glob[i - 1] == "/"):
            parts.append("(?:.*/)?")
            i += 3
        elif glob.startswith("/**", i) and i + 3 == len(glob):
            parts.append("/.*")
            i += 3
        elif glob[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(glob[i]))
            i += 1
    return "".join(parts)
