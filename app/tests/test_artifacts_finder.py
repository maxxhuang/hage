"""The artifacts finder: the `file` and `url` extractors of the built-in `artifacts` (#324).

Each sample is hand-made in the agent's measured transcript format and goes through that
agent's normalizer and the feed's `messages_of`, as the feed gives it to an extractor.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import call, every_adapter, running_daemon
from test_message_feed import World, answer, ends, said, settle, write
from test_turn_index import FileAdapter

from hage.adapters.pi_family import omp_updates
from hage.extension_api import Batch, Finds, ModelUnavailable
from hage.extension_host import BUILTINS, ExtensionHost
from hage.extensions.agy.transcripts import agy_updates
from hage.extensions.claude.transcripts import claude_updates
from hage.extensions.codex.transcripts import codex_updates
from hage.feed import messages_of

_spec = importlib.util.spec_from_file_location(
    "artifacts_under_test", BUILTINS / "artifacts" / "daemon.py"
)
_artifacts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_artifacts)


@pytest.fixture(autouse=True)
def pytest_temp_folder_is_not_a_temp_folder(monkeypatch):
    monkeypatch.setattr(_artifacts, "temp_roots", lambda: ("/hage-fake-tmp",))


class _Messages:
    def __init__(self) -> None:
        self.handlers: dict = {}

    def extractor(self, key, handler) -> None:
        self.handlers[key] = handler


DEFAULTS = {
    s["key"]: s["default"] if "default" in s else s["options"][0][0]
    for s in json.loads((BUILTINS / "artifacts" / "extension.json").read_text())["settings"]
}


class _Settings:
    def __init__(self, values: dict) -> None:
        self.values = values

    def get(self, key):
        return self.values.get(key, DEFAULTS[key])


class _Doctor:
    def Feature(self, *args, **kw):  # noqa: N802 - as hage.doctor.Feature
        return None

    def check(self, *args, **kw) -> None:
        pass

    def feature(self, *args, **kw) -> None:
        pass


class _State(dict):
    def put(self, key, value) -> None:
        self[key] = value

    def delete(self, key) -> None:
        self.pop(key, None)


class _Artifacts:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.asked: list = []

    def list(self, *, session_id=None, status=None) -> list[dict]:
        self.asked.append((session_id, status))
        return [r for r in self.rows if status is None or r["status"] in status]


class FakeModel:
    def __init__(self, reply: str | Exception) -> None:
        self.reply, self.asked = reply, []

    def complete(self, system: str, user: str) -> str:
        self.asked.append(user)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class _Sessions:
    def __init__(self, agent: str) -> None:
        self.agent = agent

    def get(self, session_id):
        return {"sessionId": session_id, "agent": self.agent}


class _Agents:
    def get(self, name):
        return AGENTS.get(name)


AGENTS = every_adapter()


class FakeHage:
    def __init__(self, model=None, agent="claude", **settings) -> None:
        self.sessions = _Sessions(agent)
        self.agents = _Agents()
        self.messages = _Messages()
        self.settings = _Settings(settings)
        self.doctor = _Doctor()
        self.state = _State()
        self.artifacts = _Artifacts()
        self.model = model
        self.handlers: dict = {}
        self.statuses: dict = {}
        self.log = logging.getLogger("test.artifacts")

    def on(self, event, fn) -> None:
        self.handlers[event] = fn

    def rpc(self, name, fn, **kw) -> None:
        pass

    def status(self, key, text, *, tone="quiet") -> None:
        self.statuses[key] = (text, tone)


def run(
    key: str,
    messages: list[dict],
    *later: list[dict],
    hage: FakeHage | None = None,
    agent: str = "claude",
    **settings,
) -> list[dict]:
    """The finds of the last batch: `messages`, then each of `later`, as one session's."""
    hage = hage or FakeHage(agent=agent, **settings)
    _artifacts.register(hage)
    for batch in (messages, *later):
        finds = Finds(f"artifacts.{key}")
        hage.messages.handlers[key](Batch("s1", batch), finds)
    return finds.found


def at(offset: int, updates: list[dict]) -> list[dict]:
    return [{**u, "_meta": {**(u.get("_meta") or {}), "offset": offset}} for u in updates]


def claude(records: list[dict], cwd: str = "/nowhere") -> list[dict]:
    updates = [u for i, r in enumerate(records) for u in at(i * 100, claude_updates(r))]
    return messages_of(updates, turns=[0], cwd=cwd)


def claude_said(cwd: str, *blocks: dict) -> dict:
    return {
        "type": "assistant",
        "cwd": cwd,
        "message": {"role": "assistant", "content": list(blocks)},
    }


def test_a_file_claude_writes_is_not_found_unless_the_agent_names_it(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "plan.md").write_text("# Plan")
    (tmp_path / "helper.py").write_text("")
    write = [
        claude_said(
            str(tmp_path),
            {
                "type": "tool_use",
                "id": "t1",
                "name": "Write",
                "input": {"file_path": "docs/plan.md", "content": "# Plan"},
            },
            {
                "type": "tool_use",
                "id": "t2",
                "name": "Write",
                "input": {"file_path": "helper.py", "content": ""},
            },
        )
    ]
    assert run("file", claude(write)) == []
    named = claude(
        [
            *write,
            claude_said(
                str(tmp_path), {"type": "text", "text": "The plan is in docs/plan.md for you."}
            ),
        ]
    )
    assert run("file", named) == [
        {
            "value": str(tmp_path / "docs" / "plan.md"),
            "kind": "file",
            "how": "mentioned",
            "mediaType": "text/markdown",
            "title": "Plan",
            "context": "The plan is in for you.",
            "ref": {"turn": 0, "offset": 100},
        }
    ]


def omp(records: list[dict], cwd: str) -> list[dict]:
    """omp and pi share one record format and normalizer; the cwd comes from the head."""
    updates = [u for i, r in enumerate(records) for u in at(i * 100, omp_updates(r))]
    return messages_of(updates, turns=[0], cwd=cwd)


def omp_said(*blocks: dict) -> dict:
    return {
        "type": "message",
        "id": "m",
        "parentId": None,
        "message": {"role": "assistant", "content": list(blocks)},
    }


def omp_result(call: str, tool: str, text: str) -> dict:
    return {
        "type": "message",
        "id": "r",
        "parentId": "m",
        "message": {
            "role": "toolResult",
            "toolCallId": call,
            "toolName": tool,
            "isError": False,
            "content": [{"type": "text", "text": text}],
        },
    }


def test_omp_text_names_are_found_and_tool_inputs_results_and_missing_files_are_not(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1")
    (tmp_path / "seen.txt").write_text("seen")
    messages = omp(
        [
            omp_said(
                {
                    "type": "toolCall",
                    "id": "c1",
                    "name": "edit",
                    "arguments": {"path": "app.py", "oldText": "1", "newText": "2"},
                },
                {
                    "type": "toolCall",
                    "id": "c3",
                    "name": "read",
                    "arguments": {"path": str(tmp_path / "seen.txt")},
                },
            ),
            omp_result("c3", "read", f"see {tmp_path / 'seen.txt'}"),
            omp_said({"type": "text", "text": "I changed app.py; gone.md is not there."}),
        ],
        cwd=str(tmp_path),
    )
    assert [(f["value"], f["how"], f["mediaType"]) for f in run("file", messages)] == [
        (str(tmp_path / "app.py"), "mentioned", "text/x-python")
    ]


def claude_user(text: str) -> dict:
    return {
        "type": "user",
        "promptSource": "sdk",
        "cwd": "/w",
        "message": {"role": "user", "content": text},
    }


def test_paths_an_agent_names_in_its_text_are_found_as_mentioned(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "notes.txt").write_text("n")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "report.pdf").write_bytes(b"%PDF")
    (tmp_path / "out" / "run.py").write_text("")
    report, run_py = tmp_path / "out" / "report.pdf", tmp_path / "out" / "run.py"
    messages = claude(
        [
            claude_user(f"Read {tmp_path / 'out' / 'run.py'} first."),
            claude_said(
                str(tmp_path),
                {
                    "type": "text",
                    "text": (
                        f"The report is at `{report}`. See [the script]({run_py}:12) and ~/notes.txt.\n"
                        f"Not https://example.com{report}, but out/run.py; not {tmp_path / 'out'} "
                        f"(a folder), not {tmp_path / 'missing.md'}, not e.g. or v1.2."
                    ),
                },
            ),
        ]
    )
    assert [(f["value"], f["how"], f.get("mediaType")) for f in run("file", messages)] == [
        (str(report), "mentioned", "application/pdf"),
        (str(run_py), "mentioned", "text/x-python"),
        (str(tmp_path / "home" / "notes.txt"), "mentioned", "text/plain"),
        (str(run_py), "mentioned", "text/x-python"),
    ]


def agy(records: list[dict], cwd: str) -> list[dict]:
    """agy records name no cwd: the feed gives the workspace's."""
    updates = [u for i, r in enumerate(records) for u in at(i * 100, agy_updates(r))]
    return messages_of(updates, turns=[0], cwd=cwd)


def test_agy_file_uris_and_names_in_agent_text_become_file_paths(tmp_path: Path):
    (tmp_path / "my notes.md").write_text("n")
    (tmp_path / "main.go").write_text("package main")
    uri = (tmp_path / "my notes.md").as_uri()
    messages = agy(
        [
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-10-07T10:00:01Z",
                "tool_calls": [
                    {
                        "name": "write_to_file",
                        "args": {"TargetFile": f'"{uri}"', "CodeContent": '"n"'},
                    }
                ],
            },
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-10-07T10:00:05Z",
                "content": f"I wrote [my notes]({uri}) and changed main.go.",
            },
        ],
        cwd=str(tmp_path),
    )
    assert [(f["value"], f["how"]) for f in run("file", messages)] == [
        (str(tmp_path / "my notes.md"), "mentioned"),
        (str(tmp_path / "main.go"), "mentioned"),
    ]


def test_an_extractor_whose_switch_is_off_finds_nothing(tmp_path: Path):
    (tmp_path / "a.md").write_text("a")
    messages = claude(
        [
            claude_said(
                str(tmp_path),
                {"type": "text", "text": f"See {tmp_path / 'a.md'} and https://example.com/a"},
            )
        ]
    )
    assert run("file", messages, file=False) == []
    assert run("url", messages, url=False) == []
    assert len(run("file", messages, url=False)) == 1


def test_urls_in_user_and_agent_text_are_found_and_not_in_tool_inputs_or_results():
    messages = claude(
        [
            claude_user("Look at https://github.com/o/r/pull/3."),
            claude_said(
                "/w",
                {
                    "type": "text",
                    "text": (
                        "See [the docs](https://docs.python.org/3/library/re.html#re.sub), "
                        "<http://localhost:8080/health> and https://en.wikipedia.org/wiki/Fork_(software)."
                    ),
                },
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "WebFetch",
                    "input": {"url": "https://fetched.example.com/page"},
                },
            ),
            {
                "type": "user",
                "cwd": "/w",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "t1",
                            "content": "hit: https://result.example.com/x",
                        }
                    ],
                },
            },
        ]
    )
    assert [(u["value"], u["kind"], u.get("mediaType")) for u in run("url", messages)] == [
        ("https://github.com/o/r/pull/3", "url", None),
        ("https://docs.python.org/3/library/re.html#re.sub", "url", None),
        ("http://localhost:8080/health", "url", None),
        ("https://en.wikipedia.org/wiki/Fork_(software)", "url", None),
    ]


def test_a_pi_user_url_is_found_with_the_message_ref():
    messages = omp(
        [
            {
                "type": "message",
                "id": "m1",
                "parentId": None,
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Deploy log: https://ci.example.com/b/7, thanks"}
                    ],
                },
            }
        ],
        cwd="/w",
    )
    assert run("url", messages) == [
        {
            "value": "https://ci.example.com/b/7",
            "kind": "url",
            "ref": {"turn": 0, "offset": 0},
            "context": "Deploy log, thanks",
        }
    ]


def git_repo(path: Path, remote: str | None) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if remote:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", remote], check=True)
    (path / "src").mkdir()
    return path


def test_short_github_references_are_made_full_by_the_git_remote_of_the_cwd(tmp_path: Path):
    repo = git_repo(tmp_path / "widgets", "git@github.com:acme/widgets.git")
    messages = claude(
        [
            claude_user("Fix #12, as in acme/gears#3."),
            claude_said(
                str(repo / "src"),
                {
                    "type": "text",
                    "text": (
                        "Done; it closes #12. Not https://example.com/a#9, not a&#38;b, not #x."
                    ),
                },
            ),
        ]
    )
    messages[0]["cwd"] = str(repo)
    assert [u["value"] for u in run("url", messages, shortRefs=True)] == [
        "https://github.com/acme/widgets/issues/12",
        "https://github.com/acme/gears/issues/3",
        "https://github.com/acme/widgets/issues/12",
        "https://example.com/a#9",
    ]


def test_short_references_stay_text_while_their_switch_is_off(tmp_path: Path):
    repo = git_repo(tmp_path / "widgets", "git@github.com:acme/widgets.git")
    messages = claude(
        [
            claude_said(
                str(repo),
                {
                    "type": "text",
                    "text": (
                        "It closes #12 and acme/gears#3; see https://github.com/acme/widgets/pull/4."
                    ),
                },
            )
        ]
    )
    assert [u["value"] for u in run("url", messages, shortRefs=False)] == [
        "https://github.com/acme/widgets/pull/4"
    ]
    assert len(run("url", messages, shortRefs=True)) == 3


def test_a_short_reference_that_cannot_be_resolved_is_not_kept(tmp_path: Path):
    plain = tmp_path / "plain"
    plain.mkdir()
    no_remote = git_repo(tmp_path / "local", None)
    elsewhere = git_repo(tmp_path / "bb", "https://bitbucket.example.com/scm/acme/widgets.git")
    found = []
    for cwd in (plain, no_remote, elsewhere, tmp_path / "missing"):
        found += run(
            "url",
            claude([claude_said(str(cwd), {"type": "text", "text": "See #4 and acme/gears#5."})]),
            shortRefs=True,
        )
    assert found == []


def test_an_https_remote_gives_its_own_host(tmp_path: Path):
    repo = git_repo(tmp_path / "w", "https://github.example.org/acme/widgets")
    found = run(
        "url", claude([claude_said(str(repo), {"type": "text", "text": "PR #7"})]), shortRefs=True
    )
    assert [u["value"] for u in found] == ["https://github.example.org/acme/widgets/issues/7"]


def test_doctor_checks_the_git_that_short_references_need(paths, monkeypatch, tmp_path):
    host = ExtensionHost(paths)
    host.load()
    checks, features = host.doctor_declared()
    [git] = [c for c in checks if c.id == "artifacts.git"]
    assert git.kind == "binary" and "git" in git.fix.text
    [feature] = [f for f in features if f.id == "artifacts.git"]
    assert feature.level == "optional"
    monkeypatch.setenv("PATH", str(tmp_path))
    assert git.probe(paths).state == "missing"


def bash(cwd: str, command: str, call: str = "t1") -> dict:
    return claude_said(
        cwd,
        {
            "type": "tool_use",
            "id": call,
            "name": "Bash",
            "input": {"command": command, "description": "run it"},
        },
    )


def test_a_name_is_found_in_the_folder_a_shell_command_changed_to(tmp_path: Path):
    """s_51351d9c9e88: the report was written by a heredoc after a `cd`, and named by its name."""
    (tmp_path / "work" / "knowledge").mkdir(parents=True)
    report = tmp_path / "work" / "knowledge" / "nj-r470-vs-r670.md"
    report.write_text("# NJ R470 vs R670")
    messages = claude(
        [
            bash(
                "/w",
                f"cd {tmp_path / 'work' / 'knowledge'}; cat > nj-r470-vs-r670.md <<'EOF'\nx\nEOF",
            ),
            claude_said(
                "/w", {"type": "text", "text": "I saved the findings in `nj-r470-vs-r670.md`."}
            ),
        ]
    )
    assert [(f["value"], f["title"]) for f in run("file", messages)] == [
        (str(report), "NJ R470 vs R670")
    ]


def test_what_tool_calls_showed_carries_over_to_a_later_batch(tmp_path: Path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "pull.py").write_text("")
    first = claude([bash("/w", f"cd '{tmp_path / 'out'}' && python3 pull.py")])
    later = claude([claude_said("/w", {"type": "text", "text": "The script pull.py fetches it."})])
    hage = FakeHage()
    assert [f["value"] for f in run("file", first, later, hage=hage)] == [
        str(tmp_path / "out" / "pull.py")
    ]
    hage.handlers["session.forgotten"](type("E", (), {"sessionId": "s1"}))
    assert "s1:seen" not in hage.state


def test_agy_s_command_line_and_cwd_show_the_folder(tmp_path: Path):
    (tmp_path / "r.csv").write_text("a")
    messages = agy(
        [
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-10-07T10:00:01Z",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {
                            "CommandLine": '"python3 make.py > r.csv"',
                            "Cwd": f'"{tmp_path}"',
                        },
                    }
                ],
            },
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-10-07T10:00:05Z",
                "content": "The rows are in r.csv now.",
            },
        ],
        cwd="/elsewhere",
    )
    assert [f["value"] for f in run("file", messages, agent="agy")] == [str(tmp_path / "r.csv")]


def test_codex_s_command_and_workdir_show_the_folder(tmp_path: Path):
    """codex's `exec_command` takes `cmd` and `workdir`; in code mode they are strings in the
    model's script, which the normalizer reads out."""
    (tmp_path / "r.csv").write_text("a")
    script = (
        f'text(await tools.exec_command({{cmd:"python3 make.py > r.csv",workdir:"{tmp_path}"}}))'
    )
    records = [
        {
            "timestamp": "2026-10-30T10:00:01Z",
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call",
                "call_id": "c1",
                "name": "exec",
                "input": script,
            },
        },
        {
            "timestamp": "2026-10-30T10:00:05Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "The rows are in r.csv now."}],
            },
        },
    ]
    updates = [u for i, r in enumerate(records) for u in at(i * 100, codex_updates(r))]
    messages = messages_of(updates, turns=[0], cwd="/elsewhere")
    assert [f["value"] for f in run("file", messages, agent="codex")] == [str(tmp_path / "r.csv")]


def test_the_model_places_a_name_no_plain_rule_finds_and_only_an_existing_file_is_kept(
    tmp_path: Path,
):
    (tmp_path / "deep" / "er").mkdir(parents=True)
    found = tmp_path / "deep" / "er" / "summary.md"
    found.write_text("x")
    messages = claude(
        [
            bash("/w", f"cd {tmp_path} && ./gen.sh"),
            claude_said("/w", {"type": "text", "text": "See summary.md and ghost.txt for it."}),
        ]
    )
    model = FakeModel(
        json.dumps(
            {
                "paths": {
                    "summary.md": [
                        str(tmp_path / "summary.md"),
                        str(found),
                        str(tmp_path / "x.md"),
                    ],
                    "ghost.txt": [str(tmp_path / "ghost.txt")],
                    "other.md": [str(found)],
                }
            }
        )
    )
    assert [f["value"] for f in run("file", messages, hage=FakeHage(model))] == [str(found)]
    [asked] = model.asked
    assert "- summary.md" in asked and "- ghost.txt" in asked
    assert f"cd {tmp_path} && ./gen.sh" in asked


def test_the_model_is_not_asked_when_plain_rules_find_every_name_or_its_switch_is_off(
    tmp_path: Path,
):
    (tmp_path / "a.md").write_text("x")
    model = FakeModel("{}")
    run(
        "file",
        claude([claude_said(str(tmp_path), {"type": "text", "text": "See a.md now."})]),
        hage=FakeHage(model),
    )
    run(
        "file",
        claude([claude_said(str(tmp_path), {"type": "text", "text": "See b.md now."})]),
        hage=FakeHage(model, fileModel=False),
    )
    assert model.asked == []


def test_a_model_that_fails_or_talks_nonsense_finds_nothing_and_breaks_nothing(tmp_path: Path):
    (tmp_path / "a.md").write_text("x")
    messages = claude(
        [claude_said("/w", {"type": "text", "text": f"See {tmp_path / 'a.md'} and b.md."})]
    )
    for reply in (
        ModelUnavailable("down"),
        "no json here",
        '{"paths": ["b.md"]}',
        '{"paths": {"b.md": "relative/b.md"}}',
    ):
        assert [f["value"] for f in run("file", messages, hage=FakeHage(FakeModel(reply)))] == [
            str(tmp_path / "a.md")
        ]


def test_the_built_in_loads_both_halves_with_two_extractors_and_their_switches(paths):
    host = ExtensionHost(paths)
    host.load()
    [row] = [r for r in host.rows() if r["id"] == "artifacts"]
    assert (row["status"], row["halves"]) == ("loaded", ["daemon", "page"])
    assert [x["id"] for x in row["extractors"]] == ["artifacts.file", "artifacts.url"]
    assert [(s["key"], s["kind"], s.get("default")) for s in row["settings"]] == [
        ("file", "switch", True),
        ("fileJudge", "number", 50),
        ("fileModel", "switch", True),
        ("url", "switch", True),
        ("urlJudge", "number", 50),
        ("shortRefs", "switch", False),
        ("editorCommand", "text", ""),
        ("urlCommand", "text", ""),
        ("layout", "choice", None),
        ("textLimit", "number", 2),
        ("fileLimit", "number", 20),
    ]


@pytest.fixture
def daemon_temp_folder_is_not_a_temp_folder(monkeypatch):
    real_import = ExtensionHost._register

    def register(self, r, reg):
        error = real_import(self, r, reg)
        for name, module in list(sys.modules.items()):
            if name.startswith("hage_ext_artifacts_"):
                monkeypatch.setattr(module, "temp_roots", lambda: ("/hage-fake-tmp",))
        return error

    monkeypatch.setattr(ExtensionHost, "_register", register)


async def test_a_running_daemon_finds_a_session_s_files_and_urls_as_found(
    paths, tmp_path, daemon_temp_folder_is_not_a_temp_folder
):
    report = tmp_path / "report.md"
    report.write_text("# Report")
    async with running_daemon(paths, FileAdapter()) as d:
        await settle(d)
    w = World(tmp_path, said("Use https://a.io/spec"), answer(f"Wrote {report}."))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        await settle(d)
        await call(paths, "settings.set", {"extensions": {"artifacts": {"url": False}}})
        write(w.path, ends(), said("and https://b.io"))
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        listed = await call(paths, "artifacts.list", {"sessionId": sid})
    assert sorted((a["extractor"], a["value"], a["status"]) for a in listed["artifacts"]) == [
        ("artifacts.file", str(report), "found"),
        ("artifacts.url", "https://a.io/spec", "found"),
    ]


async def test_a_file_like_a_dismissed_one_is_hidden_listed_on_request_and_keep_undoes_it(
    paths, tmp_path, daemon_temp_folder_is_not_a_temp_folder
):
    make(tmp_path, "out/old.md", "out/new.md", "out/later.md", "doc/plan.html")
    async with running_daemon(paths, FileAdapter()) as d:
        await settle(d)
    w = World(tmp_path, said("go"), answer("On it."))
    async with running_daemon(paths, w.adapter, scan=lambda: w.handles) as d:
        d.store.create_session(
            session_id="old",
            agent_type="claude",
            origin="created",
            cwd="/w",
            mode=None,
            created_at=1.0,
        )
        d.store.put_artifacts(
            "artifacts.file",
            "old",
            [{"value": str(tmp_path / "out/old.md"), "kind": "file"}],
            at=1.0,
        )
        [old] = d.store.list_artifacts(session_id="old")
        d.store.set_artifact_status(old.id, "dismissed")
        await settle(d)
        write(
            w.path,
            ends(),
            answer(f"Then {tmp_path / 'out/new.md'} and {tmp_path / 'doc/plan.html'}."),
        )
        await settle(d)
        sid = d.store.find_binding("fake", "a-1").session_id
        shown = await call(paths, "artifacts.list", {"sessionId": sid})
        hidden = await call(paths, "artifacts.list", {"sessionId": sid, "status": "hidden"})
        assert [a["value"] for a in shown["artifacts"]] == [str(tmp_path / "doc/plan.html")]
        [h] = hidden["artifacts"]
        assert (h["value"], h["status"], h["how"]) == (
            str(tmp_path / "out/new.md"),
            "hidden",
            f"like dismissed {tmp_path / 'out/old.md'}",
        )
        await call(paths, "artifacts.status", {"id": h["id"], "status": "kept"})
        shown = await call(paths, "artifacts.list", {"sessionId": sid})
        assert {a["value"]: a["status"] for a in shown["artifacts"]} == {
            str(tmp_path / "doc/plan.html"): "found",
            str(tmp_path / "out/new.md"): "kept",
        }
        write(w.path, ends(), answer(f"And {tmp_path / 'out/later.md'}."))
        await settle(d)
        [tied] = [
            a
            for a in (await call(paths, "artifacts.list", {"sessionId": sid}))["artifacts"]
            if a["value"].endswith("later.md")
        ]
        assert tied["status"] == "found"


# -- each artifact's words: a title only from a file's own heading, a context from the text


def test_a_url_s_context_is_its_sentence_without_markdown_noise_or_the_url_and_noise_is_none():
    long = "This one " + "goes on and on " * 15 + "to https://e.com/long and stops."
    messages = claude(
        [
            claude_said(
                "/w",
                {
                    "type": "text",
                    "text": (
                        "Done. **Fixed** the bug; see [the PR](https://github.com/o/r/pull/3) for details.\n"
                        "- Next: `https://e.com/x` too\n\n"
                        "https://e.com/bare\n" + long
                    ),
                },
            )
        ]
    )
    found = {u["value"]: u.get("context") for u in run("url", messages)}
    assert found["https://github.com/o/r/pull/3"] == "Fixed the bug; see the PR for details."
    assert found["https://e.com/x"] is None
    assert found["https://e.com/bare"] is None
    assert len(found["https://e.com/long"]) <= 160
    assert "https://e.com/long" not in found["https://e.com/long"]
    assert "to and stops." in found["https://e.com/long"]
    assert found["https://e.com/long"].startswith("…")
    assert found["https://e.com/long"].endswith("stops.")


def test_a_markdown_file_takes_its_heading_as_title_and_the_sentence_as_context(tmp_path: Path):
    (tmp_path / "plan.md").write_text("intro\n\n## The *release* plan\n\nbody\n# Later\n")
    (tmp_path / "run.py").write_text("# not a heading\nprint(1)\n")
    messages = claude(
        [
            claude_said(
                str(tmp_path),
                {
                    "type": "text",
                    "text": (
                        "I wrote the steps to plan.md for your review. Run it later.\nAlso run.py."
                    ),
                },
            )
        ]
    )
    found = run("file", messages)
    assert [(f.get("title"), f.get("context")) for f in found] == [
        ("The release plan", "I wrote the steps to for your review."),
        (None, None),
    ]


def test_a_mentioned_file_s_context_is_the_sentence_that_names_it(tmp_path: Path):
    (tmp_path / "report.pdf").write_bytes(b"%PDF")
    messages = claude(
        [
            claude_said(
                str(tmp_path),
                {
                    "type": "text",
                    "text": (
                        f"All good. The numbers are in `{tmp_path / 'report.pdf'}`, page 2! Ask me more."
                    ),
                },
            )
        ]
    )
    [f] = run("file", messages)
    assert f["context"] == "The numbers are in, page 2!"
    assert "title" not in f


def test_a_context_skips_a_log_line_and_a_table_row(tmp_path: Path):
    (tmp_path / "out.log").write_text("x")
    messages = claude(
        [
            claude_said(
                str(tmp_path),
                {
                    "type": "text",
                    "text": (
                        "2026-10-25T10:01:02Z INFO fetched https://e.com/a in 20 ms with no error\n"
                        "[10:01:02] GET https://e.com/b returned the page we wanted\n"
                        "| https://e.com/c | the main page of the docs | 200 |\n"
                        f"Then the run wrote its log to {tmp_path / 'out.log'} for you to read."
                    ),
                },
            )
        ]
    )
    urls = {u["value"]: u.get("context") for u in run("url", messages)}
    assert urls == {"https://e.com/a": None, "https://e.com/b": None, "https://e.com/c": None}
    [f] = run("file", messages)
    assert f["context"] == "Then the run wrote its log to for you to read."


# -- Jev judges each file the agent names (#357)


class FakeJev:
    """Jev's answers by file name; records each request's questions."""

    def __init__(self, scores: dict, fail: Exception | None = None) -> None:
        self.scores, self.fail, self.asked = scores, fail, []

    def __call__(self, key: str, body: dict) -> dict:
        assert key == "k" and body["model"] == "jev-latest"
        if self.fail:
            raise self.fail
        questions = body["questions"]
        self.asked.append([q["instructions"] for q in questions.values()])
        return {
            "answers": {
                k: {
                    "type": "noul",
                    "noul": self.scores[q["instructions"].get("file") or q["instructions"]["link"]],
                }
                for k, q in questions.items()
            }
        }


def with_jev(monkeypatch, jev: FakeJev) -> None:
    monkeypatch.setattr(_artifacts, "jev_key", lambda: "k")
    monkeypatch.setattr(_artifacts, "jev_post", jev)


def said_by_agent(cwd, text: str) -> dict:
    return claude_said(str(cwd), {"type": "text", "text": text})


def test_without_a_jev_key_every_placed_file_is_kept_and_the_page_header_says_so(tmp_path):
    (tmp_path / "a.md").write_text("x")
    hage = FakeHage()
    assert [
        f["value"]
        for f in run("file", claude([said_by_agent(tmp_path, "I read a.md.")]), hage=hage)
    ] == [str(tmp_path / "a.md")]
    assert hage.statuses["jev"] == (_artifacts.NO_KEY, "caution")


def test_jev_keeps_a_file_at_the_threshold_or_above_and_the_threshold_is_a_setting(
    tmp_path, monkeypatch
):
    for name in ("report.md", "notes.md", "read.md"):
        (tmp_path / name).write_text("x")
    jev = FakeJev({"report.md": 0.97, "notes.md": 0.7, "read.md": 0.06})
    with_jev(monkeypatch, jev)
    messages = claude(
        [said_by_agent(tmp_path, "I wrote report.md and notes.md after I read read.md.")]
    )
    hage = FakeHage()

    def offered(found):
        return [Path(f["value"]).name for f in found if not f.get("status")]

    assert offered(run("file", messages, hage=hage)) == ["report.md", "notes.md"]
    assert hage.statuses["jev"] == (None, "caution")
    assert offered(run("file", messages, fileJudge=80)) == ["report.md"]


def make(root: Path, *names: str) -> list[Path]:
    paths = [root / name for name in names]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    return paths


def test_files_in_places_that_hold_no_results_are_not_offered_with_or_without_jev(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(_artifacts, "temp_roots", lambda: (str(tmp_path / "tmp"),))
    noise = make(
        home,
        ".claude/CLAUDE.md",
        ".claude.json",
        ".config/tool/state.json",
        ".a5c/runs/r1/output.json",
        ".claude/skills/s/SKILL.md",
    )
    noise += make(
        tmp_path,
        "tmp/report.md",
        "proj/tests/helper.md",
        "proj/test_it.py",
        "proj/it.test.js",
        "proj/ItTest.java",
        "proj/KNOWLEDGE.md",
        "proj/knowledge/kb.index",
        "proj/scripts/run.py",
    )
    wanted = make(home, ".a5c/processes/deploy.js", ".claude/projects/p/memory/note.md")
    wanted += make(
        tmp_path,
        "proj/report.html",
        "proj/it.py",
        "proj/.claude/skills/v/SKILL.md",
        "proj/.claude/skills/v/scripts/guard.py",
        "proj/doc/q.sql",
    )
    messages = claude([said_by_agent(tmp_path, " ".join(str(p) for p in [*noise, *wanted]))])
    assert [Path(f["value"]) for f in run("file", messages)] == wanted
    with_jev(monkeypatch, jev := FakeJev({p.name: 0.9 for p in wanted}))
    assert [Path(f["value"]) for f in run("file", messages)] == wanted
    assert sorted(q["file"] for q in jev.asked[0]) == sorted(str(p) for p in wanted)


# -- the human's marks decide a file like the ones they marked before


def marked(*pairs: tuple[str, str], extractor: str = "artifacts.file") -> list[dict]:
    return [{"extractor": extractor, "value": p, "status": s} for p, s in pairs]


def test_a_file_follows_the_marks_on_the_first_alike_key_that_has_a_vote():
    marks = _artifacts.Marks.of(
        marked(
            ("/p/doc/a.md", "dismissed"),
            ("/p/doc/b.md", "dismissed"),
            ("/p/doc/c.md", "kept"),
            ("/p/doc/d.sql", "kept"),
            ("/f/a.md", "kept"),
            ("/f/b.sql", "kept"),
            ("/q/x/e.md", "kept"),
            ("/q/y/f.md", "kept"),
        )
    )
    assert marks.verdict("/p/doc/x.md") == ("dismissed", "/p/doc/a.md")
    assert marks.verdict("/p/doc/y.sql") == ("kept", "/p/doc/d.sql")
    assert marks.verdict("/f/z.txt") == ("kept", "/f/a.md")
    assert marks.verdict("/q/z/w.md") == ("kept", "/q/x/e.md")
    assert marks.verdict("/q/z/w.txt") is None
    assert marks.verdict("/far/deep/w.md") is None


def test_marks_that_tie_give_no_verdict_and_do_not_fall_to_a_wider_key():
    marks = _artifacts.Marks.of(
        marked(
            ("/p/a.md", "kept"),
            ("/p/b.md", "dismissed"),
            ("/p/sub/c.md", "kept"),
            ("/p/sub/d.md", "kept"),
        )
    )
    assert marks.verdict("/p/e.md") is None
    assert marks.verdict("/p/sub/e.md") == ("kept", "/p/sub/c.md")


def test_a_file_never_votes_on_itself_and_only_the_humans_marks_count():
    marks = _artifacts.Marks.of(
        marked(
            ("/p/a.md", "dismissed"),
            ("/p/b.md", "hidden"),
            ("/p/c.md", "found"),
            ("/p/d.md", "hidden"),
            ("/p/e.md", "found"),
        )
        + marked(("/p/u.md", "kept"), ("/p/v.md", "kept"), extractor="artifacts.url")
    )
    assert marks.verdict("/p/a.md") is None
    assert marks.verdict("/p/x.md") == ("dismissed", "/p/a.md")


def decided(tmp_path, monkeypatch, marks: list[dict], text: str, jev=None) -> tuple:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    if jev:
        with_jev(monkeypatch, jev)
    hage = FakeHage()
    hage.artifacts.rows = marks
    return hage, run("file", claude([said_by_agent(tmp_path, text)]), hage=hage)


def test_a_file_like_dismissed_ones_is_stored_hidden_with_the_reason_and_jev_is_not_asked(
    tmp_path, monkeypatch
):
    make(tmp_path, "scratch/old.md", "scratch/new.md", "elsewhere/other.sql")
    jev = FakeJev({"elsewhere/other.sql": 0.9})
    hage, found = decided(
        tmp_path,
        monkeypatch,
        marked((str(tmp_path / "scratch/old.md"), "dismissed")),
        "See scratch/new.md and elsewhere/other.sql.",
        jev,
    )
    assert {f["value"]: (f.get("status"), f["how"]) for f in found} == {
        str(tmp_path / "scratch/new.md"): (
            "hidden",
            f"like dismissed {tmp_path / 'scratch/old.md'}",
        ),
        str(tmp_path / "elsewhere/other.sql"): (None, "mentioned"),
    }
    assert [q["file"] for q in jev.asked[0]] == ["elsewhere/other.sql"]


def test_a_file_like_kept_ones_is_offered_in_a_place_that_holds_no_results_and_skips_jev(
    tmp_path, monkeypatch
):
    make(tmp_path, "proj/tests/golden.md", "proj/tests/new.md", "proj/tests/rule.sql")
    hage, found = decided(
        tmp_path,
        monkeypatch,
        marked((str(tmp_path / "proj/tests/golden.md"), "kept")),
        "See proj/tests/new.md, proj/tests/rule.sql.",
        FakeJev({}),
    )
    assert [Path(f["value"]).name for f in found] == ["new.md", "rule.sql"]
    assert all("status" not in f for f in found)


def test_a_file_like_dismissed_ones_in_a_place_that_holds_no_results_is_dropped_not_hidden(
    tmp_path, monkeypatch
):
    make(tmp_path, "proj/tests/a.md", "proj/tests/b.md")
    hage, found = decided(
        tmp_path,
        monkeypatch,
        marked((str(tmp_path / "proj/tests/a.md"), "dismissed")),
        "See proj/tests/b.md.",
    )
    assert found == []


def test_a_file_with_no_alike_mark_goes_to_the_places_and_jev_as_before(tmp_path, monkeypatch):
    make(tmp_path, "a/new.md", "b/test_it.py")
    jev = FakeJev({"a/new.md": 0.9})
    hage, found = decided(
        tmp_path,
        monkeypatch,
        marked(("/zz/far/old.md", "kept")),
        "See a/new.md and b/test_it.py.",
        jev,
    )
    assert [Path(f["value"]).name for f in found] == ["new.md"]
    assert [q["file"] for q in jev.asked[0]] == ["a/new.md"]


def test_a_mark_made_between_batches_changes_the_next_verdict(tmp_path, monkeypatch):
    make(tmp_path, "d/a.md", "d/b.md", "d/c.md")
    hage = FakeHage()
    _artifacts.register(hage)
    batch = lambda text: (  # noqa: E731
        lambda finds: (
            hage.messages.handlers["file"](
                Batch("s1", claude([said_by_agent(tmp_path, text)])), finds
            ),
            finds.found,
        )[1]
    )(Finds("artifacts.file"))
    assert [f.get("status") for f in batch("See d/a.md.")] == [None]
    hage.artifacts.rows = marked((str(tmp_path / "d/a.md"), "dismissed"))
    assert [f.get("status") for f in batch("See d/b.md.")] == ["hidden"]
    hage.artifacts.rows = marked((str(tmp_path / "d/a.md"), "kept"))
    assert [f.get("status") for f in batch("See d/c.md.")] == [None]


def test_a_hidden_file_is_no_mark_so_the_finder_does_not_reinforce_itself(tmp_path, monkeypatch):
    make(tmp_path, "d/a.md", "d/b.md", "d/c.md")
    rows = marked((str(tmp_path / "d/a.md"), "dismissed"))
    hage, found = decided(tmp_path, monkeypatch, rows, "See d/b.md.")
    [hidden] = found
    assert hidden["status"] == "hidden"
    rows += marked((hidden["value"], hidden["status"]))
    marks = _artifacts.Marks.of(rows)
    assert marks.verdict(str(tmp_path / "d/c.md")) == ("dismissed", str(tmp_path / "d/a.md"))
    assert marks.verdict(str(tmp_path / "d/b.md")) == ("dismissed", str(tmp_path / "d/a.md"))
    rows[0]["status"] = "kept"
    assert _artifacts.Marks.of(rows).verdict(str(tmp_path / "d/c.md")) == (
        "kept",
        str(tmp_path / "d/a.md"),
    )


def test_the_marks_are_read_once_for_a_batch_that_names_a_file_and_not_for_one_that_names_none(
    tmp_path, monkeypatch
):
    make(tmp_path, "d/a.md")
    hage, _ = decided(tmp_path, monkeypatch, [], "See d/a.md and d/a.md.")
    assert hage.artifacts.asked == [(None, ["kept", "dismissed"])]
    quiet = FakeHage()
    run("file", claude([said_by_agent(tmp_path, "Nothing to name.")]), hage=quiet)
    assert quiet.artifacts.asked == []


def test_each_file_is_judged_once_by_its_path_and_again_later_only_while_it_has_not_passed(
    tmp_path, monkeypatch
):
    (tmp_path / "sql").mkdir()
    (tmp_path / "sql" / "rule.sql").write_text("x")
    (tmp_path / "read.md").write_text("x")
    jev = FakeJev({"rule.sql": 0.9, "sql/rule.sql": 0.9, "read.md": 0.1})
    with_jev(monkeypatch, jev)

    def turn():
        return claude(
            [
                bash("/w", f"cd {tmp_path / 'sql'} && ls"),
                said_by_agent(tmp_path, "See sql/rule.sql, also called rule.sql, and read.md."),
            ]
        )

    run("file", turn(), turn(), turn(), turn(), hage=FakeHage())
    assert [[q["file"] for q in asked] for asked in jev.asked] == [
        ["sql/rule.sql", "read.md"],
        ["read.md"],
        ["read.md"],
    ]


def test_jev_is_told_what_the_session_wrote_and_sees_the_text_around_the_name(
    tmp_path, monkeypatch
):
    (tmp_path / "k").mkdir()
    (tmp_path / "k" / "r.md").write_text("# R")
    jev = FakeJev({"r.md": 0.9, "y": 0.9})
    with_jev(monkeypatch, jev)
    messages = claude(
        [
            bash("/w", f"cd {tmp_path / 'k'}; cat > r.md <<'EOF'\nif a > y: pass\nEOF"),
            said_by_agent("/w", "| Rule | File |\n|---|---|\n| low | r.md |"),
        ]
    )
    hage = FakeHage()
    run("file", messages, hage=hage)
    [[q]] = jev.asked
    assert q["file"] == "r.md" and q["the_session_tool_calls_wrote_it"] is True
    assert "| low | r.md |" in q["text_around_it"]
    assert hage.state["s1:seen"]["made"] == [str(tmp_path / "k" / "r.md")]


def test_a_placed_file_jev_rejects_is_stored_hidden_with_its_score_and_an_unplaced_name_is_not(
    tmp_path, monkeypatch
):
    make(tmp_path, "report.md", "read.md")
    jev = FakeJev({"report.md": 0.97, "read.md": 0.12, "ghost.md": 0.01})
    with_jev(monkeypatch, jev)
    found = run(
        "file",
        claude([said_by_agent(tmp_path, "I wrote report.md, read read.md and ghost.md.")]),
        hage=FakeHage(),
    )
    assert {Path(f["value"]).name: (f.get("status"), f["how"]) for f in found} == {
        "report.md": (None, "mentioned"),
        "read.md": ("hidden", "Jev: 12%, below 50%"),
    }


def test_an_old_judged_entry_without_a_score_still_hides_the_file_it_rejected(
    tmp_path, monkeypatch
):
    [a] = make(tmp_path, "read.md")
    with_jev(monkeypatch, FakeJev({}))
    hage = FakeHage()
    hage.state["s1:seen"] = {"judged": {str(a): [_artifacts.JUDGE_TRIES, False]}}
    [f] = run("file", claude([said_by_agent(tmp_path, "See read.md.")]), hage=hage)
    assert (f["status"], f["how"]) == ("hidden", "Jev: below 50%")


def test_when_jev_cannot_answer_every_file_is_kept_and_asked_again_later(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("x")
    jev = FakeJev({"a.md": 0.1}, fail=OSError("timed out"))
    with_jev(monkeypatch, jev)
    hage = FakeHage()
    messages = claude([said_by_agent(tmp_path, "See a.md now.")])
    assert len(run("file", messages, hage=hage)) == 1
    assert hage.state["s1:seen"]["judged"] == {}
    jev.fail = _artifacts.Refused("403")
    assert len(run("file", messages, hage=hage)) == 1
    assert hage.statuses["jev"] == (_artifacts.REFUSED, "caution")


def test_a_bare_extension_or_a_folder_is_not_a_file_name_but_a_hidden_file_is(
    tmp_path, monkeypatch
):
    (tmp_path / "explainers" / "files").mkdir(parents=True)
    (tmp_path / ".claude.json").write_text("{}")
    jev = FakeJev({".claude.json": 0.9})
    with_jev(monkeypatch, jev)
    messages = claude(
        [
            said_by_agent(
                tmp_path,
                (
                    "Pages are explainers/files/<name>.html, old ones .v1.html and .sql.old; "
                    "settings in .claude.json."
                ),
            )
        ]
    )
    assert [Path(f["value"]).name for f in run("file", messages, hage=FakeHage())] == [
        ".claude.json"
    ]
    assert [[q["file"] for q in asked] for asked in jev.asked] == [[".claude.json"]]


def test_the_model_is_asked_only_for_the_unplaced_names_jev_kept(tmp_path, monkeypatch):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "summary.md").write_text("x")
    jev = FakeJev({"summary.md": 0.9, "ghost.md": 0.1})
    with_jev(monkeypatch, jev)
    model = FakeModel(json.dumps({"paths": {"summary.md": [str(tmp_path / "out" / "summary.md")]}}))
    messages = claude([said_by_agent("/w", "See summary.md; ghost.md was only read.")])
    assert [f["value"] for f in run("file", messages, hage=FakeHage(model))] == [
        str(tmp_path / "out" / "summary.md")
    ]
    [asked] = model.asked
    assert "- summary.md" in asked and "ghost.md" not in asked


def test_doctor_checks_the_jev_key_the_judgment_needs(paths, monkeypatch):
    host = ExtensionHost(paths)
    host.load()
    checks, features = host.doctor_declared()
    [key] = [c for c in checks if c.id == "artifacts.jev-key"]
    assert "JEV_API_KEY" in key.fix.text
    assert key.probe(paths).state == "missing"
    monkeypatch.setenv("JEV_API_KEY", "k")
    assert key.probe(paths).state == "ok"
    assert [f.level for f in features if f.id == "artifacts.jev-key"] == ["optional"]


# -- Jev judges each link the agent names; a link the human gave is kept


def shell_output(call: str, text: str) -> dict:
    return {
        "type": "user",
        "cwd": "/w",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": call, "content": text}],
        },
    }


PR = "https://github.com/acme/w/pull/7"
DOCS = "https://docs.python.org/3/library/re.html"


def test_jev_keeps_the_agent_s_links_at_the_threshold_and_every_link_the_human_gave(monkeypatch):
    jev = FakeJev({PR: 0.95, DOCS: 0.05})
    with_jev(monkeypatch, jev)
    messages = claude(
        [
            claude_user("Look at https://slack.example.com/t/1 first."),
            said_by_agent("/w", f"Opened {PR}. See {DOCS} and https://slack.example.com/t/1."),
        ]
    )
    assert [u["value"] for u in run("url", messages, hage=FakeHage())] == [
        "https://slack.example.com/t/1",
        PR,
        "https://slack.example.com/t/1",
    ]
    assert [[q["link"] for q in asked] for asked in jev.asked] == [[PR, DOCS]]
    assert [u["value"] for u in run("url", messages, urlJudge=99)] == [
        "https://slack.example.com/t/1",
        "https://slack.example.com/t/1",
    ]


def test_a_link_in_skill_text_or_a_subagent_notice_is_judged_not_kept_as_the_human_s(monkeypatch):
    api = "https://api.example.com/incidents"
    jev = FakeJev({api: 0.05, PR: 0.95})
    with_jev(monkeypatch, jev)
    skill = {
        **claude_user(f"Base directory for this skill. Call {api} to list them."),
        "isMeta": True,
    }
    notice = {
        **claude_user(f"<task-notification>The subagent opened {PR}.</task-notification>"),
        "origin": {"kind": "task-notification"},
    }
    messages = claude([skill, notice, said_by_agent("/w", f"I listed {api}. The PR is {PR}.")])
    assert [u["value"] for u in run("url", messages, hage=FakeHage())] == [PR, PR]
    assert [[q["link"] for q in asked] for asked in jev.asked] == [[api, PR]]


def test_a_link_from_a_subagent_or_a_peer_is_judged_and_the_human_s_link_next_to_it_is_kept(
    monkeypatch,
):
    sub, mate, peer = (f"https://{h}.example.com/x" for h in ("sub", "mate", "peer"))
    mine = "https://slack.example.com/t/1"
    jev = FakeJev({sub: 0.05, mate: 0.05, peer: 0.05})
    with_jev(monkeypatch, jev)

    def plain(text):
        return {"type": "user", "cwd": "/w", "message": {"role": "user", "content": text}}

    messages = claude(
        [
            {**claude_user(f"Read {sub} for me."), "isSidechain": True},
            plain(f'<teammate-message teammate_id="a">See {mate}.</teammate-message>'),
            claude_user(f"Look at {mine} first."),
            plain(f"Another Claude session sent a message: see {peer}."),
        ]
    )
    assert [u["value"] for u in run("url", messages, hage=FakeHage())] == [mine]
    assert [[q["link"] for q in asked] for asked in jev.asked] == [[sub, mate, peer]]


def test_a_link_the_human_types_after_a_slash_command_is_given(monkeypatch, tmp_path):
    link = "https://jira.example.com/browse/OPS-1"
    jev = FakeJev({})
    with_jev(monkeypatch, jev)
    typed = {
        "type": "user",
        "cwd": "/w",
        "message": {
            "role": "user",
            "content": (
                f"<command-message>triage</command-message>\n<command-name>/triage</command-name>\n"
                f"<command-args>{link}</command-args>"
            ),
        },
    }
    omp_typed = {
        "type": "custom_message",
        "customType": "skill-prompt",
        "content": "Base directory for this skill. Call https://api.example.com/v1.",
        "details": {"name": "triage", "args": link},
    }
    found = run("url", claude([typed]), hage=FakeHage())
    found += run("url", omp([omp_typed], str(tmp_path)), hage=FakeHage())
    assert [u["value"] for u in found] == [link, link]
    assert jev.asked == []


def test_a_link_in_a_scheduled_prompt_is_judged_unless_the_human_gave_it_in_the_loop_command(
    monkeypatch,
):
    mine, cron = "https://jira.example.com/browse/OPS-1", "https://ci.example.com/job/1"
    jev = FakeJev({cron: 0.05})
    with_jev(monkeypatch, jev)
    loop = {
        "type": "user",
        "cwd": "/w",
        "message": {
            "role": "user",
            "content": (
                f"<command-message>loop</command-message>\n<command-name>/loop</command-name>\n"
                f"<command-args>check {mine}</command-args>"
            ),
        },
    }
    fire = lambda text: {**claude_user(text), "turnOrigin": "scheduled"}  # noqa: E731
    messages = claude([loop, fire(f"check {mine}"), fire(f"check {cron}")])
    assert [u["value"] for u in run("url", messages, hage=FakeHage())] == [mine, mine]
    assert [[q["link"] for q in asked] for asked in jev.asked] == [[cron]]


def test_jev_is_told_when_a_shell_command_of_the_session_printed_the_link(monkeypatch):
    jev = FakeJev({PR: 0.9, DOCS: 0.1})
    with_jev(monkeypatch, jev)
    messages = claude(
        [
            bash("/w", "gh pr create --fill"),
            shell_output("t1", f"{PR}\n"),
            said_by_agent("/w", f"The PR is {PR}; the docs are at {DOCS}."),
        ]
    )
    run("url", messages, hage=FakeHage())
    [[pr, docs]] = jev.asked
    assert pr["a_shell_command_of_the_session_printed_it"] is True
    assert docs["a_shell_command_of_the_session_printed_it"] is False
    assert "The PR is" in pr["text_around_it"]


def test_each_link_is_judged_once_and_again_later_only_while_it_has_not_passed(monkeypatch):
    jev = FakeJev({PR: 0.9, DOCS: 0.1})
    with_jev(monkeypatch, jev)

    def turn():
        return claude([said_by_agent("/w", f"See {PR} and {DOCS}.")])

    hage = FakeHage()
    run("url", turn(), turn(), turn(), turn(), hage=hage)
    assert [[q["link"] for q in asked] for asked in jev.asked] == [[PR, DOCS], [DOCS], [DOCS]]
    hage.handlers["session.forgotten"](type("E", (), {"sessionId": "s1"}))
    assert "s1:links" not in hage.state and "s1:seen" not in hage.state


def test_when_jev_cannot_answer_every_link_is_kept(monkeypatch):
    with_jev(monkeypatch, FakeJev({}, fail=OSError("timed out")))
    messages = claude([said_by_agent("/w", f"See {PR} and {DOCS}.")])
    assert [u["value"] for u in run("url", messages, hage=FakeHage())] == [PR, DOCS]


def test_without_a_jev_key_every_link_is_kept_and_none_is_judged():
    messages = claude([said_by_agent("/w", f"See {PR} and {DOCS}.")])
    hage = FakeHage()
    assert [u["value"] for u in run("url", messages, hage=hage)] == [PR, DOCS]
    assert hage.statuses["jev"] == (_artifacts.NO_KEY, "caution")
