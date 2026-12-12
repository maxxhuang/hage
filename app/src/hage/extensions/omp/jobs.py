"""An omp session's background jobs, read from its session file and omp's daemon records (#373).

Two kinds, measured on omp 17.4.0, 2026-10-30:

- `bash`: a `bash` call whose result has `details.async.state == "running"` (asked: the call has
  `async: true`; moved: omp's `bash.autoBackground`, off by default). The handle `bg_N` is reused
  in one file, so a start pairs with the next end of its id: an `async-result` message (no status;
  a failure adds "Command exited with code N" or "Command timed out" to the job's text), a `hub`
  `wait`/`jobs` result (`completed`, `failed`), or a `hub` `cancel`. omp's exit kills the job and
  writes only `session_exit`. A `task` job is a subagent, never listed here.
- `process`: a `hub op:"start"` result with `details.daemon`, a named process under omp's daemon
  broker. Later `hub` results and `launch-completion` messages carry the same `id`. The broker
  writes the newest state to `<daemons root>/<scope>/daemons/<name>/meta.json`; with `persist`
  or `detached` the process outlives omp, so that record wins over the session file. The broker,
  not the session, owns the process: a record with a dead pid, or another process under the
  name, ends the job while the session still lives.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from hage.agent_api import Folded, is_alive, job_row, one_line, stamp

_FAILED = re.compile(r"Command exited with code (-?\d+)|Command timed out")
_SECTION = re.compile(r"── Job (\S+) \(")
_ARTIFACT = re.compile(r"\[raw output: artifact://(\d+)\]")
_HUB_STATES = {"completed": "done", "failed": "failed", "cancelled": "stopped"}
_RUNNING = {"starting", "ready", "running", "restarting", "stopping"}
_WANTED = ('"bash"', '"hub"', "async-result", "launch-completion", "session_exit")
_NO_RECORD = "omp's daemon keeps no record of it"


def background_jobs(transcript: str | None, daemons_root: Path) -> list[dict[str, Any]]:
    if not transcript:
        return []
    found: _Jobs = _main.read(transcript)
    artifacts = Path(transcript).with_suffix("")
    rows = []
    for job in found.jobs:
        if job["kind"] == "process":
            rows.append(_process_row(job, daemons_root))
        else:
            rows.append(_bash_row(job, artifacts))
    return rows


class _Jobs:
    def __init__(self) -> None:
        self.calls: dict[str, dict[str, Any]] = {}
        self.jobs: list[dict[str, Any]] = []
        self.open: dict[str, dict[str, Any]] = {}
        self.processes: dict[str, dict[str, Any]] = {}


def _take(record: dict[str, Any], found: _Jobs) -> None:
    at = stamp(record.get("timestamp"))
    kind = record.get("type")
    message = record.get("message") or {}
    if kind == "message" and message.get("role") == "assistant":
        for block in message.get("content") or []:
            if (
                isinstance(block, dict)
                and block.get("type") == "toolCall"
                and block.get("name") in ("bash", "hub")
                and isinstance(block.get("arguments"), dict)
            ):
                found.calls[block.get("id")] = block["arguments"]
    elif kind == "message" and message.get("role") == "toolResult":
        details = message.get("details")
        if not isinstance(details, dict):
            return
        if message.get("toolName") == "bash":
            _take_start(message, details, at, found)
        elif message.get("toolName") == "hub":
            _take_hub(message, details, at, found)
    elif kind == "custom_message" and record.get("customType") == "async-result":
        _take_delivery(record, at, found)
    elif kind == "custom_message" and record.get("customType") == "launch-completion":
        for daemon in (record.get("details") or {}).get("daemons") or []:
            _take_snapshot(daemon, None, found)
    elif kind == "custom" and record.get("customType") == "session_exit":
        for job in found.open.values():
            job["end"] = ("ended", None, at)
        found.open.clear()


def _take_start(
    message: dict[str, Any], details: dict[str, Any], at: float | None, found: _Jobs
) -> None:
    started = details.get("async")
    if not isinstance(started, dict) or started.get("state") != "running":
        return
    if started.get("type") != "bash" or not isinstance(started.get("jobId"), str):
        return
    call_id = message.get("toolCallId")
    raw = found.calls.get(call_id, {})
    command = str(raw.get("command") or "")
    job = {
        "kind": "bash",
        "id": started["jobId"],
        "toolUseId": call_id,
        "label": one_line(str(raw.get("i") or command)),
        "command": command,
        "how": "asked" if raw.get("async") else "moved",
        "startedAt": at,
        "end": None,
    }
    found.jobs.append(job)
    found.open[job["id"]] = job


def _take_hub(
    message: dict[str, Any], details: dict[str, Any], at: float | None, found: _Jobs
) -> None:
    for item in details.get("jobs") or []:
        if not isinstance(item, dict) or item.get("type") != "bash":
            continue
        state = _HUB_STATES.get(item.get("status"))
        if state:
            text = str(item.get("resultText") or "")
            _close(found, item.get("id"), state, text, item.get("durationMs"), at)
    for item in details.get("cancelled") or []:
        if isinstance(item, dict):
            _close(found, item.get("id"), "stopped", "", None, at)
    op = details.get("op")
    daemon = details.get("daemon")
    if op == "start" and isinstance(daemon, dict) and isinstance(daemon.get("id"), str):
        raw = found.calls.get(message.get("toolCallId"), {})
        command = " ".join(
            str(a) for a in [raw.get("application") or "", *(raw.get("args") or [])] if a
        )
        job = {
            "kind": "process",
            "id": str(daemon.get("name") or daemon["id"]),
            "daemonId": daemon["id"],
            "toolUseId": message.get("toolCallId"),
            "label": one_line(str(daemon.get("name") or command)),
            "command": command,
            "how": "asked",
            "startedAt": at,
            "snapshot": daemon,
            "stopped": False,
        }
        found.jobs.append(job)
        found.processes[daemon["id"]] = job
        return
    for snapshot in [daemon, *(details.get("daemons") or [])]:
        _take_snapshot(snapshot, op, found)


def _take_snapshot(snapshot: Any, op: str | None, found: _Jobs) -> None:
    if not isinstance(snapshot, dict):
        return
    job = found.processes.get(snapshot.get("id"))
    if job is None:
        return
    job["snapshot"] = snapshot
    if op == "stop":
        job["stopped"] = True
    elif op in ("start", "restart"):
        job["stopped"] = False


def _take_delivery(record: dict[str, Any], at: float | None, found: _Jobs) -> None:
    items = [j for j in (record.get("details") or {}).get("jobs") or [] if isinstance(j, dict)]
    texts = _sections(str(record.get("content") or ""), [j.get("jobId") for j in items])
    for item in items:
        if item.get("type") != "bash":
            continue
        text = texts.get(item.get("jobId"), "")
        state = "failed" if _FAILED.search(text) else "done"
        _close(found, item.get("jobId"), state, text, item.get("durationMs"), at)


def _sections(content: str, ids: list[Any]) -> dict[Any, str]:
    """Each job's own part of an `async-result` text; one job has the whole text."""
    if len(ids) == 1:
        return {ids[0]: content}
    marks = list(_SECTION.finditer(content))
    return {
        m.group(1): content[m.start() : marks[i + 1].start() if i + 1 < len(marks) else None]
        for i, m in enumerate(marks)
    }


def _close(
    found: _Jobs, job_id: Any, state: str, text: str, duration_ms: Any, at: float | None
) -> None:
    job = found.open.pop(job_id, None) if isinstance(job_id, str) else None
    if job is None:
        return
    code = _FAILED.search(text)
    exit_code = int(code.group(1)) if code and code.group(1) else None
    if state == "done":
        exit_code = 0
    ended_at = at
    if isinstance(duration_ms, (int, float)) and job["startedAt"] is not None:
        ended_at = job["startedAt"] + duration_ms / 1000
    job["end"] = (state, exit_code, ended_at)
    artifact = _ARTIFACT.search(text)
    job["artifact"] = artifact.group(1) if artifact else None


def _bash_row(job: dict[str, Any], artifacts: Path) -> dict[str, Any]:
    state, code, ended_at = job["end"] or ("running", None, None)
    output = None
    if job.get("artifact"):
        output = next(
            (str(p) for p in sorted(artifacts.glob(f"{job['artifact']}.bash*.log"))), None
        )
    return job_row(job, state, code, ended_at, output)


def _process_row(job: dict[str, Any], daemons_root: Path) -> dict[str, Any]:
    snapshot, stopped, note = job["snapshot"], job["stopped"], None
    record, other = _daemon_record(daemons_root, job["id"], job["daemonId"])
    if record is not None:
        snapshot, stopped = record, False
    state, code = _process_state(snapshot, stopped)
    if record is not None and state == "running" and not _alive(snapshot.get("pid")):
        state = "ended"
    if record is None and other:
        state = "ended" if state == "running" else state
    elif record is None and state == "running":
        note = _NO_RECORD
    exited = snapshot.get("exitedAt")
    ended_at = exited / 1000 if isinstance(exited, (int, float)) and state != "running" else None
    row = {
        **job_row(job, state, code, ended_at, _log(record), kind="process"),
        "outlivesSession": record is not None or other,
    }
    if note:
        row["note"] = note
    return row


def _process_state(snapshot: dict[str, Any], stopped: bool) -> tuple[str, int | None]:
    state, code = snapshot.get("state"), snapshot.get("exitCode")
    code = code if isinstance(code, int) else None
    if state in _RUNNING:
        return "running", None
    if state == "failed":
        return "failed", code
    if snapshot.get("exitReason") == "previous broker exited":
        return "ended", code
    if code == 0 and not stopped:
        return "done", 0
    return "stopped", code


def _daemon_record(root: Path, name: str, daemon_id: str) -> tuple[dict[str, Any] | None, bool]:
    """omp's own record of the process, and whether its name now holds another process."""
    other = False
    for meta in [
        *root.glob(f"*/daemons/{_glob_safe(name)}/meta.json"),
        *root.glob(f"global/*/daemons/{_glob_safe(name)}/meta.json"),
    ]:
        try:
            daemon = json.loads(meta.read_text()).get("daemon")
        except OSError, ValueError, AttributeError:
            continue
        if not isinstance(daemon, dict):
            continue
        if daemon.get("id") == daemon_id:
            return {**daemon, "_dir": str(meta.parent)}, False
        other = True
    return None, other


def _log(record: dict[str, Any] | None) -> str | None:
    if record is None:
        return None
    log = Path(record["_dir"]) / "output.log"
    return str(log) if log.exists() else None


def _glob_safe(name: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", name)


def _alive(pid: Any) -> bool:
    """A process with no pid (starting, restarting) counts as alive: the broker owns it."""
    return not isinstance(pid, int) or pid <= 0 or is_alive(pid)


_main = Folded(_Jobs, _take, lambda line: any(word in line for word in _WANTED))
