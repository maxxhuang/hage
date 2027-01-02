"""The help of an extension's command comes from the extension's folder: it starts no daemon, and
a running daemon changes nothing in it (#1261)."""

from __future__ import annotations

import json

import pytest
from conftest import call, running_daemon
from test_extension_commands import greet
from test_extension_load import write_ext

from hage.cli import _main
from hage.client import AUTOSTART_ENV, ping
from hage.extension_api import API_LEVEL

DAEMON_FILES = ("daemon.sock", "daemon.lock", "daemon.log", "hage.db")

HELP_CALLS = [
    (["schedule", "--help"], "usage: hage schedule <verb>"),
    (["schedule", "-h"], "usage: hage schedule <verb>"),
    (["schedule", "help"], "usage: hage schedule <verb>"),
    (["schedule"], "usage: hage schedule <verb>"),
    (["schedule", "add", "--help"], "usage: hage schedule <verb>"),
    (["message", "--help"], "usage: hage message send <to>"),
    (["message", "-h"], "usage: hage message send <to>"),
    (["message", "send", "bob", "--help"], "usage: hage message send <to>"),
    (["assistant", "--help"], "usage: hage assistant queue"),
    (["assistant", "rules", "-h"], "usage: hage assistant rules"),
    (["assistant", "rules", "help"], "usage: hage assistant rules"),
    (["assistant", "acts", "--help"], "usage: hage assistant acts"),
    (["search", "--help"], "usage: hage search <query>"),
    (["search", "billing", "-h"], "usage: hage search <query>"),
]


async def run(paths, *argv) -> int:
    return await _main(["--home", str(paths.home), *argv])


async def no_daemon(paths) -> None:
    assert await ping(paths) is None
    assert [name for name in DAEMON_FILES if (paths.home / name).exists()] == []


@pytest.mark.parametrize(("argv", "first"), HELP_CALLS, ids=[" ".join(a) for a, _ in HELP_CALLS])
async def test_the_help_prints_and_starts_no_daemon(paths, monkeypatch, capsys, argv, first):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    assert await run(paths, *argv) == 0
    assert capsys.readouterr().out.startswith(first)
    await no_daemon(paths)


async def test_with_a_daemon_up_the_help_is_the_extensions_own_text(
    paths, adapter, monkeypatch, capsys
):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    assert await run(paths, "assistant", "rules", "--help") == 0
    without = capsys.readouterr().out
    async with running_daemon(paths, adapter):
        assert await run(paths, "assistant", "rules", "--help") == 0
        with_daemon = capsys.readouterr().out
        own = await call(
            paths, "extensions.command", {"name": "assistant", "argv": ["rules", "help"]}
        )
    assert with_daemon == without == own["text"] + "\n"


async def test_a_command_with_no_help_file_answers_from_its_manifest(
    paths, adapter, monkeypatch, capsys
):
    greet(paths, api=API_LEVEL)
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    assert await run(paths, "greet", "-h") == 0
    assert (
        capsys.readouterr().out
        == "hage greet: a command of the Greet extension: the greet extension\n"
    )
    await no_daemon(paths)
    async with running_daemon(paths, adapter):
        assert await run(paths, "greet") == 0
    assert json.loads(capsys.readouterr().out)["argv"] == []


async def test_the_help_of_an_extension_that_is_off_is_the_usual_usage_error(
    paths, monkeypatch, capsys
):
    paths.settings.write_text(json.dumps({"disabledExtensions": ["scheduler"]}))
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    with pytest.raises(SystemExit) as exc:
        await run(paths, "schedule", "--help")
    assert exc.value.code == 2 and "invalid choice: 'schedule'" in capsys.readouterr().err
    await no_daemon(paths)


async def test_a_local_extension_gives_a_help_file_for_its_command_and_a_verb(
    paths, monkeypatch, capsys
):
    folder = greet(paths, api=API_LEVEL, help={"greet": "greet.txt", "greet loud": "loud.txt"})
    (folder / "greet.txt").write_text("usage: hage greet <name>\n")
    (folder / "loud.txt").write_text("usage: hage greet loud <name>\n")
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    assert await run(paths, "greet") == 0
    assert await run(paths, "greet", "loud", "--help") == 0
    assert await run(paths, "greet", "wave", "--help") == 0
    assert capsys.readouterr().out == (
        "usage: hage greet <name>\nusage: hage greet loud <name>\nusage: hage greet <name>\n"
    )
    await no_daemon(paths)


def test_a_manifest_names_a_help_file_for_its_commands(paths):
    from hage.extension_host import BadManifest, read_manifest

    home = paths.home / "extensions"
    ok = write_ext(home, "greet", api=API_LEVEL, commands={"greet": "cli"}, help={"greet": "h.txt"})
    (ok / "h.txt").write_text("usage\n")
    for name, body, why in (
        ("other", {"help": {"wave": "h.txt"}}, "help is"),
        ("deep", {"help": {"greet a b": "h.txt"}}, "help is"),
        ("gone", {"help": {"greet": "none.txt"}}, "is not there"),
        ("older", {"api": 143, "help": {"greet": "h.txt"}}, "help needs api"),
    ):
        folder = write_ext(home, name, **{"api": API_LEVEL, "commands": {"greet": "cli"}, **body})
        (folder / "h.txt").write_text("usage\n")
        with pytest.raises(BadManifest, match=why):
            read_manifest(folder, "local")
    assert read_manifest(ok, "local").help == {"greet": "h.txt"}


@pytest.mark.parametrize("argv", [["assistant help"], ["asistant"], ["asistant", "queue"]])
async def test_an_unknown_command_word_is_the_usual_usage_error_and_starts_no_daemon(
    paths, monkeypatch, capsys, argv
):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    with pytest.raises(SystemExit) as exc:
        await run(paths, *argv)
    assert exc.value.code == 2 and f"invalid choice: {argv[0]!r}" in capsys.readouterr().err
    await no_daemon(paths)


async def test_with_a_daemon_up_an_unknown_command_word_is_the_usual_usage_error(
    paths, adapter, monkeypatch, capsys
):
    async with running_daemon(paths, adapter):
        with pytest.raises(SystemExit) as exc:
            await run(paths, "asistant")
    assert exc.value.code == 2 and "invalid choice: 'asistant'" in capsys.readouterr().err
