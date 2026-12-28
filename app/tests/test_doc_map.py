"""The doc map (docs/agents/doc-map.md): each tracked doc has one entry, and each entry is true (#1259)."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import commit, git, load_script, make_repo, run_script, script_files

ROOT = Path(__file__).resolve().parents[2]
doc_map = load_script("doc_map")
concern_diff = load_script("concern_diff")

SPLIT = "# Split\n\nIntro.\n\n## One\n\nText.\n\n## Two\n\n```\n## Not a heading\n```\n"
DOCS = {
    "README.md": "# Small\n",
    "app/README.md": SPLIT,
    "docs/research/a.md": "# A\n",
    "docs/research/b.html": "<p>B</p>\n",
}
TRACKED = frozenset(DOCS) | {"app/src/hage/cli.py", "app/tests/test_cli.py"}

SAMPLE = """\
# Doc map

## The entries

### README.md

- **Kind**: living
- **Describes**: `app/src/hage/*.py`
- **Checked by**: manual

### app/README.md

- **Kind**: living
- **Sections**: yes
- **Checked by**: manual

### app/README.md § One

- **Kind**: living
- **Describes**: `app/src/hage/cli.py`
- **Checked by**: `app/tests/test_cli.py`; partly manual

### app/README.md § Two

- **Kind**: living
- **Describes**: `app/src/hage/**`
- **Checked by**: manual

### docs/research/**

- **Kind**: record
- **Checked by**: manual
"""


def problems(text: str = SAMPLE, docs: dict[str, str] = DOCS) -> list[str]:
    return doc_map.problems(text, docs, TRACKED | set(docs))


def test_the_sample_map_passes():
    assert problems() == []


def test_a_doc_with_no_entry_fails():
    found = problems(docs={**DOCS, "SCOPE.md": "# Scope\n"})

    assert any("SCOPE.md" in p and "no entry" in p for p in found)


def test_a_doc_in_two_entries_fails():
    text = SAMPLE + "\n### docs/research/a.md\n\n- **Kind**: record\n- **Checked by**: manual\n"

    assert any("docs/research/a.md" in p and "2 entries" in p for p in problems(text))


def test_section_entries_without_sections_yes_fail():
    text = SAMPLE.replace("- **Sections**: yes\n", "")

    assert any("app/README.md" in p and "Sections: yes" in p for p in problems(text))


def test_an_opted_in_doc_with_a_heading_that_has_no_entry_fails():
    one = SAMPLE.index("### app/README.md § Two")
    text = SAMPLE[:one] + SAMPLE[SAMPLE.index("### docs/research/**") :]

    assert any("'## Two'" in p and "no entry" in p for p in problems(text))


def test_an_opted_in_doc_needs_no_describes_on_its_whole_entry():
    assert not any("### app/README.md:" in p for p in problems())


def test_sections_on_a_section_entry_or_a_glob_entry_fails():
    on_section = SAMPLE.replace(
        "- **Describes**: `app/src/hage/**`\n",
        "- **Describes**: `app/src/hage/**`\n- **Sections**: yes\n",
    )
    on_glob = SAMPLE.replace("- **Kind**: record\n", "- **Kind**: record\n- **Sections**: yes\n")

    assert any("§ Two" in p and "Sections" in p for p in problems(on_section))
    assert any("docs/research/**" in p and "Sections" in p for p in problems(on_glob))


def test_a_long_doc_without_sections_yes_needs_no_section_entries():
    docs = {**DOCS, "README.md": "# Long\n\n## A\n\n" + "line\n" * 400}

    assert problems(docs=docs) == []


def test_a_section_entry_for_a_heading_the_doc_lacks_fails():
    text = SAMPLE.replace("§ Two", "§ Three")

    found = problems(text)

    assert any("§ Three" in p and "no '## Three'" in p for p in found)
    assert any("'## Two'" in p and "no entry" in p for p in found)


def test_a_heading_inside_a_code_fence_needs_no_entry():
    assert doc_map.headings(SPLIT) == ["One", "Two"]


def test_a_fence_closes_only_on_its_own_marker_at_least_as_long():
    text = "````\n~~~\n## Hidden\n```\n## Hidden too\n`````\n## Shown\n~~~ python\n## In tildes\n~~~~\n"

    assert doc_map.headings(text) == ["Shown"]


def test_an_entry_for_a_doc_that_does_not_exist_fails():
    text = SAMPLE + "\n### docs/gone.md\n\n- **Kind**: record\n- **Checked by**: manual\n"

    assert any("### docs/gone.md" in p and "names no tracked doc" in p for p in problems(text))


def test_a_section_entry_named_twice_fails():
    two = SAMPLE[SAMPLE.index("### app/README.md § Two") : SAMPLE.index("### docs/research/**")]
    text = SAMPLE.replace(two, two + two)

    assert any("'## Two'" in p and "more than one entry" in p for p in problems(text))


@pytest.mark.parametrize(
    "checked", ["manual; `app/tests/test_cli.py`", "`app/tests/test_cli.py`, manual"]
)
def test_checked_by_manual_mixed_with_a_path_fails(checked):
    text = SAMPLE.replace("- **Checked by**: manual\n", f"- **Checked by**: {checked}\n", 1)

    assert any("### README.md" in p and "Checked by" in p for p in problems(text))


def test_a_describes_glob_that_matches_no_tracked_path_fails():
    text = SAMPLE.replace("`app/src/hage/*.py`", "`app/src/gone/*.py`")

    assert any("app/src/gone/*.py" in p and "matches no tracked path" in p for p in problems(text))


def test_a_checked_by_path_that_does_not_exist_fails():
    text = SAMPLE.replace("`app/tests/test_cli.py`", "`app/tests/test_gone.py`")

    assert any("app/tests/test_gone.py" in p and "untracked" in p for p in problems(text))


def test_a_living_entry_without_describes_fails():
    text = SAMPLE.replace("- **Describes**: `app/src/hage/*.py`\n", "")

    assert any("### README.md" in p and "Describes" in p for p in problems(text))


def test_a_record_with_describes_fails():
    text = SAMPLE.replace(
        "- **Kind**: record\n", "- **Kind**: record\n- **Describes**: `app/src/hage/cli.py`\n"
    )

    assert any("docs/research/**" in p and "Describes" in p for p in problems(text))


def test_a_living_glob_entry_fails():
    text = SAMPLE.replace("- **Kind**: record\n", "- **Kind**: living\n- **Describes**: `app/**`\n")

    assert any("docs/research/**" in p and "record" in p for p in problems(text))


def test_an_unknown_kind_fails():
    text = SAMPLE.replace("- **Kind**: record", "- **Kind**: draft")

    assert any("docs/research/**" in p and "Kind" in p for p in problems(text))


def test_a_checked_by_that_is_not_manual_or_paths_fails():
    text = SAMPLE.replace("- **Checked by**: manual\n", "- **Checked by**: partly manual\n", 1)

    assert any("### README.md" in p and "Checked by" in p for p in problems(text))


def test_recheck_lists_the_entries_whose_describes_globs_a_diff_touches():
    entries = doc_map.load(SAMPLE)

    hits = [e.heading for e in doc_map.recheck(entries, ["app/src/hage/cli.py"])]

    assert hits == ["README.md", "app/README.md § One", "app/README.md § Two"]
    assert doc_map.recheck(entries, ["app/src/hage/web/page.js"])[0].heading == (
        "app/README.md § Two"
    )
    assert doc_map.recheck(entries, ["docs/research/a.md"]) == []


def test_the_recheck_block_names_each_entry_and_its_checks():
    entries = doc_map.load(SAMPLE)

    out = doc_map.render(entries, ["app/src/hage/web/page.js"])

    assert out == (
        "Docs to recheck (docs/agents/doc-map.md):\n  app/README.md § Two (checked by: manual)\n"
    )
    assert doc_map.render(entries, []) == "Docs to recheck (docs/agents/doc-map.md): none\n"


def test_just_concerns_prints_the_sections_a_diff_touches(tmp_path):
    files = script_files()
    files["docs/agents/doc-map.md"] = SAMPLE
    repo = make_repo(tmp_path, files)
    git(repo, "checkout", "-q", "-b", "work")
    commit(repo, {"app/src/hage/cli.py": "x = 1\n"})

    done = run_script(repo, "scripts/concerns.py", "main")

    assert done.returncode == 0, done.stderr
    block = done.stdout.split("\n\nAdvisory lint", 1)[0].split("\n\n")[-1]
    assert block == (
        "Docs to recheck (docs/agents/doc-map.md):\n"
        "  README.md (checked by: manual)\n"
        "  app/README.md § One (checked by: `app/tests/test_cli.py`; partly manual)\n"
        "  app/README.md § Two (checked by: manual)"
    )


def test_just_concerns_without_a_doc_map_skips_the_block(tmp_path):
    files = script_files()
    del files["docs/agents/doc-map.md"]
    repo = make_repo(tmp_path, files)
    git(repo, "checkout", "-q", "-b", "work")
    commit(repo, {"app/src/hage/cli.py": "x = 1\n"})

    done = run_script(repo, "scripts/concerns.py", "main")

    assert done.returncode == 0, done.stderr
    assert "Docs to recheck: no docs/agents/doc-map.md, skipped\n" in done.stdout


def worktree_files() -> frozenset[str]:
    """The tracked and the new, not ignored files that are on disk, so a new doc fails before
    `git add` and a deleted one before it is staged."""
    names = concern_diff.tracked_files() + concern_diff.untracked_files()
    return frozenset(p for p in names if (ROOT / p).is_file())


def test_the_doc_map_is_complete_and_true():
    files = worktree_files()
    docs = {p: (ROOT / p).read_text(errors="replace") for p in files if doc_map.is_doc(p)}

    assert doc_map.problems(doc_map.MAP.read_text(), docs, files) == []
