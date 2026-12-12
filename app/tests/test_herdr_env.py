"""hage never lends its own Herdr pane to a process it starts (#203)."""

from __future__ import annotations

import os

import pytest

from hage import cli, daemon
from hage.herdr import drop_pane_identity

PANE = {
    "HERDR_ENV": "1",
    "HERDR_PANE_ID": "w2E:p2",
    "HERDR_TAB_ID": "w2E:t2",
    "HERDR_WORKSPACE_ID": "w2E",
}
SOCKET = {
    "HERDR_SOCKET_PATH": "/run/herdr.sock",
    "HERDR_SESSION": "work",
    "HERDR_BIN_PATH": "/opt/homebrew/bin/herdr",
    "HERDR_CONFIG_PATH": "/etc/herdr.toml",
}


def test_the_pane_identity_goes_and_the_way_to_herdr_stays():
    env = {**PANE, **SOCKET, "PATH": "/usr/bin", "HOME": "/Users/me"}

    assert drop_pane_identity(env) == {**SOCKET, "PATH": "/usr/bin", "HOME": "/Users/me"}


def test_outside_herdr_nothing_changes():
    env = {"PATH": "/usr/bin", "HOME": "/Users/me"}

    assert drop_pane_identity(env) == env


@pytest.mark.parametrize("command", ["daemon", "web"])
async def test_the_daemon_and_the_bridge_start_without_their_pane(command, monkeypatch, tmp_path):
    for key, value in {**PANE, **SOCKET}.items():
        monkeypatch.setenv(key, value)
    seen: dict[str, str] = {}

    async def runs(*_: object, **__: object) -> int:
        seen.update(os.environ)
        return 0

    monkeypatch.setattr(daemon, "run", runs)
    monkeypatch.setattr(cli, "_web", runs)

    assert await cli._main(["--home", str(tmp_path), command]) == 0

    assert not set(PANE) & set(seen)
    assert {k: seen[k] for k in SOCKET} == SOCKET
