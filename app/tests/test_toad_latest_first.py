"""A latest-first replay paints the same widgets as a top-to-bottom one (#746).

Each test runs a real, installed Toad on the fake ACP agent of `toad_cards.py`. The agent sends
the history in the wire order that hage acp-proxy uses: the tail first, then the older history
marked to fill in above it, then the end mark. A top-to-bottom replay of the same history is the
reference. Live updates come right after the replay, so they are drawn while the fill runs.
"""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from test_conversation import toads_python

from hage.acp_proxy import latest_first
from hage.web.views import TOAD_PATCH

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(toads_python() is None, reason="needs an installed toad"),
]

HERE = Path(__file__).parent
REPLAYED = {"hage": {"replay": True}}
FILL = {"hage": {"replay": True, "fill": True}}
FILL_END = {"hage": {"fillEnd": True}}
LIVE = {"hage": {"live": True}}
LIVE_TAIL = {"hage": {"live": True, "tail": True}}
NOTE = "\n_[hage] history above; live from here_\n"
LIVE_UPDATES = [
    {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "LIVE_ONE\n"}},
    {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "LIVE_DONE"}},
]
TURNS = 40
CACHE: dict[str, Any] = {}


def text(kind: str, value: str) -> dict[str, Any]:
    return {"sessionUpdate": kind, "content": {"type": "text", "text": value}}


def tool(kind: str, call: str, title: str, status: str, content: list | None = None) -> dict:
    body: dict[str, Any] = {"sessionUpdate": kind, "toolCallId": call, "status": status}
    if kind == "tool_call":
        body.update({"title": title, "kind": "execute", "content": content or []})
    elif content is not None:
        body["content"] = content
    return body


def output(value: str) -> list[dict[str, Any]]:
    return [{"type": "content", "content": {"type": "text", "text": value}}]


def history(turns: int = TURNS) -> list[dict[str, Any]]:
    """Each turn: two tool calls that overlap, an edit, and the answer, in order."""
    updates: list[dict[str, Any]] = []
    for turn in range(turns):
        updates.append(text("user_message_chunk", f"Turn {turn}: compare the two exports."))
        updates.append(text("agent_message_chunk", f"Comparing the exports for turn {turn}.\n"))
        updates.append(tool("tool_call", f"read-{turn}", f"Read export {turn}", "in_progress"))
        updates.append(tool("tool_call", f"grep-{turn}", f"Search export {turn}", "in_progress"))
        updates.append(
            tool("tool_call_update", f"grep-{turn}", "", "completed", output(f"hit {turn}\n" * 40))
        )
        updates.append(text("agent_message_chunk", f"Found the rows for turn {turn}.\n"))
        updates.append(
            tool("tool_call_update", f"read-{turn}", "", "completed", output(f"row {turn}\n" * 60))
        )
        updates.append(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": f"edit-{turn}",
                "title": f"Edit exports_{turn}.py",
                "kind": "edit",
                "status": "completed",
                "content": [
                    {
                        "type": "diff",
                        "path": f"exports_{turn}.py",
                        "oldText": f"TAX = {turn}\n",
                        "newText": f"TAX = {turn + 1}\n",
                    }
                ],
            }
        )
        for step in ("reading", "comparing"):
            entries = [
                {"content": f"{step} turn {turn}", "priority": "medium", "status": "pending"}
            ]
            updates.append({"sessionUpdate": "plan", "entries": entries})
        updates.append(text("agent_message_chunk", f"Turn {turn} is done.\n"))
    return updates


def note() -> dict[str, Any]:
    return text("agent_message_chunk", NOTE)


def top_to_bottom(updates: list[dict[str, Any]]) -> list[list[Any]]:
    wire = [[u, REPLAYED] for u in updates]
    return wire + [[note(), LIVE]]


def latest(updates: list[dict[str, Any]]) -> list[list[Any]]:
    """The wire order of hage acp-proxy for the same history."""
    everything = [*updates, note()]
    cut = latest_first([_message(u) for u in everything])
    assert cut is not None, "the history has no cut for a latest-first replay"
    wire = [[u, REPLAYED] for u in everything[cut:-1]]
    wire.append([everything[-1], LIVE_TAIL])
    wire += [[u, FILL] for u in everything[:cut]]
    wire.append([text("agent_message_chunk", ""), FILL_END])
    return wire


def _message(update: dict[str, Any]) -> dict[str, Any]:
    return {"method": "session/update", "params": {"sessionId": "s", "update": update}}


def run(
    name: str,
    tmp: Path,
    wire: list[list[Any]],
    *,
    mode: str = "tree",
    fault: str = "",
    prune: tuple[int, int] | None = None,
    probe: bool = False,
    replay_first: bool = False,
) -> dict[str, Any]:
    """The conversation's widgets, and whether its view ends at the bottom."""
    if name in CACHE:
        return CACHE[name]
    tmp.mkdir(parents=True, exist_ok=True)
    fixture = tmp / "tree.json"
    # replay_first: the replay comes before the session's reply, and the agent's reply comes at
    # the prompt, as hage acp-proxy's does on session/load (#746).
    replayed = {"wire": wire, "live": [] if replay_first else LIVE_UPDATES}
    fixture.write_text(
        json.dumps(
            {
                **replayed,
                "replayFirst": replay_first,
                "onPrompt": LIVE_UPDATES if replay_first else [],
            }
        )
    )
    work, config = tmp / "work", tmp / "config/toad"
    work.mkdir(parents=True)
    config.mkdir(parents=True)
    # Pruning is off unless asked: it removes the oldest widgets by height (#746).
    low, excess = prune or (10**6, 0)
    limits = {"prune_low_mark": low, "prune_excess": excess}
    settings = {"tools": {"expand": "never"}, "ui": limits}
    (config / "toad.json").write_text(json.dumps(settings))
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp),
        "PYTHONPATH": str(TOAD_PATCH),
        "XDG_CONFIG_HOME": str(tmp / "config"),
        "XDG_DATA_HOME": str(tmp / "data"),
        "XDG_STATE_HOME": str(tmp / "state"),
    }
    out = subprocess.run(
        [toads_python(), str(HERE / "toad_cards.py"), mode, str(fixture), str(work)],
        env={**env, "HAGE_REPLAY_FAULT": fault, "HAGE_PRUNE_PROBE": "1" if probe else ""},
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert out.returncode == 0, out.stderr[-3000:]
    CACHE[name] = json.loads(out.stdout)
    return CACHE[name]


def differences(got: list[dict[str, Any]], want: list[dict[str, Any]]) -> list[str]:
    """Each way the widgets differ: type, id, text, or a tool card's call."""
    found = []
    if len(got) != len(want):
        found.append(f"{len(got)} widgets, {len(want)} expected")
    for index, (g, w) in enumerate(zip(got, want, strict=False)):
        if g["type"] != w["type"] or g["id"] != w["id"]:
            found.append(f"widget {index}: {g['type']} {g['id']} for {w['type']} {w['id']}")
        if g.get("texts") != w.get("texts"):
            found.append(f"widget {index} {w['id']}: text differs")
        if g.get("call") != w.get("call") or g.get("header") != w.get("header"):
            found.append(f"tool {w.get('tool')}: call differs")
    return found


def reference(tmp: Path) -> dict[str, Any]:
    return run("top", tmp / "top", top_to_bottom(history()))


def test_a_latest_first_replay_paints_the_widgets_of_a_top_to_bottom_one(tmp_path: Path) -> None:
    want = reference(tmp_path)
    got = run("latest", tmp_path / "latest", latest(history()))
    assert differences(got["tree"], want["tree"]) == []
    assert got["atBottom"] and want["atBottom"]


def test_the_live_update_after_the_replay_is_drawn_once_at_the_bottom(tmp_path: Path) -> None:
    got = run("latest", tmp_path / "latest", latest(history()))["tree"]
    assert "LIVE_DONE" in "".join(got[-1]["texts"])
    assert sum("LIVE_DONE" in "".join(w["texts"]) for w in got) == 1


def test_a_tool_card_that_lost_its_body_is_rejected(tmp_path: Path) -> None:
    """Negative control: the comparison must name the card whose output went missing."""
    want = reference(tmp_path)
    broken = copy.deepcopy(latest(history()))
    for body, _meta in broken:
        if body.get("toolCallId") == "grep-0" and body.get("content"):
            body["content"] = []
    got = run("broken-body", tmp_path / "broken", broken)
    found = differences(got["tree"], want["tree"])
    assert any("grep-0" in d for d in found), found


def test_a_changed_order_is_rejected(tmp_path: Path) -> None:
    """Negative control: two older updates swapped must show as a different order."""
    want = reference(tmp_path)
    swapped = latest(history())
    fill = [i for i, (_b, meta) in enumerate(swapped) if meta == FILL]
    first, second = fill[1], fill[2]
    swapped[first], swapped[second] = swapped[second], swapped[first]
    got = run("swapped", tmp_path / "swapped", swapped)
    found = differences(got["tree"], want["tree"])
    assert found and any(d.startswith("widget ") for d in found), found


def single_turn(steps: int = 40) -> list[dict[str, Any]]:
    """One turn with no user message after its first: each step reads, runs two overlapping
    tool calls and says what it found (#746)."""
    updates = [text("user_message_chunk", "Audit every export in this one turn.")]
    for step in range(steps):
        updates.append(text("agent_message_chunk", f"Step {step}: reading export {step}.\n"))
        updates.append(tool("tool_call", f"scan-{step}", f"Scan export {step}", "in_progress"))
        updates.append(tool("tool_call", f"check-{step}", f"Check export {step}", "in_progress"))
        updates.append(
            tool("tool_call_update", f"check-{step}", "", "completed", output(f"ok {step}\n" * 30))
        )
        updates.append(
            tool("tool_call_update", f"scan-{step}", "", "completed", output(f"row {step}\n" * 50))
        )
        updates.append(text("agent_message_chunk", f"Export {step} is clean.\n"))
    return updates


def test_a_single_long_turn_paints_latest_first_as_a_top_to_bottom_replay_does(
    tmp_path: Path,
) -> None:
    """A turn with no user message to cut at splits at a tool card's start (#746)."""
    updates = single_turn()
    want = run("top-long", tmp_path / "top-long", top_to_bottom(updates))
    got = run("latest-long", tmp_path / "latest-long", latest(updates))
    assert differences(got["tree"], want["tree"]) == []
    assert got["atBottom"] and want["atBottom"]


def with_fault(updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The history with an agent message `FAULT` in the older part, after turn 3's edit."""
    cut = next(i for i, u in enumerate(updates) if u.get("toolCallId") == "edit-3")
    return [*updates[: cut + 1], text("agent_message_chunk", "FAULT"), *updates[cut + 1 :]]


def faulted(name: str, tmp: Path, wire: list[list[Any]], fault: str) -> dict[str, Any]:
    return run(name, tmp, wire, mode="faulted", fault=fault)


def test_a_fill_that_loses_its_end_mark_ends_at_the_first_live_update(tmp_path: Path) -> None:
    got = faulted("no-end", tmp_path / "no-end", latest(history()), "no-end")
    assert not got["fillActive"] and got["lines"] == 0 and got["held"] == 0
    assert differences(got["tree"], reference(tmp_path)["tree"]) == []
    assert got["typedSent"] == 1


def test_a_fill_whose_agent_disconnects_ends_and_leaves_the_prompt_editable(tmp_path: Path) -> None:
    got = faulted("disconnect", tmp_path / "disconnect", latest(history()), "disconnect")
    assert "error" not in got, got
    assert not got["fillActive"] and got["lines"] == 0 and got["held"] == 0
    assert got["typedLands"]
    assert "history above" in "".join(got["tree"][-1]["texts"])


def test_a_hung_fill_step_releases_the_hold_and_the_fill_completes(tmp_path: Path) -> None:
    want = reference_with_fault(tmp_path)
    got = faulted("hang", tmp_path / "hang", latest(with_fault(history())), "hang")
    assert "error" not in got, got
    assert got["heldDuringHang"] == 0
    assert not got["fillActive"] and got["lines"] == 0 and got["held"] == 0
    assert differences(got["tree"], want["tree"]) == []
    assert got["typedSent"] == 1


def test_a_failed_fill_step_leaves_a_line_where_its_widget_was_and_the_fill_completes(
    tmp_path: Path,
) -> None:
    """The failed update leaves one line in its place; every other widget is as a top-to-bottom
    replay's (#746)."""
    want = reference_with_fault(tmp_path)["tree"]
    got = faulted("raise", tmp_path / "raise", latest(with_fault(history())), "raise")
    assert "error" not in got, got
    assert not got["fillActive"] and got["lines"] == 0 and got["held"] == 0
    at = next(i for i, w in enumerate(want) if "FAULT" in "".join(w["texts"]))
    assert got["tree"][at]["type"] == "Static"
    assert "could not show this step" in "".join(got["tree"][at]["texts"])
    rest = [w for i, w in enumerate(got["tree"]) if i != at]
    assert differences(rest, [w for i, w in enumerate(want) if i != at]) == []
    assert len(got["tree"]) == len(want)
    assert got["typedSent"] == 1


def test_a_cancelled_fill_ends_and_releases_its_hold(tmp_path: Path) -> None:
    got = faulted("cancel", tmp_path / "cancel", latest(with_fault(history())), "cancel")
    assert "error" not in got, got
    assert not got["fillActive"] and got["lines"] == 0 and got["held"] == 0


NEW_PROMPT = "Typed during the fill, 746"


def test_a_prompt_sent_during_the_fill_gets_its_reply_under_it(tmp_path: Path) -> None:
    """The reply to a prompt sent while the fill is open lands under that prompt (#746)."""
    new_turn = [[text("user_message_chunk", NEW_PROMPT), LIVE]]
    want = run("top-typed", tmp_path / "top-typed", [*top_to_bottom(history()), *new_turn])
    got = run(
        "submitted", tmp_path / "submitted", latest(history()), mode="submitted", fault="submit"
    )
    assert "error" not in got, got
    assert got["fillActiveAtSubmit"] and not got["fillActive"]
    assert got["typedSent"] == 1
    assert differences(got["tree"], want["tree"]) == []


def test_a_prompt_submitted_during_the_fill_is_sent_once_and_its_reply_shows_under_it(
    tmp_path: Path,
) -> None:
    """Toad takes the prompt once its agent is there, not once the fill is drawn: the prompt goes to
    the agent once, and the tree is a top-to-bottom replay's plus the new turn (#746)."""
    new_turn = [[text("user_message_chunk", NEW_PROMPT), LIVE]]
    want = run("top-typed", tmp_path / "top-typed", [*top_to_bottom(history()), *new_turn])
    got = run("typed", tmp_path / "typed", latest(history()), mode="typed", replay_first=True)
    assert "error" not in got, got
    assert got["fillActiveAtSubmit"] and not got["fillActive"], got
    assert got["promptReadyAtSubmit"], "Toad's prompt was not ready for the Enter"
    assert got["typedSent"] == 1 and got["textLeft"] == "", got
    assert got["told"] and all(told["promptReady"] for told in got["told"]), got["told"]
    assert differences(got["tree"], want["tree"]) == []


def reference_with_fault(tmp: Path) -> dict[str, Any]:
    return run("top-fault", tmp / "top-fault", top_to_bottom(with_fault(history())))


# A turn is about 17 lines tall, so 170 turns pass Toad's default high mark (1500 + 1000 lines).
@pytest.mark.parametrize(
    "limits,turns",
    [((300, 200), TURNS), ((1500, 1000), 170)],
    ids=["small", "toad-default"],
)
def test_with_pruning_on_a_latest_first_replay_keeps_the_lines_a_top_to_bottom_one_keeps(
    tmp_path: Path, limits: tuple[int, int], turns: int
) -> None:
    updates = history(turns)
    tag = f"{limits[0]}-{turns}"
    unpruned = run(f"top-unpruned-{turns}", tmp_path / f"unpruned-{turns}", top_to_bottom(updates))
    want = run(
        f"top-prune-{tag}", tmp_path / f"top-prune-{tag}", top_to_bottom(updates), prune=limits
    )
    got = run(
        f"latest-prune-{tag}", tmp_path / f"latest-prune-{tag}", latest(updates), prune=limits
    )
    assert unpruned["height"] > sum(limits), "the replay is too short to reach the limit"
    assert len(want["tree"]) < len(unpruned["tree"]), "pruning did not cut the replay"
    found = differences(got["tree"], want["tree"])
    shape = [[w["type"] for w in t[:4]] for t in (got["tree"], want["tree"])]
    assert found == [], (shape, found[:6])


def test_a_replay_is_pruned_only_once_its_widgets_are_laid_out(tmp_path: Path) -> None:
    """Each prune reads the settled content height, with no widget still waiting for layout."""
    updates = history(TURNS)
    settled = run(f"top-unpruned-{TURNS}", tmp_path / "unpruned", top_to_bottom(updates))["height"]
    for name, wire in (("top", top_to_bottom(updates)), ("latest", latest(updates))):
        got = run(f"probe-{name}", tmp_path / f"probe-{name}", wire, prune=(300, 200), probe=True)
        assert got["pruneProbe"], f"{name}: no replay prune ran"
        assert got["pruneProbe"] == [[settled, 0]] * len(got["pruneProbe"]), (
            name,
            got["pruneProbe"],
        )
