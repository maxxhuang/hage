"""Toad shows a tool call whose id holds a control character, as Cursor sends.

Toad makes a card's widget id from the hex of each character of the tool call id, padded with a
space: "\\n" gave " A", an id Textual refuses, and Toad ended at each open of that session.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from bench_toad_replay import history, merged
from test_conversation import toads_python

from hage.web.views import TOAD_PATCH

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(toads_python() is None, reason="needs an installed toad"),
]

HERE = Path(__file__).parent
CURSOR_ID = "call-5959e584-0eaf-4d09-a6f9-9eec52330dfc-0\nfc_8b01696c-eb77-4e13-9ff4-a3db62e3eccd_0"
REPLY = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "PROMPT_DONE"}}


def test_a_tool_call_id_with_a_line_break_replays_and_takes_a_prompt(tmp_path: Path) -> None:
    updates = history(2, 3)
    for update in updates:
        if update.get("toolCallId") == "call-1":
            update["toolCallId"] = CURSOR_ID
    fixture = tmp_path / "replay.json"
    fixture.write_text(json.dumps({"replay": updates, "marked": True, "onPrompt": [REPLY]}))
    work, config = tmp_path / "work", tmp_path / "config/toad"
    work.mkdir(parents=True)
    config.mkdir(parents=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "PYTHONPATH": str(TOAD_PATCH),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }
    out = subprocess.run(
        [toads_python(), str(HERE / "toad_cards.py"), "replay", str(fixture), str(work)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-3000:]
    got = json.loads(out.stdout)
    assert "error" not in got, got["error"]
    assert got["toolCalls"] == merged(updates)
