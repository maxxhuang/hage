"""A pi session's skill uses, read from its session file (#446).

Shapes measured on pi 1.1.0, 2026-11-05. The person's slash skill is a user message that starts
`<skill name="x" location="…/SKILL.md">`; the model's use is a `read` of a `SKILL.md`. `/exit`
and other commands stay plain text. pi has no subagents.
"""

from __future__ import annotations

import json
from datetime import datetime

from hage.extensions.pi.adapter import PiAdapter


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def at(second: int) -> str:
    return f"2026-11-05T10:00:{second:02d}.000Z"


def user(text: str, second: int, record_id: str = "u1") -> dict:
    return {
        "type": "message",
        "id": record_id,
        "timestamp": at(second),
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def expanded(name: str, location: str, request: str = "go") -> str:
    return (
        f'<skill name="{name}" location="{location}">\nReferences are relative to x.\n\n'
        f"Body\n</skill>\n\n<request>{request}</request>"
    )


def read(path: str, second: int, record_id: str = "a1") -> dict:
    return {
        "type": "message",
        "id": record_id,
        "timestamp": at(second),
        "message": {
            "role": "assistant",
            "content": [
                {
                    "type": "toolCall",
                    "id": f"c-{record_id}",
                    "name": "read",
                    "arguments": {"path": path},
                }
            ],
        },
    }


def uses(tmp_path, records: list[dict]) -> list[dict]:
    path = tmp_path / "sess.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return PiAdapter().skills(str(path), None)


def rows(found: list[dict]) -> list[tuple]:
    return [(u["name"], u["origin"]) for u in found]


def test_a_skill_message_is_a_human_use_with_its_time_and_turn(tmp_path):
    [use] = uses(
        tmp_path,
        [user(expanded("api-knowledge", "/home/<user>/.claude/skills/api-knowledge/SKILL.md"), 1)],
    )
    assert use == {
        "name": "api-knowledge",
        "short": "api-knowledge",
        "origin": "human",
        "at": epoch("2026-11-05T10:00:01+00:00"),
        "turn": "u1",
        "subagentId": None,
        "subagentLabel": None,
    }


def test_a_read_of_a_skill_file_is_a_model_use_named_from_its_plugin_path(tmp_path):
    plugin = "/home/<user>/.claude/plugins/cache/market/tools/1/skills/wayfinder/SKILL.md"
    found = uses(
        tmp_path,
        [
            user("go", 1),
            read(plugin, 2),
            read("/home/<user>/.claude/skills/tdd/references/a.md", 3, "a2"),
        ],
    )
    assert rows(found) == [("tools:wayfinder", "model")]


def test_a_skill_read_twice_in_a_turn_is_one_use_and_again_in_the_next_turn(tmp_path):
    skill = "/home/<user>/.claude/skills/tdd/SKILL.md"
    found = uses(
        tmp_path,
        [
            user("go", 1),
            read(skill, 2),
            read(skill, 3, "a2"),
            user("again", 4, "u2"),
            read(skill, 5, "a3"),
        ],
    )
    assert [u["turn"] for u in found] == ["u1", "u2"]


def test_a_typed_name_pi_did_not_expand_and_the_model_then_reads_is_one_human_use(tmp_path):
    found = uses(
        tmp_path, [user("/tdd the parser", 1), read("/home/<user>/.claude/skills/tdd/SKILL.md", 2)]
    )
    assert rows(found) == [("tdd", "human")]


def test_a_plain_slash_command_is_no_use(tmp_path):
    assert uses(tmp_path, [user("/exit", 1)]) == []


def test_no_transcript_yet_is_none():
    assert PiAdapter().skills(None, None) is None
