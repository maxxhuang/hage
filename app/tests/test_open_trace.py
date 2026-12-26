"""The open trace (#742): one record for each Toad view open, with a mark at each step, from the
browser, hage web, the Toad patch and hage acp-proxy. Off by default, and then it writes
nothing."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import websockets
from bench_toad_replay import history
from conftest import FakeAdapter, call, running_daemon
from test_acp_proxy import View, new_session, settle
from test_conversation import FakeToad, bridge, free_port, key_of, served, toads_python, wait_for
from test_web import TOKEN, a_claude_session

from hage import web
from hage.open_trace import MARKS, REASONS, Marks, OpenTrace, main, steps, summarize
from hage.web.views import TOAD_PATCH

HERE = Path(__file__).parent

BROWSER = {
    "click": 0.0,
    "post": 0.01,
    "replied": 0.4,
    "iframe": 0.41,
    "iframeLoad": 0.6,
    "socketOpen": 0.65,
    "firstData": 0.9,
    "recentShown": 0.2,
    "ready": 1.5,
    "firstKey": 2.0,
}
APP = ["appStart", "appImports", "appPaint", "firstPainted", "lastPainted", "told"]
PROXY = ["proxyStart", "proxyAttach", "marksReady", "replayRequest", "replayReply", "askPending"]


def files_under(path):
    return sorted(p for p in path.rglob("*") if p.is_file()) if path.exists() else []


def marks_written(path, lines, timeout=5.0):
    """The marks file once its writer thread has put `lines` lines in it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and len(path.read_text().splitlines()) >= lines:
            return path
        time.sleep(0.01)
    raise AssertionError(f"{path} has fewer than {lines} lines")


async def open_and_connect(b, port, sid):
    reply = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
    assert reply.status_code == 200, reply.text
    result = reply.json()["result"]
    origin = f"http://127.0.0.1:{port}"
    open_id = (result.get("trace") or {}).get("openId")
    query = "width=80&height=24" + (f"&hageOpen={open_id}" if open_id else "")
    ws = f"ws://127.0.0.1:{port}{result['url']}ws?{query}"
    return result, websockets.connect(ws, origin=origin)


async def test_with_the_trace_off_an_open_writes_nothing(paths):
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, _, app):
            async with served(app, port):
                result, connecting = await open_and_connect(b, port, sid)
                async with connecting as s:
                    await s.recv()
                said = await b.post(
                    "/api/conversation/trace",
                    headers=TOKEN,
                    json={"openId": "0123456789ab", "marks": {"click": time.time()}},
                )
    assert "trace" not in result
    assert said.status_code == 404
    [(_, _, env)] = toad.launched
    assert not any(k.startswith("HAGE_TRACE") for k in env)
    assert files_under(paths.home / "trace") == []


async def test_with_the_trace_on_each_open_writes_one_complete_record(paths, tmp_path):
    toad, port = FakeToad(), free_port()
    trace = OpenTrace(paths.home / "trace", settle=0)
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, trace=trace) as (b, views, app):
            async with served(app, port):
                records = []
                for _ in range(2):
                    result, connecting = await open_and_connect(b, port, sid)
                    open_id = result["trace"]["openId"]
                    async with connecting as s:
                        await s.recv()
                        [(_, _, env)] = toad.launched
                        # The first open starts the Toad app, which claims the open. The second
                        # takes the parked app back, and starts none.
                        if not records:
                            out = run_app(
                                tmp_path,
                                {
                                    "HAGE_TRACE_DIR": env["HAGE_TRACE_DIR"],
                                    "HAGE_TRACE_CLAIM": env["HAGE_TRACE_CLAIM"],
                                    "TEXTUAL_DRIVER": WEB_DRIVER,
                                },
                                [*APP, "keyTaken"],
                            )
                            assert out.stderr == "" and out.stdout.strip() == open_id
                            proxy_marks = Marks(env["HAGE_TRACE_DIR"], open_id, "proxy")
                            for name in PROXY:
                                proxy_marks.mark(
                                    name, **({"updates": 3} if name == "replayReply" else {})
                                )
                            marks = Path(env["HAGE_TRACE_DIR"]) / f"marks/{open_id}.jsonl"
                            marks_written(marks, len(APP) + 1 + len(PROXY))
                        base = time.time()
                        said = await b.post(
                            "/api/conversation/trace",
                            headers=TOKEN,
                            json={
                                "openId": open_id,
                                "reason": "new-tab",
                                "outcome": "ready",
                                "marks": {k: base + v for k, v in BROWSER.items()},
                            },
                        )
                    assert said.status_code == 200, said.text
                    records.append(said.json()["result"])
                    await wait_for(lambda: all(v.browser is None for v in views.views.values()))
    written = [
        json.loads(line) for line in (paths.home / "trace/opens.jsonl").read_text().splitlines()
    ]
    assert written == records
    first, second = written
    assert first["openId"] != second["openId"]
    assert (first["server"], second["server"]) == ("new", "reused")
    assert (first["view"], second["view"]) == ("new", "reattached")
    assert first["sessionId"] == sid and (first["reason"], second["reason"]) == (
        "never-opened",
        "new-tab",
    )
    assert first["missing"] == [] and set(first["marks"]) == set(MARKS) - {
        "fillDone",
        "bound",
        "fleet",
    }
    assert "spawn" not in second["marks"] and second["missing"] == []
    assert first["replay"] == {"updates": 3}
    assert first["steps"]["total"] > 0
    # The app and proxy marks were read into the record and their file removed.
    assert files_under(paths.home / "trace/marks") == []


class FileThreads(OpenTrace):
    """Notes the thread of each file write."""

    def __init__(self, directory):
        super().__init__(directory, settle=0)
        self.threads = set()

    def leave_claim(self, opened):
        self.threads.add(threading.get_ident())
        super().leave_claim(opened)

    def _append(self, name, record):
        self.threads.add(threading.get_ident())
        super()._append(name, record)


async def test_hage_web_writes_the_trace_off_its_event_loop(paths):
    toad, port = FakeToad(), free_port()
    trace = FileThreads(paths.home / "trace")
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, trace=trace) as (b, _, app):
            async with served(app, port):
                result, connecting = await open_and_connect(b, port, sid)
                async with connecting as s:
                    await s.recv()
                    said = await b.post(
                        "/api/conversation/trace",
                        headers=TOKEN,
                        json={"openId": result["trace"]["openId"], "marks": {}},
                    )
    assert said.status_code == 200
    assert trace.threads and threading.get_ident() not in trace.threads


async def test_with_the_trace_on_each_kept_view_adds_its_memory_and_latency(paths):
    toad, port = FakeToad(), free_port()
    trace = OpenTrace(paths.home / "trace", settle=0)

    async def table():
        pgid = toad.servers[0].pid
        return (
            f"{pgid} 1 {pgid} 51200 toad acp --serve\n"
            f"{pgid + 1} {pgid} {pgid} 102400 toad acp\n"
            f"{pgid + 2} {pgid + 1} {pgid} 30720 python -m hage acp-proxy s\n"
        )

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, trace=trace, measure=table) as (b, _, app):
            async with served(app, port):
                result, connecting = await open_and_connect(b, port, sid)
                view = key_of(result["url"])
                async with connecting as s:
                    await s.recv()
                    said = await b.post(
                        "/api/conversation/views",
                        headers=TOKEN,
                        json={
                            "tab": "t1",
                            "shown": view,
                            "views": [{"sid": sid, "view": view, "latencyMs": [12.5, 30]}],
                        },
                    )
    assert said.status_code == 200, said.text
    [line] = (paths.home / "trace/views.jsonl").read_text().splitlines()
    sample = json.loads(line)
    assert sample["sessionId"] == sid and sample["shown"] is True
    assert (sample["serverMb"], sample["appsMb"], sample["proxiesMb"]) == (50, 100, 30)
    assert sample["latencyMs"] == [12.5, 30]


def test_the_summary_gives_p50_and_max_of_each_step():
    records = [
        {"marks": {"click": 0, "replayRequest": 900, "replayReply": 950, "ready": 1000}},
        {"marks": {"click": 0, "replayRequest": 1000, "replayReply": 1100, "ready": 1400}},
        {"marks": {"click": 0, "replayRequest": 1100, "replayReply": 1400, "ready": 3000}},
    ]
    got = summarize(records)
    assert got["total"] == {"n": 3, "p50": 1400, "max": 3000}
    assert got["replay"] == {"n": 3, "p50": 100, "max": 300}
    assert "appPaint" not in got


def test_the_replay_step_starts_when_the_attach_and_the_request_are_both_done():
    early_request = {"click": 0, "replayRequest": 400, "proxyAttach": 500, "replayReply": 800}
    assert steps(early_request)["replay"] == 300
    old_order = {"click": 0, "proxyAttach": 300, "replayRequest": 400, "replayReply": 800}
    assert steps(old_order)["replay"] == 400


def test_a_pick_made_before_the_first_list_has_its_wait_as_a_boot_step():
    got = steps({"click": 0, "fleet": 400, "post": 420})
    assert got["boot"] == 400
    assert got["listToPost"] == 20
    assert "boot" not in steps({"click": 0, "post": 420})


def test_a_view_that_ended_with_an_earlier_hage_web_was_cold_from_its_restart(tmp_path):
    before, after = OpenTrace(tmp_path), OpenTrace(tmp_path)
    ended = after.begin("s_1", False)
    record = after.finish(ended.open_id, {"click": time.time()}, "ended", "ready", before.boot)
    assert record["reason"] == "restart"
    again = after.begin("s_1", False)
    assert after.finish(again.open_id, {}, "ended", "ready", after.boot)["reason"] == "ended"


def test_a_ready_after_a_failed_record_is_its_second_record_and_nothing_else_is(tmp_path):
    trace = OpenTrace(tmp_path, settle=0)
    opened = trace.begin("s_1", False)
    failed = trace.finish(opened.open_id, {"post": 1.0}, outcome="failed", boot=trace.boot)
    late = trace.finish(
        opened.open_id, {"post": 1.0, "firstKey": 99.0}, outcome="ready", boot=trace.boot
    )
    assert trace.finish(opened.open_id, {}, outcome="ready", boot=trace.boot) is None
    assert trace.finish(opened.open_id, {}, outcome="dropped", boot=trace.boot) is None
    lines = (tmp_path / "opens.jsonl").read_text().splitlines()
    assert [json.loads(line)["outcome"] for line in lines] == ["failed", "ready"]
    assert failed["openId"] == late["openId"] == opened.open_id


def test_a_ready_after_a_failed_record_carries_the_marks_the_failed_one_read(tmp_path):
    trace = OpenTrace(tmp_path, settle=0)
    opened = trace.begin("s_1", False)
    names = ("appStart", "appImports", "appPaint", "marksReady", "fillDone")
    writer = Marks(tmp_path, opened.open_id, "app")
    for name in names:
        writer.mark(name)
    marks_written(tmp_path / "marks" / f"{opened.open_id}.jsonl", len(names))
    trace.finish(opened.open_id, {"post": 1.0}, outcome="failed", boot=trace.boot)
    assert trace.marked(opened.open_id, "fillDone")
    late = trace.finish(
        opened.open_id, {"post": 1.0, "ready": 2.0}, outcome="ready", boot=trace.boot
    )
    for name in names:
        assert name in late["marks"]
        assert name not in late["missing"]


def test_a_ready_after_a_failed_record_says_the_cause_of_its_open_too(tmp_path):
    cause = {"rule": "rss", "unit": "KiB", "base": 100000, "current": 300000}
    trace = OpenTrace(tmp_path, settle=0)
    opened = trace.begin("s_1", False)
    failed = trace.finish(opened.open_id, {"post": 1.0}, "recycled", "failed", trace.boot, cause)
    late = trace.finish(opened.open_id, {"post": 1.0}, "recycled", "ready", trace.boot)
    assert failed["recycled"] == late["recycled"] == cause


def test_a_reattached_view_is_complete_without_the_marks_of_a_new_toad(tmp_path):
    trace = OpenTrace(tmp_path)
    opened = trace.begin("s_1", False)
    opened.view = "reattached"
    page = {
        "click": 1.0,
        "post": 1.1,
        "attach": 1.16,
        "reply": 1.17,
        "replied": 1.2,
        "iframe": 1.3,
        "iframeLoad": 1.4,
        "socketOpen": 1.5,
        "webSocket": 1.55,
        "firstData": 1.6,
        "ready": 1.7,
    }
    record = trace.finish(opened.open_id, page, "new-tab", "ready")
    assert record["view"] == "reattached"
    assert record["missing"] == []
    assert "appStart" not in record["marks"]


async def test_the_proxy_of_a_traced_open_marks_its_steps(paths):
    open_id = "0123456789ab"
    directory = paths.home / "trace"
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        await call(paths, "session.prompt", {"sessionId": sid, "text": "hi"})
        view = View(paths, sid, "toad-1", trace=Marks(directory, open_id, "proxy"))
        await view.attached(sid)
        await settle()
        marks = marks_written(directory / f"marks/{open_id}.jsonl", len(PROXY))
        await view.close()
    lines = [json.loads(x) for x in marks.read_text().splitlines()]
    assert [x["mark"] for x in lines] == PROXY
    assert {x["by"] for x in lines} == {"proxy"}
    reply = next(x for x in lines if x["mark"] == "replayReply")
    assert reply["updates"] > 0


# A Toad app under the real Toad patch: it imports a patched module, which takes the claim, and
# marks the names it is given.
APP_SCRIPT = """
import os, subprocess, sys, time
import toad.directory_watcher
import sitecustomize
child = subprocess.run(
    [sys.executable, "-c", "import os; print(os.environ.get('HAGE_TRACE_OPEN'))"],
    capture_output=True, text=True,
)
print(child.stdout.strip())
for name in sys.argv[1:]:
    sitecustomize._TRACE.mark(name)
time.sleep(0.3)
"""
WEB_DRIVER = "textual.drivers.web_driver:WebDriver"


def run_app(tmp_path, env, marks=()):
    (tmp_path / "toad").mkdir(exist_ok=True)
    (tmp_path / "toad/__init__.py").write_text("")
    (tmp_path / "toad/directory_watcher.py").write_text("class DirectoryWatcher: pass\n")
    base = {"PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}", "PATH": "/usr/bin:/bin"}
    return subprocess.run(
        [sys.executable, "-c", APP_SCRIPT, *marks],
        env={**base, **env},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_the_web_toad_app_takes_its_open_and_hands_it_to_its_proxy(tmp_path):
    directory = tmp_path / "trace"
    claim = directory / "claims/s_1"
    claim.parent.mkdir(parents=True)
    claim.write_text("0123456789ab")
    env = {
        "HAGE_TRACE_DIR": str(directory),
        "HAGE_TRACE_CLAIM": str(claim),
        "TEXTUAL_DRIVER": WEB_DRIVER,
    }
    out = run_app(tmp_path, env)
    assert out.stderr == ""
    assert out.stdout.strip() == "0123456789ab"
    assert not claim.exists()
    [line] = (directory / "marks/0123456789ab.jsonl").read_text().splitlines()
    assert json.loads(line)["mark"] == "appStart"


def test_a_toad_that_is_not_a_socket_s_app_leaves_the_claim(tmp_path):
    directory = tmp_path / "trace"
    claim = directory / "claims/s_1"
    claim.parent.mkdir(parents=True)
    claim.write_text("0123456789ab")
    out = run_app(tmp_path, {"HAGE_TRACE_DIR": str(directory), "HAGE_TRACE_CLAIM": str(claim)})
    assert out.stdout.strip() == "None"
    assert claim.exists()
    assert not (directory / "marks").exists()


KEYED_PROMPT = """
class PromptTextArea:
    read_only = False

    def check_action(self, action, parameters):
        return True

    def on_key(self, event):
        print("toad took", event.key)
"""

KEYS = """
import time
from types import SimpleNamespace
from toad.widgets.prompt import PromptTextArea
prompt = PromptTextArea()
for key in ("a", "b"):
    prompt.on_key(SimpleNamespace(key=key))
time.sleep(0.3)
"""


def test_the_toad_app_marks_when_its_prompt_takes_the_first_key(tmp_path):
    (tmp_path / "toad/widgets").mkdir(parents=True)
    (tmp_path / "toad/__init__.py").write_text("")
    (tmp_path / "toad/widgets/__init__.py").write_text("")
    (tmp_path / "toad/widgets/prompt.py").write_text(KEYED_PROMPT)
    directory = tmp_path / "trace"
    env = {
        "PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}",
        "PATH": "/usr/bin:/bin",
        "HAGE_TRACE_DIR": str(directory),
        "HAGE_TRACE_OPEN": "0123456789ab",
    }
    out = subprocess.run(
        [sys.executable, "-c", KEYS], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stderr == ""
    assert out.stdout.splitlines() == ["toad took a", "toad took b"]
    marks = marks_written(directory / "marks/0123456789ab.jsonl", 2)
    lines = [json.loads(x) for x in marks.read_text().splitlines()]
    assert [x["mark"] for x in lines] == ["appStart", "keyTaken"]


def replay_real_toad(tmp_path, extra_env=None, turns=5, lines=50, live=()):
    """One replay in the real Toad app; returns its completed process and its trace directory."""
    directory = tmp_path / "trace"
    fixture = tmp_path / "replay.json"
    reply = {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": "PROMPT_DONE"},
    }
    fixture.write_text(
        json.dumps(
            {
                "replay": history(turns, lines) if turns else [],
                "marked": True,
                "onPrompt": [reply],
                "live": list(live),
            }
        )
    )
    work, config = tmp_path / "work", tmp_path / "config/toad"
    work.mkdir()
    config.mkdir(parents=True)
    (config / "toad.json").write_text(json.dumps({"tools": {"expand": "never"}}))
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "PYTHONPATH": str(TOAD_PATCH),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "HAGE_TRACE_DIR": str(directory),
        "HAGE_TRACE_OPEN": "0123456789ab",
        # A loaded machine can take more than the script's default 30 s for one wait.
        "TOAD_CARDS_WAIT": "120",
        **(extra_env or {}),
    }
    out = subprocess.run(
        [toads_python(), str(HERE / "toad_cards.py"), "replay", str(fixture), str(work)],
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert out.returncode == 0, out.stderr[-3000:]
    return out, directory


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
def test_a_real_toad_marks_its_paints_and_its_ready(tmp_path):
    out, directory = replay_real_toad(tmp_path)
    lines = [
        json.loads(x) for x in (directory / "marks/0123456789ab.jsonl").read_text().splitlines()
    ]
    at = {x["mark"]: x["at"] for x in lines}
    # The replay script types a prompt once the replay is drawn.
    assert set(at) == {*APP, "keyTaken"}, out.stdout[-1000:]
    assert at["appStart"] <= at["appImports"] <= at["appPaint"] <= at["firstPainted"]
    assert at["firstPainted"] <= at["told"] <= at["lastPainted"]


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
def test_a_real_toad_tells_the_page_ready_only_after_its_first_paint(tmp_path):
    # A delayed refresh callback makes a page signal sent too early visible.
    out, _ = replay_real_toad(tmp_path, {"TOAD_INVOKE_DELAY": "0.3"})
    report = json.loads(out.stdout.splitlines()[-1])
    assert report["readyFirstPaints"] == 1, out.stdout[-1000:]


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
def test_a_real_toad_tells_the_page_ready_after_one_paint_when_the_replay_spans_refreshes(tmp_path):
    out, _ = replay_real_toad(tmp_path, {"TOAD_INVOKE_DELAY": "0.3"}, turns=20, lines=200)
    report = json.loads(out.stdout.splitlines()[-1])
    assert report["readyFirstPaints"] == 1, out.stdout[-1000:]


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
def test_a_real_toad_tells_the_page_ready_at_once_when_nothing_was_replayed(tmp_path):
    live = [
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "REPLAY_DONE"}}
    ]
    out, _ = replay_real_toad(tmp_path, {"TOAD_INVOKE_DELAY": "0.3"}, turns=0, live=live)
    report = json.loads(out.stdout.splitlines()[-1])
    assert report["readyFirstPaints"] == 0, out.stdout[-1000:]


async def test_an_untraced_proxy_writes_no_marks(paths):
    async with running_daemon(paths, FakeAdapter()):
        sid = await new_session(paths)
        view = View(paths, sid, "toad-1")
        await view.attached(sid)
        await view.close()
    assert view.proxy.trace is None
    assert files_under(paths.home / "trace") == []


def test_a_spare_open_is_complete_when_its_app_marks_start_at_its_bind(tmp_path):
    trace = OpenTrace(tmp_path)
    opened = trace.begin("s_1", False)
    opened.server = "spare"
    opened.view = "spare"
    page = {
        "click": 1.0,
        "post": 1.1,
        "attach": 1.13,
        "reply": 1.17,
        "replied": 1.18,
        "iframe": 1.3,
        "iframeLoad": 1.31,
        "socketOpen": 1.32,
        "webSocket": 1.33,
        "firstData": 1.34,
        "ready": 1.7,
    }
    marks = tmp_path / "marks"
    marks.mkdir()
    app = [
        ("bound", 1.2),
        ("askPending", 1.44),
        ("appPaint", 1.3),
        ("proxyStart", 1.35),
        ("proxyAttach", 1.4),
        ("marksReady", 1.42),
        ("replayRequest", 1.43),
        ("replayReply", 1.45),
        ("firstPainted", 1.5),
        ("lastPainted", 1.55),
        ("told", 1.6),
    ]
    (marks / f"{opened.open_id}.jsonl").write_text(
        "".join(json.dumps({"mark": m, "at": at, "by": "app"}) + "\n" for m, at in app)
    )
    record = trace.finish(opened.open_id, page, "ended", "ready")
    assert record["server"] == "spare" and record["view"] == "spare"
    assert record["missing"] == []
    assert "appStart" not in record["marks"] and "spawn" not in record["marks"]
    assert record["steps"]["total"] == 700.0


def test_a_new_tab_is_named_for_a_kept_view_only(tmp_path):
    trace = OpenTrace(tmp_path, settle=0)
    alone = trace.begin("s_1", False)
    assert (
        trace.finish(alone.open_id, {"click": 1.0}, "new-tab", "ready")["reason"] == "never-opened"
    )
    kept = trace.begin("s_1", False)
    kept.kept = True
    assert trace.finish(kept.open_id, {"click": 1.0}, "new-tab", "ready")["reason"] == "new-tab"
    again = trace.begin("s_1", False)
    assert (
        trace.finish(again.open_id, {"click": 1.0}, "new-tab", "ready")["reason"] == "never-opened"
    )


def test_a_view_refilled_before_its_click_says_so(tmp_path):
    trace = OpenTrace(tmp_path)
    opened = trace.begin("s_1", False)
    record = trace.finish(opened.open_id, {"click": time.time()}, "refilled", "ready")
    assert record["reason"] == "refilled"


def test_page_marks_on_a_clock_an_hour_ahead_give_the_same_record(tmp_path):
    def finish(skew):
        trace = OpenTrace(tmp_path / str(skew), settle=0)
        opened = trace.begin("s_1", False)
        opened.marks.update({"webPost": 1000.01, "reply": 1000.19})
        true = {"click": 999.95, "post": 1000.0, "replied": 1000.2, "ready": 1001.5}
        return trace.finish(opened.open_id, {k: v + skew for k, v in true.items()}, "new-tab")

    hour, true = finish(3600.0), finish(0.0)
    assert hour["marks"] == true["marks"]
    assert hour["steps"] == true["steps"]
    assert (hour["steps"]["toWeb"], hour["steps"]["request"], hour["steps"]["total"]) == (
        10.0,
        200.0,
        1550.0,
    )


async def post_reload(b, result):
    """The page's trace of a reloaded open, with its marks at the time of the call."""
    said = await b.post(
        "/api/conversation/trace",
        headers=TOKEN,
        json={
            "openId": result["trace"]["openId"],
            "reason": "reload",
            "outcome": "ready",
            "marks": {"click": time.time(), "post": time.time()},
        },
    )
    assert said.status_code == 200, said.text
    return said.json()["result"]


async def test_a_reload_is_named_for_a_kept_view_it_takes_back(paths, monkeypatch):
    monkeypatch.setattr(web, "FILL_WAIT", 0.0)
    toad, port = FakeToad(), free_port()
    trace = OpenTrace(paths.home / "trace", settle=0)
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, trace=trace) as (b, views, app):
            async with served(app, port):
                result, connecting = await open_and_connect(b, port, sid)
                async with connecting as s:
                    await s.recv()
                    cold = await post_reload(b, result)
                await wait_for(lambda: all(v.browser is None for v in views.views.values()))
                result, connecting = await open_and_connect(b, port, sid)
                async with connecting as s:
                    await s.recv()
                    kept = await post_reload(b, result)
    assert (cold["reason"], cold["view"]) == ("never-opened", "new")
    assert (kept["reason"], kept["view"]) == ("reload", "reattached")
    assert not {"appPaint", "replayRequest", "told"} & set(kept["missing"])


async def test_a_reload_takes_back_a_spare_bound_view_and_says_so(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    monkeypatch.setattr(web, "FILL_WAIT", 0.0)
    toad, port = FakeToad(), free_port()
    trace = OpenTrace(paths.home / "trace", settle=0)
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, trace=trace) as (b, views, app):
            await views.start_spare()
            async with served(app, port):
                result, connecting = await open_and_connect(b, port, sid)
                async with connecting as s:
                    await s.recv()
                    bound = await post_reload(b, result)
                await wait_for(lambda: all(v.browser is None for v in views.views.values()))
                result, connecting = await open_and_connect(b, port, sid)
                async with connecting as s:
                    await s.recv()
                    kept = await post_reload(b, result)
    assert (bound["server"], bound["view"]) == ("spare", "spare")
    assert (kept["reason"], kept["server"], kept["view"]) == ("reload", "reused", "reattached")
    assert not {"appPaint", "replayRequest", "told"} & set(kept["missing"])


def test_the_reader_reads_an_open_without_a_clock_for_the_steps_on_one_clock(tmp_path, capsys):
    path = tmp_path / "opens.jsonl"
    old = {
        "marks": {
            "click": 0,
            "post": 100,
            "webPost": 110,
            "rowFor": 400,
            "attach": 450,
            "ready": 2000,
        }
    }
    clocked = {"clock": "hage-web", "marks": {"click": 0, "ready": 1000}}
    path.write_text(json.dumps(old) + "\n" + json.dumps(clocked) + "\n")
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "2 opens in" in out and "1 opens without a clock" in out
    rows = {line.split()[0]: line.split() for line in out.splitlines()[2:]}
    assert rows["attach"] == ["attach", "1", "340.0", "340.0"]
    assert rows["total"] == ["total", "2", "1500.0", "2000.0"]
    assert "rowFor" not in rows and "toWeb" not in rows and "request" not in rows


def test_an_open_without_a_clock_keeps_only_the_steps_whose_marks_share_a_side():
    marks = {
        "click": 0,
        "post": 100,
        "webPost": 110,
        "attach": 400,
        "iframe": 500,
        "iframeLoad": 560,
    }
    assert steps(marks, None) == {"attach": 290.0, "iframeLoad": 60.0}
    assert "toWeb" in steps(marks)


def test_a_view_recycled_for_its_growth_or_latency_is_a_reason_of_its_open():
    assert "recycled" in REASONS


def test_each_view_sample_says_its_app_memory_and_last_repaint_probe():
    body = web.ViewsReport(
        tab="t1",
        shown="v1",
        views=[{"sid": "s1", "view": "v1"}, {"sid": "s1", "view": "v2"}],
    )
    said = {
        "usage": {"s1": {"serverMb": 50, "appsMb": 150, "proxiesMb": 30, "apps": 2, "views": 2}},
        "views": {"v1": {"appMb": 176}, "v2": {"appMb": 90, "probeMs": 12.5}},
    }
    got = web.view_samples(body, said)
    assert [(line["view"], line["appMb"], line.get("probeMs")) for line in got] == [
        ("v1", 176, None),
        ("v2", 90, 12.5),
    ]


def test_a_recycled_view_says_why_in_its_sample_and_in_its_next_open(tmp_path):
    cause = {"rule": "rss", "unit": "KiB", "base": 100000, "current": 300000}
    body = web.ViewsReport(tab="t1", shown=None, views=[{"sid": "s1", "view": "v1"}])
    said = {"usage": {"s1": {"serverMb": 1, "appsMb": 2, "proxiesMb": 3, "apps": 1, "views": 0}}}
    [line] = web.view_samples(body, said, {"v1": cause})
    assert line["recycled"] == cause
    assert "recycled" not in web.view_samples(body, said)[0]
    trace = OpenTrace(tmp_path, settle=0)
    opened = trace.begin("s1", False)
    record = trace.finish(opened.open_id, {}, "recycled", None, None, cause)
    assert record["reason"] == "recycled" and record["recycled"] == cause
    later = trace.begin("s1", False)
    assert "recycled" not in trace.finish(later.open_id, {}, "reload", None, None)


def test_the_fill_end_mark_is_read_from_the_open_marks_file(tmp_path):
    trace = OpenTrace(tmp_path)
    open_id = "0123456789ab"
    (tmp_path / "marks").mkdir()
    path = tmp_path / "marks" / f"{open_id}.jsonl"
    path.write_text('{"mark": "lastPainted", "at": 1.0, "by": "app"}\n')
    assert not trace.marked(open_id, "fillDone")
    path.write_text(path.read_text() + '{"mark": "fillDone", "at": 2.0, "by": "app"}\n')
    assert trace.marked(open_id, "fillDone")
