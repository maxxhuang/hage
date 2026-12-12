"""A claude session's skill uses, read from its transcript and its subagents' (#446).

Shapes measured on claude 2.1.316, 2026-11-05. A slash skill or plugin command is a user record
whose text starts `<command-message>`; `origin.kind:"human"` marks the person, a `/loop` fire
has `turnOrigin:"scheduled"` and no `origin`. A built-in (`/model`) starts `<command-name>`. The
model's use is a `Skill` tool_use; a refused call has an `is_error` result.
"""

from __future__ import annotations

import json
from datetime import datetime

from hage.extensions.claude import skills as claude_skills

PLUGIN = "/home/<user>/.claude/plugins/cache/market/tools/1.2.3/skills/engineering/wayfinder"


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def slash(name: str, at: str, prompt: str, origin: str | None = "human", args: str = "") -> dict:
    record = {
        "type": "user",
        "timestamp": at,
        "uuid": f"u-{prompt}",
        "promptId": prompt,
        "turnOrigin": origin or "scheduled",
        "message": {
            "role": "user",
            "content": f"<command-message>{name}</command-message>\n"
            f"<command-name>/{name}</command-name>\n<command-args>{args}</command-args>",
        },
    }
    if origin:
        record["origin"] = {"kind": origin}
    return record


def base_directory(parent: str, prompt: str, path: str, at: str) -> dict:
    return {
        "type": "user",
        "isMeta": True,
        "timestamp": at,
        "promptId": prompt,
        "parentUuid": parent,
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": f"Base directory for this skill: {path}\n\nBody"}],
        },
    }


def builtin(name: str, at: str, prompt: str) -> dict:
    return {
        "type": "user",
        "timestamp": at,
        "promptId": prompt,
        "message": {
            "role": "user",
            "content": f"<command-name>/{name}</command-name>\n<command-message>{name}"
            f"</command-message>\n<command-args></command-args>",
        },
    }


def text(words: str, at: str, prompt: str) -> dict:
    return {
        "type": "user",
        "timestamp": at,
        "promptId": prompt,
        "origin": {"kind": "human"},
        "message": {"role": "user", "content": words},
    }


def skill_call(call_id: str, skill: str, at: str) -> dict:
    return {
        "type": "assistant",
        "timestamp": at,
        "message": {
            "content": [
                {"type": "tool_use", "id": call_id, "name": "Skill", "input": {"skill": skill}}
            ]
        },
    }


def skill_result(
    call_id: str, at: str, prompt: str, command: str | None = None, error: bool = False
) -> dict:
    block = {
        "type": "tool_result",
        "tool_use_id": call_id,
        "content": "Launching skill" if not error else "refused",
    }
    if error:
        block["is_error"] = True
    out = {
        "type": "user",
        "timestamp": at,
        "promptId": prompt,
        "message": {"role": "user", "content": [block]},
    }
    if command:
        out["toolUseResult"] = {"success": True, "commandName": command}
    return out


def skill_body(call_id: str, path: str, at: str, prompt: str) -> dict:
    return {
        "type": "user",
        "isMeta": True,
        "timestamp": at,
        "promptId": prompt,
        "sourceToolUseID": call_id,
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": f"Base directory for this skill: {path}\n\nBody"}],
        },
    }


def write(tmp_path, records: list[dict], name: str = "sess.jsonl") -> str:
    path = tmp_path / name
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


def rows(found: list[dict]) -> list[tuple]:
    return [(u["name"], u["origin"]) for u in found]


def test_a_slash_skill_is_a_human_use_with_its_time_turn_and_short_name(tmp_path):
    t = write(
        tmp_path,
        [
            slash("tools:wayfinder", "2026-11-05T10:00:00.000Z", "p1", args="go"),
            base_directory("u-p1", "p1", PLUGIN, "2026-11-05T10:00:00.000Z"),
        ],
    )
    [use] = claude_skills.skill_uses(t)
    assert use == {
        "name": "tools:wayfinder",
        "short": "wayfinder",
        "origin": "human",
        "at": epoch("2026-11-05T10:00:00+00:00"),
        "turn": "p1",
        "subagentId": None,
        "subagentLabel": None,
    }


def test_a_scheduled_fire_has_the_scheduled_origin(tmp_path):
    t = write(tmp_path, [slash("loop", "2026-11-05T10:00:00.000Z", "p1", origin=None)])
    assert rows(claude_skills.skill_uses(t)) == [("loop", "scheduled")]


def test_built_ins_and_hages_own_prompts_are_not_skill_uses(tmp_path):
    t = write(
        tmp_path,
        [
            builtin("model", "2026-11-05T10:00:00.000Z", "p1"),
            builtin("compact", "2026-11-05T10:01:00.000Z", "p2"),
            text("write the handoff", "2026-11-05T10:02:00.000Z", "p3"),
        ],
    )
    assert claude_skills.skill_uses(t) == []


def test_a_model_skill_call_is_a_model_use_named_in_full_from_the_path(tmp_path):
    t = write(
        tmp_path,
        [
            text("go", "2026-11-05T10:00:00.000Z", "p1"),
            skill_call("c1", "wayfinder", "2026-11-05T10:00:05.000Z"),
            skill_result("c1", "2026-11-05T10:00:06.000Z", "p1", command="wayfinder"),
            skill_body("c1", PLUGIN, "2026-11-05T10:00:06.000Z", "p1"),
        ],
    )
    [use] = claude_skills.skill_uses(t)
    assert (use["name"], use["short"], use["origin"], use["turn"]) == (
        "tools:wayfinder",
        "wayfinder",
        "model",
        "p1",
    )


def test_a_short_name_with_no_plugin_in_its_path_stays_short(tmp_path):
    t = write(
        tmp_path,
        [
            text("go", "2026-11-05T10:00:00.000Z", "p1"),
            skill_call("c1", "grilling", "2026-11-05T10:00:05.000Z"),
            skill_body(
                "c1", "/home/<user>/.claude/skills/grilling", "2026-11-05T10:00:06.000Z", "p1"
            ),
        ],
    )
    assert rows(claude_skills.skill_uses(t)) == [("grilling", "model")]


def test_the_same_skill_called_twice_in_one_turn_is_one_use_and_again_in_the_next(tmp_path):
    t = write(
        tmp_path,
        [
            text("go", "2026-11-05T10:00:00.000Z", "p1"),
            skill_call("c1", "tdd", "2026-11-05T10:00:05.000Z"),
            skill_call("c2", "tdd", "2026-11-05T10:00:09.000Z"),
            text("again", "2026-11-05T10:05:00.000Z", "p2"),
            skill_call("c3", "tdd", "2026-11-05T10:05:05.000Z"),
        ],
    )
    assert [(u["turn"], u["origin"]) for u in claude_skills.skill_uses(t)] == [
        ("p1", "model"),
        ("p2", "model"),
    ]


def test_a_refused_call_is_not_a_use(tmp_path):
    t = write(
        tmp_path,
        [
            text("go", "2026-11-05T10:00:00.000Z", "p1"),
            skill_call("c1", "setup", "2026-11-05T10:00:05.000Z"),
            skill_result("c1", "2026-11-05T10:00:06.000Z", "p1", error=True),
        ],
    )
    assert claude_skills.skill_uses(t) == []


def test_a_typed_name_the_model_then_loads_is_one_human_use(tmp_path):
    t = write(
        tmp_path,
        [
            text("/tdd the parser", "2026-11-05T10:00:00.000Z", "p1"),
            skill_call("c1", "tdd", "2026-11-05T10:00:05.000Z"),
        ],
    )
    assert rows(claude_skills.skill_uses(t)) == [("tdd", "human")]


def test_a_model_load_in_a_scheduled_turn_stays_a_model_use(tmp_path):
    t = write(
        tmp_path,
        [
            slash("loop", "2026-11-05T10:00:00.000Z", "p1", origin=None),
            skill_call("c1", "tdd", "2026-11-05T10:00:05.000Z"),
        ],
    )
    assert rows(claude_skills.skill_uses(t)) == [("loop", "scheduled"), ("tdd", "model")]


def test_a_subagents_use_is_named_by_the_subagent(tmp_path):
    main = write(
        tmp_path,
        [
            text("go", "2026-11-05T10:00:00.000Z", "p1"),
            {
                "type": "assistant",
                "timestamp": "2026-11-05T10:00:01.000Z",
                "message": {
                    "content": [{"type": "tool_use", "id": "t1", "name": "Agent", "input": {}}]
                },
            },
        ],
    )
    folder = tmp_path / "sess" / "subagents"
    folder.mkdir(parents=True)
    write(
        folder,
        [
            {
                "type": "user",
                "isSidechain": True,
                "timestamp": "2026-11-05T10:00:02.000Z",
                "promptId": "s1",
                "message": {"role": "user", "content": "review it"},
            },
            skill_call("c9", "tools:review", "2026-11-05T10:00:03.000Z"),
        ],
        name="agent-aaa.jsonl",
    )
    (folder / "agent-aaa.meta.json").write_text(
        json.dumps({"agentType": "reviewer", "description": "Review the diff"})
    )
    found = claude_skills.skill_uses(main)
    [use] = [u for u in found if u["subagentId"]]
    assert (use["name"], use["origin"], use["subagentId"], use["subagentLabel"]) == (
        "tools:review",
        "model",
        "aaa",
        "Review the diff",
    )


def test_uses_come_in_time_order(tmp_path):
    t = write(
        tmp_path,
        [
            slash("a", "2026-11-05T10:00:00.000Z", "p1"),
            text("go", "2026-11-05T10:01:00.000Z", "p2"),
            skill_call("c1", "b", "2026-11-05T10:01:05.000Z"),
            slash("c", "2026-11-05T10:02:00.000Z", "p3"),
        ],
    )
    assert [u["short"] for u in claude_skills.skill_uses(t)] == ["a", "b", "c"]


def test_a_transcript_read_again_after_it_grew_has_the_new_uses(tmp_path):
    t = write(tmp_path, [slash("a", "2026-11-05T10:00:00.000Z", "p1")])
    assert len(claude_skills.skill_uses(t)) == 1
    with open(t, "a") as f:
        f.write(json.dumps(slash("b", "2026-11-05T10:01:00.000Z", "p2")) + "\n")
    assert [u["short"] for u in claude_skills.skill_uses(t)] == ["a", "b"]
