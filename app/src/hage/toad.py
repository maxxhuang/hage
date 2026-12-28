"""Toad, the full-screen view of a session hage drives, run through `hage acp-proxy`."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from pathlib import Path

from .paths import Paths

PACKAGE = "batrachian-toad@0.6.20"
VERSION = PACKAGE.split("@")[1]
# Toad needs Python 3.14 or later; uv left alone can pick an older one, where the build fails.
PYTHON = f"{sys.version_info.major}.{sys.version_info.minor}"
INSTALL = ("uv", "tool", "install", "--python", PYTHON, f"batrachian-toad=={VERSION}")
# A sitecustomize that fits Toad to hage: its prompt keys, and its busy bar for any view's turn.
PATCH = Path(__file__).parent / "web" / "toad_patch"


def argv() -> list[str] | None:
    """`toad` on PATH, else uvx with the pinned version; absolute, for a shell with another PATH."""
    if found := shutil.which("toad"):
        return [found]
    if uvx := shutil.which("uvx"):
        return [uvx, "--python", PYTHON, "--from", PACKAGE, "toad"]
    return None


# Agent logs kept under Toad's state folder. Toad logs every agent line (a full replay is MBs).
KEPT_LOGS = 20

CONFIG = {
    "sidebar": {"hide": True},
    "ui": {"column": False, "sessions-bar": "never"},
    "diff": {"wrap": "wrap"},
    "tools": {"expand": "never"},
}


# Written by scripts/toad-themes.py.
THEMES = json.loads((Path(__file__).parent / "toad_themes.json").read_text())


def _home(paths: Paths) -> Path:
    return paths.home / "toad"


def config_file(paths: Paths) -> Path:
    return _home(paths) / "config/toad/toad.json"


def theme_colours(paths: Paths) -> dict[str, str]:
    """The colours of the theme set in hage's Toad config (`ui.theme`), else Toad's default.
    Key `k` is the CSS variable `--toad-k` in hage web."""
    try:
        ui = json.loads(config_file(paths).read_text()).get("ui")
        name = ui.get("theme") if isinstance(ui, dict) else None
    except OSError, ValueError, AttributeError:
        name = None
    themes = THEMES["themes"]
    return (
        themes.get(name) if isinstance(name, str) and name in themes else themes[THEMES["default"]]
    )


def xdg(paths: Paths, session_id: str) -> dict[str, str]:
    """hage's own Toad config, so the person's is not changed: the sidebar stays hidden until
    Ctrl+B, the conversation fills the width, not a 100-character column, there is no sessions
    bar (one Toad shows one session, so its one tab says only "New Session"), a diff wraps
    its long lines, and a tool card stays closed until it is clicked, also when it failed.

    Toad keeps its prompt history per project folder in its data folder, and keeps nothing
    else there: a data folder per session gives each conversation its own history."""
    home = _home(paths)
    config = config_file(paths)
    config.parent.mkdir(parents=True, exist_ok=True)
    try:
        kept = json.loads(config.read_text())
    except OSError, ValueError:
        kept = {}
    kept = kept if isinstance(kept, dict) else {}
    # Set from Toad's own settings screen, the rest of the file stays.
    for section, values in CONFIG.items():
        kept[section] = {
            **(kept.get(section) if isinstance(kept.get(section), dict) else {}),
            **values,
        }
    config.write_text(json.dumps(kept))
    logs = home / "state/toad/logs"
    log = logs / f"{session_id}.txt"
    prune_logs(logs, keep=log)
    return {
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_DATA_HOME": str(home / "sessions" / session_id),
        "XDG_STATE_HOME": str(home / "state"),
        "TOAD_LOG": str(log),
    }


def prune_logs(logs: Path, keep: Path) -> None:
    """Toad's default is a new agent log at each start, never removed. With TOAD_LOG, one file
    serves each session and a Toad start for the session replaces it. Concurrent views of a
    session share it (Toad unlinks it at start, then appends by name), so it stays bounded and
    no view loses its writes. This leaves the newest KEPT_LOGS files, `keep` among them, and
    so also removes the files of earlier versions."""
    try:
        found = sorted(
            (f for f in logs.iterdir() if f.is_file() and f != keep),
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return
    for stale in found[KEPT_LOGS - 1 :]:
        stale.unlink(missing_ok=True)


def history_file(paths: Paths, session_id: str, cwd: str) -> Path | None:
    """Toad's prompt history for the session; None when Toad runs with another data folder."""
    data = os.environ.get("XDG_DATA_HOME")
    if not data or Path(data) != paths.home / "toad" / "sessions" / session_id:
        return None
    # Toad's own name for a project folder (`toad.paths.path_to_name`).
    project = str(Path(cwd).resolve()).lstrip("/").replace("/", "-")
    return Path(data) / "toad" / project / "prompt_history.jsonl"


def seed_history(path: Path, prompts: list[tuple[str, float]]) -> None:
    """The session's prompts and the file's own lines, by time. A line Toad wrote for a
    prompt the session also has is not kept two times."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        lines = []
    said = {text for text, _ in prompts}
    entries = [{"input": text, "timestamp": at} for text, at in prompts]
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("input"), str)
            and entry["input"] not in said
        ):
            entries.append(entry)
    entries.sort(key=lambda e: e.get("timestamp") or 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    written = path.with_suffix(".tmp")
    written.write_text("".join(json.dumps(e) + "\n" for e in entries))
    written.replace(path)


def proxy_command(paths: Paths, session_id: str | None, *, full_history: bool = False) -> str:
    # The Toad process may have neither this hage on PATH nor its HAGE_HOME.
    return shlex.join(
        [
            sys.executable,
            "-m",
            "hage",
            "--home",
            str(paths.home),
            "acp-proxy",
            *([session_id] if session_id else []),
            *(["--full-history"] if full_history else []),
        ]
    )


def shell_command(paths: Paths, toad: list[str], session_id: str, cwd: str) -> str:
    """A line for a pane's shell; `env` sets the variables in any shell, fish too."""
    env = {"PYTHONPATH": str(PATCH), **xdg(paths, session_id)}
    variables = [f"{k}={v}" for k, v in env.items()]
    return shlex.join(["env", *variables, *toad, "acp", proxy_command(paths, session_id), cwd])
