"""`hage subagents <id>` prints a subagent's own subagents under it, indented (#253)."""

from __future__ import annotations

import re

from hage import cli


def sub(sid: str, start: float, parent: str | None = None) -> dict:
    return {
        "id": sid,
        "description": sid,
        "type": "general-purpose",
        "state": "done",
        "startedAt": start,
        "endedAt": start + 60,
        "lastStep": "Bash(ls)",
        "parentId": parent,
    }


def test_a_subagents_subagent_prints_indented_under_its_parent(capsys):
    cli._print_subagents(
        {
            "readable": True,
            "subagents": [
                sub("inner-b", 30, "outer"),
                sub("other", 20),
                sub("outer", 10),
                sub("inner-a", 25, "outer"),
                sub("deep", 40, "inner-a"),
            ],
        }
    )
    names = [
        re.search(r" m  (.*?) \(", line).group(1) for line in capsys.readouterr().out.splitlines()
    ]
    assert names == ["outer", "└ inner-a", "  └ deep", "└ inner-b", "other"]


def test_a_subagent_whose_parent_is_not_listed_prints_at_the_top(capsys):
    cli._print_subagents({"readable": True, "subagents": [sub("orphan", 10, "gone")]})
    assert "└" not in capsys.readouterr().out
