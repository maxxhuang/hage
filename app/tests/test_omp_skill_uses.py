"""An omp session's skill uses, read from its session file and its subagents' files (#446).

Shapes measured on omp 17.4.0, 2026-11-05. The person's slash skill is a `custom_message` with
`customType:"skill-prompt"` and `details.{name,path}`; the model's use is a `read` of
`skill://<name>`. A read of `skill://x/references/…` is inside a skill. `/herdr` typed and not
expanded is a user message; the model then reads `skill://herdr`. omp never writes a plugin
prefix: only `details.path` shows the plugin.
"""

from __future__ import annotations

from datetime import datetime

import test_omp_subagents as osub

from hage.extensions.omp import adapter as omp

PLUGIN = (
    "/home/<user>/.claude/plugins/cache/market/tools/1.2.3/skills/engineering/wayfinder/SKILL.md"
)


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def at(second: int) -> str:
    return f"2026-11-05T10:00:{second:02d}.000Z"


def prompt(name: str, path: str, second: int, record_id: str = "p1") -> dict:
    return {
        "type": "custom_message",
        "customType": "skill-prompt",
        "id": record_id,
        "timestamp": at(second),
        "attribution": "user",
        "content": f'[IMPORTANT: User invoked the "{name}" skill]',
        "details": {"name": name, "path": path},
    }


def typed(text: str, second: int, record_id: str = "u1") -> dict:
    return {
        "type": "message",
        "id": record_id,
        "timestamp": at(second),
        "message": {
            "role": "user",
            "attribution": "user",
            "content": [{"type": "text", "text": text}],
        },
    }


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


def uses(tmp_path, records: list[dict], **children: list[dict]) -> list[dict]:
    return omp.OmpAdapter().skills(osub.session(tmp_path, records, **children))


def rows(found: list[dict]) -> list[tuple]:
    return [(u["name"], u["origin"], u["subagentId"]) for u in found]


def test_a_skill_prompt_is_a_human_use_named_in_full_from_its_path(tmp_path):
    [use] = uses(tmp_path, [prompt("wayfinder", PLUGIN, 1)])
    assert use == {
        "name": "tools:wayfinder",
        "short": "wayfinder",
        "origin": "human",
        "at": epoch("2026-11-05T10:00:01+00:00"),
        "turn": "p1",
        "subagentId": None,
        "subagentLabel": None,
    }


def test_a_read_of_skill_uri_is_a_model_use_and_keeps_the_path_the_skill_prompt_gave(tmp_path):
    found = uses(
        tmp_path,
        [
            typed("go", 1),
            read("skill://Fleet Metrics", 2),
            prompt("wayfinder", PLUGIN, 3, "p2"),
            typed("more", 4, "u2"),
            read("skill://wayfinder", 5, "a2"),
        ],
    )
    assert [(u["name"], u["origin"]) for u in found] == [
        ("Fleet Metrics", "model"),
        ("tools:wayfinder", "human"),
        ("tools:wayfinder", "model"),
    ]


def test_a_read_inside_a_skill_is_no_use_and_a_plain_skill_file_read_is(tmp_path):
    found = uses(
        tmp_path,
        [
            typed("go", 1),
            read("skill://tdd/references/x.md", 2),
            read("/home/<user>/.claude/skills/grilling/references/y.md", 3, "a2"),
            read("/home/<user>/.claude/skills/grilling/SKILL.md", 4, "a3"),
        ],
    )
    assert rows(found) == [("grilling", "model", None)]


def test_a_skill_read_twice_in_a_turn_is_one_use(tmp_path):
    found = uses(tmp_path, [typed("go", 1), read("skill://tdd", 2), read("skill://tdd", 3, "a2")])
    assert len(found) == 1


def test_a_typed_name_omp_did_not_expand_and_the_model_then_reads_is_one_human_use(tmp_path):
    found = uses(tmp_path, [typed("/herdr list", 1), read("skill://herdr", 2)])
    assert rows(found) == [("herdr", "human", None)]


def test_a_plain_slash_text_with_no_skill_read_is_no_use(tmp_path):
    assert uses(tmp_path, [typed("/exit", 1)]) == []


def test_a_subagents_use_is_named_by_the_subagent(tmp_path):
    found = uses(
        tmp_path,
        [osub.task_call(osub.CALL, "Prober"), typed("go", 1)],
        Prober=[*osub.header(), read("skill://billing-api-knowledge", 3, "s1")],
    )
    [use] = [u for u in found if u["subagentId"]]
    assert (use["name"], use["origin"], use["subagentId"], use["subagentLabel"]) == (
        "billing-api-knowledge",
        "model",
        "Prober",
        "Prober",
    )


def test_no_transcript_yet_is_none():
    assert omp.OmpAdapter().skills(None, None) is None
