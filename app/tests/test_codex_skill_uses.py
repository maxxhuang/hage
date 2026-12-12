"""A codex thread's skill uses, read from its rollout and its child rollouts (#446).

Shapes measured on codex-cli 0.166.0, 2026-11-05. The person's `$name` is a user message, then
a user-role `<skill><name>…</name><path>…</path>` block. The model has no skill tool: it reads
`SKILL.md`, which shows as an `item_completed` `CommandExecution` whose `parsed_cmd` has a
`read` of it. codex does not expand a `/name` sent as text. A child's rollout starts with a copy
of its parent's records, before `subagent_history_start_ordinal`.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from hage.extensions.codex.adapter import CodexAdapter

SOURCE = Path(__file__).parent / "fixtures" / "codex" / "subagent-jobs"
DAY = "sessions/2026/10/31"
PARENT = "01a191dc-1ed8-7821-bc14-e2ff3c07bf2a"
CHILD = "01a191dc-44a8-7903-8fbe-4a58245c5e73"
PLUGIN_SKILL = "/srv/u/.codex/plugins/cache/market/pstack/0.9.1/skills/teach/SKILL.md"
T = "01a19667-8303-7850-854f-f9cf79d99947"


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def at(second: int) -> str:
    return f"2026-11-05T10:00:{second:02d}.000Z"


def started(turn: str, second: int = 0, ordinal: int = 100) -> dict:
    return {
        "timestamp": at(second),
        "ordinal": ordinal,
        "type": "event_msg",
        "payload": {"type": "task_started", "turn_id": turn},
    }


def user(text: str, turn: str, second: int, ordinal: int = 101) -> dict:
    return {
        "timestamp": at(second),
        "ordinal": ordinal,
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": text}],
            "internal_chat_message_metadata_passthrough": {"turn_id": turn},
        },
    }


def skill_block(name: str, path: str, turn: str, second: int, ordinal: int = 102) -> dict:
    return user(
        f"<skill>\n<name>{name}</name>\n<path>{path}</path>\n---\nname: x\n---\nBody",
        turn,
        second,
        ordinal,
    )


def reads(turn: str, second: int, *paths: str, kind: str = "read", ordinal: int = 103) -> dict:
    parsed = [
        {"type": kind, "cmd": f"cat {p}", "name": p.rsplit("/", 1)[-1], "path": p} for p in paths
    ]
    return {
        "timestamp": at(second),
        "ordinal": ordinal,
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "turn_id": turn,
            "item": {
                "type": "CommandExecution",
                "command": ["/bin/zsh", "-lc", "cat"],
                "parsed_cmd": parsed,
            },
        },
    }


def home(tmp_path: Path, parent: list[dict], child: list[dict] | None = None) -> CodexAdapter:
    shutil.copytree(SOURCE, tmp_path / "home")
    folder = tmp_path / "home" / DAY
    for thread, extra in ((PARENT, parent), (CHILD, child or [])):
        [path] = folder.glob(f"rollout-*-{thread}.jsonl")
        with open(path, "a") as f:
            f.write("".join(json.dumps(r) + "\n" for r in extra))
    return CodexAdapter(home=str(tmp_path / "home"))


def uses(tmp_path: Path, parent: list[dict], child: list[dict] | None = None) -> list[dict]:
    adapter = home(tmp_path, parent, child)
    [path] = (tmp_path / "home" / DAY).glob(f"rollout-*-{PARENT}.jsonl")
    return adapter.skills(str(path), PARENT)


def rows(found: list[dict]) -> list[tuple]:
    return [(u["name"], u["origin"], u["subagentId"]) for u in found]


def test_a_dollar_skill_block_is_a_human_use_named_in_full_with_its_time_and_turn(tmp_path):
    [use] = uses(
        tmp_path,
        [started(T), user("$pstack:teach", T, 1), skill_block("pstack:teach", PLUGIN_SKILL, T, 2)],
    )
    assert use == {
        "name": "pstack:teach",
        "short": "teach",
        "origin": "human",
        "at": epoch("2026-11-05T10:00:02+00:00"),
        "turn": T,
        "subagentId": None,
        "subagentLabel": None,
    }


def test_a_read_of_a_skills_root_file_is_a_model_use_named_from_its_plugin_path(tmp_path):
    [use] = uses(tmp_path, [started(T), user("go on", T, 1), reads(T, 2, PLUGIN_SKILL)])
    assert (use["name"], use["short"], use["origin"]) == ("pstack:teach", "teach", "model")


def test_reads_inside_a_skill_folder_and_other_commands_are_no_use(tmp_path):
    inside = PLUGIN_SKILL.replace("SKILL.md", "references/codex-tools.md")
    assert (
        uses(tmp_path, [started(T), reads(T, 1, inside), reads(T, 2, PLUGIN_SKILL, kind="search")])
        == []
    )


def test_a_skill_read_many_times_in_a_turn_is_one_use_and_again_in_the_next_turn(tmp_path):
    other = "01a19667-9999-7850-854f-f9cf79d99947"
    found = uses(
        tmp_path,
        [
            started(T),
            reads(T, 1, PLUGIN_SKILL),
            reads(T, 2, PLUGIN_SKILL),
            started(other, 3),
            reads(other, 4, PLUGIN_SKILL),
        ],
    )
    assert [u["turn"] for u in found] == [T, other]


def test_a_slash_name_codex_did_not_expand_and_the_model_then_reads_is_one_human_use(tmp_path):
    found = uses(tmp_path, [started(T), user("/teach the parser", T, 1), reads(T, 2, PLUGIN_SKILL)])
    assert rows(found) == [("pstack:teach", "human", None)]


def test_a_skill_with_no_plugin_in_its_path_keeps_its_short_name(tmp_path):
    [use] = uses(tmp_path, [started(T), reads(T, 1, "/srv/u/.agents/skills/tdd/SKILL.md")])
    assert use["name"] == "tdd"


def test_a_childs_use_is_named_by_the_child_and_its_copied_history_is_not_read_again(tmp_path):
    found = uses(
        tmp_path,
        [started(T, 1), reads(T, 2, PLUGIN_SKILL)],
        [
            reads(T, 3, PLUGIN_SKILL, ordinal=15),
            started("01a191dc-44c3-7b91-995a-1c0374f5d1cf", 4, ordinal=30),
            reads(
                "01a191dc-44c3-7b91-995a-1c0374f5d1cf",
                5,
                "/srv/u/.codex/skills/review/SKILL.md",
                ordinal=31,
            ),
        ],
    )
    assert rows(found) == [("pstack:teach", "model", None), ("review", "model", CHILD)]


def test_a_child_rollout_stored_as_a_session_lists_none(tmp_path):
    adapter = home(
        tmp_path, [], [started("c", 1, ordinal=30), reads("c", 2, PLUGIN_SKILL, ordinal=31)]
    )
    [path] = (tmp_path / "home" / DAY).glob(f"rollout-*-{CHILD}.jsonl")
    assert adapter.skills(str(path), CHILD) == []


def test_no_transcript_yet_is_none(tmp_path):
    assert CodexAdapter(home=str(tmp_path)).skills(None, None) is None
