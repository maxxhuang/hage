"""D8: an extension's top-level command, `hage <name> <argv…>`, with a caller core stamps."""

from __future__ import annotations

import io
import json
import os

import pytest
from conftest import call, running_daemon
from test_extension_daemon import no_builtins  # noqa: F401
from test_extension_load import write_ext

from hage import cli
from hage.cli import RemoteError, _main

GREET = """
import json

from hage.extension_api import CommandCall, CommandResult


def register(hage):
    def cli(p: CommandCall, call):
        if p.argv[:1] == ["fail"]:
            return CommandResult(text="no: " + " ".join(p.argv[1:]), exit=3)
        if p.argv[:1] == ["cat"]:
            if p.stdin is None:
                return CommandResult(stdin=True)
            return CommandResult(text=json.dumps({"stdin": p.stdin}))
        if p.argv[:1] == ["stream"]:
            n = p.cursor or 0
            if n < 2:
                return CommandResult(text=f"<{n}>", cursor=n + 1)
            return CommandResult(text="end")
        return CommandResult(text=json.dumps({"argv": p.argv, "caller": p.caller and
                                              p.caller.model_dump()}))

    hage.rpc("cli", cli, params=CommandCall, result=CommandResult)
"""


def greet(paths, id_="greet", commands=None, **manifest):
    return write_ext(
        paths.home / "extensions",
        id_,
        daemon=GREET,
        api=manifest.pop("api", 14),
        commands=commands or {"greet": "cli"},
        **manifest,
    )


async def test_a_command_gets_its_argv_and_prints_its_text_with_its_exit_code(
    paths, adapter, capsys
):
    greet(paths)
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "greet", "a", "--b", "c d"]) == 0
        out = capsys.readouterr()
        assert json.loads(out.out) == {"argv": ["a", "--b", "c d"], "caller": None}
        assert await _main(["--home", str(paths.home), "greet", "fail", "why"]) == 3
        out = capsys.readouterr()
    assert out.out == "" and out.err == "no: why\n"


async def run(paths, *argv) -> int:
    return await _main(["--home", str(paths.home), *argv])


async def test_the_agents_session_variable_picks_the_caller_of_a_shared_process(
    paths, adapter, capsys, monkeypatch
):
    greet(paths, api=58, access={"commands": {"greet": "read"}})
    async with running_daemon(paths, adapter) as daemon:
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        other = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        daemon.live_pids[made["sessionId"]] = daemon.live_pids[other["sessionId"]] = os.getppid()
        monkeypatch.setenv("FAKE_SESSION_ID", made["agentSessionId"])
        assert await run(paths, "greet") == 0
    assert json.loads(capsys.readouterr().out)["caller"] == {
        "sessionId": made["sessionId"],
        "agent": "fake",
    }


async def test_a_shared_process_with_nothing_to_pick_the_caller_is_an_error(paths, adapter):
    greet(paths)
    async with running_daemon(paths, adapter) as daemon:
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        other = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        daemon.live_pids[made["sessionId"]] = daemon.live_pids[other["sessionId"]] = os.getppid()
        with pytest.raises(RemoteError, match="more than one session"):
            await run(paths, "greet")


async def test_with_no_agent_process_above_the_agents_session_variable_is_the_caller(
    paths, adapter, capsys, monkeypatch
):
    greet(paths, api=58, access={"commands": {"greet": "read"}})
    async with running_daemon(paths, adapter):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        monkeypatch.setenv("FAKE_SESSION_ID", made["agentSessionId"])
        assert await run(paths, "greet") == 0
    assert json.loads(capsys.readouterr().out)["caller"] == {
        "sessionId": made["sessionId"],
        "agent": "fake",
    }


async def test_else_core_walks_up_the_parent_processes_to_an_agent(
    paths, adapter, capsys, monkeypatch
):
    greet(paths, api=58, access={"commands": {"greet": "read"}})
    monkeypatch.setenv("FAKE_SESSION_ID", "not-a-session-hage-knows")
    async with running_daemon(paths, adapter) as daemon:
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        daemon.live_pids[made["sessionId"]] = os.getppid()
        assert await run(paths, "greet") == 0
    assert json.loads(capsys.readouterr().out)["caller"] == {
        "sessionId": made["sessionId"],
        "agent": "fake",
    }


async def test_a_command_method_answers_only_the_command(paths, adapter):
    greet(paths)
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError) as direct:
            await call(
                paths,
                "ext.greet.cli",
                {"argv": [], "caller": {"sessionId": "s-forged", "agent": "fake"}},
            )
    assert "run hage greet" in str(direct.value)


async def test_an_unknown_command_is_still_the_usual_usage_error(paths, adapter, capsys):
    greet(paths)
    async with running_daemon(paths, adapter):
        with pytest.raises(SystemExit) as exc:
            await run(paths, "gret")
    assert exc.value.code == 2 and "invalid choice: 'gret'" in capsys.readouterr().err


async def test_a_command_that_clashes_fails_the_load_with_the_reason(paths, adapter):
    greet(paths)
    greet(paths, "other")  # loads after greet: built-ins first, then by id
    greet(paths, "core", commands={"ls": "cli"})
    greet(paths, "nomethod", commands={"hello": "absent"})
    async with running_daemon(paths, adapter):
        rows = {r["id"]: r for r in (await call(paths, "extensions.list"))["extensions"]}
    assert (rows["other"]["status"], rows["other"]["reason"]) == (
        "failed",
        "command 'greet' is already the command of greet",
    )
    assert rows["core"]["reason"] == "command 'ls' is a core command"
    assert rows["nomethod"]["reason"] == "command 'hello': no method 'absent'"
    assert rows["greet"]["status"] == "loaded" and rows["greet"]["commands"] == {"greet": "cli"}


async def test_hage_extensions_names_the_commands(paths, adapter, capsys):
    greet(paths)
    async with running_daemon(paths, adapter):
        assert await run(paths, "extensions") == 0
    assert "    commands: hage greet" in capsys.readouterr().out.splitlines()


async def test_a_bad_commands_entry_fails_the_manifest(paths, adapter):
    greet(paths, "shouty", commands={"Hello": "cli"})
    write_ext(
        paths.home / "extensions", "pageonly", daemon=None, page=True, commands={"draw": "cli"}
    )
    async with running_daemon(paths, adapter):
        rows = {r["id"]: r for r in (await call(paths, "extensions.list"))["extensions"]}
    assert rows["shouty"]["status"] == "failed" and "lowercase" in rows["shouty"]["reason"]
    assert rows["pageonly"]["reason"] == "commands need a daemon half"


def piped(monkeypatch, data: bytes, *, close: bool = True):
    """stdin as a pipe that holds `data`; its write end stays open unless `close`."""
    r, w = os.pipe()
    os.write(w, data)
    if close:
        os.close(w)
    monkeypatch.setattr("sys.stdin", os.fdopen(r))
    return w


async def test_a_streaming_command_is_called_again_with_its_cursor_until_none(
    paths, adapter, capsys
):
    greet(paths, api=107)
    async with running_daemon(paths, adapter):
        assert await run(paths, "greet", "stream") == 0
        out = capsys.readouterr()
    assert out.out == "<0><1>end\n" and out.err == ""


async def test_a_command_that_asks_for_stdin_gets_what_was_piped(
    paths, adapter, capsys, monkeypatch
):
    greet(paths)
    async with running_daemon(paths, adapter):
        piped(monkeypatch, "from a pipe\nline two ✓\n".encode())
        assert await run(paths, "greet", "cat") == 0
        out = json.loads(capsys.readouterr().out)
    assert out == {"stdin": "from a pipe\nline two ✓\n"}


async def test_a_command_that_does_not_ask_leaves_stdin_unread(paths, adapter, capsys, monkeypatch):
    greet(paths)
    async with running_daemon(paths, adapter):
        piped(monkeypatch, b"keep me")
        assert await run(paths, "greet", "x") == 0
    assert os.read(cli.sys.stdin.fileno(), 100) == b"keep me"


async def test_a_terminal_or_an_open_empty_stdin_is_no_text_and_does_not_hang(
    paths, adapter, capsys, monkeypatch
):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    greet(paths)
    monkeypatch.setattr(cli, "STDIN_WAIT", 0.05)
    async with running_daemon(paths, adapter):
        monkeypatch.setattr("sys.stdin", Terminal("never read"))
        assert await run(paths, "greet", "cat") == 0
        terminal = json.loads(capsys.readouterr().out)
        w = piped(monkeypatch, b"", close=False)
        assert await run(paths, "greet", "cat") == 0
        left_open = json.loads(capsys.readouterr().out)
        os.close(w)
    assert terminal == left_open == {"stdin": ""}


async def test_stdin_that_stays_open_after_its_text_is_an_error_not_a_hang(
    paths, adapter, capsys, monkeypatch
):
    greet(paths)
    monkeypatch.setattr(cli, "STDIN_IDLE", 0.05)
    async with running_daemon(paths, adapter):
        w = piped(monkeypatch, b"half", close=False)
        code = await run(paths, "greet", "cat")
        os.close(w)
        out = capsys.readouterr()
    assert code == 2 and out.out == ""
    assert "stdin stayed open" in out.err
