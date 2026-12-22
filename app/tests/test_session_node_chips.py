"""The session node's daemon half: the data of card G's + Files touched and + PR / CI chips."""

from __future__ import annotations

import json
import shutil
import time

import pytest
from conftest import builtin, call, running_daemon
from test_extension_load import write_ext
from test_message_feed import World, said, settle, stamp, write
from test_turn_index import FileAdapter

from hage.extension_api import Batch, Finds

node = builtin("session-node")
NOW = 1_800_000_000.0


class FakeHage:
    """The parts of `hage` the daemon half uses: settings, state, sessions and row fields."""

    def __init__(self, sessions=(), **settings):
        self.settings_values = {"pr": False, "files": False, **settings}
        self.kept: dict = {}
        self.rows: dict = {}
        self.forms = list(sessions)
        self.briefs: list = []

    # hage.settings / hage.state / hage.session / hage.sessions all point here.
    @property
    def settings(self):
        return self

    @property
    def state(self):
        return _State(self.kept)

    @property
    def session(self):
        return self

    @property
    def sessions(self):
        return self

    def get(self, key):
        return self.settings_values[key]

    def set(self, sid, key, value):
        self.rows.setdefault(sid, {})[key] = value

    def list(self):
        raise AssertionError("the tick builds the full session snapshot")

    def brief(self, activeSince=None, ids=()):
        self.briefs.append(activeSince)
        return [
            f
            for f in self.forms
            if activeSince is None or f["live"] or (f["lastActivityAt"] or 0) >= activeSince
        ]


class _State:
    def __init__(self, kept):
        self.kept = kept

    def get(self, key, default=None):
        return self.kept.get(key, default)

    def put(self, key, value):
        self.kept[key] = value

    def delete(self, key):
        self.kept.pop(key, None)

    def items(self, prefix=""):
        return [(k, v) for k, v in self.kept.items() if k.startswith(prefix)]


def tool(*paths, effect="write", cwd="/r"):
    return {
        "type": "tool",
        "effect": effect,
        "write": "edit" if effect == "write" else None,
        "paths": list(paths),
        "cwd": cwd,
        "ref": {"turn": 0, "offset": 0},
        "at": NOW,
    }


def feed(files, sid, *messages, look_back=False):
    files.extract(Batch(sid, list(messages), look_back), Finds("session-node.files"))


# -- files touched ---------------------------------------------------------------------


def test_files_counts_each_path_written_once_and_names_the_last():
    hage = FakeHage()
    files = node.Files(hage)
    feed(files, "s1", tool("/r/a.py"), tool("/r/b.py", "/r/a.py"))
    feed(files, "s1", tool("/r/c.md", effect="read"), tool("/r/b.py"))
    assert hage.rows["s1"]["files"] == {"count": 2, "last": "b.py"}


def test_files_ignores_a_batch_with_no_write_and_text_messages():
    hage = FakeHage()
    files = node.Files(hage)
    feed(files, "s1", {"type": "text", "role": "user", "text": "hi"}, tool(effect="run"))
    assert "s1" not in hage.rows


def test_a_look_back_gives_the_same_count_again():
    hage = FakeHage()
    files = node.Files(hage)
    feed(files, "s1", tool("/r/a.py"), tool("/r/b.py"))
    feed(files, "s1", tool("/r/a.py"), tool("/r/b.py"), look_back=True)
    assert hage.rows["s1"]["files"] == {"count": 2, "last": "b.py"}


def test_files_are_kept_in_state_and_pushed_again_after_a_restart():
    hage = FakeHage()
    feed(node.Files(hage), "s1", tool("/r/a.py"))
    hage.rows.clear()
    node.Files(hage).swept(None)
    assert hage.rows["s1"]["files"] == {"count": 1, "last": "a.py"}


def test_a_forgotten_session_drops_its_files():
    hage = FakeHage()
    files = node.Files(hage)
    feed(files, "s1", tool("/r/a.py"))
    files.forgotten(type("E", (), {"sessionId": "s1"})())
    assert hage.kept == {}


def test_a_session_that_wrote_many_files_keeps_a_bounded_list_and_counts_on():
    hage = FakeHage()
    files = node.Files(hage)
    feed(files, "s1", *[tool(f"/r/{i}.py") for i in range(node.FILES_KEEP + 5)])
    assert hage.rows["s1"]["files"]["count"] == node.FILES_KEEP + 5
    assert len(hage.kept["files:s1"]["paths"]) == node.FILES_KEEP


# -- PR / CI ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rollup", "ci"),
    [
        ([], None),
        ([{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}], "pass"),
        (
            [
                {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"},
                {"__typename": "StatusContext", "state": "SUCCESS"},
            ],
            "pass",
        ),
        (
            [
                {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""},
                {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ],
            "run",
        ),
        ([{"__typename": "StatusContext", "state": "PENDING"}], "run"),
        (
            [
                {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""},
                {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"},
            ],
            "fail",
        ),
        ([{"__typename": "StatusContext", "state": "ERROR"}], "fail"),
        ([{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "TIMED_OUT"}], "fail"),
    ],
)
def test_ci_is_fail_before_run_before_pass(rollup, ci):
    assert node.ci_of(rollup) == ci


def test_a_pr_is_its_number_state_draft_ci_and_url():
    raw = {
        "number": 88,
        "state": "OPEN",
        "isDraft": True,
        "url": "https://github.com/o/r/pull/88",
        "statusCheckRollup": [{"__typename": "StatusContext", "state": "PENDING"}],
    }
    assert node.pr_of(raw) == {
        "number": 88,
        "state": "open",
        "draft": True,
        "ci": "run",
        "url": "https://github.com/o/r/pull/88",
    }


class FakeRun:
    """Stands in for git and gh: `branches` by cwd, `prs` by branch. Records each gh call."""

    def __init__(self, branches, prs):
        self.branches, self.prs, self.gh = branches, prs, []

    def __call__(self, argv, cwd):
        if argv[0] == "git":
            branch = self.branches.get(cwd)
            return (0, branch + "\n") if branch else (1, "")
        self.gh.append((cwd, argv[3]))
        pr = self.prs.get(argv[3])
        if pr is None:
            return 1, ""
        rollup = [{"__typename": "StatusContext", "state": "SUCCESS"}]
        return 0, json.dumps(
            {
                "number": pr,
                "state": "OPEN",
                "isDraft": False,
                "url": "u",
                "statusCheckRollup": rollup,
            }
        )


def form(sid, cwd, *, live=True, at=NOW, archived=False):
    return {"id": sid, "cwd": cwd, "live": live, "lastActivityAt": at, "archived": archived}


def prs_with(sessions, branches, prs, on=True):
    hage = FakeHage(sessions, pr=on)
    run = FakeRun(branches, prs)
    clock = [NOW]
    return hage, run, clock, node.Prs(hage, run=run, clock=lambda: clock[0])


def test_the_pr_flag_off_calls_no_gh():
    hage, run, _, prs = prs_with([form("s1", "/a")], {"/a": "feat"}, {"feat": 7}, on=False)
    prs.tick()
    assert run.gh == []
    assert hage.rows == {}


def test_a_session_on_a_branch_with_a_pr_gets_the_pr_and_one_without_gets_none():
    hage, run, _, prs = prs_with(
        [form("s1", "/a"), form("s2", "/b")], {"/a": "feat", "/b": "spike"}, {"feat": 7}
    )
    prs.tick()
    assert hage.rows["s1"]["pr"] == {
        "number": 7,
        "state": "open",
        "draft": False,
        "ci": "pass",
        "url": "u",
    }
    assert hage.rows.get("s2", {}).get("pr") is None


def test_sessions_on_one_branch_share_one_gh_call_and_a_cached_result_is_not_asked_again():
    hage, run, clock, prs = prs_with(
        [form("s1", "/a"), form("s2", "/a")], {"/a": "feat"}, {"feat": 7}
    )
    prs.tick()
    clock[0] += node.PR_TTL - 1
    prs.tick()
    assert run.gh == [("/a", "feat")]
    assert hage.rows["s2"]["pr"]["number"] == 7
    clock[0] += 2
    prs.tick()
    assert len(run.gh) == 2


def test_a_session_neither_live_nor_recent_and_an_archived_one_call_no_gh():
    old = NOW - node.RECENT - 1
    hage, run, _, prs = prs_with(
        [form("s1", "/a", live=False, at=old), form("s2", "/b", archived=True)],
        {"/a": "feat", "/b": "fix"},
        {"feat": 7, "fix": 8},
    )
    prs.tick()
    assert run.gh == []


def test_a_tick_reads_only_the_brief_of_the_live_and_recent_sessions():
    hage, _, _, prs = prs_with([form("s1", "/a")], {"/a": "feat"}, {"feat": 7})
    prs.tick()
    assert hage.briefs == [NOW - node.RECENT]


def test_a_session_with_no_branch_calls_no_gh():
    hage, run, _, prs = prs_with([form("s1", "/a")], {}, {})
    prs.tick()
    assert run.gh == []


def test_a_tick_asks_gh_at_most_a_few_times_live_sessions_first():
    n = node.GH_PER_TICK + 2
    sessions = [form("old", "/old", live=False, at=NOW - 60)] + [
        form(f"s{i}", f"/{i}") for i in range(n)
    ]
    branches = {"/old": "old", **{f"/{i}": f"b{i}" for i in range(n)}}
    hage, run, _, prs = prs_with(sessions, branches, {})
    prs.tick()
    assert len(run.gh) == node.GH_PER_TICK
    assert ("/old", "old") not in run.gh
    prs.tick()
    assert len(run.gh) == n + 1


def test_switching_the_flag_off_clears_the_chips():
    hage, run, _, prs = prs_with([form("s1", "/a")], {"/a": "feat"}, {"feat": 7})
    prs.tick()
    hage.settings_values["pr"] = False
    prs.tick()
    assert hage.rows["s1"]["pr"] is None


def test_the_gh_check_is_off_while_the_flag_is_off():
    hage = FakeHage(pr=False)
    assert node.gh_off(hage) is not None
    hage.settings_values["pr"] = True
    assert node.gh_off(hage) is None


def test_gh_is_the_binary_hage_gh_names(monkeypatch):
    monkeypatch.setenv(node.GH_ENV, "/no/such/gh")
    assert node.gh_argv("feat")[0] == "/no/such/gh"
    assert node.run(node.gh_argv("feat"), "/") is None


# -- through a running daemon ---------------------------------------------------------------


@pytest.fixture
def only_session_node(tmp_path, monkeypatch):
    from hage import extension_host

    builtins = tmp_path / "builtins"
    shutil.copytree(extension_host.BUILTINS / "session-node", builtins / "session-node")
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


def wrote(path):
    return {
        "sessionUpdate": "tool_call",
        "toolCallId": path,
        "title": "Edit",
        "status": "pending",
        "effect": "write",
        "write": "part",
        "paths": [path],
        "timestamp": stamp(),
    }


async def test_the_files_a_live_session_writes_reach_its_row(only_session_node, paths, tmp_path):
    async with running_daemon(paths, FileAdapter()) as d:
        await settle(d)
    w = World(tmp_path, said("fix the retry"), wrote("retry.py"), wrote("/work/test_retry.py"))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        write(w.path, wrote("/work/retry.py"))
        await settle(d)
        [row] = (await call(paths, "session.list", {}))["sessions"]
    assert row["ext"]["session-node"]["files"] == {"count": 2, "last": "retry.py"}


PR_PROBE = """
import importlib.util
import time
from types import SimpleNamespace

from pydantic import RootModel


class Anything(RootModel):
    root: object = None


def register(hage):
    spec = importlib.util.spec_from_file_location("node_in_probe", %r)
    node = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(node)
    pr_on = SimpleNamespace(settings={"pr": True}, sessions=hage.sessions, session=hage.session)

    def ticked(p, call):
        asked = []
        node.Prs(pr_on, run=lambda argv, cwd: asked.append(cwd)).tick()
        return asked

    def listed(p, call):
        now = time.time()
        shown = [
            f
            for f in hage.sessions.list()
            if f.get("cwd")
            and not f.get("archived")
            and (f.get("live") or now - (f.get("lastActivityAt") or 0) < node.RECENT)
        ]
        shown.sort(key=lambda f: (not f.get("live"), -(f.get("lastActivityAt") or 0)))
        return [f["cwd"] for f in shown]

    hage.rpc("ticked", ticked, params=Anything, result=Anything)
    hage.rpc("listed", listed, params=Anything, result=Anything)
"""


async def test_the_tick_shows_what_the_full_list_showed_without_building_it(
    paths, adapter, monkeypatch
):
    from hage import extension_host

    write_ext(
        paths.home / "extensions",
        "prprobe",
        daemon=PR_PROBE % str(extension_host.BUILTINS / "session-node" / "daemon.py"),
        api=82,
    )
    async with running_daemon(paths, adapter) as daemon:
        names = ["live", "recent", "old", "never", "archived", "nocwd", "off"]
        sids = {}
        for name in names:
            sids[name] = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))[
                "sessionId"
            ]
        for name in ("recent", "old", "never"):
            await call(paths, "session.stop", {"sessionId": sids[name]})
        await call(paths, "session.archive", {"sessionId": sids["archived"]})
        db = daemon.store._conn
        for name, sid in sids.items():
            db.execute("UPDATE session SET cwd = ? WHERE session_id = ?", (f"/w/{name}", sid))
        db.execute("UPDATE session SET cwd = '' WHERE session_id = ?", (sids["nocwd"],))
        db.execute("UPDATE session SET last_activity_at = ?", (time.time(),))
        for name, at in (("live", 1.0), ("old", 1.0), ("never", None)):
            db.execute(
                "UPDATE session SET last_activity_at = ? WHERE session_id = ?", (at, sids[name])
            )
        db.execute("UPDATE session SET agent_type = 'gone' WHERE session_id = ?", (sids["off"],))
        monkeypatch.setitem(daemon.agents_off, "gone", "off")
        expected = await call(paths, "ext.prprobe.listed", {})
        forms = []
        read = extension_host.Backend.sessions

        def spy(backend, session_id):
            if backend.id == "prprobe":
                forms.append(session_id)
            return read(backend, session_id)

        monkeypatch.setattr(extension_host.Backend, "sessions", spy)
        asked = await call(paths, "ext.prprobe.ticked", {})
    assert asked == expected == ["/w/live", "/w/recent"]
    assert forms == []
