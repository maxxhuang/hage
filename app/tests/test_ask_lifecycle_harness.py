"""The ask-lifecycle harness keeps its test claude out of the live daemon's view.

Unit checks of the two seams the harness owns: the env and argv of a claude TUI, and the
live-daemon forget step. No agent runs and no socket is opened.
"""

from __future__ import annotations

import os
from pathlib import Path

from ask_lifecycle import CLAUDE_TUI, claude_tui_command, forget_test_rows


def test_a_claude_tui_runs_under_a_scratch_home_linked_to_the_real_keychains(
    tmp_path: Path, monkeypatch
) -> None:
    real = tmp_path / "real-home"
    (real / "Library" / "Keychains").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(real))
    run = tmp_path / "run"
    settings = run / "claude-settings.json"

    argv, env = claude_tui_command(run, settings, "default", "touch s1.txt")

    home = Path(env["HOME"])
    assert home.is_relative_to(run)
    assert home != real
    assert env == {"HOME": str(home)}
    keychains = home / "Library" / "Keychains"
    assert keychains.is_symlink()
    assert os.readlink(keychains) == str(real / "Library" / "Keychains")
    assert argv == [
        *CLAUDE_TUI,
        "--settings",
        str(settings),
        "--permission-mode",
        "default",
        "touch s1.txt",
    ]


class FakeClient:
    """The two calls the forget step makes, answered from a list of rows."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, dict]] = []

    async def call(self, method: str, params: dict | None = None) -> dict:
        self.calls.append((method, params or {}))
        if method == "session.list":
            return {"sessions": self.rows}
        return {}


async def test_the_live_forget_takes_only_omp_and_pi_rows_under_a_run_workdir(
    tmp_path: Path,
) -> None:
    run = tmp_path / "hgat-run"
    rows = [
        {"sessionId": "claude-1", "agent": "claude", "cwd": f"{run}/a"},
        {"sessionId": "omp-1", "agent": "omp", "cwd": f"{run}/a"},
        {"sessionId": "pi-1", "agent": "pi", "cwd": f"{run}/b"},
        {"sessionId": "codex-1", "agent": "codex", "cwd": f"{run}/c"},
        {"sessionId": "omp-outside", "agent": "omp", "cwd": str(tmp_path / "elsewhere")},
    ]
    client = FakeClient(rows)

    forgotten = await forget_test_rows(client, [run])

    assert forgotten == ["omp-1", "pi-1"]
    assert [p["sessionId"] for m, p in client.calls if m == "session.forget"] == [
        "omp-1",
        "pi-1",
    ]
