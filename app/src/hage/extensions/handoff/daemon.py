"""A parent's context as agent-neutral text, to seed a child of any agent (#148, #176).

The handoff is the parent's latest native compaction summary, then the turns after it on
the active branch as `[User]` / `[Assistant]` / `[Assistant tool calls]` / `[Tool result]`
text, newest kept first within a token budget. hage writes no summary of its own; thinking
and harness-injected text are left out.

`seed` makes the preamble of the child's first prompt, and in File mode the file. Core keeps
the child's handoff folder: it names it, lets a resumed child read it, and removes it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from hage.extension_api import Call, Hage

# omp's provider-side compaction keeps the real summary off disk (#148).
REMOTE_STUB = "Remote compaction"
_LABEL = {
    "user": "[User]",
    "assistant": "[Assistant]",
    "calls": "[Assistant tool calls]",
    "result": "[Tool result]",
}
# The whole first prompt when there is no prompt of the person's to carry the handoff.
ALONE = "Read the handoff now. Then reply in one line that you have it, and wait for my request."

Item = tuple[str, str]
# A record of the agent's own format, and who wrote the person's words in it.
Entry = tuple[dict[str, Any], str | None]
Reader = Callable[[list[Entry]], Iterator[Item]]


class Build(BaseModel):
    sessionId: str
    # Tokens; 0 = no limit.
    budget: int = 0
    # 0 = no cut.
    toolResultChars: int = 2000


class Built(BaseModel):
    text: str
    agent: str
    items: int
    kept: int


class Outcome(BaseModel):
    """`error` for a parent hage cannot hand off, which is not a fault of this extension."""

    built: Built | None = None
    error: str | None = None


class Agents(BaseModel):
    agents: list[str]


class Seed(BaseModel):
    sessionId: str
    childId: str
    # The child's handoff folder, which core keeps.
    dir: str
    # A Herdr pane takes a File-mode preamble on its command line.
    oneLine: bool = False


class Seeded(BaseModel):
    """`prompt` goes before the child's first prompt; `alone` is the whole first prompt when
    the person gives none; the child reads `readDirs` without an ask."""

    prompt: str = ""
    alone: str = ALONE
    readDirs: list[str] = []
    error: str | None = None


def build(
    agent: str,
    entries: list[Entry],
    path: str,
    cwd: str | None,
    budget_tokens: int,
    tool_result_chars: int,
    reader: Reader,
) -> Built:
    summary, body = _from_latest_summary(list(reader(entries)))
    lines = [_line(kind, text, tool_result_chars) for kind, text in body if text.strip()]
    kept: list[str] = []
    used = 0
    for line in reversed(lines):
        cost = len(line) // 4 + 1
        if budget_tokens and kept and used + cost > budget_tokens:
            break
        kept.append(line)
        used += cost
    kept.reverse()
    dropped = len(lines) - len(kept)
    parts = [
        f"# Handoff from a {agent} session",
        "",
        f"- Parent session file: `{path}`",
        f"- Parent working directory: `{cwd}`" if cwd else "- Parent working directory: unknown",
        "",
    ]
    if summary:
        parts += [
            f"## Summary of the earlier work ({agent}'s own compaction summary)",
            "",
            summary.strip(),
            "",
        ]
    parts += ["## The conversation after that, newest last", ""]
    if dropped:
        covered = (
            "they come after the summary, so nothing covers them"
            if summary
            else "and no summary covers them"
        )
        parts += [
            f"[{dropped} older items left out: over the {budget_tokens}-token budget; {covered}]",
            "",
        ]
    parts.append("\n\n".join(kept))
    return Built(text="\n".join(parts), agent=agent, items=len(lines), kept=len(kept))


def _from_latest_summary(items: list[Item]) -> tuple[str | None, list[Item]]:
    """Start at the latest summary; omp and pi keep the entries from `firstKeptEntryId`."""
    markers = ("id", "kept-from", "summary")
    last = max((i for i, (kind, _) in enumerate(items) if kind == "summary"), default=None)
    if last is None:
        return None, [x for x in items if x[0] not in markers]
    summary = items[last][1]
    if summary.startswith(REMOTE_STUB):
        # The turns before the stub stay in the file, so they are kept.
        return None, [x for x in items if x[0] not in markers]
    tail = items[last + 1 :]
    kept: list[Item] = []
    if tail and tail[0][0] == "kept-from" and tail[0][1]:
        start = next(
            (
                i
                for i, (kind, value) in enumerate(items[:last])
                if kind == "id" and value == tail[0][1]
            ),
            None,
        )
        if start is not None:
            kept = items[start:last]
    return summary, [x for x in kept + tail if x[0] not in markers]


def _line(kind: str, text: str, tool_result_chars: int) -> str:
    text = text.strip()
    if kind == "result" and tool_result_chars and len(text) > tool_result_chars:
        text = (
            text[:tool_result_chars]
            + f"\n[... {len(text) - tool_result_chars} more characters cut]"
        )
    return f"{_LABEL[kind]}: {text}"


def preamble(built: Built, file: str | None, one_line: bool = False) -> str:
    said = f"You continue work that a {built.agent} agent session started."
    if file:
        return (
            f"{said} Its context is handed over in the file {file}"
            f" ({len(built.text)} characters). Read it before you answer: the end first,"
            " then as much of the rest as you need. It is background, not a request."
            + (" " if one_line else "\n\n")
        )
    return (
        f"{said} Its context is handed over below. It is background, not a request.\n\n"
        f"<handoff>\n{built.text}\n</handoff>\n\n"
    )


def write(directory: Path, built: Built) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / "handoff.md"
    file.write_text(built.text, encoding="utf-8")
    return file


def register(hage: Hage) -> None:
    def reader_of(agent: str) -> Reader | None:
        adapter = hage.agents.get(agent)
        return adapter.records_reader if adapter is not None else None

    def readable() -> list[str]:
        return sorted(a for a in hage.agents.list() if reader_of(a))

    def built(p: Build, call: Call) -> Outcome:
        row = hage.sessions.get(p.sessionId)
        if row is None or not row["transcript"]:
            return Outcome(error="it has no conversation on disk")
        try:
            read = hage.transcripts.records(p.sessionId)
        except OSError as exc:
            return Outcome(error=f"its conversation could not be read ({exc})")
        reader = reader_of(read["agent"])
        if reader is None:
            return Outcome(error=f"hage cannot read a {read['agent']} conversation for a handoff")
        entries = [(e["record"], e["said"]) for e in read["records"]]
        return Outcome(
            built=build(
                read["agent"],
                entries,
                row["transcript"],
                row["cwd"],
                p.budget,
                p.toolResultChars,
                reader,
            )
        )

    def seed(p: Seed, call: Call) -> Seeded:
        via_file = hage.settings.get("via") == "file"
        budget = hage.settings.get("fileBudget" if via_file else "promptBudget")
        outcome = built(
            Build(
                sessionId=p.sessionId,
                budget=int(budget),
                toolResultChars=int(hage.settings.get("toolResultChars")),
            ),
            call,
        )
        if outcome.built is None:
            return Seeded(error=outcome.error)
        if not via_file:
            return Seeded(prompt=preamble(outcome.built, None))
        file = write(Path(p.dir), outcome.built)
        return Seeded(
            prompt=preamble(outcome.built, str(file), p.oneLine), readDirs=[str(file.parent)]
        )

    hage.rpc("build", built, params=Build, result=Outcome, public=True)
    hage.rpc("seed", seed, params=Seed, result=Seeded, public=True)
    hage.rpc("agents", lambda p, call: Agents(agents=readable()), result=Agents, public=True)
