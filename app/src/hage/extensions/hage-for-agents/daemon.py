"""hage for agents (#582): the core standing text. Core puts it first in the joined text.

The first line is the session's identity; then one line for each access level that is on
(Talk is the `agent-messages` text); the last line points to `--help`."""

from __future__ import annotations

from typing import Any

from hage.extension_api import Hage, StandingFor, StandingText

ABOUT = (
    "hage runs and tracks the coding-agent sessions on this machine; use its CLI to see and"
    " coordinate them. <s> is a session id or name."
)
UNKNOWN = "Run `hage whoami` to learn your hage session."
LINES = {
    "read": (
        "- See: `hage ls`, `hage read <s>` (new output since your last read),"
        " `hage activity <s>`, `hage pending`, `hage show <ask>`, `hage task ls`,"
        " `hage task show <task>`."
    ),
    "organise": (
        "- Organise (only your own session and its task): `hage name <s> <name>`,"
        ' `hage assign <s> <task>`, `hage task new "<description>"`,'
        ' `hage task rename <task> <name>`, `hage task set <task> --description "<text>"`.'
    ),
    "drive": (
        '- Drive (other sessions only): `hage new --agent <agent>`, `hage prompt <s> "<text>"`,'
        " `hage stop <s>`."
    ),
}
LAST = (
    "`hage whoami` gives your session and access. Use `hage <cmd> --help` for flags; do not"
    " guess. Add `--json` where offered. hage refuses what your access does not allow; do not"
    " try another way."
)


def identity(session_id: str | None, name: str | None, task: str | None) -> str:
    if not session_id:
        return UNKNOWN
    line = f"You are hage session {session_id}"
    if name:
        line += f' "{name}"'
    if task:
        line += f' in task "{task}"'
    return line + "."


def text(session_id: str | None, name: str | None, task: str | None, on: dict[str, bool]) -> str:
    lines = [f"{identity(session_id, name, task)} {ABOUT}"]
    lines += [line for level, line in LINES.items() if on.get(level)]
    lines.append(LAST)
    return "\n".join(lines)


def register(hage: Hage) -> None:
    def standing(p: StandingFor, call: Any) -> StandingText:
        session = p.session
        task_id = session.get("taskId")
        task = hage.tasks.get(task_id) if task_id else None
        return StandingText(
            text=text(
                session.get("id"),
                session.get("name"),
                task and task["name"],
                hage.settings.core("agentAccess"),
            )
        )

    hage.rpc("standing", standing, params=StandingFor, result=StandingText, public=True)
