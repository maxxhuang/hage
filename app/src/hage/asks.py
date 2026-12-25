"""Every open Ask: its row and whoever waits on it, together.

An Ask is held open through one of two routes: an ACP gate in a session hage drives, or an
agent's approval hook. Each open one has a row in the store and, while hage can still
answer it, a waiter. Every way an Ask ends goes through here, so the row and the waiter
never disagree: no Ask outlives its turn or its process, and nothing here answers on its
own.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from . import discovery, jsonrpc
from .adapters.base import AgentAdapter, Ending, HookCall, HookPart, OperationUnavailable
from .extension_api import SENDER_FOR_HUMAN
from .ids import new_ask_id
from .store import (
    AmbiguousAskPrefix,
    AskAlreadyResolved,
    AskRow,
    Store,
    UnknownAsk,
    UnknownSession,
)

log = logging.getLogger(__name__)

# How often an agent's dialog log is read (#175): well inside T.
DIALOG_POLL = 0.25
DIALOG_CALLS_KEPT = 32
# Per session and match key: ids of calls the agent made that no ask has claimed yet.
CALL_IDS_KEPT = 16
EARLY_ENDS_KEPT = 256


class NoSuchOption(Exception):
    """The agent did not offer an option of that kind. Substituting the nearest one
    would answer something the human never chose."""


class StandingGrantTooWide(Exception):
    """The agent offers the option, but stores the grant far wider than the ask the
    human read. Carrying that answer through would collect consent for calls nobody
    has seen yet."""


@dataclass
class _Waiter:
    future: asyncio.Future[str | None]
    session_id: str
    route: Literal["gate", "hook"]
    tell: Callable[[dict[str, Any]], None] | None


def policy_refusal(row: Any, policy: dict[str, Any], own_terminal: bool) -> str:
    agent = row.agent_type
    said = f"{agent}'s policy {policy.get('policy') or '(unknown)'} ({policy.get('source')})"
    if policy.get("gate") == "gating" and not own_terminal:
        return f"{said} blocks the call in headless mode: hage can only deny it"
    if policy.get("gate") == "gating":
        return (
            f"{said} makes a hage allow only open {agent}'s own dialog: answer it in"
            f" {agent}'s terminal, or hage deny"
        )
    return (
        f"{said} is not known, so a hage allow may not run the call: hage deny, or"
        f" hage handback to let {agent} decide"
    )


def _clocked(own_terminal: bool, tool_call: dict[str, Any]) -> bool:
    """A Deadline only where no decision lets the agent's policy decide. An agy that hage
    starts runs a call on no decision (#174), so hage holds its ask until someone answers;
    under a gating policy (no `--dangerously-skip-permissions`) agy soft-denies it instead."""
    gate = (tool_call.get("agentPolicy") or {}).get("gate")
    return own_terminal or gate == "gating"


def _observed(ask: AskRow) -> bool:
    """Pending with no hook to answer through: the agent's own record ends it."""
    return not ask.options or ask.handed_back_at is not None


def _overrules(ask: AskRow, ending: Ending) -> bool:
    """Whether the agent's own end of a call shows it took another decision than hage's."""
    if ending.ended_by == "hage" or ending.result == "unknown":
        return False
    if ask.chosen_kind == "answer":
        return ending.result == "not-run" or (
            ending.answers is not None and ending.answers != ask.answers
        )
    allowed = ask.chosen_kind in ("allow_once", "allow_always")
    return allowed != (ending.result == "ran")


def _checked_feedback(option: dict[str, Any], feedback: Any) -> str | None:
    """Text is taken only where the agent can read it: an option that does not say it
    takes feedback would drop it, and the record would show words the agent never got."""
    if feedback is None:
        return None
    if not option.get("takesFeedback"):
        raise jsonrpc.RpcError(
            jsonrpc.INVALID_PARAMS,
            f"the agent cannot receive text with {option.get('kind')!r} on"
            " this ask; send it without feedback",
        )
    if not isinstance(feedback, str) or not feedback.strip():
        raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, "feedback must be non-empty text")
    return feedback.strip()


def _checked_answers(option: dict[str, Any], answers: Any) -> dict[str, str] | None:
    """A Question is answered whole or not at all: a part answer would reach the agent
    as the human's choice for questions nobody answered."""
    if option.get("kind") != "answer":
        if answers is not None:
            raise jsonrpc.RpcError(
                jsonrpc.INVALID_PARAMS, "answers are only for an ask that is a Question"
            )
        return None
    asked = [q.get("question") for q in option.get("questions") or []]
    if not isinstance(answers, dict) or not all(
        isinstance(v, str) and v.strip() for v in answers.values()
    ):
        raise jsonrpc.RpcError(
            jsonrpc.INVALID_PARAMS, "a Question needs answers: question text to a non-empty answer"
        )
    missing = [q for q in asked if q not in answers]
    extra = [k for k in answers if k not in asked]
    if missing or extra:
        raise jsonrpc.RpcError(
            jsonrpc.INVALID_PARAMS,
            "answer every question and only those"
            + (f"; not answered: {missing}" if missing else "")
            + (f"; not asked: {extra}" if extra else ""),
        )
    return {q: answers[q] for q in asked}


def acted_by(rule: str) -> str:
    """Who the record says answered an ask that an acting rule answered."""
    return f"{SENDER_FOR_HUMAN} (rule {rule})"


def _refused(ask_id: str, refused: str, reason: str) -> dict[str, Any]:
    return {"answered": False, "refused": refused, "reason": reason, "askId": ask_id}


def _picked(
    questions: list[dict[str, Any]], picks: Any
) -> tuple[dict[str, str], tuple[str, str] | None]:
    """Each question's pick checked against its own choices. Several picks of a multi-select
    are joined with ", ", as `hage answer` and the agents' dialogs join them."""
    if not isinstance(picks, dict):
        return {}, ("incomplete", "answers map each question's text to a choice label")
    asked = [q.get("question") for q in questions]
    missing = [q for q in asked if q not in picks]
    extra = [k for k in picks if k not in asked]
    if missing or extra:
        return {}, (
            "incomplete",
            "answer every question and only those"
            + (f"; not answered: {missing}" if missing else "")
            + (f"; not asked: {extra}" if extra else ""),
        )
    answers: dict[str, str] = {}
    for q in questions:
        text, choices = q.get("question"), list(q.get("choices") or [])
        pick = picks[text]
        labels = [pick] if isinstance(pick, str) else pick
        if not isinstance(labels, list) or not labels:
            return {}, ("not-an-option", f"{text!r}: pick a choice label, not {pick!r}")
        if len(labels) > 1 and not q.get("multiSelect"):
            return {}, ("not-an-option", f"{text!r} takes one choice, not {labels!r}")
        wrong = [label for label in labels if label not in choices]
        if wrong:
            return {}, (
                "not-an-option",
                f"{text!r}: {wrong!r} is not one of the agent's choices {choices!r};"
                " an acting rule never answers in its own words",
            )
        answers[text] = ", ".join(labels)
    return answers, None


class Asks:
    """The daemon's half of the approval path. It parks on a human and decides nothing
    itself — no rule, no pattern, no heuristic. The app's claim is narrow and exact:
    every ask it received, a human answered, or the Assistant answered a Question for
    the human under a rule the human wrote (`act`, ADR 0006)."""

    def __init__(
        self,
        store: Store,
        adapters: dict[str, AgentAdapter],
        home: Path,
        *,
        drives: Callable[[Any], bool],
        driving: Callable[[str], bool],
        session_for_hook: Callable[[str, HookCall], Awaitable[Any]],
        agent_pid_seen: Callable[[str, int], None],
        watch_asker: Callable[[int], None] = lambda _: None,
        stream: Callable[[str], Callable[[dict[str, Any]], None] | None] = lambda _: None,
    ) -> None:
        self.store = store
        self.adapters = adapters
        self.home = home
        self._drives = drives
        self._driving = driving
        self._session_for_hook = session_for_hook
        self._agent_pid_seen = agent_pid_seen
        self._watch_asker = watch_asker
        self._stream = stream
        # ask_id -> who waits on it; only that waiter removes it. No timeout is ever attached
        # to a gate: a timeout is itself an answer.
        self._waiters: dict[str, _Waiter] = {}
        # Per parked hook ask: the agent type, the pid of the process that ran the shim, and
        # the agent's transcript.
        self._hook_parents: dict[str, tuple[str, int | None, str]] = {}
        # Per open hook ask, the pid of the agent process that asked, when the hook names it.
        self._asker_pids: dict[str, int] = {}
        # Parked hook asks from inside a process hage drives (`HookCall.driven`).
        self._driven: set[str] = set()
        # A hook ask and the agent's id for its call arrive in either order (#61). Each
        # side waits here for the other, keyed by (agent, agent session, match key).
        self._call_ids: dict[tuple[str, str, str], list[str]] = {}
        self._unbound: dict[tuple[str, str, str], list[str]] = {}
        self._early_ends: dict[tuple[str, str, str], Ending] = {}
        # Asks answered in hage through a hook keyed by the agent's own call key (agy),
        # whose result only the agent's next events tell, by (agent, agent session).
        self._owed: dict[tuple[str, str], list[str]] = {}
        # An agent whose own dialog opens with no hook event (agy, #175), per agent pid: its
        # dialog log (None: it has none), the calls its hook saw by call key, and the asks
        # its open dialogs made.
        self._dialog_logs: dict[int, Any] = {}
        self._dialog_calls: dict[int, dict[str, tuple[str, HookCall]]] = {}
        self._dialog_open: dict[tuple[int, str], str] = {}

    # -- reading -----------------------------------------------------------

    def held(self, ask_id: str) -> asyncio.Future[str | None] | None:
        """Whoever is still holding this question open, if anyone.

        An ask with nothing waiting on it cannot be answered — accepting one anyway
        would report success, record that a human decided, and leave the agent at its
        dialog. That is the exact failure this app exists to avoid.
        """
        waiter = self._waiters.get(ask_id)
        if waiter is None or waiter.future.done():
            return None
        # A gate's ask in a session hage no longer drives: its agent hears no answer.
        if waiter.route == "gate" and not self._driving(waiter.session_id):
            return None
        return waiter.future

    def why_not_hand_back(self, ask: AskRow) -> str | None:
        """Only where the agent shows its own dialog after the hook lets go, and shows none
        while hage holds it: a subagent's ask."""
        if ask.handed_back_at is not None:
            return "it is already handed back"
        waiter = self._waiters.get(ask.ask_id)
        held = waiter is not None and waiter.route == "hook" and not waiter.future.done()
        if held and ask.ask_id in self._driven:
            return "hage drives this session: the agent shows no dialog of its own"
        if (ask.tool_call.get("agentPolicy") or {}).get("gate") == "unknown":
            # No decision from hage: the agent's own policy decides.
            return None if held else "hage is not holding it"
        agent_type = self.store.get(ask.session_id).agent_type
        part = self._hook_part(agent_type)
        if part is None or not part.hands_back_to_dialog:
            return f"{agent_type} shows no dialog of its own when hage lets go"
        if not ask.tool_call.get("subagent") and part.ask_deadline is None:
            return f"it is the main agent's ask: {agent_type} already shows it at its own dialog"
        if not held:
            return "hage is not holding it"
        return None

    def gates_open(self) -> bool:
        return any(w.route == "gate" for w in self._waiters.values())

    # -- the ACP gate --------------------------------------------------------

    def open_gate(
        self, session_id: str, tool_call: dict[str, Any], options: list[dict[str, Any]]
    ) -> str:
        ask_id = new_ask_id()
        self.store.create_ask(
            ask_id=ask_id,
            session_id=session_id,
            tool_call_id=tool_call.get("toolCallId"),
            tool_call=tool_call,
            options=options,
            created_at=time.time(),
        )
        self._hold(ask_id, session_id, "gate", tool_call, options)
        log.info("ask %s pending on session %s", ask_id, session_id)
        return ask_id

    def _hold(
        self,
        ask_id: str,
        session_id: str,
        route: Literal["gate", "hook"],
        tool_call: dict[str, Any],
        options: list[dict[str, Any]],
    ) -> asyncio.Future[str | None]:
        """Wait on a human; the session's watchers (Toad, `hage watch`) see the ask open."""
        future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        tell = self._stream(session_id)
        self._waiters[ask_id] = _Waiter(future, session_id, route, tell)
        if tell is not None:
            tell(
                {
                    "sessionUpdate": "permission_requested",
                    "askId": ask_id,
                    "toolCall": tool_call,
                    "options": options,
                }
            )
        return future

    def _let_go(self, ask_id: str) -> None:
        """No one waits any more, however it ended; the watchers see the ask close."""
        waiter = self._waiters.pop(ask_id, None)
        if waiter is None or waiter.tell is None:
            return
        future = waiter.future
        option_id = future.result() if future.done() and not future.cancelled() else None
        waiter.tell(
            {"sessionUpdate": "permission_resolved", "askId": ask_id, "optionId": option_id}
        )

    async def wait_gate(self, ask_id: str) -> str | None:
        try:
            return await self._waiters[ask_id].future
        except asyncio.CancelledError:
            # The turn went away under the ask. Cancelling is not a decision about the
            # tool, so the record must not read like one.
            with contextlib.suppress(Exception):
                self.store.cancel_ask(
                    ask_id, answered_at=time.time(), reason="the turn was cancelled"
                )
            raise
        finally:
            self._let_go(ask_id)

    def tool_call_ended(self, session_id: str, update: dict[str, Any]) -> None:
        """Record a tool call's fate against the ask that allowed it. The decision record
        has to say what the decision led to."""
        tool_call_id = update.get("toolCallId")
        if not tool_call_id or update.get("status") in (None, "pending", "in_progress"):
            return
        for ask in self.store.asks_for_session(session_id):
            if ask.tool_call_id == tool_call_id and ask.outcome is None:
                with contextlib.suppress(Exception):
                    self.store.record_ask_outcome(ask.ask_id, update)
                return

    # -- a human decides -------------------------------------------------------

    def answer(
        self, handle: str, kind: Any, *, answered_by: str, answers: Any = None, feedback: Any = None
    ) -> AskRow:
        """Keyed on `kind`, never on `optionId` or `name`: the agents share nothing else,
        and claude generates the `allow_always` label per request."""
        ask = self.store.resolve_ask(handle)
        future = self.held(ask.ask_id)
        if ask.state == "pending" and ask.handed_back_at is not None:
            agent = self.store.get(ask.session_id).agent_type
            raise OperationUnavailable(
                f"ask {ask.ask_id} was handed back: {agent} shows it at its own dialog —"
                f" answer it in {agent}'s terminal"
            )
        if future is None and ask.state == "pending" and not ask.options:
            agent = self.store.get(ask.session_id).agent_type
            raise OperationUnavailable(
                f"ask {ask.ask_id} is observed only: {agent} waits at its own dialog and no"
                f" answer from hage can reach it — answer it in {agent}'s terminal"
            )
        # Only a *pending* ask can be undeliverable. A resolved one has its own, better
        # explanation waiting in the store, and this check must not shadow it.
        if future is None and ask.state == "pending":
            raise OperationUnavailable(
                f"ask {ask.ask_id} is pending but the agent's hook is no longer"
                f" listening, so this answer could not reach it — answer it at that"
                f" agent's own terminal instead"
            )
        if ask.state != "pending":
            # Where it ended; an option check on an observed ask (no options) must not shadow it.
            raise self.store.why_not_pending(ask.ask_id)
        self._check_grant_scope(ask, kind)
        option = next((o for o in ask.options if o.get("kind") == kind), None)
        if option is None:
            offered = ", ".join(sorted({str(o.get("kind")) for o in ask.options}))
            rule = ask.tool_call.get("askRule")
            policy = ask.tool_call.get("agentPolicy")
            raise NoSuchOption(
                f"the agent offered no option of kind {kind!r} on ask {ask.ask_id}"
                f" (it offered: {offered})"
                + (
                    f". The rule {rule['rule']} in {rule['file']} makes the agent ask at its"
                    f" own dialog: allow it there; hage can only deny it"
                    if rule
                    else ""
                )
                + (f". {self._refusal_for(ask.session_id, policy)}" if policy else "")
            )
        answers = _checked_answers(option, answers)
        feedback = _checked_feedback(option, feedback)
        answered = self.store.answer_ask(
            ask.ask_id,
            option_id=option["optionId"],
            kind=option["kind"],
            answered_by=answered_by,
            answered_at=time.time(),
            answers=answers,
            feedback=feedback,
        )
        if future is not None:
            future.set_result(option["optionId"])
        return answered

    def act(self, ask_id: str, picks: Any, *, rule: str) -> dict[str, Any]:
        """The Assistant answers a Question ask for the human under an acting rule: each
        question gets one of its own choices by label, never free text. A permission ask
        or a plan approval has no Question option, so it is refused."""
        try:
            ask = self.store.resolve_ask(ask_id)
        except UnknownAsk, AmbiguousAskPrefix:
            ask = None
        if ask is None or ask.ask_id != ask_id:
            return _refused(ask_id, "closed", f"no ask has the id {ask_id!r}")
        option = next((o for o in ask.options if o.get("kind") == "answer"), None)
        if option is None:
            return _refused(
                ask_id,
                "not-a-question",
                f"ask {ask_id} is a permission ask or a plan approval, not a Question:"
                " only the human answers it",
            )
        answers, why = _picked(option.get("questions") or [], picks)
        if why is not None:
            return _refused(ask_id, *why)
        try:
            self.answer(ask_id, "answer", answered_by=acted_by(rule), answers=answers)
        except (OperationUnavailable, UnknownAsk, AskAlreadyResolved) as exc:
            return _refused(ask_id, "closed", str(exc))
        return {"answered": True, "refused": None, "reason": None, "askId": ask_id}

    def hand_back(self, handle: str) -> AskRow:
        """Let go of a held ask so the agent shows its own dialog. Nothing is decided."""
        ask = self.store.resolve_ask(handle)
        if ask.state != "pending":
            raise self.store.why_not_pending(ask.ask_id)
        reason = self.why_not_hand_back(ask)
        if reason is not None:
            raise OperationUnavailable(f"ask {ask.ask_id} cannot be handed back: {reason}")
        future = self.held(ask.ask_id)
        handed = self.store.hand_back(ask.ask_id, time.time())
        log.info("ask %s handed back to %s's dialog", ask.ask_id, ask.session_id)
        if future is not None:
            future.set_result(None)
        return handed

    def _check_grant_scope(self, ask: AskRow, kind: Any) -> None:
        """A standing grant is only answerable if what the agent stores is what the
        human read. `omp` keys its grant on the tool's *name*, so allowing one `bash`
        call always would allow every later one — consent for calls nobody has seen.
        The narrow answer stays available; only the wide one is refused.
        """
        if kind != "allow_always":
            return
        row = self.store.get(ask.session_id)
        adapter = self.adapters.get(row.agent_type)
        if adapter is None or adapter.gate(row.mode).standing_grant != "per-tool":
            return
        tool = ask.tool_call.get("name") or ask.tool_call.get("kind") or "this tool"
        raise StandingGrantTooWide(
            f"{row.agent_type} stores a standing grant per tool, not per call:"
            f" allowing this {tool} call always would allow every later {tool} call in"
            f" this session, whatever it turns out to be. Allow this one instead."
        )

    def _refusal_for(self, session_id: str, policy: dict[str, Any]) -> str:
        row = self.store.get(session_id)
        return policy_refusal(row, policy, not self._drives(row))

    # -- endings no human decided --------------------------------------------

    def cancel_session(self, session_id: str, reason: str) -> list[str]:
        """hage interrupted or stopped a session it drives: both its ACP asks and the hook
        asks of an app-created session that has no ACP gate. Returns the cancelled ask ids."""
        cancelled = []
        for ask_id, waiter in list(self._waiters.items()):
            if waiter.session_id != session_id or waiter.future.done():
                continue
            with contextlib.suppress(AskAlreadyResolved, UnknownAsk):
                self.store.cancel_ask(ask_id, answered_at=time.time(), reason=reason)
            waiter.future.set_result(None)
            cancelled.append(ask_id)
        return cancelled

    def end_waiting(
        self,
        session_id: str,
        *,
        note: str,
        result: str,
        hooks: bool = False,
        tool_call_id: str | None = None,
        before: float | None = None,
    ) -> None:
        """The agent stopped waiting and decided nothing: it exited, withdrew the
        request, or ended the turn under it."""
        for ask_id, waiter in list(self._waiters.items()):
            if waiter.session_id != session_id or (waiter.route == "hook" and not hooks):
                continue
            if waiter.future.done():
                continue
            ask = self.store.get_ask(ask_id)
            if tool_call_id is not None and ask.tool_call_id != tool_call_id:
                continue
            if before is not None and ask.created_at >= before:
                continue
            with contextlib.suppress(AskAlreadyResolved, UnknownAsk):
                self.store.end_elsewhere(
                    ask_id, answered_at=time.time(), ended_by="nobody", result=result, note=note
                )
            waiter.future.set_result(None)

    def process_gone(self, session_id: str, agent_type: str, pid: int | None) -> None:
        """The agent process `pid` is gone: nothing it asked can still be waiting. An ask of
        another known process stays; with no `pid`, every ask of the session ends."""
        for ask in self.store.pending_asks(session_id):
            asker = self._asker_pids.get(ask.ask_id)
            if pid is not None and asker is not None and asker != pid:
                continue
            self._gone(ask, agent_type)

    def asker_gone(self, pid: int) -> None:
        """The process that asked is gone, also one no session names as its process (a
        standalone OpenCode TUI's `serve --stdio` child)."""
        for ask_id in [a for a, asker in self._asker_pids.items() if asker == pid]:
            with contextlib.suppress(UnknownAsk, UnknownSession):
                ask = self.store.get_ask(ask_id)
                if ask.state == "pending":
                    self._gone(ask, self.store.get(ask.session_id).agent_type)
            self._asker_pids.pop(ask_id, None)

    def _gone(self, ask: AskRow, agent_type: str) -> None:
        waiter = self._waiters.get(ask.ask_id)
        if waiter is not None and waiter.route == "hook":
            self._unreachable(ask.ask_id, agent_alive=False)
            if not waiter.future.done():
                waiter.future.set_result(None)
        elif _observed(ask) and self.held(ask.ask_id) is None:
            self._end_wait(
                ask,
                "nobody",
                "not-run",
                f"the {agent_type} process ended with this question open",
            )

    def close_all(self, note: str) -> None:
        """Every open ask, hook, gate or observed, loses its route: the daemon stops."""
        self.store.end_open_asks(answered_at=time.time(), note=note)
        for waiter in self._waiters.values():
            if not waiter.future.done():
                waiter.future.set_result(None)

    def _end_wait(self, ask: Any, ended_by: str, result: str, note: str) -> None:
        self._asker_pids.pop(ask.ask_id, None)
        with contextlib.suppress(AskAlreadyResolved, UnknownAsk):
            self.store.end_elsewhere(
                ask.ask_id, answered_at=time.time(), ended_by=ended_by, result=result, note=note
            )

    # -- the hook path ---------------------------------------------------------

    async def from_hook(
        self,
        agent_type: str,
        part: HookPart,
        row: Any,
        hook: HookCall,
        *,
        parent: int | None,
        deadline: float | None,
    ) -> dict[str, Any]:
        """Record a hook's ask and hold it for a human. `deadline` is the agent's Deadline,
        used only where no decision lets the agent's policy decide.

        Every path out of here that is not a human's answer returns no stdout — which is
        not a decision, and lands the question back in the terminal it came from.
        """
        tool_call, options = hook.tool_call, hook.options
        ask_id = new_ask_id()
        created_at = time.time()
        seconds = (
            deadline
            if hook.action == "ask" and _clocked(not self._drives(row), tool_call)
            else None
        )
        self.store.create_ask(
            ask_id=ask_id,
            session_id=row.session_id,
            # Only the agent's own key: written in the payload (agy's step index), or
            # learned from the agent's own event for the same call (claude's
            # `PreToolUse`). Minting an id would invent a correlation.
            tool_call_id=hook.call_key or self._take_call_id(agent_type, hook, ask_id),
            tool_call=tool_call,
            options=options,
            created_at=created_at,
            deadline_at=created_at + seconds if seconds else None,
        )
        asker = hook.agent_pid if hook.agent_pid is not None else hook.payload.get("pid")
        if isinstance(asker, int) and not isinstance(asker, bool) and asker > 0:
            self._asker_pids[ask_id] = asker
            self._watch_asker(asker)
        if (early := self._early_end(agent_type, hook)) is not None:
            self._end_wait(self.store.get_ask(ask_id), early.ended_by, early.result, early.note)
            log.info("ask %s ended elsewhere before it opened: %s", ask_id, early.note)
            return {
                "stdout": None,
                "askId": ask_id,
                "sessionId": row.session_id,
                "ended": early.ended_by,
            }
        if hook.action == "observe":
            # The agent waits in its own terminal; no reply from here can answer it.
            log.info("observed ask %s on %s", ask_id, row.session_id)
            return {"stdout": None, "askId": ask_id, "sessionId": row.session_id}
        if hook.hand_back:
            self.store.hand_back(ask_id, time.time())
            log.info("ask %s handed back at once to %s's dialog", ask_id, agent_type)
            return {
                "stdout": None,
                "askId": ask_id,
                "sessionId": row.session_id,
                "handedBack": True,
            }
        log.info("hook ask %s pending on %s session %s", ask_id, row.origin, row.session_id)
        self._hook_parents[ask_id] = (agent_type, parent, hook.transcript_path)
        if hook.driven:
            self._driven.add(ask_id)
        try:
            option_id = await self._park(ask_id, row.session_id, tool_call, options, seconds)
        finally:
            self._hook_parents.pop(ask_id, None)
            self._driven.discard(ask_id)
            parked = self.store.get_ask(ask_id)
            if parked.state != "pending":
                self._asker_pids.pop(ask_id, None)
            # A handed-back ask still needs its call id: claude's own events end it.
            if parked.handed_back_at is None:
                self._forget_unbound(agent_type, hook, ask_id)
        if option_id is None:
            closed = self.store.get_ask(ask_id)
            if closed.state == "ended-elsewhere":
                # No decision: the shim prints nothing and exits.
                return {
                    "stdout": None,
                    "askId": ask_id,
                    "sessionId": row.session_id,
                    "ended": closed.ended_by,
                }
            if closed.state == "cancelled" and closed.ended_by == "policy":
                # Past the deadline: no decision, so the agent's own policy decides.
                return {
                    "stdout": None,
                    "askId": ask_id,
                    "sessionId": row.session_id,
                    "ended": "policy",
                }
            if closed.state == "pending" and closed.handed_back_at is not None:
                return {
                    "stdout": None,
                    "askId": ask_id,
                    "sessionId": row.session_id,
                    "handedBack": True,
                }
            stdout = (
                part.closed(closed.note or "the session ended")
                if closed.state == "cancelled"
                else None
            )
            if stdout is not None:
                # The app interrupted or stopped the session; the tool must not run.
                return {"stdout": stdout, "askId": ask_id, "sessionId": row.session_id}
            return {
                "stdout": None,
                "askId": ask_id,
                "sessionId": row.session_id,
                "unreachable": True,
            }
        option = next((o for o in options if o.get("optionId") == option_id), None)
        if option is None:
            return {"stdout": None, "askId": ask_id, "sessionId": row.session_id}
        answered = self.store.get_ask(ask_id)
        fixed = part.answered_result(option)
        if fixed is not None:
            self.store.learn_result(ask_id, fixed)
        if hook.call_key is not None:
            self._owed.setdefault((agent_type, hook.agent_session_id), []).append(ask_id)
        return {
            "stdout": part.decision(option, hook, answered.answers, answered.feedback),
            "askId": ask_id,
            "sessionId": row.session_id,
            "kind": option.get("kind"),
        }

    async def _park(
        self,
        ask_id: str,
        session_id: str,
        tool_call: dict[str, Any],
        options: list[dict[str, Any]],
        deadline: float | None = None,
    ) -> str | None:
        """Hold the question open for exactly as long as the agent holds it open.

        **No timeout, deliberately.** A clock here would let this app report `expired`
        while the agent is still sitting at its dialog — a claim about a managed agent
        that nothing observed. The connection is the only fact available: while the hook
        holds it, the agent is waiting; when it drops, this app can no longer answer.
        That is the whole of what is known, and the app states no more than that.

        This also makes the two approval paths one rule. The ACP gate never had a
        timeout, on the grounds that a timeout is itself an answer. The hook path was
        the exception; now it is not.

        The one clock is a hook that decides first (`deadline`, #128): its agent shows no
        dialog while it waits, so at the deadline hage stops waiting, says so (Cancelled),
        and gives no decision. It still claims nothing about what the agent then did.
        """
        loop = asyncio.get_running_loop()
        future = self._hold(ask_id, session_id, "hook", tool_call, options)
        timer = (
            loop.call_later(deadline, self._past_deadline, ask_id, deadline) if deadline else None
        )
        try:
            return await future
        except asyncio.CancelledError:
            # The connection dropped: the session ended, the turn was aborted, or claude
            # hit the entry's own kill switch. An observation, not a deadline — and it
            # says only that this app can no longer answer, never that the agent moved on.
            if self.store.get_ask(
                ask_id
            ).handed_back_at is None and not await self._ended_at_dialog(ask_id):
                self._unreachable(ask_id)
            raise
        finally:
            if timer is not None:
                timer.cancel()
            self._let_go(ask_id)

    def _past_deadline(self, ask_id: str, seconds: float) -> None:
        agent_type = self._hook_parents.get(ask_id, ("the agent",))[0]
        ask = self.store.get_ask(ask_id)
        policy = ask.tool_call.get("agentPolicy") or {}
        if policy.get("gate") == "gating":
            # Headless, a gating policy turns "no decision" into a deny (#153).
            self._end_wait(
                ask,
                "policy",
                "not-run",
                f"no answer in {seconds:g} s; {agent_type}'s policy"
                f" {policy.get('policy')} blocks the call in headless mode",
            )
            self._release(ask_id)
            return
        part = self._hook_part(agent_type)
        decider = (
            "own dialog or reviewer decides"
            if part is not None and part.hands_back_to_dialog
            else "policy decided"
        )
        try:
            self.store.cancel_ask(
                ask_id,
                answered_at=time.time(),
                ended_by="policy",
                reason=f"no answer in {seconds:g} s; {agent_type}'s {decider}",
            )
        except AskAlreadyResolved, UnknownAsk:
            return
        log.info("ask %s passed its deadline", ask_id)
        self._release(ask_id)

    def _release(self, ask_id: str) -> None:
        future = self.held(ask_id)
        if future is not None:
            future.set_result(None)

    def _hook_part(self, agent_type: str | None) -> HookPart | None:
        adapter = self.adapters.get(agent_type) if agent_type else None
        return adapter.hook if adapter is not None else None

    async def _ended_at_dialog(self, ask_id: str) -> bool:
        """The agent's own record of a decision its hook did not see."""
        agent_type, _, transcript = self._hook_parents.get(ask_id, (None, None, ""))
        part = self._hook_part(agent_type)
        if part is None or part.drop_wait is None:
            return False
        deadline = time.monotonic() + part.drop_wait
        while True:
            ask = self.store.get_ask(ask_id)
            if ask.state != "pending":
                return True
            ending = part.dropped(transcript, ask.tool_call_id)
            if ending is not None:
                with contextlib.suppress(AskAlreadyResolved):
                    self.store.end_elsewhere(
                        ask_id,
                        answered_at=time.time(),
                        ended_by=ending.ended_by,
                        result=ending.result,
                        note=ending.note,
                    )
                    log.info("ask %s ended elsewhere: %s", ask_id, ending.note)
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.05)

    def _unreachable(self, ask_id: str, agent_alive: bool | None = None) -> str | None:
        """The store settles the race, not the connection. An answer that landed in the
        same instant the hook went away is a human's decision and must not be thrown
        away for losing by a microsecond — so this is attempted, and a refusal is read."""
        # claude stops its hook on No or Esc at its dialog (read first, from its transcript),
        # on an interrupt and on exit.
        result, reason = "unknown", "the agent's hook is no longer listening"
        agent_type, parent, _ = self._hook_parents.get(ask_id, (None, None, ""))
        part = self._hook_part(agent_type)
        if part is not None:
            if agent_alive is None and parent is not None:
                agent_alive = discovery.is_alive(parent)
            ask = self.store.get_ask(ask_id)
            result, reason = part.gone(self.home, time.time() - ask.created_at, agent_alive)
        try:
            self.store.mark_unreachable(
                ask_id,
                answered_at=time.time(),
                reason=reason,
                ended_by="nobody",
                result=result,
            )
        except AskAlreadyResolved:
            answered = self.store.get_ask(ask_id)
            return answered.chosen_option_id if answered.state == "answered" else None
        log.info("hook ask %s can no longer be answered from here", ask_id)
        return None

    # -- the agent's own record of its calls -----------------------------------

    def _take_call_id(self, agent_type: str, hook: HookCall, ask_id: str) -> str | None:
        if hook.match_key is None:
            return None
        key = (agent_type, hook.agent_session_id or "", hook.match_key)
        waiting = self._call_ids.get(key)
        if waiting:
            call_id = waiting.pop(0)
            if not waiting:
                del self._call_ids[key]
            return call_id
        self._unbound.setdefault(key, []).append(ask_id)
        return None

    def _forget_unbound(self, agent_type: str, hook: HookCall, ask_id: str) -> None:
        key = (agent_type, hook.agent_session_id or "", hook.match_key or "")
        asks = self._unbound.get(key)
        if asks and ask_id in asks:
            asks.remove(ask_id)
            if not asks:
                del self._unbound[key]

    def bind_call(self, agent_type: str, hook: HookCall) -> None:
        """Every tool call fires this, asked about or not, so it touches the store only
        when an ask is waiting for its id."""
        if not hook.agent_session_id or hook.call_key is None or hook.match_key is None:
            return
        key = (agent_type, hook.agent_session_id, hook.match_key)
        asks = self._unbound.get(key)
        if asks:
            self.store.bind_ask_call(asks.pop(0), hook.call_key)
            if not asks:
                del self._unbound[key]
            return
        waiting = self._call_ids.setdefault(key, [])
        waiting.append(hook.call_key)
        # Calls nobody asked about end without a bind; keep only the newest.
        del waiting[:-CALL_IDS_KEPT]

    def end_calls(self, agent_type: str, hook: HookCall) -> None:
        """The agent's own record of how each call ended (#53): an open ask ends
        elsewhere and its parked hook gets no decision; an answered one learns its
        result."""
        ended = {e.call_key for e in hook.endings}
        for key in [k for k in self._call_ids if k[:2] == (agent_type, hook.agent_session_id)]:
            self._call_ids[key] = [c for c in self._call_ids[key] if c not in ended]
            if not self._call_ids[key]:
                del self._call_ids[key]
        binding = self.store.find_binding(agent_type, hook.agent_session_id)
        for ending in hook.endings:
            ask = self.store.ask_for_call(binding.session_id, ending.call_key) if binding else None
            if ask is None:
                self._keep_early_end(agent_type, hook, ending)
                continue
            if ask.state == "answered" and _overrules(ask, ending):
                self._overrule(agent_type, ask, ending)
                continue
            if ask.state != "pending":
                self.store.learn_result(ask.ask_id, ending.result)
                continue
            self._asker_pids.pop(ask.ask_id, None)
            self.store.end_elsewhere(
                ask.ask_id,
                answered_at=time.time(),
                ended_by=ending.ended_by,
                result=ending.result,
                note=ending.note,
            )
            log.info("ask %s ended elsewhere: %s", ask.ask_id, ending.note)
            waiter = self._waiters.get(ask.ask_id)
            if waiter is not None and waiter.route == "hook":
                self._release(ask.ask_id)

    def _keep_early_end(self, agent_type: str, hook: HookCall, ending: Ending) -> None:
        part = self._hook_part(agent_type)
        if part is None or not part.end_may_precede_ask or not hook.agent_session_id:
            return
        key = (agent_type, hook.agent_session_id, ending.call_key)
        self._early_ends.pop(key, None)
        self._early_ends[key] = ending
        while len(self._early_ends) > EARLY_ENDS_KEPT:
            del self._early_ends[next(iter(self._early_ends))]

    def _early_end(self, agent_type: str, hook: HookCall) -> Ending | None:
        if hook.call_key is None or not hook.agent_session_id:
            return None
        return self._early_ends.pop((agent_type, hook.agent_session_id, hook.call_key), None)

    def end_observed(self, agent_type: str, hook: HookCall) -> None:
        """The agent's own "question ended" signal. Only observed asks close here: an
        ask a hook still holds open ends with its own answer."""
        self._end_owed(agent_type, hook)
        binding = self.store.find_binding(agent_type, hook.agent_session_id)
        if binding is None:
            return
        part = self._hook_part(agent_type)
        for ask in self.store.pending_asks(binding.session_id):
            dropping = hook.call_key is None and self._dropping(ask.ask_id)
            if self.held(ask.ask_id) is not None or not (_observed(ask) or dropping):
                continue
            if ask.tool_call_id == hook.call_key and hook.call_key is not None:
                if ask.tool_call.get("agentPolicy"):
                    self._end_wait(
                        ask,
                        "policy",
                        "ran",
                        f"{agent_type}'s PostToolUse: its policy let the call run"
                        " (at once, or at its own dialog)",
                    )
                else:
                    self._end_wait(
                        ask, "dialog", "ran", f"{agent_type}'s PostToolUse: the call finished"
                    )
            elif hook.call_key is None and ask.tool_call.get("agentDialog"):
                # Esc at the dialog leaves no record but agy's log; a run past it, none.
                self._end_wait(
                    ask,
                    "nobody",
                    "unknown",
                    f"{agent_type} went on with no answer from its dialog in its"
                    " hooks, transcript or log",
                )
            elif hook.call_key is None:
                # A handed-back ask waits at the agent's dialog: the dialog ended the turn.
                by = (
                    "dialog"
                    if ask.handed_back_at is not None
                    and part is not None
                    and part.hands_back_to_dialog
                    else "nobody"
                )
                self._end_wait(
                    ask,
                    by,
                    hook.end_result,
                    hook.end_note or f"{agent_type}'s turn ended before this call had a result",
                )
        for ask in self.store.asks_for_session(binding.session_id):
            # Past its deadline the agent's policy decided; only its own events tell how.
            if ask.ended_by != "policy" or ask.result is not None:
                continue
            if hook.call_key is None:
                self.store.learn_result(ask.ask_id, hook.end_result)
            elif ask.tool_call_id == hook.call_key:
                self.store.learn_result(ask.ask_id, "ran")

    def _dropping(self, ask_id: str) -> bool:
        """The hook let go and `_park` still looks for the agent's own record of why."""
        waiter = self._waiters.get(ask_id)
        return waiter is not None and waiter.route == "hook" and waiter.future.done()

    def _overrule(self, agent_type: str, ask: AskRow, ending: Ending) -> None:
        tried = time.strftime("%H:%M:%S", time.localtime(ask.answered_at))
        self.store.overrule_answer(
            ask.ask_id,
            answered_at=time.time(),
            ended_by=ending.ended_by,
            result=ending.result,
            note=f"{agent_type} decided first — {ending.note}. hage's"
            f" {ask.chosen_kind} by {ask.answered_by} at {tried} was not used",
        )
        log.info("ask %s: %s did not act on hage's answer", ask.ask_id, agent_type)

    def _end_owed(self, agent_type: str, hook: HookCall) -> None:
        """The result of a call hage answered: its `PostToolUse` says it ran; an end
        of the invocation with none says it did not (agy fires none for a denied call)."""
        key = (agent_type, hook.agent_session_id)
        owed = []
        for ask_id in self._owed.pop(key, []):
            ask = self.store.get_ask(ask_id)
            if hook.call_key is None:
                ending = Ending(
                    ask.tool_call_id or "",
                    "not-run",
                    "dialog",
                    f"{agent_type} ended the invocation with no PostToolUse for this call",
                )
            elif hook.call_key == ask.tool_call_id:
                ending = Ending(
                    hook.call_key, "ran", "dialog", f"{agent_type}'s PostToolUse: the call ran"
                )
            else:
                owed.append(ask_id)
                continue
            if ask.state != "answered":
                continue
            if _overrules(ask, ending):
                self._overrule(agent_type, ask, ending)
            else:
                self.store.learn_result(ask.ask_id, ending.result)
        if owed:
            self._owed[key] = owed

    # -- the agent's own dialog (agy, #175) --------------------------------------

    async def see_call(self, agent_type: str, part: HookPart, pid: int, hook: HookCall) -> None:
        """Every call the hook sees, asked about or not: the agent's dialog log names only
        the call key, so the call itself comes from here."""
        if hook.call_key is None:
            return
        if pid not in self._dialog_logs:
            self._dialog_logs[pid] = await asyncio.to_thread(part.watch_dialog, pid)
            if self._dialog_logs[pid] is not None:
                log.info(
                    "reading %s's dialog log %s (pid %d)",
                    agent_type,
                    self._dialog_logs[pid].path,
                    pid,
                )
        if self._dialog_logs[pid] is None:
            return
        calls = self._dialog_calls.setdefault(pid, {})
        calls.pop(hook.call_key, None)
        calls[hook.call_key] = (agent_type, hook)
        while len(calls) > DIALOG_CALLS_KEPT:
            del calls[next(iter(calls))]

    async def watch_dialogs_forever(self) -> None:
        while True:
            await asyncio.sleep(DIALOG_POLL)
            try:
                await self.poll_dialogs()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a log that cannot be read must not stop the daemon
                log.exception("reading a dialog log failed")

    async def poll_dialogs(self) -> None:
        for pid, dialog_log in list(self._dialog_logs.items()):
            if not discovery.is_alive(pid):
                self._dialog_logs.pop(pid, None)
                self._dialog_calls.pop(pid, None)
                for key in [k for k in self._dialog_open if k[0] == pid]:
                    with contextlib.suppress(UnknownAsk, UnknownSession):
                        ask = self.store.get_ask(self._dialog_open.pop(key))
                        agent = self.store.get(ask.session_id).agent_type
                        self._end_wait(
                            ask, "nobody", "not-run", f"the {agent} process ended at its own dialog"
                        )
                continue
            if dialog_log is None:
                continue
            for event in dialog_log.poll():
                if event.kind == "open":
                    await self._dialog_opened(pid, dialog_log, event)
                elif event.kind == "answer":
                    ask_id = self._dialog_open.pop((pid, event.step), None)
                    said = "Yes" if event.approved else "No"
                    if ask_id is not None:
                        self._end_dialog(
                            ask_id, "ran" if event.approved else "not-run", said, event.source
                        )
                else:
                    for key in [k for k in self._dialog_open if k[0] == pid]:
                        self._end_dialog(self._dialog_open.pop(key), "not-run", "Esc", "log")

    async def _dialog_opened(self, pid: int, dialog_log: Any, event: Any) -> None:
        """The agent waits at its own dialog: a handed-back ask, made only when the log names
        a call its hook saw, by the same key and tool. Anything else shows nothing."""
        agent_type, hook = self._dialog_calls.get(pid, {}).get(event.step, (None, None))
        if hook is None or hook.tool_name != event.tool:
            log.info(
                "pid %d: a dialog for %s at %s matches no call its hook saw",
                pid,
                event.tool,
                event.step,
            )
            return
        try:
            row = await self._session_for_hook(agent_type, hook)
        except OperationUnavailable as exc:
            log.info("pid %d: dialog at %s not shown: %s", pid, event.step, exc.reason)
            return
        self._agent_pid_seen(row.session_id, pid)
        ask = self.store.ask_for_call(row.session_id, event.step)
        if ask is None or ask.state != "pending":
            now = time.time()
            # A policy note would end it as `policy`; the dialog is the agent's own.
            tool_call = {k: v for k, v in hook.tool_call.items() if k != "agentPolicy"}
            tool_call["agentDialog"] = {"pid": pid, "callKey": event.step}
            ask = self.store.create_ask(
                ask_id=new_ask_id(),
                session_id=row.session_id,
                tool_call_id=event.step,
                tool_call=tool_call,
                options=[],
                created_at=now,
            )
            self.store.hand_back(ask.ask_id, now)
            log.info(
                "ask %s: %s waits at its own dialog on %s", ask.ask_id, agent_type, row.session_id
            )
        self._dialog_open[(pid, event.step)] = ask.ask_id
        dialog_log.follow(event.step, hook.transcript_path)

    def _end_dialog(self, ask_id: str, result: str, said: str, source: str) -> None:
        with contextlib.suppress(UnknownAsk, UnknownSession):
            ask = self.store.get_ask(ask_id)
            agent = self.store.get(ask.session_id).agent_type
            note = f"{said} at {agent}'s own dialog ({agent}'s {source})"
            if ask.state == "pending":
                self._end_wait(ask, "dialog", result, note)
                log.info("ask %s ended at the agent's dialog: %s", ask_id, note)
            else:
                self.store.learn_result(ask_id, result)
