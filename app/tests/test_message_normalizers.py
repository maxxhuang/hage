"""What the message feed needs from each normalizer: a tool's `effect` (and a write's paths),
a result's text as `rawOutput`, and claude's per-record `cwd`."""

from __future__ import annotations

from hage.adapters.pi_family import omp_updates
from hage.adapters.transcripts import RAW_OUTPUT_LIMIT
from hage.extensions.agy.transcripts import agy_updates
from hage.extensions.claude.transcripts import claude_updates


def _tool(updates):
    return next(u for u in updates if u["sessionUpdate"] == "tool_call")


def _result(updates):
    return next(u for u in updates if u["sessionUpdate"] == "tool_call_update")


def claude_call(name, args, cwd="/w"):
    return {
        "type": "assistant",
        "cwd": cwd,
        "message": {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": name, "input": args}],
        },
    }


def test_claude_maps_its_tools_to_effects_and_names_what_a_write_wrote():
    seen = {
        name: _tool(claude_updates(claude_call(name, args)))
        for name, args in (
            ("Write", {"file_path": "/w/a.md", "content": "x"}),
            ("Edit", {"file_path": "b.py", "old_string": "1"}),
            ("NotebookEdit", {"notebook_path": "/w/n.ipynb"}),
            ("Read", {"file_path": "/w/c.py"}),
            ("Grep", {"pattern": "x"}),
            ("Bash", {"command": "ls"}),
            ("WebFetch", {"url": "u"}),
            ("WebSearch", {"query": "q"}),
            ("TodoWrite", {"todos": []}),
        )
    }
    assert {n: u["effect"] for n, u in seen.items()} == {
        "Write": "write",
        "Edit": "write",
        "NotebookEdit": "write",
        "Read": "read",
        "Grep": "read",
        "Bash": "run",
        "WebFetch": "fetch",
        "WebSearch": "search",
        "TodoWrite": "other",
    }
    assert seen["Write"]["paths"] == ["/w/a.md"]
    assert seen["Edit"]["paths"] == ["b.py"]
    assert seen["NotebookEdit"]["paths"] == ["/w/n.ipynb"]
    assert "paths" not in seen["Read"]


def test_claude_passes_the_records_own_cwd():
    updates = claude_updates(claude_call("Bash", {"command": "ls"}, cwd="/w/sub"))
    assert updates[0]["_meta"]["cwd"] == "/w/sub"


def test_claude_keeps_a_results_text_as_raw_output():
    def result(content, error=False):
        return _result(
            claude_updates(
                {
                    "type": "user",
                    "message": {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "t1",
                                "content": content,
                                "is_error": error,
                            }
                        ],
                    },
                }
            )
        )

    assert result("1 failed")["rawOutput"] == "1 failed"
    blocks = result(
        [{"type": "text", "text": "a"}, {"type": "image"}, {"type": "text", "text": "b"}]
    )
    assert blocks["rawOutput"] == "a\nb"
    assert "rawOutputTruncated" not in blocks


def test_a_long_result_is_cut_to_the_limit_and_says_so():
    long = "é" * RAW_OUTPUT_LIMIT
    cut = _result(
        claude_updates(
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "t1", "content": long}],
                },
            }
        )
    )
    assert len(cut["rawOutput"].encode()) <= RAW_OUTPUT_LIMIT
    assert cut["rawOutput"] == long[: len(cut["rawOutput"])]
    assert cut["rawOutputTruncated"] is True


def test_omp_and_pi_map_their_tools_and_keep_results():
    def call(name, args):
        return _tool(
            omp_updates(
                {
                    "type": "message",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "toolCall", "id": "c1", "name": name, "arguments": args}
                        ],
                    },
                }
            )
        )

    assert call("write", {"path": "a.md", "content": "x"})["paths"] == ["a.md"]
    assert call("edit", {"path": "/w/b.py"})["effect"] == "write"
    assert [
        call(n, {})["effect"]
        for n in ("read", "grep", "find", "ls", "bash", "fetch", "web_search", "todo")
    ] == ["read", "read", "read", "read", "run", "fetch", "search", "other"]
    result = _result(
        omp_updates(
            {
                "type": "message",
                "message": {
                    "role": "toolResult",
                    "toolCallId": "c1",
                    "toolName": "bash",
                    "isError": True,
                    "content": [{"type": "text", "text": "1 failed"}],
                },
            }
        )
    )
    assert result["rawOutput"] == "1 failed" and result["status"] == "failed"


def test_agy_maps_its_tools_and_keeps_results():
    updates = agy_updates(
        {
            "type": "PLANNER_RESPONSE",
            "step_index": 3,
            "tool_calls": [
                {
                    "name": "write_to_file",
                    "args": {"TargetFile": '"/w/a.md"', "CodeContent": '"x"'},
                },
                {"name": "view_file", "args": {"AbsolutePath": '"/w/b.py"'}},
                {"name": "run_command", "args": {"CommandLine": '"ls"'}},
                {"name": "read_url_content", "args": {"Url": '"https://x"'}},
                {"name": "search_web", "args": {"query": '"q"'}},
            ],
        }
    )
    tools = [u for u in updates if u["sessionUpdate"] == "tool_call"]
    assert [t["effect"] for t in tools] == ["write", "read", "run", "fetch", "search"]
    assert tools[0]["paths"] == ["/w/a.md"]
    result = _result(
        agy_updates(
            {"type": "GENERIC", "step_index": 4, "status": "DONE", "content": "Stdout:\n1 failed\n"}
        )
    )
    assert result["rawOutput"] == "Stdout:\n1 failed\n"


def test_each_normalizer_says_if_a_write_made_the_whole_file_or_edited_it():
    def omp_call(name):
        return _tool(
            omp_updates(
                {
                    "type": "message",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "toolCall",
                                "id": "c1",
                                "name": name,
                                "arguments": {"path": "a"},
                            }
                        ],
                    },
                }
            )
        )

    def agy_call(name):
        return _tool(
            agy_updates(
                {
                    "type": "PLANNER_RESPONSE",
                    "step_index": 1,
                    "tool_calls": [{"name": name, "args": {"TargetFile": '"/w/a"'}}],
                }
            )
        )

    claude = {
        n: _tool(claude_updates(claude_call(n, {"file_path": "a"})))["write"]
        for n in ("Write", "Edit", "MultiEdit")
    }
    assert claude == {"Write": "whole", "Edit": "part", "MultiEdit": "part"}
    assert [omp_call(n)["write"] for n in ("write", "edit")] == ["whole", "part"]
    assert [
        agy_call(n)["write"]
        for n in ("write_to_file", "replace_file_content", "multi_replace_file_content")
    ] == ["whole", "part", "part"]
    assert "write" not in _tool(claude_updates(claude_call("Read", {"file_path": "a"})))


def test_an_omp_edit_names_its_files_in_the_patch_and_pi_in_path():
    def call(args):
        return _tool(
            omp_updates(
                {
                    "type": "message",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "toolCall", "id": "c1", "name": "edit", "arguments": args}
                        ],
                    },
                }
            )
        )

    patch = "*** Begin Patch\n[docs/a.md#7AD0]\nPUT >3:\n+x\n[/w/b.py#01FF]\nDEL 2\n*** End Patch"
    assert call({"input": patch})["paths"] == ["docs/a.md", "/w/b.py"]
    assert call({"path": "c.md", "oldText": "1", "newText": "2"})["paths"] == ["c.md"]


def test_newer_tool_names_are_mapped():
    def omp_call(name):
        return _tool(
            omp_updates(
                {
                    "type": "message",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "toolCall",
                                "id": "c1",
                                "name": name,
                                "arguments": {"path": "a"},
                            }
                        ],
                    },
                }
            )
        )

    def agy_call(name):
        return _tool(
            agy_updates(
                {
                    "type": "PLANNER_RESPONSE",
                    "step_index": 1,
                    "tool_calls": [{"name": name, "args": {"Path": '"/w/a"'}}],
                }
            )
        )

    assert omp_call("glob")["effect"] == "read"
    assert agy_call("read_file")["effect"] == "read"
    assert [(t["write"], t["paths"]) for t in (agy_call("write_file"), agy_call("edit_file"))] == [
        ("whole", ["/w/a"]),
        ("part", ["/w/a"]),
    ]


def test_a_turn_end_keeps_the_agents_own_stop_reason():
    def end(updates):
        return next(u for u in updates if u["sessionUpdate"] == "turn_end")

    claude = claude_updates(
        {
            "type": "assistant",
            "message": {"role": "assistant", "id": "m1", "stop_reason": "end_turn", "content": []},
        }
    )
    omp = omp_updates(
        {
            "type": "message",
            "message": {"role": "assistant", "stopReason": "aborted", "content": []},
        }
    )
    assert (end(claude)["reason"], end(claude)["stopReason"]) == ("completed", "end_turn")
    assert (end(omp)["reason"], end(omp)["stopReason"]) == ("interrupted", "aborted")


def test_claude_stamps_a_scheduled_prompt_with_its_record_id():
    record = {
        "type": "user",
        "uuid": "u-1",
        "turnOrigin": "scheduled",
        "message": {"role": "user", "content": "check the build"},
    }
    [said] = [u for u in claude_updates(record) if u["sessionUpdate"] == "user_message_chunk"]
    assert said["provenance"] == "scheduled"
    assert said["_meta"]["recordId"] == "u-1"
