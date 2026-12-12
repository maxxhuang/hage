"""The scheduler (#644). Schedules, their runs and the Schedules switch are rows in
`hage.state` (`store.py`, over the model in `model.py`); `timer.py` fires them and
`runners.py` runs each action. `hage schedule` is `cli.py` over the verbs in `verbs.py`."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from hage.extension_api import CommandCall, CommandResult, Hage

from . import doctor
from .cli import run_command
from .runners import Runners
from .store import Store
from .timer import TICK, Timer
from .verbs import METHODS, Verbs

SWEEP = 5.0


class Wire(BaseModel):
    """A verb's answer on the socket and in hage web: an object. A list is `items`, a text is `text`."""

    model_config = ConfigDict(extra="allow")


class Args(BaseModel):
    """A verb's params, as the verb takes them: checked by the verb, not here."""

    model_config = ConfigDict(extra="allow")


def _wire(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return {"items": value}
    return {"text": value}


def register(hage: Hage) -> None:
    hage.event("changed", None)

    def changed() -> None:
        hage.emit("changed")

    store = Store(hage.state)
    runners = Runners(hage, store)
    timer = Timer(
        store,
        runners,
        auto_pause_after=lambda: hage.settings.get("autoPauseAfter"),
        changed=changed,
    )
    runners.attach(timer)
    verbs = Verbs(hage, store, timer, runners, changed=changed)
    doctor.declare(hage)

    def method(name: str):
        return lambda params, call: _wire(verbs.call(name, params.model_dump(), call))

    for name in METHODS:
        hage.rpc(name, method(name), params=Args, result=Wire, web=True)

    def cli(p: CommandCall, call: object) -> CommandResult:
        return run_command(verbs, p.argv, p.caller.sessionId if p.caller else None, p.cursor)

    hage.rpc("cli", cli, params=CommandCall, result=CommandResult)
    hage.every(TICK, timer.tick)
    hage.every(SWEEP, runners.sweep)
    hage.on("turn.started", runners.turn_started)
    hage.on("turn.ended", runners.turn_ended)
    hage.on("turn.ended", verbs.turn_ended)
    hage.on("session.ended", runners.session_ended)
    hage.on("ask.opened", runners.ask_opened)
    hage.on("ask.closed", runners.ask_closed)
    hage.on_stop(runners.stop)
