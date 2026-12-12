"""An agy conversation's skill uses, read from its transcript and its child conversations (#446).

Shapes measured on agy 1.4.12, 2026-11-05. The person's slash skill is a `USER_INPUT` step whose
text has `/x is a [Slash Command]:` and `<SKILL>The user has explicitly invoked the (x) skill`.
The model has no skill tool: a `PLANNER_RESPONSE` calls `view_file` (`AbsolutePath`) or
`read_file` (`Path`) on a `SKILL.md`. A `[Slash Command]` for `<PLAN>`, `/goal` and the like
holds no `<SKILL>`; `/babysitter:call` is sometimes left as text that the model then loads.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import test_agy_background_jobs as aj

from hage.extensions.agy.adapter import AgyAdapter

PLUGIN_SKILL = "/home/<user>/.gemini/config/plugins/babysitter/skills/babysit/SKILL.md"


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def asked(index: int, at: str, text: str, expanded: str = "") -> dict:
    content = f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nTime\n{expanded}</ADDITIONAL_METADATA>"
    return {
        "step_index": index,
        "source": "USER_EXPLICIT",
        "type": "USER_INPUT",
        "status": "DONE",
        "created_at": at,
        "content": content,
    }


def slash(
    name: str,
    body: str = "<SKILL>The user has explicitly invoked the ({name}) skill. "
    "You must strictly follow the instructions.</SKILL>",
) -> str:
    return f"/{name} is a [Slash Command]:\n" + body.format(name=name)


def view(index: int, at: str, path: str, tool: str = "view_file") -> dict:
    key = "AbsolutePath" if tool == "view_file" else "Path"
    return aj.called(index, at, (tool, {key: path}))


def uses(tmp_path: Path, steps: list[dict]) -> list[dict]:
    path = aj.transcript(tmp_path, steps)
    return AgyAdapter(home=str(tmp_path)).skills(str(path), aj.CID)


def rows(found: list[dict]) -> list[tuple]:
    return [(u["name"], u["origin"], u["subagentId"]) for u in found]


def test_a_slash_skill_is_a_human_use_with_its_time_and_turn(tmp_path):
    [use] = uses(tmp_path, [asked(0, "2026-11-05T10:00:00Z", "/handoff now", slash("handoff"))])
    assert use == {
        "name": "handoff",
        "short": "handoff",
        "origin": "human",
        "at": epoch("2026-11-05T10:00:00+00:00"),
        "turn": 0,
        "subagentId": None,
        "subagentLabel": None,
    }


def test_a_slash_command_with_no_skill_is_not_a_use(tmp_path):
    plan = "<PLAN>\nYou are in plan mode.\n</PLAN>"
    assert (
        uses(
            tmp_path,
            [
                asked(0, "2026-11-05T10:00:00Z", "/plan x", slash("plan", plan)),
                asked(1, "2026-11-05T10:01:00Z", "/goal y", slash("goal", plan)),
            ],
        )
        == []
    )


def test_a_model_read_of_a_skill_file_is_a_model_use_named_from_its_plugin_path(tmp_path):
    found = uses(
        tmp_path,
        [
            asked(0, "2026-11-05T10:00:00Z", "go"),
            view(1, "2026-11-05T10:00:05Z", PLUGIN_SKILL),
            view(2, "2026-11-05T10:00:09Z", PLUGIN_SKILL, tool="read_file"),
        ],
    )
    assert [(u["name"], u["short"], u["origin"], u["turn"]) for u in found] == [
        ("babysitter:babysit", "babysit", "model", 0)
    ]


def test_a_read_inside_a_skill_folder_is_no_use(tmp_path):
    inside = PLUGIN_SKILL.replace("SKILL.md", "references/x.md")
    assert (
        uses(
            tmp_path,
            [asked(0, "2026-11-05T10:00:00Z", "go"), view(1, "2026-11-05T10:00:05Z", inside)],
        )
        == []
    )


def test_a_file_url_path_is_read_as_a_path(tmp_path):
    found = uses(
        tmp_path,
        [
            asked(0, "2026-11-05T10:00:00Z", "go"),
            view(1, "2026-11-05T10:00:05Z", "file://" + PLUGIN_SKILL),
        ],
    )
    assert [u["name"] for u in found] == ["babysitter:babysit"]


def test_the_same_skill_in_the_next_turn_is_a_new_use(tmp_path):
    found = uses(
        tmp_path,
        [
            asked(0, "2026-11-05T10:00:00Z", "go"),
            view(1, "2026-11-05T10:00:05Z", PLUGIN_SKILL),
            asked(2, "2026-11-05T10:05:00Z", "again"),
            view(3, "2026-11-05T10:05:05Z", PLUGIN_SKILL),
        ],
    )
    assert [u["turn"] for u in found] == [0, 2]


def test_a_typed_name_agy_did_not_expand_and_the_model_then_loads_is_one_human_use(tmp_path):
    found = uses(
        tmp_path,
        [
            asked(0, "2026-11-05T10:00:00Z", "/babysit do it"),
            view(1, "2026-11-05T10:00:05Z", PLUGIN_SKILL),
        ],
    )
    assert rows(found) == [("babysitter:babysit", "human", None)]


def test_a_child_conversations_use_is_named_by_the_child(tmp_path):
    path = aj.transcript(tmp_path, [asked(0, "2026-11-05T10:00:00Z", "go")])
    meta = aj.own(tmp_path) / "subagents" / f"{aj.CHILD}.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(
        json.dumps({"conversationId": aj.CHILD, "subagentDescriptor": {"role": "Probe"}})
    )
    aj.transcript(tmp_path, [view(1, "2026-11-05T10:00:07Z", PLUGIN_SKILL)], aj.CHILD)
    found = AgyAdapter(home=str(tmp_path)).skills(str(path), aj.CID)
    assert [(u["name"], u["origin"], u["subagentId"], u["subagentLabel"]) for u in found] == [
        ("babysitter:babysit", "model", aj.CHILD, "Probe")
    ]


def test_no_conversation_yet_is_none(tmp_path):
    assert AgyAdapter(home=str(tmp_path)).skills(None, None) is None
    assert AgyAdapter(home=str(tmp_path)).skills(None, aj.CID) is None
