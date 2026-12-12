"""A codex thread's subagents, read from disk (#394).

Rollouts as codex 0.164.0 writes them (measured 2026-10-30, `/tmp/cx394`, trimmed to what the
reader and the read path use): each child is a rollout of its own whose head names its parent
(`source.subagent.thread_spawn`); the parent writes a `SubAgentActivity` item when it starts,
interrupts or hears from one. Three `codex exec` runs: one child that ran `echo hi`, one child
interrupted at once, and a child that started a child of its own.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from hage.extensions.codex.adapter import CodexAdapter

HOME = Path(__file__).parent / "fixtures" / "codex" / "subagents"
DAY = HOME / "sessions" / "2026" / "10" / "30"
DONE_PARENT = "01a18d49-8639-7862-b27b-e4b93823092a"
DONE_CHILD = "01a18d49-99c4-7773-834c-4b13f058a400"


def rollout(thread_id: str) -> str:
    [path] = DAY.glob(f"rollout-*-{thread_id}.jsonl")
    return str(path)


def test_a_child_that_finished_its_turn_is_done_with_its_last_call_and_times():
    [sub] = CodexAdapter(home=str(HOME)).subagents(rollout(DONE_PARENT), DONE_PARENT)
    assert sub == {
        "id": DONE_CHILD,
        "toolUseId": "call_1e924a8aa23347eeba2b0be4d9401289",
        "type": None,
        "description": "probe",
        "background": True,
        "state": "done",
        "lastStep": "exec(echo hi)",
        "startedAt": 1793371773.38,
        "endedAt": 1793371778.973,
        "lastAt": 1793371778.973,
        "parentId": None,
        "depth": 1,
    }


STOPPED_PARENT = "01a18d4a-5e35-7603-a83c-20a29d1ea430"


def test_a_child_its_parent_interrupted_is_stopped_at_its_aborted_turn():
    [sub] = CodexAdapter(home=str(HOME)).subagents(rollout(STOPPED_PARENT), STOPPED_PARENT)
    assert (sub["description"], sub["state"], sub["lastStep"], sub["endedAt"]) == (
        "sleeper",
        "stopped",
        None,
        1793371831.194,
    )


NESTED_PARENT = "01a18d4a-8917-7342-995f-93f5f13fa143"
OUTER = "01a18d4a-999e-7513-8492-9f1ca677a07e"
INNER = "01a18d4a-a724-7b80-bca8-6795907f178b"


def test_a_childs_own_child_is_read_from_the_childs_rollout_under_it():
    found = CodexAdapter(home=str(HOME)).subagents(None, NESTED_PARENT)
    assert [
        (s["id"], s["description"], s["state"], s["lastStep"], s["parentId"], s["depth"])
        for s in found
    ] == [
        (OUTER, "outer", "done", "wait_agent", None, 1),
        (INNER, "inner", "done", "inner-done.", OUTER, 2),
    ]


def copied(tmp_path: Path, child: list[dict] | None) -> CodexAdapter:
    """The finished run in a home of its own, with the child's records given (None: no
    rollout yet)."""
    day = tmp_path / "sessions" / "2026" / "10" / "30"
    day.mkdir(parents=True)
    shutil.copy(rollout(DONE_PARENT), day)
    if child is not None:
        name = Path(rollout(DONE_CHILD)).name
        (day / name).write_text("".join(json.dumps(r) + "\n" for r in child))
    return CodexAdapter(home=str(tmp_path))


def child_records(upto: int | None = None) -> list[dict]:
    """The child's records with an ordinal below `upto`."""
    records = [json.loads(line) for line in Path(rollout(DONE_CHILD)).read_text().splitlines()]
    return [r for r in records if upto is None or r["ordinal"] < upto]


def state(adapter: CodexAdapter) -> tuple[str, float | None]:
    [sub] = adapter.subagents(None, DONE_PARENT)
    return sub["state"], sub["endedAt"]


def test_a_child_in_its_turn_runs_though_its_copy_of_the_parents_history_ends_a_turn(tmp_path):
    # Ordinal 13 is the parent's turn, aborted in the copy; 17 the child's own start.
    assert state(copied(tmp_path, child_records(upto=18))) == ("running", None)


def test_a_childs_turn_that_ends_with_an_error_is_failed(tmp_path):
    records = child_records()
    records[-1]["payload"]["error"] = {"message": "stream disconnected"}
    assert state(copied(tmp_path, records)) == ("failed", 1793371778.973)


def test_with_no_rollout_yet_the_parents_word_gives_the_state(tmp_path):
    assert state(copied(tmp_path, None)) == ("done", 1793371778.974)


def test_an_older_codex_that_writes_the_files_length_as_the_history_start_reads_the_last_turn(
    tmp_path,
):
    records = child_records()
    records[0]["payload"]["subagent_history_start_ordinal"] = records[-1]["ordinal"] + 1
    assert state(copied(tmp_path, records)) == ("done", 1793371778.973)


def test_a_parent_waiting_on_its_child_was_last_active_when_the_child_last_wrote(tmp_path):
    # `wait_agent` writes nothing in the parent's rollout while the child works.
    records = child_records()
    records[-1]["timestamp"] = "2026-10-30T14:49:50.000Z"
    adapter = copied(tmp_path, records)
    [parent] = tmp_path.rglob(f"rollout-*-{DONE_PARENT}.jsonl")
    assert adapter.files.wrote(str(parent)) == 1793371790.0


def test_a_parent_counts_its_childs_own_child_as_activity():
    files = CodexAdapter(home=str(HOME)).files
    assert sorted(files.companions(rollout(NESTED_PARENT))) == sorted(
        [rollout(OUTER), rollout(INNER)]
    )
    assert list(files.companions(rollout(DONE_CHILD))) == []


def test_no_transcript_yet_is_none_and_a_thread_with_no_children_has_none(tmp_path):
    assert CodexAdapter(home=str(tmp_path)).subagents(None, DONE_PARENT) is None
    assert CodexAdapter(home=str(HOME)).subagents(rollout(DONE_CHILD), DONE_CHILD) == []
