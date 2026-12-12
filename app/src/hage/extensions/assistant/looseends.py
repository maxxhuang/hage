"""Loose-end detection on each turn end, on worker threads, feeding the queue.

`detect.py` decides; this part runs it off the event thread (a handler gets 5 s, the model call
takes seconds), reads Jev, the model setting and the human's promotion rules, and feeds each
loose end to the queue. Jobs are memory only: a turn whose check had not run at a daemon stop
gets none.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from hage.extension_api import Hage, ModelUnavailable

from .acting import (
    ASK_KINDS,
    MODEL_FAILED,
    ask_questions,
    ask_reply,
    ask_system,
    ask_user,
    match_ask,
)
from .detect import DEFAULT_RULE, Checks, JevAnswer, detect, jev_answer, jev_body, report
from .queue import ASK, LooseEnd, Part
from .workers import Workers

WORKERS = 2
# The end of a turn's words an item keeps, for the quote on the page.
TAIL_CHARS = 600
RULES = "promotion"
DAEMON_MODEL = "daemon"
JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_KEYS = ("JEV_API_KEY", "TYPESAFE_API_KEY")
JEV_TIMEOUT = 20.0
REFUSED = "Assistant: Jev refused the key, so the model reads every turn end. Check JEV_API_KEY."


class Rule(BaseModel):
    text: str
    on: bool = True


class Rules(BaseModel):
    rules: list[Rule]


class Detecting(BaseModel):
    waiting: int
    running: int


class Nothing(BaseModel):
    pass


class Refused(Exception):
    """Jev said no to the key (401 or 403)."""


def jev_key() -> str | None:
    return next((os.environ[k] for k in JEV_KEYS if os.environ.get(k)), None)


def jev_post(key: str, body: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(
        JEV_URL,
        json.dumps(body).encode(),
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=JEV_TIMEOUT) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise Refused(str(exc)) from exc
        raise


class Detection:
    def __init__(
        self,
        hage: Hage,
        feed: Callable[[LooseEnd], bool],
        assistant_ids: Callable[[], set[str]] = set,
        acting: Callable[[str], list[dict[str, Any]]] = lambda sid: [],
        matched: Callable[[str, dict[str, Any] | None], Any] = lambda item_id, m: None,
        found_nothing: Callable[[str, str], Any] = lambda turn_id, tail: None,
    ) -> None:
        self.hage = hage
        self.feed = feed
        self.found_nothing = found_nothing
        # The acting rules that are on and cover a session; where an ask's match goes.
        self.acting = acting
        self.matched = matched
        # The Assistant sessions, whose turns are never read for loose ends.
        self.assistant_ids = assistant_ids
        self.workers = Workers(hage, "assistant-detect", WORKERS)
        self.refused = False

    def rules(self) -> list[dict[str, Any]]:
        stored = self.hage.state.get(RULES)
        return stored if stored is not None else [{"text": DEFAULT_RULE, "on": True}]

    def get_rules(self, p: Nothing, call: Any) -> dict[str, Any]:
        return {"rules": self.rules()}

    def set_rules(self, p: Rules, call: Any) -> dict[str, Any]:
        if call.via != "web":
            raise PermissionError("promotion rules are the human's: change them in hage web")
        rules = [{"text": r.text.strip(), "on": r.on} for r in p.rules if r.text.strip()]
        self.hage.state.put(RULES, rules)
        return {"rules": rules}

    def detecting(self, p: Nothing, call: Any) -> dict[str, Any]:
        waiting, running = self.workers.busy()
        return {"waiting": waiting, "running": running}

    def turn_ended(self, p: Any) -> None:
        if p.turnId is None:
            return
        self.workers.put(f"loose-end check of {p.turnId}", lambda: self._check(p))

    def ask_came(self, ask: dict[str, Any]) -> None:
        """A Question ask in the queue: one model call when an acting rule covers it."""
        questions = ask_questions(ask)
        if questions is None or ask["sessionId"] in self.assistant_ids():
            return
        rules = [r for r in self.acting(ask["sessionId"]) if r["kind"] in ASK_KINDS]
        if rules:
            self.workers.put(
                f"acting match of ask {ask['askId']}",
                lambda: self._check_ask(ask, questions, rules),
            )

    def _check(self, p: Any) -> None:
        row = self.hage.sessions.get(p.sessionId)
        if row is None or p.sessionId in self.assistant_ids():
            return
        rules = [r["text"] for r in self.rules() if r.get("on")]
        # A loose end can sit in the report before a closing line.
        text = "\n\n".join(t for t in (p.priorText, p.finalText) if t) or p.finalText
        found = detect(
            text,
            p.ended,
            rules,
            Checks(jev=self._jev(), model=self._model()),
            acting=self.acting(p.sessionId),
            late=p.late,
        ) or report(text, p.ended)
        tail = (text or "")[-TAIL_CHARS:]
        if found is None:
            self.found_nothing(p.turnId, tail)
            return
        self.feed(
            LooseEnd(
                sessionId=p.sessionId,
                turnId=p.turnId,
                at=p.at if p.at is not None else time.time(),
                late=p.late,
                items=[Part(**i) for i in found.items],
                reason=found.reason,
                found=found.found,
                rule=found.rule,
                draft=found.draft,
                tail=tail,
                acting=found.acting,
            )
        )

    def _check_ask(
        self, ask: dict[str, Any], questions: list[dict[str, Any]], rules: list[dict[str, Any]]
    ) -> None:
        model = self._model()
        matches = None
        if model is not None:
            try:
                matches = ask_reply(model(ask_system(rules), ask_user(ask, questions)))
            except ModelUnavailable:
                matches = None
        found = MODEL_FAILED if matches is None else match_ask(questions, rules, matches)
        self.matched(ASK + ask["askId"], found)

    def _model(self) -> Callable[[str, str], str] | None:
        model = self.hage.model
        if model is None:
            return None
        chosen = self.hage.settings.get("looseEndModel")
        name = None if chosen in (None, "", DAEMON_MODEL) else chosen
        return lambda system, user: model.complete(system, user, model=name)

    def _jev(self) -> Callable[[str], JevAnswer | None] | None:
        key = jev_key()
        if key is None or self.hage.model is None:
            return None

        def ask(text: str) -> JevAnswer | None:
            try:
                return jev_answer(jev_post(key, jev_body(text)))
            except Refused:
                if not self.refused:
                    self.refused = True
                    self.hage.status("jev", REFUSED, tone="caution")
                return None
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.hage.log.warning("Jev did not answer: %s: %s", type(exc).__name__, exc)
                return None

        return ask


def register_detection(
    hage: Hage,
    feed: Callable[[LooseEnd], bool],
    assistant_ids: Callable[[], set[str]] = set,
    acting: Callable[[str], list[dict[str, Any]]] = lambda sid: [],
    matched: Callable[[str, dict[str, Any] | None], Any] = lambda item_id, m: None,
    found_nothing: Callable[[str, str], Any] = lambda turn_id, tail: None,
) -> Detection:
    d = Detection(hage, feed, assistant_ids, acting, matched, found_nothing)
    hage.on("turn.ended", d.turn_ended)
    hage.rpc("promotionRules", d.get_rules, params=Nothing, result=Rules, web=True, public=True)
    hage.rpc("setPromotionRules", d.set_rules, params=Rules, result=Rules, web=True)
    hage.rpc("detecting", d.detecting, params=Nothing, result=Detecting, web=True)
    hage.doctor.feature(
        "looseEndModel",
        "Assistant: typed loose ends, promotion rules and prepared replies",
        impact="a loose end is found by the regex alone (Jev is not asked): its kind is a"
        " guess, no promotion rule applies, and no reply is prepared",
        needs=("model",),
        group="inference",
    )
    return d
