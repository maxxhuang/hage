"""The scheduler's verbs (#714): one method per verb, called by the `hage schedule` command and by
hage web. `Verbs.call` is the one entry point. An agent caller's access level is checked by the
command (extension.json) before a verb runs. A verb checks only what depends on the kind of the
schedule or its target: a command is the human's, a message is Talk, a prompt is Drive."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter, ValidationError

from hage.agent_api import agent_schedule_view, local_zone, span
from hage.extension_api import Call, Hage, TurnEnded

from .command import CAP, HEAD, file_size, read_span, whole_chars
from .doctor import kept_up_status
from .model import When, as_prompt, started_by_schedule, target_of
from .runners import SETTLE_TRIES, Runners
from .store import Store
from .timer import RunRefused, Timer, counted_from, fire_times

PREVIEW_TIMES = 5
# The runs the schedules page draws as a strip, per schedule (the last one is its `lastRun`).
STRIP_RUNS = 10
ACTIVE, PAUSED, DONE = "active", "paused", "done"
LIVE = frozenset({"waiting", "running"})
OVER_CAP = (
    "[the output passed 1 MiB, so the rest is not streamed: `hage schedule run {run}` shows"
    " its first and last {kept} KiB]"
)
# The verbs that only read: they do not say `changed` to the page.
READS = frozenset({"ls", "show", "runs", "run", "follow", "overview", "preview"})
METHODS = (
    "add",
    "ls",
    "show",
    "edit",
    "rename",
    "delete",
    "pause",
    "resume",
    "run-now",
    "runs",
    "run",
    "follow",
    "cancel",
    "ask-cancel",
    "new-kept",
    "on",
    "off",
    "overview",
    "preview",
)
# The sender of an ask to cancel an agent's schedule; its turn's end marks the ask answered.
CANCEL_SENDER = "hage: cancel a schedule"
CANCEL_REFUSED = {
    "busy": "the session is busy: a turn, an ask or a queued prompt runs; ask again when idle",
    "not-driven": "hage does not drive this session, so it is never prompted (ADR 0002)",
}
_WHEN = TypeAdapter(When)
# An agent caller's level for adding a schedule, by its action kind (ADR 0010). A command is
# Never: the human's alone. The kind decides the level, which a manifest cannot say per verb.
ADD_LEVEL = {"message": "talk", "prompt": "drive", "command": "never"}
LABEL = {"read": "Read", "talk": "Talk", "organise": "Organise", "drive": "Drive"}
# The modes that skip every permission ask; an agent may not name one (ADR 0010).
BYPASS_MODES = frozenset({"bypassPermissions", "yolo"})
INTERNAL = Call("daemon", "scheduler")
# The fields of a prompt to a schedule session, and those a kept session has once it is started.
SESSION_FIELDS = ("agent", "model", "effort", "mode", "fork", "end")
STARTED_FIELDS = ("agent", "model", "effort", "mode", "fork")
SESSION_ONLY = (
    "only a prompt to a schedule session has --agent, --model, --effort, --mode, --fork and --end"
)
# An empty value of these is not set: add and edit both store None for it.
NOT_SET_IF_EMPTY = ("agent", "model", "effort", "mode", "sessionName", "forkOf", "fork", "end")


def _unset_if_empty(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: None if k in NOT_SET_IF_EMPTY and v == "" else v for k, v in fields.items()}


class Refused(Exception):
    """A verb the rules do not allow; `text` says why, and is shown to the person."""

    exit = 1

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def _why(e: ValueError) -> str:
    """The reason of a rejected save: each field's message, or the error's own text."""
    if isinstance(e, ValidationError):
        return "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())
    return str(e)


def why_never_promptable(form: dict[str, Any]) -> str | None:
    """Why a session can never take a prompt from a schedule: hage does not drive it and cannot
    resume it. A session live in a terminal may take one later (ADR 0010), so it is not refused."""
    if form.get("resumable") or form.get("live"):
        return None
    return form.get("notResumableReason") or "hage does not drive it and cannot resume it"


def problem_of(
    s: dict[str, Any], recent: list[dict[str, Any]], settles: list[dict[str, Any]] = ()
) -> dict[str, Any] | None:
    """The Needs you problem of a schedule (ADR 0015): a session it uses that hage cannot end, its
    last run that ran failed for its target, or hage paused it after failed runs. An edit, a human
    pause, a resume or a later success clears it: only what happened after the schedule's last
    change counts. A session stays a problem until hage ends it."""
    stuck = next(
        (
            r
            for r in settles
            if r.get("scheduleId") == s["id"] and r.get("tries", 0) >= SETTLE_TRIES
        ),
        None,
    )
    if stuck:
        return {
            "code": "session-not-stopped",
            "text": f"Schedule {s['name']} could not end session {stuck['sessionId']}: "
            f"{stuck['why']}. hage keeps trying.",
            "fingerprint": f"settle:{stuck['sessionId']}",
        }
    paused = s["paused"]
    if s["done"] is not None or (paused and paused["by"]["kind"] == "human"):
        return None
    since = max(s["updatedAt"], s["anchor"])
    if paused and paused["by"]["kind"] == "hage" and paused["reason"].startswith("failed "):
        if paused["at"] > since:
            return {
                "code": "paused-after-failures",
                "text": f"Schedule {s['name']} is paused: {paused['reason']}.",
                "fingerprint": f"paused:{paused['at']}",
            }
    ran = [r for r in recent if r["state"] in ("succeeded", "failed")]
    last = ran[-1] if ran else None
    if last and last["problem"] and last["endedAt"] > since:
        text = (
            f"Schedule {s['name']} is paused: {last['error']}."
            if last["problem"] == "target-gone"
            else f"Schedule {s['name']} did not run: {last['error']}."
        )
        return {"code": last["problem"], "text": text, "fingerprint": last["id"]}
    return None


def _session_of(action: dict[str, Any]) -> str | None:
    return action.get("sessionId") or action.get("to")


def _folder(path: str) -> None:
    if not Path(path).is_dir():
        raise Refused(f"the folder {path} does not exist")


def when_text(when: dict[str, Any]) -> str:
    if when["kind"] == "once":
        at = datetime.fromtimestamp(when["at"], ZoneInfo(when["zone"]))
        return f"once at {at:%Y-%m-%d %H:%M} {when['zone']}"
    if when["kind"] == "interval":
        return f"every {span(when['every'])} {when['zone']}"
    return f"cron {when['cron']} {when['zone']}"


def action_text(a: dict[str, Any]) -> str:
    if a["kind"] == "prompt":
        target = target_of(a)
        if target == "existing":
            return f"prompt {a['sessionId']}"
        if target == "new":
            return f"prompt a new {a['agent']} session in {a['cwd']}"
        return f"prompt the kept {a['agent']} session in {a['cwd']}"
    if a["kind"] == "message":
        return f"message {a['to']}"
    return f"command {a['command']} in {a['cwd']}"


class Verbs:
    def __init__(
        self,
        hage: Hage,
        store: Store,
        timer: Timer,
        runners: Runners,
        changed: Callable[[], None] = lambda: None,
    ) -> None:
        self._hage = hage
        self._store = store
        self._timer = timer
        self._runners = runners
        self._changed = changed
        # The stored rows are made current once, before the first verb reads them.
        self._migrated = False
        # Asks to cancel an agent's schedule, by (session, schedule); in memory, as a restart ends them.
        self._asks: dict[tuple[str, str], dict[str, Any]] = {}
        self._methods: dict[str, Callable[[str | None, dict[str, Any]], Any]] = {
            "add": lambda c, p: self.add(c, p["spec"]),
            "ls": lambda c, p: self.ls(c, p.get("which", ACTIVE)),
            "show": lambda c, p: self.show(c, p["schedule"]),
            "edit": lambda c, p: self.edit(c, p["schedule"], p["changes"]),
            "rename": lambda c, p: self.rename(c, p["schedule"], p["name"]),
            "delete": lambda c, p: self.delete(c, p["schedule"]),
            "pause": lambda c, p: self.pause(c, p["schedule"], p.get("reason")),
            "resume": lambda c, p: self.resume(c, p["schedule"]),
            "run-now": lambda c, p: self.run_now(c, p["schedule"]),
            "runs": lambda c, p: self.runs(c, p["schedule"]),
            "run": lambda c, p: self.run(c, p["run"]),
            "follow": lambda c, p: self.follow(c, p["run"], p.get("cursor")),
            "cancel": lambda c, p: self.cancel(c, p["run"]),
            "ask-cancel": lambda c, p: self.ask_cancel(c, p["session"], p["schedule"]),
            "new-kept": lambda c, p: self.new_kept(c, p["schedule"]),
            "on": lambda c, p: self.switch(c, True),
            "off": lambda c, p: self.switch(c, False),
            "overview": lambda c, p: self.overview(),
            "preview": lambda c, p: self.preview(p["when"]),
        }

    def call(self, method: str, params: dict[str, Any], via: Call) -> Any:
        """One verb. The agent caller's session id is `params["caller"]`, read only from a call
        the scheduler makes on itself (the command, `INTERNAL`); a socket call of a verb is
        refused, so a client cannot name its own caller."""
        if via.via == "cli":
            raise Refused(f"{method} is a verb of hage schedule: run `hage schedule`")
        caller = params.get("caller") if via.via == "daemon" else None
        if not self._migrated:
            self._store.migrate()
            self._migrated = True
        out = self._methods[method](caller, params)
        if method not in READS:
            self._changed()
        return out

    # -- the rules for an agent caller ----------------------------------------------

    def _grant(self, caller: str | None, operation: str, level: str) -> None:
        """The level of one kind of operation, for an agent caller. The switches are read
        through `settings.core`, as the command check reads them."""
        if caller is None:
            return
        if level == "never":
            raise Refused(
                f"hage {operation} is never allowed for agent sessions; only the human runs it"
            )
        if not self._hage.settings.core("agentAccess").get(level):
            name = LABEL[level]
            raise Refused(
                f"hage {operation} is a {name} operation, and {name} is off for agent sessions:"
                f" the human can turn on {name} in hage web Settings → Agent access"
            )

    def _kind_rule(self, caller: str | None, s: dict[str, Any], what: str, command_ok=False):
        """A command schedule is the human's: an agent may not change it, unless `command_ok`."""
        if s["action"]["kind"] == "command" and not command_ok:
            self._grant(caller, f"schedule {what}", "never")

    def _bypass(self, caller: str | None, mode: str | None) -> None:
        if caller is not None and mode in BYPASS_MODES:
            raise Refused(
                f"hage schedule names the bypass mode {mode}: only the human may name one"
            )

    # -- addressing -------------------------------------------------------------------

    def _schedule(self, handle: str) -> dict[str, Any]:
        s = self._store.get(handle) or self._store.find(handle)
        if s is None:
            raise Refused(f"no schedule {handle!r}: `hage schedule ls` lists them")
        return s

    def _run(self, run_id: str) -> dict[str, Any]:
        run = self._store.run(run_id)
        if run is None:
            raise Refused(f"no run {run_id!r}: `hage schedule runs <schedule>` lists them")
        return run

    def _session(self, handle: str) -> dict[str, Any]:
        try:
            return self._hage.sessions.resolve(handle)
        except LookupError as e:
            raise Refused(str(e)) from None

    # -- what a schedule shows ----------------------------------------------------------

    def _view(self, s: dict[str, Any]) -> dict[str, Any]:
        nxt = None if s["done"] else next(fire_times(s, counted_from(s)), None)
        state = DONE if s["done"] else PAUSED if s["paused"] else ACTIVE
        return {**s, "next": nxt, "state": state}

    def _mode(self, agent: str | None, mode: str | None) -> None:
        """The mode must be one the agent has; None is its default."""
        if mode is None:
            return
        adapter = self._hage.agents.get(agent or "")
        if adapter is None:
            raise Refused(f"no agent {agent!r}: `hage agents` lists them")
        modes = tuple(adapter.modes)
        if mode not in modes:
            raise Refused(f"{agent} has no mode {mode!r}; it offers: {', '.join(modes) or 'none'}")

    def _target(self, caller: str | None, kind: str, handle: str, verb: str) -> tuple[str, str]:
        """The session a prompt or a message goes to, and its label. A prompt needs Drive, is not
        the caller's own session, and must be a session that can take a prompt. The verb checks
        the caller's level."""
        form = self._session(handle)
        if kind == "prompt":
            if form["id"] == caller:
                raise Refused(
                    f"hage schedule {verb} of a prompt to your own session is not allowed"
                )
            if why := why_never_promptable(form):
                raise Refused(f"session {form['id']} cannot take a prompt: {why}")
        return form["id"], form.get("name") or form.get("line") or form["id"]

    def _action(self, caller: str | None, a: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        """The stored action, with its session handles resolved, and the target's label."""
        a = as_prompt(a)
        kind = a["kind"]
        if kind == "prompt" and target_of(a) == "existing":
            if any(a.get(k) is not None for k in ("model", "effort", "mode", "forkOf")):
                raise Refused(SESSION_ONLY)
            sid, label = self._target(caller, "prompt", a["session"], "add")
            return {"kind": kind, "target": "existing", "sessionId": sid, "text": a["text"]}, label
        if kind == "prompt":
            mode = a.get("mode")
            self._bypass(caller, mode)
            if not a.get("agent") or not a.get("cwd"):
                raise Refused("a prompt to a new or kept session needs an agent and a folder")
            _folder(a["cwd"])
            self._mode(a["agent"], mode)
            fork = self._session(a["forkOf"])["id"] if a.get("forkOf") else None
            keep = ("agent", "cwd", "model", "effort", "sessionName")
            return {
                "kind": kind,
                "target": a["target"],
                "text": a["text"],
                "mode": mode,
                **{k: a.get(k) for k in keep},
                "forkOf": fork,
                "end": a.get("end") or "forget",
            }, None
        if kind == "message":
            sid, label = self._target(caller, kind, a["to"], "add")
            return {"kind": kind, "to": sid, "text": a["text"]}, label
        _folder(a["cwd"])
        return {
            "kind": "command",
            "command": a["command"],
            "cwd": a["cwd"],
            "env": a.get("env") or {},
        }, None

    # -- the verbs -------------------------------------------------------------------------

    def add(self, caller: str | None, spec: dict[str, Any]) -> dict[str, Any]:
        """`spec`: `when`, `action` (handles, not ids), and optional `name`, `missed`,
        `timeout`. An agent caller's schedule is owned by its session."""
        spec = {**spec, "action": _unset_if_empty(as_prompt(spec["action"]))}
        kind = spec["action"]["kind"]
        if caller is not None:
            if started_by_schedule(self._hage.sessions.get(caller), self._hage.id):
                raise Refused("a session a schedule spawned cannot make schedules")
            self._grant(caller, "schedule add", ADD_LEVEL[kind])
        action, label = self._action(caller, spec["action"])
        fields: dict[str, Any] = {"when": spec["when"], "action": action}
        fields.update(
            {k: spec[k] for k in ("name", "missed", "timeout") if spec.get(k) is not None}
        )
        made_by: dict[str, Any] = {"kind": "human"}
        if caller is not None:
            made_by = {"kind": "session", "id": caller}
        if spec.get("owner") is not None:
            fields["owner"] = self._owner(caller, spec["owner"])
        elif caller is not None:
            fields["owner"] = {"kind": "session", "id": caller}
        try:
            s = self._store.add(fields, made_by=made_by, label=label)
        except ValueError as e:
            raise Refused(_why(e)) from None
        self._timer.poke()
        return self._view(s)

    def ls(self, caller: str | None, which: str = ACTIVE) -> list[dict[str, Any]]:
        done = {ACTIVE: False, DONE: True}.get(which)
        return [self._view(s) for s in self._store.list(done=done)]

    def show(self, caller: str | None, handle: str) -> dict[str, Any]:
        s = self._schedule(handle)
        runs = self._store.recent(s["id"], STRIP_RUNS)
        return {
            **self._view(s),
            "lastRun": runs[-1] if runs else None,
            "problem": problem_of(s, runs, self._store.settles()),
        }

    def edit(self, caller: str | None, handle: str, changes: dict[str, Any]) -> dict[str, Any]:
        """`changes`: any of `name`, `when` (a part of one, merged), `missed`, `timeout`, and
        for the action `text`, `command`, `cwd`, or for a prompt to a schedule session `agent`,
        `model`, `effort`, `mode`, `fork` (a session; empty for a blank one) and `end`."""
        s = self._schedule(handle)
        self._kind_rule(caller, s, "edit")
        changes = _unset_if_empty(changes)
        fields: dict[str, Any] = {
            k: changes[k] for k in ("name", "missed", "timeout") if k in changes
        }
        if "when" in changes:
            new, old = changes["when"], s["when"]
            same = "kind" not in new or new["kind"] == old["kind"]
            fields["when"] = {**old, **new} if same else {"zone": old["zone"], **new}
        if "owner" in changes:
            if caller is not None:
                raise Refused("only the human changes an owner: run it in your own terminal")
            fields["owner"] = self._owner(caller, changes["owner"])
        if any(k in changes for k in ("text", "command", "cwd", "session", *SESSION_FIELDS)):
            fields["action"] = self._edited(caller, s["action"], changes)
        try:
            out = self._store.update(s["id"], fields)
        except ValueError as e:
            raise Refused(_why(e)) from None
        if "action" in fields and _session_of(fields["action"]) != _session_of(s["action"]):
            out = self._store.bookkeep(s["id"], failedInRow=0)
        return self._view(out)

    def _owner(self, caller: str | None, owner: dict[str, Any]) -> dict[str, Any]:
        """The owner a caller may set (#169): the human any global, task or session; an agent
        only its own session."""
        kind, handle = owner["kind"], owner.get("id")
        if caller is not None:
            if kind != "session" or self._session(handle)["id"] != caller:
                raise Refused(
                    "only the human sets another owner: a schedule you make is owned by your session"
                )
            return {"kind": "session", "id": caller}
        if kind == "global":
            return {"kind": "global"}
        if kind == "task":
            task = self._hage.tasks.get(handle)
            if task is None:
                raise Refused(f"no task {handle!r}: `hage task ls` lists them")
            return {"kind": "task", "id": task["taskId"]}
        return {"kind": "session", "id": self._session(handle)["id"]}

    def _edited(self, caller: str | None, action: dict[str, Any], changes: dict[str, Any]):
        out = dict(action)
        if "text" in changes:
            if action["kind"] == "command":
                raise Refused("a command has --command and --cwd, not --text")
            out["text"] = changes["text"]
        if "session" in changes:
            if action["kind"] not in ("prompt", "message"):
                raise Refused("only a prompt or a message has --session")
            if target_of(action) in ("new", "kept"):
                raise Refused(
                    "only a prompt or a message has --session: a new or kept session keeps its"
                    " own agent and folder"
                )
            key = "sessionId" if action["kind"] == "prompt" else "to"
            if changes["session"] != action[key]:
                if action["kind"] == "prompt":
                    self._grant(caller, "schedule edit", "drive")
                out[key] = self._target(caller, action["kind"], changes["session"], "edit")[0]
        if "command" in changes or "cwd" in changes:
            if action["kind"] != "command":
                raise Refused("only a command has --command and --cwd")
            out["command"] = changes.get("command", action["command"])
            if "cwd" in changes:
                _folder(changes["cwd"])
                out["cwd"] = changes["cwd"]
        set_fields = {k for k in SESSION_FIELDS if changes.get(k) is not None}
        if target_of(action) not in ("new", "kept"):
            if set_fields:
                raise Refused(SESSION_ONLY)
        elif any(k in changes for k in SESSION_FIELDS):
            started = target_of(action) == "kept" and action.get("sessionId")
            if started and any(k in changes for k in STARTED_FIELDS):
                raise Refused(
                    "the kept session is started: its agent, model, effort, mode and fork are set"
                )
            if "mode" in changes:
                self._bypass(caller, changes["mode"])
            for key in ("agent", "model", "effort", "mode"):
                if key in changes:
                    out[key] = changes[key]
            if "end" in changes:
                out["end"] = changes["end"] or "forget"
            self._mode(out["agent"], out["mode"])
            if "fork" in changes:
                out["forkOf"] = self._session(changes["fork"])["id"] if changes["fork"] else None
        return out

    def rename(self, caller: str | None, handle: str, name: str) -> dict[str, Any]:
        s = self._schedule(handle)
        self._kind_rule(caller, s, "rename")
        try:
            return self._view(self._store.rename(s["id"], name))
        except ValueError as e:
            raise Refused(_why(e)) from None

    def delete(self, caller: str | None, handle: str) -> str:
        """Cancels each run in progress by its own rule, then deletes the schedule and its
        runs. The text says what each cancel left."""
        s = self._schedule(handle)
        self._kind_rule(caller, s, "delete")
        said = [
            self._runners.cancel(run["id"])
            for run in self._store.runs(s["id"])
            if run["state"] in ("running", "waiting")
        ]
        self._runners.retired(s)
        self._store.delete(s["id"])
        self._timer.poke()
        return " ".join([f"Deleted schedule {s['name']}.", *said])

    def pause(self, caller: str | None, handle: str, reason: str | None = None) -> dict[str, Any]:
        s = self._schedule(handle)
        by = {"kind": "human"} if caller is None else {"kind": "session", "id": caller}
        text = reason or ("paused by the human" if caller is None else "paused by an agent")
        out = self._store.pause(s["id"], text, by=by)
        self._timer.poke()
        return self._view(out)

    def new_kept(self, caller: str | None, handle: str) -> dict[str, Any]:
        """Forget which kept session a schedule has, so its next run starts a new one (the
        Needs you problem's action). The edit time clears the problem of the run that failed."""
        s = self._schedule(handle)
        self._kind_rule(caller, s, "start a new kept session")
        action = s["action"]
        if action["kind"] != "prompt" or target_of(action) != "kept" or not action.get("sessionId"):
            raise Refused(f"schedule {s['name']} has no started kept session to replace")
        return self._view(self._store.update(s["id"], {"action": {**action, "sessionId": None}}))

    def resume(self, caller: str | None, handle: str) -> dict[str, Any]:
        s = self._schedule(handle)
        self._kind_rule(caller, s, "resume")
        out = self._store.resume(s["id"])
        self._timer.poke()
        return self._view(out)

    def run_now(self, caller: str | None, handle: str) -> dict[str, Any]:
        s = self._schedule(handle)
        self._kind_rule(caller, s, "run now")
        try:
            return self._timer.run_now(s["id"])
        except RunRefused as e:
            raise Refused(f"schedule {s['name']} is not run now: {e}") from None

    def runs(self, caller: str | None, handle: str) -> list[dict[str, Any]]:
        return self._store.runs(self._schedule(handle)["id"])

    def run(self, caller: str | None, run_id: str) -> dict[str, Any]:
        """The run, and its command output when it has one, as far as it has got."""
        run = self._run(run_id)
        return {**run, "output": self._output(run)}

    def follow(
        self, caller: str | None, run_id: str, cursor: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """One step of `run --follow` (#738): the output the run wrote after the cursor's offset,
        and whether the run has ended. The command calls it again with the returned cursor until
        `done`. Output past the cap is not streamed: the file is rewritten then (`Output`)."""
        run = self._run(run_id)
        ended = run["state"] not in LIVE
        cur = {"offset": 0, "over": False, **(cursor or {})}
        text = ""
        if run.get("outputPath"):
            text, cur = self._stream(run_id, run["outputPath"], cur, final=ended)
        return {"run": run, "text": text, "cursor": None if ended else cur, "done": ended}

    def _stream(
        self, run_id: str, path: str, cur: dict[str, Any], *, final: bool
    ) -> tuple[str, dict[str, Any]]:
        if cur["over"]:
            return "", cur
        total = self._written(run_id)
        if total is None:
            return "", cur
        if over := _past_cap(run_id, cur, total):
            return over
        data = read_span(path, cur["offset"], total)
        after = self._written(run_id)
        if after is None:
            return "", cur
        if over := _past_cap(run_id, cur, after):
            return over
        if not final:
            data = data[: whole_chars(data)]
        return data.decode(errors="replace"), {**cur, "offset": cur["offset"] + len(data)}

    def _written(self, run_id: str) -> int | None:
        """The bytes the command run wrote: live, from the runner; ended, its stored count. None
        while it is ending (the runner has let go, the store does not yet say so)."""
        live = self._runners.written(run_id)
        if live is not None:
            return live
        run = self._store.run(run_id)
        if run is None or run["state"] in LIVE:
            return None
        if run.get("outputBytes") is not None:
            return run["outputBytes"]
        return file_size(run.get("outputPath"))

    def _output(self, run: dict[str, Any]) -> str | None:
        path = run.get("outputPath")
        if not path:
            return None
        try:
            return Path(path).read_text(errors="replace")
        except OSError:
            return None

    def cancel(self, caller: str | None, run_id: str) -> str:
        run = self._run(run_id)
        s = self._store.get(run["scheduleId"])
        if s is not None:
            self._kind_rule(caller, s, "cancel")
        return self._runners.cancel(run_id)

    def ask_cancel(self, caller: str | None, handle: str, schedule: str) -> dict[str, Any]:
        """Ask the agent of a session to cancel one of its own schedules (#767): a prompt to a
        session hage drives, live and idle, that makes the agent call its own cancel tool. The
        schedule ends when the agent's record shows the cancel, not here."""
        sess = self._session(handle)
        if caller is not None:
            self._grant(caller, "schedule ask-cancel", "drive")
            if sess["id"] == caller:
                raise Refused("hage schedule ask-cancel of your own session is not allowed")
        if not sess.get("live"):
            raise Refused(f"session {sess['id']} is not live: resume it, then ask again")
        adapter = self._hage.agents.get(sess.get("agent") or "")
        row = self._open_schedule(sess, adapter, schedule)
        make = getattr(adapter, "cancel_schedule_prompt", None)
        text = make(row) if make else None
        if not text:
            raise Refused(f"{sess.get('agent')} cannot cancel this schedule from hage")
        res = self._hage.sessions.prompt(
            sess["id"],
            text,
            sender=CANCEL_SENDER,
            hop=0,
            ifIdle=True,
            wake=False,
            channel=False,
        )
        if not res.get("requestId"):
            why = res.get("refused")
            raise Refused(CANCEL_REFUSED.get(why, f"the session did not take the request: {why}"))
        mark = {
            "sessionId": sess["id"],
            "scheduleId": row["id"],
            "asked": time.time(),
            "answered": False,
        }
        self._asks[(sess["id"], row["id"])] = mark
        return dict(mark)

    def _open_schedules(self, sess: dict[str, Any], adapter: Any) -> list[dict[str, Any]]:
        """The session's agent schedules that are not ended, in the state core's reader gives."""
        read = getattr(adapter, "schedules", None)
        rows = (
            read(sess.get("transcript"), sess.get("agentSessionId"), sess.get("cwd"))
            if read
            else None
        )
        states = agent_schedule_view(
            rows or [],
            alive=bool(sess.get("live")),
            now=time.time(),
            process_started=sess.get("processStartedAt"),
        )
        return [r for r in states if r["state"] != "ended"]

    def _open_schedule(self, sess: dict[str, Any], adapter: Any, schedule: str) -> dict[str, Any]:
        open_ = self._open_schedules(sess, adapter)
        for r in open_:
            if r["id"] == schedule:
                return r
        names = ", ".join(f"{r['id']} ({r['source']})" for r in open_) or "none"
        raise Refused(f"no open agent schedule {schedule} in session {sess['id']}; open: {names}")

    def turn_ended(self, e: TurnEnded) -> None:
        """An ask's turn ended: the ask is answered, and the schedule shows what the reader sees."""
        if e.sender != CANCEL_SENDER:
            return
        waiting = [
            m for m in self._asks.values() if m["sessionId"] == e.sessionId and not m["answered"]
        ]
        if waiting:
            max(waiting, key=lambda m: m["asked"])["answered"] = True

    def asks(self) -> list[dict[str, Any]]:
        """The asks to cancel an agent schedule that is still open (`answered`: the turn of the
        ask has ended). An ask whose schedule has ended is dropped (#767)."""
        for key, mark in list(self._asks.items()):
            if not self._still_open(mark):
                del self._asks[key]
        return [dict(m) for m in self._asks.values()]

    def _still_open(self, mark: dict[str, Any]) -> bool:
        sess = self._hage.sessions.get(mark["sessionId"])
        if sess is None:
            return False
        adapter = self._hage.agents.get(sess.get("agent") or "")
        return any(r["id"] == mark["scheduleId"] for r in self._open_schedules(sess, adapter))

    def switch(self, caller: str | None, on: bool) -> dict[str, Any]:
        value = self._store.switch(on)
        self._timer.poke()
        return value

    # -- the schedules page -------------------------------------------------------------

    def overview(self) -> dict[str, Any]:
        """Every schedule with its last run and words, the switch, the caps and the daemon's
        keep-up rule: what the page shows. The running count is the runs in progress, the set
        that the run cap (`maxRuns`) counts."""
        schedules = []
        settles = self._store.settles()
        for s in self._store.list():
            runs = self._store.recent(s["id"], STRIP_RUNS)
            schedules.append(
                {
                    **self._view(s),
                    "lastRun": runs[-1] if runs else None,
                    "recentRuns": runs,
                    "problem": problem_of(s, runs, settles),
                    "whenWords": when_text(s["when"]),
                    "actionWords": action_text(s["action"]),
                }
            )
        return {
            "schedules": schedules,
            "agents": self._agents(),
            "agentAsks": self.asks(),
            "switch": self._store.schedules_on(),
            "caps": {
                "runs": {
                    "running": len(self._store.running()),
                    "max": self._hage.settings.get("maxRuns"),
                },
                "spawned": {
                    "live": self._runners.spawned_live(),
                    "max": self._hage.settings.get("maxSpawned"),
                },
            },
            "keptUp": kept_up_status(self._hage),
            "now": time.time(),
            "zone": local_zone(),
        }

    def _agents(self) -> dict[str, dict[str, Any]]:
        """Each agent's modes, its default first: the page's mode list."""
        out = {}
        for name in self._hage.agents.list():
            adapter = self._hage.agents.get(name)
            default = getattr(adapter, "default_mode", None)
            modes = list(adapter.modes)
            if default in modes:
                modes.remove(default)
                modes.insert(0, default)
            out[name] = {"modes": modes, "default": default}
        return out

    def preview(self, when: dict[str, Any]) -> dict[str, Any]:
        """The words and the next fire times of a `when`, as a schedule with this moment as its
        anchor would fire. Nothing is saved."""
        now = time.time()
        try:
            checked = _WHEN.validate_python(when).model_dump(mode="json")
        except ValueError as e:
            raise Refused(_why(e)) from None
        probe = {"when": checked, "anchor": now, "lastFireTime": None}
        return {
            "words": when_text(checked),
            "times": list(islice(fire_times(probe, now), PREVIEW_TIMES)),
            "error": None,
        }


def _over(run_id: str) -> str:
    return OVER_CAP.format(run=run_id, kept=HEAD // 1024)


def _past_cap(run_id: str, cur: dict[str, Any], size: int) -> tuple[str, dict[str, Any]] | None:
    """The text and cursor of a run whose output passed the cap, or None while it fits."""
    if size <= CAP:
        return None
    return _over(run_id), {**cur, "over": True}
