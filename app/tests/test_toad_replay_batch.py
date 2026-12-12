"""Toad paints a replay that hage acp-proxy marks a slice at a time, never freezes (#561).

Each test runs a real, installed Toad on the fake ACP agent of `toad_cards.py`, which replays a
history built here, marked as hage acp-proxy marks it. The same history unmarked is how Toad
paints without the hold.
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
TYPED = "Exact replay input, 561"
UPDATES = history(30, 200)
UPDATES.insert(
    len(UPDATES) // 2,
    {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "FAULT"}},
)
REPLY = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "PROMPT_DONE"}}
CACHE: dict[tuple, dict] = {}


def replay(tmp: Path, *, marked: bool, fault: str = "") -> dict:
    key = (marked, fault)
    if key in CACHE:
        return CACHE[key]
    tmp.mkdir(parents=True, exist_ok=True)
    fixture = tmp / "replay.json"
    fixture.write_text(json.dumps({"replay": UPDATES, "marked": marked, "onPrompt": [REPLY]}))
    work, config = tmp / "work", tmp / "config/toad"
    work.mkdir(parents=True)
    config.mkdir(parents=True)
    (config / "toad.json").write_text(json.dumps({"tools": {"expand": "never"}}))
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp),
        "PYTHONPATH": str(TOAD_PATCH),
        "XDG_CONFIG_HOME": str(tmp / "config"),
        "XDG_DATA_HOME": str(tmp / "data"),
        "XDG_STATE_HOME": str(tmp / "state"),
        "HAGE_REPLAY_FAULT": fault,
    }
    out = subprocess.run(
        [toads_python(), str(HERE / "toad_cards.py"), "replay", str(fixture), str(work)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-3000:]
    CACHE[key] = json.loads(out.stdout)
    return CACHE[key]


def test_a_marked_replay_paints_in_slices_and_far_less_often(tmp_path: Path) -> None:
    marked = replay(tmp_path / "marked", marked=True)
    plain = replay(tmp_path / "plain", marked=False)
    during = [t for t in marked["paints"] if t <= marked["drawnSeconds"]]
    assert len(during) >= 2, "no paint between slices: the replay showed nothing until its end"
    assert len(marked["paints"]) * 2 < len(plain["paints"])
    assert marked["heldAfter"] == 0


def test_a_marked_replay_keeps_every_tool_call_and_takes_the_typed_prompt(tmp_path: Path) -> None:
    got = replay(tmp_path / "marked", marked=True)
    assert got["toolCalls"] == merged(UPDATES)
    texts = [[b["text"] for b in p["params"]["prompt"]] for p in got["prompts"]]
    assert texts == [[TYPED]]


def test_live_output_after_the_replay_is_painted_at_once(tmp_path: Path) -> None:
    got = replay(tmp_path / "marked", marked=True)
    assert got["heldLive"] == 0
    assert got["paintsAfterPrompt"] > len(got["paints"])


@pytest.mark.parametrize("fault", ["no-end", "disconnect"])
def test_a_replay_that_stops_without_its_end_mark_is_not_left_held(
    tmp_path: Path, fault: str
) -> None:
    got = replay(tmp_path, marked=True, fault=fault)
    assert got["heldAfter"] == 0
    if fault == "disconnect":
        assert got["tailOnScreen"]
    else:
        assert [[b["text"] for b in p["params"]["prompt"]] for p in got["prompts"]] == [[TYPED]]


def test_an_error_while_a_slice_is_held_releases_it(tmp_path: Path) -> None:
    got = replay(tmp_path, marked=True, fault="raise")
    assert got["heldAtFault"] == 1
    assert got["error"] == "RuntimeError: injected replay fault"
    assert got["heldAtError"] == 0


def test_a_slice_that_never_ends_is_released_and_the_screen_paints(tmp_path: Path) -> None:
    got = replay(tmp_path, marked=True, fault="hang")
    assert got["heldAtFault"] == 1
    assert got["heldDuringHang"] == 0
    assert got["paintsDuringHang"] > 0
    assert got["toolCalls"] == merged(UPDATES)


def test_a_cancelled_conversation_releases_its_slice(tmp_path: Path) -> None:
    got = replay(tmp_path, marked=True, fault="cancel")
    assert got["heldAtFault"] == 1
    assert got["heldAfter"] == 0
