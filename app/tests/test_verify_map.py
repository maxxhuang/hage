"""The verify skill's feature map keeps the rules in its README: variables, script paths, headings, versions."""

from __future__ import annotations

import re
import tomllib
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".agents" / "skills" / "verify"
FEATURES = SKILL / "features"
VH = SKILL / "scripts" / "vh"
FIRST_RELEASE = (0, 1, 0)

VARIABLE = re.compile(r"\$\{?([A-Z_][A-Z0-9_]*)\b")
DEFINITION = re.compile(
    r"(?:^|[^\w$])([A-Za-z_]\w*)=|\bfor ([A-Za-z_]\w*) in\b|\bread (?:-r )?([A-Za-z_]\w*)|\b(?:as|[Tt]ake) `([A-Za-z_]\w*)`|`([A-Za-z_]\w*)` is\b",
    re.M,
)
NAMED_DOC = re.compile(r"\b([\w-]+\.md)\b")
REPO_PATH = re.compile(
    r"(?<![\w./$-])(?:\$REPO/)?((?:\.agents/skills/verify/)?(?:scripts|fakes)/[\w./*-]+"
    r"|app/[\w./*-]+|docs/[\w./*-]+|tests/[\w./*-]+)"
)
VERSION = re.compile(r"(?<![\w.])v?(\d+)\.(\d+)\.(\d+)(?!\.?\d)")
DATE = re.compile(r"\b20\d\d-\d\d\b")


def _docs() -> list[Path]:
    return [SKILL / "SKILL.md", *sorted(FEATURES.glob("*.md"))]


def _lines():
    for doc in _docs():
        for number, line in enumerate(doc.read_text().splitlines(), 1):
            yield f"{doc.relative_to(SKILL)}:{number}", line


@cache
def _known_variables() -> frozenset[str]:
    """vh's `save`d keys, the instance environment, HV_ROOT, and the `HAGE_*` names that hage sets or reads."""
    text = VH.read_text()
    inst_env = text.split("inst_env() {", 1)[1].split("\n}\n", 1)[0]
    hage = {
        name
        for source in (ROOT / "app" / "src").rglob("*.py")
        for name in re.findall(r"\bHAGE_[A-Z0-9_]+", source.read_text())
    }
    return frozenset(
        {
            "HV_ROOT",
            *re.findall(r"\bsave (\w+)", text),
            *re.findall(r"\b([A-Z_][A-Z0-9_]*)=", inst_env),
            *hage,
        }
    )


def _definitions(doc: Path) -> set[str]:
    return {name for groups in DEFINITION.findall(doc.read_text()) for name in groups if name}


def _unknown_variables() -> list[str]:
    """A doc may use what it sets, what SKILL.md and the README set, and what a feature file it names sets."""
    problems = []
    for doc in _docs():
        text = doc.read_text()
        named = {FEATURES / name for name in NAMED_DOC.findall(text) if (FEATURES / name).exists()}
        scope = {doc, SKILL / "SKILL.md", FEATURES / "README.md", *named}
        known = _known_variables() | {name for source in scope for name in _definitions(source)}
        for number, line in enumerate(text.splitlines(), 1):
            problems += [
                f"{doc.relative_to(SKILL)}:{number}: ${name}"
                for name in VARIABLE.findall(line)
                if name not in known
            ]
    return problems


def _path_exists(token: str) -> bool:
    path = token.rstrip(".,:;)")
    if ".venv" in path:
        return True
    bases = (
        [SKILL, ROOT]
        if path.startswith(("scripts/", "fakes/"))
        else [ROOT / "app"]
        if path.startswith("tests/")
        else [ROOT]
    )
    return any(
        next(base.glob(path), None) if "*" in path else (base / path).exists() for base in bases
    )


def _missing_paths() -> list[str]:
    return [
        f"{where}: {token}"
        for where, line in _lines()
        for token in REPO_PATH.findall(line)
        if not _path_exists(token)
    ]


def _contract_headings() -> list[str]:
    section = (
        FEATURES.joinpath("README.md")
        .read_text()
        .split("## Feature entry contract", 1)[1]
        .split("\n## ", 1)[0]
    )
    return re.findall(r"`([^`]+)`", section.split("in this order:", 1)[1])


def _headings(text: str) -> tuple[list[str], list[str]]:
    h1, h2, fenced = [], [], False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("# "):
            h1.append(line[2:].strip())
        elif not fenced and line.startswith("## "):
            h2.append(line[3:].strip())
    return h1, h2


def _heading_drift() -> list[str]:
    want = _contract_headings()
    drift = []
    for doc in sorted(FEATURES.glob("*.md")):
        if doc.name == "README.md":
            continue
        h1, h2 = _headings(doc.read_text())
        if len(h1) != 1:
            drift.append(f"{doc.name}: {len(h1)} H1s, want 1")
        if h2 != want:
            drift.append(f"{doc.name}: H2s {h2}, want {want}")
    return drift


def _undated_releases() -> list[str]:
    pyproject = tomllib.loads((ROOT / "app" / "pyproject.toml").read_text())
    current = tuple(int(part) for part in pyproject["project"]["version"].split(".")[:3])
    found = []
    for where, line in _lines():
        for match in VERSION.finditer(line):
            version = tuple(map(int, match.groups()))
            if FIRST_RELEASE <= version <= current and not DATE.search(line):
                found.append(f"{where}: {match.group(0)}")
    return found


def _report(problems: list[str], rule: str) -> str:
    return "\n".join([rule, *problems])


def test_recipe_variables_are_saved_by_vh_or_defined_in_the_docs() -> None:
    problems = _unknown_variables()
    assert not problems, _report(problems, "vh does not save these and no doc sets them:")


def test_recipe_paths_exist() -> None:
    problems = _missing_paths()
    assert not problems, _report(problems, "these paths do not exist:")


def test_feature_files_keep_the_contract_headings() -> None:
    assert len(_contract_headings()) == 4
    problems = _heading_drift()
    assert not problems, _report(problems, "the entry contract in features/README.md:")


def test_hage_release_versions_are_dated() -> None:
    problems = _undated_releases()
    assert not problems, _report(
        problems, "write <version>, or date the measured fact on its line:"
    )
