"""A command that refuses its own arguments says so without a daemon: it starts none, and a
`hage daemon stop` mark stays (#1274, #1281)."""

from __future__ import annotations

import pytest
from test_extension_help import no_daemon

from hage import control, update
from hage.cli import _main
from hage.client import AUTOSTART_ENV
from hage.install import InstallChannel

REFUSALS = [
    (["assign", "s1"], "hage: name a task, or pass --none to unassign"),
    (
        ["activity", "s1", "--all", "--limit", "3"],
        "hage: --all prints every entry; it does not go with --limit or --before",
    ),
    (["extensions", "on"], "hage extensions on: name an extension"),
    (["describe", "s1", "a", "b"], "hage describe: give [SESSION] TEXT"),
    (["name", "--self", "n", "s1"], "hage name: --self names your own session; give no SESSION"),
    (["name", "s1", "n", "--clear"], "hage name: give a name, --clear, --release OLD or --suggest"),
    (["inventory", "--limit", "0"], "hage inventory: offset must be nonnegative"),
    (["artifacts", "keep", "x"], "hage artifacts keep: x: not an artifact id"),
    (["discover", "--since", "soon"], "hage: --since wants a duration like 24h or 7d"),
    (["config", "s1", "--set", "model"], "hage: --set expects KEY=VALUE"),
]


async def refused(paths, capsys, argv: list[str]) -> str:
    """What the command prints as its refusal; it exits 1 or 2."""
    try:
        code = await _main(["--home", str(paths.home), *argv])
    except SystemExit as exc:
        code = exc.code
    captured = capsys.readouterr()
    text = code if isinstance(code, str) else captured.err
    assert code not in (0, None), text
    return text


@pytest.mark.parametrize(("argv", "says"), REFUSALS, ids=[" ".join(a) for a, _ in REFUSALS])
async def test_a_refused_command_starts_no_daemon(paths, monkeypatch, capsys, argv, says):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    assert says in await refused(paths, capsys, argv)
    await no_daemon(paths)


@pytest.mark.parametrize(("argv", "says"), REFUSALS[:2], ids=[" ".join(a) for a, _ in REFUSALS[:2]])
async def test_a_refusal_after_a_daemon_stop_is_the_refusal(paths, monkeypatch, capsys, argv, says):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    control.mark_stopped(paths, None)
    assert says in await refused(paths, capsys, argv)
    assert paths.stopped_marker.exists()


@pytest.mark.parametrize("problem", ["unmanaged", "no uv"])
async def test_a_refused_update_starts_no_daemon(paths, monkeypatch, capsys, problem):
    monkeypatch.setenv(AUTOSTART_ENV, "1")
    if problem == "unmanaged":
        monkeypatch.setattr(update, "install_channel", lambda: InstallChannel("unmanaged", "0"))
    else:
        monkeypatch.setattr(update, "install_channel", lambda: InstallChannel("release", "0"))
        monkeypatch.setattr(update.upgrade, "check_uv", no_uv)
    monkeypatch.setattr(update, "stranded", lambda paths: _false())
    assert (await refused(paths, capsys, ["update"])).startswith("hage update: ")
    await no_daemon(paths)


def no_uv() -> None:
    raise update.InstallError("uv is not on PATH")


async def _false() -> bool:
    return False
