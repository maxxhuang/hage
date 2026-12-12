"""The accuracy checks of the Session ask (#576, ADR 0008; #609, #624) and of the Subject's task (#625), on a copy of a hage store.

    uv run --directory app python ../scripts/session-ask-accuracy.py copy OUT
    uv run --directory app python ../scripts/session-ask-accuracy.py request OUT [--turns 60]
    uv run --directory app python ../scripts/session-ask-accuracy.py asks OUT [--sessions 20]
    uv run --directory app python ../scripts/session-ask-accuracy.py labelled OUT [--variants a,b]
    uv run --directory app python ../scripts/session-ask-accuracy.py subjects OUT [--task NAME]
    uv run --directory app python ../scripts/session-ask-accuracy.py sizes OUT
    uv run --directory app python ../scripts/session-ask-accuracy.py limit OUT [--count 10]

`copy` takes a copy of the store (default `~/.hage/hage.db`, opened read-only) into OUT/hage.db.
The other modes read a store (`--store`, default OUT/hage.db) and the transcripts it names; they
never talk to a daemon.

A prompt is a named variant (`--current`, `--prior`, `--variants`):
- `current`: REQUEST_SYSTEM in the working tree.
- `prior-623`: the prompt before #623 (PRIOR_SYSTEM below).
- `pre-609`, `main`: the prompt before #609, and on main before #624 (`session-ask-prompts/`).
- `pre-838`: the prompt on main before #838 (the handoff example, `session-ask-prompts/`).
- `without-workflow`, `without-control`, `without-handoff`: `current` minus one keep rule.

- `request`: the prior prompt and the current prompt, chained over the newest human turns, side by
  side, with the measured cost of each call. The Request must not get worse. It reports the
  Session ask's words under each prompt, and how many replies the word limit rejects.
- `asks`: for each session, the Session ask under the current prompt and under the prior one
  (each chained over the session's human turns, as the daemon does) and the fallback (the first
  turn's Request, else the first human message), in a random order per session. A person rates
  the file; `key.json` says which is which. `stats.md` has the word counts and rejections, and
  `asks.jsonl` each session's turns with both prompts' Request and Session ask after each.
  `--min-turns` picks longer sessions; `--skip` leaves out the sessions of an earlier `key.json`;
  `--only` keeps the session ids listed in a file. The fallback is `fallback_request`: the first
  Request that names work (not a handoff pointer, not a control message), else the first handoff
  pointer, else the first human message; `stats.md` also shows the fallback of the prior line (the
  first Request, as main showed it).
- `labelled`: the labelled turns (`--labels PATH`, JSON lines with session, offset, label `keep` or
  `replace`, and a kind). Each turn runs once under each variant, from the Session ask the store
  has before it, so the variants are compared on the same context. A keep label is right when the
  ask stays; a replace label is right when it changes. Without `--variants` it writes only
  `turns.md`, the turns as the labeller sees them. It reports the missed replaces and wrong
  replaces of each variant, and for each keep rule the turns it fixes and breaks. `--samples 2`
  answers each turn twice: two identical prompts disagree on some turns, so a gap of one or two
  is noise.

- `subjects`: for sampled sessions of a few tasks (the `--task` names, else the four with the most
  sessions), the Subject under the prompt before #625 (no task line) and under the current one
  (the task's description first), each on the whole transcript, the daemon's own
  `subject_title`. Two blinded Subjects per session in `subjects.md`; `key.json` says which is
  which. `stats.md` has the word counts, how many Subjects repeat their task's words, and how
  alike the Subjects of one task are. `subjects.jsonl` has every value and its cost.
- `sizes`: every session's whole transcript as the Subject call renders it, and how many pass
  `SUBJECT_BUDGET`. It writes `sizes.md` and `sizes.jsonl`. It makes no model call.
- `limit`: the Subject of sessions over `SUBJECT_BUDGET`, sampled evenly by size from the smallest
  over the budget to the largest. Each gets the Subject with the budget and with it lifted, blinded
  in `limit.md`; `key.json` says which is which, `limit-stats.md` has the cost and the bytes sent.
  Run `sizes` first.

Every mode prints its total cost. Put OUT outside the repo: the output holds what sessions said.
The labelled file holds only ids, labels and kinds, never the turns' text.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import random
import re
import sqlite3
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest import mock

from hage.agents import registry
from hage.extension_host import BUILTINS
from hage.inference import (
    DEFAULT_MODEL,
    REQUEST_BYTES,
    REQUEST_SOURCES,
    REQUEST_SYSTEM,
    SESSION_ASK_WORDS,
    ClaudeCliDriver,
    Inference,
    _clip,
    _cut,
    _parse,
    _phrase,
    render,
)
from hage.handoff_text import fallback_request
from hage.paths import Paths
from hage.turns import READ_BUDGET, read_range

# REQUEST_SYSTEM before #623: a widening that does not fit replaces the Session ask.
PRIOR_SYSTEM = """You are given the messages that asked for one turn of an AI coding-agent
session: the prompt that started it and any steering sent while it ran, oldest first. A first
line "Session ask so far: ..." restates what the human asked for in the earlier turns.

"request": say what this turn was asked for, as one imperative phrase of under 16 words, for
example "fix the cache key in prose.py and keep the tests green". Rules:
- Report only what the messages ask; do not say whether it was done.
- Name the concrete thing (a file, a command, a ticket) when the messages name one.
- Turn a question into an imperative: "any issues with the 3 DCs?" is "check whether the 3 DCs
  have issues". Never copy a question as written.
- A slash command or a scheduled prompt is the command as written, with its arguments:
  "/implement-spec 397", not "implement spec 397".
- If the messages ask for nothing you can name, write exactly: no request

"session_ask": say what the human has asked for across the whole session, as one imperative
phrase of at most 10 words. Restate what the human asked; never guess a goal; a question is an
imperative here too. Leave out workflow steps (commit, merge, push, clean up, open a PR) and
agent commands (/context, /exit): they are not the ask, so a turn that asks only for those
leaves the ask so far as it is. Count the words: 11 or more is wrong. With a session ask so far:
- keep it word for word when this turn is a follow-up, a detail or a question about the same
  ask, or a step that serves it (re-run, check, verify, try another way);
- widen it when the human adds a second thing to do in the same work: one short phrase that
  names both. If both do not fit in 10 words, keep the earlier ask and shorten it; the new thing
  gets at most one word;
- replace it when the human moves to different work: the earlier ask is done, dropped, or not
  served by this turn, as when the turn asks about another system, tool or problem. Then say
  only the ask the human is on now. A step that serves the earlier ask never replaces it.
Never reword it for any other reason. With none so far, write it from this turn's messages.

Reply with JSON only: {"request": "<the phrase>", "session_ask": "<the phrase>"}"""
PRIOR_WORDS = 10

# SUBJECT_SYSTEM before #625: no task line in the prompt.
PRIOR_SUBJECT_SYSTEM = """You are given the complete transcript of one AI coding-agent session,
oldest first, already condensed to one line per record.

Name what this session HAS BEEN FOR across its whole span, as a NOUN PHRASE of 2 to 5
words. Rules:
- A noun phrase only: no verb, no "-ing" word, no sentence.
- Lead with the most specific named thing the session works on (a repo, file, system,
  ticket or question), exactly as the transcript spells it.
- Do not describe progress, state, or completion.
- If the transcript does not show a subject, write exactly: no subject in the transcript

Reply with JSON only: {"title": "<the noun phrase>"}"""
WHOLE_FILE = 1 << 40
SUBJECT_TASKS = 4
SUBJECT_STOP_WORDS = frozenset(
    "the and for with from that this into your about work new via over how what when "
    "session sessions task tasks".split()
)


PROMPT_DIR = Path(__file__).parent / "session-ask-prompts"
SNAPSHOTS = {"pre-609": "pre-609.txt", "main": "main-b5aac1c8.txt", "pre-838": "pre-838.txt"}
# The keep rules of `session_ask`, as the prompt words them. `without-<rule>` removes one.
RULES = {
    "workflow": (
        "Leave out workflow steps (commit, merge, push, clean up, open a PR, handoff) and agent "
        "commands (/context, /exit): they are not the ask, so a turn that asks only for those "
        "leaves the ask so far as it is."
    ),
    "handoff": (
        "A turn that only points to a handoff file or to earlier work (continue from handoff.md, "
        "resume the prior session) is not the ask either: it keeps the ask so far."
    ),
    "control": (
        'A control message to the agent (stop, continue, resume, "that message was for your '
        'parent", a status question) is not the ask either: it never replaces it or leaves it '
        "out, so the ask so far stays as it is."
    ),
}

COPY = "hage.db"


def without(system: str, sentence: str) -> str:
    """The prompt with one sentence taken out, whatever its line breaks."""
    pattern = r"\s+".join(re.escape(word) for word in sentence.split())
    cut, found = re.subn(pattern, "", system)
    if found != 1:
        raise SystemExit(f"the rule appears {found} times in the prompt, not once: {sentence[:50]}")
    return re.sub(r"(?<=\S) {2,}(?=\S)", " ", cut)


def prompt(name: str) -> str:
    if name == "current":
        return REQUEST_SYSTEM
    if name == "prior-623":
        return PRIOR_SYSTEM
    if name in SNAPSHOTS:
        return (PROMPT_DIR / SNAPSHOTS[name]).read_text().rstrip("\n")
    if name.startswith("without-") and name.removeprefix("without-") in RULES:
        return without(REQUEST_SYSTEM, RULES[name.removeprefix("without-")])
    raise SystemExit(
        f"unknown prompt variant {name!r}: current, prior-623, pre-609, main, "
        + ", ".join(f"without-{rule}" for rule in RULES)
    )


def copy(out: Path, db: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dst = sqlite3.connect(out / COPY)
    src.backup(dst)
    dst.close()
    src.close()
    print(f"copied {db} to {out / COPY}")


class Journal:
    """Each session's answer, appended as it finishes; a rerun skips what is already there."""

    def __init__(self, path: Path) -> None:
        self.done: dict[str, Any] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                row = json.loads(line)
                self.done[row["key"]] = row["value"]
        self.path = path
        self.lock = threading.Lock()

    def put(self, key: str, value: Any) -> None:
        with self.lock:
            self.done[key] = value
            with self.path.open("a") as log:
                log.write(json.dumps({"key": key, "value": value}) + "\n")


def prompt_key(current: str, prior: str, session_id: str) -> str:
    shas = [hashlib.sha1(prompt(v).encode()).hexdigest()[:10] for v in (current, prior)]
    return "|".join([*shas, session_id])


class Run:
    """The copy, the agents' readers, and a model driver that adds up what it cost."""

    def __init__(self, store: Path) -> None:
        if store.is_dir():
            store = store / COPY
        if not store.exists():
            raise SystemExit(f"no store at {store}: run `copy` first")
        self.store = store
        self._conns = threading.local()
        # A scratch home: the built-in agents only, nothing of a live home.
        self.adapters = registry(Paths.resolve(tempfile.mkdtemp(prefix="ask-accuracy-")))[0]
        self.driver = ClaudeCliDriver(os.environ.get("HAGE_MODEL") or DEFAULT_MODEL)
        self.inference = Inference(self.driver)
        self.cost = 0.0
        self.unpriced = 0
        self.calls = 0
        self._lock = threading.Lock()

    @property
    def db(self) -> sqlite3.Connection:
        """One read-only connection per thread: the workers read the copy at once."""
        if not hasattr(self._conns, "db"):
            conn = sqlite3.connect(f"file:{self.store}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            self._conns.db = conn
        return self._conns.db

    def measure(self) -> float | None:
        measured = self.inference.measured()
        cost = measured[0] if measured else None
        with self._lock:
            self.calls += 1
            if cost is None:
                self.unpriced += 1
            else:
                self.cost += cost
        return cost

    def updates(self, t: sqlite3.Row) -> list[dict[str, Any]]:
        adapter = self.adapters.get(t["agent_type"])
        if adapter is None or not t["transcript_path"]:
            return []
        try:
            got, _ = read_range(
                adapter,
                t["transcript_path"],
                t["inode"],
                t["start_offset"],
                t["end_offset"],
                READ_BUDGET,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"skip {t['session_id']}@{t['start_offset']}: {exc}", file=sys.stderr)
            return []
        return got

    def human_turns(self, session_id: str) -> list[sqlite3.Row]:
        return self.db.execute(
            """SELECT t.*, s.agent_type, s.transcript_path FROM activity_turn t
               JOIN session s USING (session_id)
               WHERE t.session_id = ? AND t.source = 'human' AND t.end_offset IS NOT NULL
               ORDER BY t.start_offset""",
            (session_id,),
        ).fetchall()

    def total(self) -> str:
        unpriced = f", {self.unpriced} calls not priced at list" if self.unpriced else ""
        return f"{self.calls} model calls, ${self.cost:.4f}{unpriced}"


def asked_text(updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        u
        for u in updates
        if u.get("sessionUpdate") == "user_message_chunk"
        and u.get("provenance", "human") in REQUEST_SOURCES
    ]


class Step:
    """One call of a prompt and its limit: what the daemon keeps, and what the model said."""

    def __init__(
        self,
        request: str | None,
        ask: str | None,
        raw: str | None,
        rejected: bool,
        cost: float | None,
        control: bool = False,
    ):
        self.request, self.ask, self.raw, self.rejected, self.cost, self.control = (
            request,
            ask,
            raw,
            rejected,
            cost,
            control,
        )


def step(run: Run, system: str, limit: int, updates: list[dict[str, Any]], ask: str | None) -> Step:
    body = _cut(render(asked_text(updates)).splitlines(), REQUEST_BYTES)
    if ask:
        body = f"Session ask so far: {_clip(ask, 400)}\n\n{body}"
    reply = _parse(run.driver.complete(system, body))
    cost = run.measure()
    raw = _phrase(reply.get("session_ask"))
    rejected = bool(raw and len(raw.split()) > limit)
    return Step(
        _phrase(reply.get("request")),
        (None if rejected else raw) or ask,
        raw,
        rejected,
        cost,
        reply.get("control") is True,
    )


def words(text: str | None) -> int:
    return len((text or "").split())


def ask_stats(label: str, asks: list[str | None], rejected: int, calls: int, limit: int) -> str:
    counts = [words(a) for a in asks if a]
    mean = sum(counts) / max(len(counts), 1)
    return (
        f"{label} (limit {limit}): {len(counts)} asks, mean {mean:.1f} words,"
        f" max {max(counts, default=0)}; {rejected} of {calls} replies rejected by the limit."
    )


def request_check(
    out: Path, store: Path, n: int, per_session: int, current: str, prior: str, workers: int
) -> None:
    """The newest closed human turns, at most `per_session` from each session, in order, so the
    new prompt reads a Session ask the way it would in the daemon (the earlier turn's)."""
    out.mkdir(parents=True, exist_ok=True)
    run = Run(store)
    old_system, new_system = prompt(prior), prompt(current)
    sessions = [
        r["session_id"]
        for r in run.db.execute(
            """SELECT session_id, MAX(started_at) AS at FROM activity_turn
               WHERE source = 'human' AND end_offset IS NOT NULL
               GROUP BY session_id ORDER BY at DESC"""
        )
    ]

    journal = Journal(out / "chains.jsonl")

    def chain(session_id: str) -> list[dict[str, Any]]:
        key = prompt_key(current, prior, session_id)
        if key not in journal.done:
            journal.put(key, chain_once(session_id))
        return journal.done[key]

    def chain_once(session_id: str) -> list[dict[str, Any]]:
        out_rows: list[dict[str, Any]] = []
        old_ask: str | None = None
        new_ask: str | None = None
        for t in run.human_turns(session_id)[-per_session:]:
            updates = run.updates(t)
            if not asked_text(updates):
                continue
            old = step(run, old_system, PRIOR_WORDS, updates, old_ask)
            new = step(run, new_system, SESSION_ASK_WORDS, updates, new_ask)
            old_ask, new_ask = old.ask, new.ask
            out_rows.append(
                {
                    "session": session_id,
                    "offset": t["start_offset"],
                    "asked": render(asked_text(updates))[:300],
                    "old": old.request,
                    "new": new.request,
                    "oldAsk": old.ask,
                    "newAsk": new.ask,
                    "oldRaw": old.raw,
                    "newRaw": new.raw,
                    "oldRejected": old.rejected,
                    "newRejected": new.rejected,
                    "same": (old.request or "").strip().lower()
                    == (new.request or "").strip().lower(),
                    "oldCost": old.cost,
                    "newCost": new.cost,
                }
            )
        return out_rows

    rows: list[dict[str, Any]] = []
    for batch in _batches(sessions, workers):
        if len(rows) >= n:
            break
        for got in _map(chain, batch, workers):
            rows += got
        print(f"{len(rows)}/{n} turns", file=sys.stderr)
    rows = rows[:n]
    (out / "request.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    old_costs = [r["oldCost"] for r in rows if r["oldCost"] is not None]
    new_costs = [r["newCost"] for r in rows if r["newCost"] is not None]
    lines = [
        f"# Request and Session ask: {prior} prompt vs {current} prompt",
        "",
        f"{len(rows)} turns; {sum(r['same'] for r in rows)} the same Request text; {run.total()}.",
        f"Mean cost per call: {prior} ${sum(old_costs) / max(len(old_costs), 1):.5f},"
        f" {current} ${sum(new_costs) / max(len(new_costs), 1):.5f}.",
        ask_stats(
            f"Session ask, {prior} prompt",
            [r["oldRaw"] for r in rows],
            sum(r["oldRejected"] for r in rows),
            len(rows),
            PRIOR_WORDS,
        ),
        ask_stats(
            f"Session ask, {current} prompt",
            [r["newRaw"] for r in rows],
            sum(r["newRejected"] for r in rows),
            len(rows),
            SESSION_ASK_WORDS,
        ),
        "",
        f"| # | asked (cut) | {prior} Request | {current} Request | {prior} Session ask |"
        f" {current} Session ask |",
        "|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(rows, 1):
        cells = [
            str(i),
            r["asked"],
            r["old"] or "—",
            r["new"] or "—",
            r["oldRaw"] or "—",
            r["newRaw"] or "—",
        ]
        if r["same"]:
            cells[3] = "(same)"
        lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    (out / "request.md").write_text("\n".join(lines) + "\n")
    print(f"wrote {out / 'request.md'}: {run.total()}")


def asks_check(
    out: Path,
    store: Path,
    n: int,
    min_turns: int,
    max_turns: int,
    seed: int,
    skip: set[str],
    current: str,
    prior: str,
    workers: int,
    only: set[str] | None = None,
) -> None:
    """Sessions with `min_turns` to `max_turns` closed human turns, newest first; each Session ask
    is a call chained over all of the session's turns, as a Whole-session read makes it. `only`
    keeps the listed sessions. A session whose Session ask ends empty is still listed."""
    out.mkdir(parents=True, exist_ok=True)
    run = Run(store)
    old_system, new_system = prompt(prior), prompt(current)
    picked = [
        s
        for s in run.db.execute(
            """SELECT t.session_id, COUNT(*) AS n, MAX(t.started_at) AS at,
                      s.cwd, s.name, s.description FROM activity_turn t
               JOIN session s USING (session_id)
               WHERE t.source = 'human' AND t.end_offset IS NOT NULL
               GROUP BY t.session_id HAVING n BETWEEN ? AND ? ORDER BY at DESC""",
            (min_turns, max_turns),
        ).fetchall()
        if s["session_id"] not in skip and (only is None or s["session_id"] in only)
    ]
    rng = random.Random(seed)
    journal = Journal(out / "chains.jsonl")

    def chain(s: sqlite3.Row) -> dict[str, Any] | None:
        key = prompt_key(current, prior, s["session_id"])
        if key in journal.done:
            got = journal.done[key]
            return None if got is None else {**got, "session": s}
        got = chain_once(s)
        journal.put(key, None if got is None else {**got, "session": None})
        return got

    def chain_once(s: sqlite3.Row) -> dict[str, Any] | None:
        old_ask, new_ask, first_message, said = None, None, None, []
        requests: list[tuple[str | None, bool]] = []
        steps: list[dict[str, Any]] = []
        for t in run.human_turns(s["session_id"]):
            updates = run.updates(t)
            asked = asked_text(updates)
            if not asked:
                continue
            said.append(render(asked).replace("\n", " ")[:200])
            old = step(run, old_system, PRIOR_WORDS, updates, old_ask)
            new = step(run, new_system, SESSION_ASK_WORDS, updates, new_ask)
            old_ask, new_ask = old.ask, new.ask
            steps.append(
                {
                    "asked": render(asked)[:1500],
                    "oldRequest": old.request,
                    "newRequest": new.request,
                    "oldRaw": old.raw,
                    "newRaw": new.raw,
                    "oldAsk": old.ask,
                    "newAsk": new.ask,
                    "oldRejected": old.rejected,
                    "newRejected": new.rejected,
                    "cost": sum(c for c in (old.cost, new.cost) if c),
                }
            )
            requests.append((t["request"] or new.request, new.control))
            if first_message is None:
                first_message = (asked[0].get("content") or {}).get("text", "")
        if not said:
            return None
        return {
            "session": s,
            "said": said,
            "steps": steps,
            "old": old_ask,
            "new": new_ask,
            "fallbackPrior": _fallback(requests[0][0] if requests else None, first_message),
            "fallback": _fallback(fallback_request(requests), first_message),
        }

    items, key = [], {}
    olds: list[str | None] = []
    news: list[str | None] = []
    fallbacks: list[tuple[str, str]] = []
    detail: list[dict[str, Any]] = []
    for batch in _batches(picked, workers):
        if len(items) >= n:
            break
        for got in _map(chain, batch, workers):
            if got is None or len(items) >= n:
                continue
            s, said, steps = got["session"], got["said"], got["steps"]
            label = f"S{len(items) + 1}"
            olds.append(got["old"])
            news.append(got["new"])
            detail.append({"label": label, "session": s["session_id"], "turns": steps})
            fallbacks.append((got["fallbackPrior"], got["fallback"]))
            trio = [
                ("current", f"≈ {got['new']}" if got["new"] else "(empty: no Session ask)"),
                ("prior", f"≈ {got['old']}" if got["old"] else "(empty: no Session ask)"),
                ("fallback", got["fallback"]),
            ]
            rng.shuffle(trio)
            key[label] = {
                "A": trio[0][0],
                "B": trio[1][0],
                "C": trio[2][0],
                "session": s["session_id"],
            }
            items.append((label, s, said, trio))
        print(f"{len(items)}/{n} sessions", file=sys.stderr)
    lines = [
        f"# Session ask ({current}, {prior}) vs fallback: rate each session",
        "",
        "For each session, which line tells you better what you asked for across the session?",
        "Write A, B, C or = after **Better:**. `key.json` says which line is which;",
        "read it only after you rate.",
        "",
        f"{len(items)} sessions; {run.total()}.",
    ]
    for label, s, said, trio in items:
        where = " · ".join(x for x in (Path(s["cwd"] or "").name, s["name"]) if x)
        lines += ["", f"## {label} ({where}, {len(said)} human turns)", ""]
        lines += [
            f"- you said: {_cell(m)}"
            for m in (said[:3] + (["…"] if len(said) > 4 else []) + said[3:][-1:])
        ]
        lines += [f"- **{c}:** {trio[i][1]}" for i, c in enumerate("ABC")]
        lines += ["", "**Better:** "]
    (out / "asks.md").write_text("\n".join(lines) + "\n")
    tally = {
        "old": [sum(d["oldRejected"] for s in detail for d in s["turns"]), 0],
        "new": [sum(d["newRejected"] for s in detail for d in s["turns"]), 0],
    }
    tally["old"][1] = tally["new"][1] = sum(len(d["turns"]) for d in detail)
    stats = [
        f"# Session ask: {prior} prompt vs {current} prompt",
        "",
        ask_stats(f"{prior}", olds, tally["old"][0], tally["old"][1], PRIOR_WORDS),
        ask_stats(f"{current}", news, tally["new"][0], tally["new"][1], SESSION_ASK_WORDS),
        "",
        f"| session | {prior} ask | {current} ask | {prior} fallback | {current} fallback |",
        "|---|---|---|---|---|",
    ]
    for (label, *_), o, n_, (fb_old, fb_new) in zip(items, olds, news, fallbacks, strict=True):
        stats.append(
            f"| {label} | {_cell(o or '—')} | {_cell(n_ or '—')} "
            f"| {_cell(fb_old)} | {_cell(fb_new)} |"
        )
    (out / "stats.md").write_text("\n".join(stats) + "\n")
    print("\n".join(stats[2:4]))
    (out / "key.json").write_text(json.dumps(key, indent=2) + "\n")
    (out / "asks.jsonl").write_text("".join(json.dumps(d) + "\n" for d in detail))
    print(f"wrote {out / 'asks.md'} and {out / 'key.json'}: {run.total()}")


def _fallback(request: str | None, first_message: str | None) -> str:
    """The Session ask's fallback line: the Request given, else the first message as written."""
    if request:
        return f"≈ {request}"
    return f"you wrote: {' '.join((first_message or '').split())}"


def _batches(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _map(fn: Any, batch: list[Any], workers: int) -> list[Any]:
    """`fn` over `batch` in parallel, in order: each session's chain is sequential inside."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, batch))


def _norm(text: str | None) -> str:
    return " ".join((text or "").split()).lower()


ASK_STOP_WORDS = frozenset(
    "a an the of to in on for and or with by from at as is are be it this that our your my me we "
    "you i do not no per if then so".split()
)


def _tokens(text: str | None) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in ASK_STOP_WORDS}


def moved(before: str | None, ask: str | None) -> bool:
    """Whether a Session ask changed in content. A dropped word is not a change; an added word,
    or a Jaccard similarity under one half, is."""
    if _norm(ask) == _norm(before):
        return False
    old, new = _tokens(before), _tokens(ask)
    if not new or new - old:
        return True
    return len(old & new) / len(old | new) < 0.5


def labelled_check(
    out: Path, store: Path, labels_path: Path, variants: list[str], samples: int
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    run = Run(store)
    labels = [json.loads(line) for line in labels_path.read_text().splitlines() if line.strip()]
    items: list[dict[str, Any]] = []
    for lab in labels:
        turns = run.human_turns(lab["session"])
        at = [i for i, t in enumerate(turns) if t["start_offset"] == lab["offset"]]
        if len(at) != 1 or at[0] == 0:
            raise SystemExit(
                f"{lab['id']}: no turn after the first at {lab['session']}@{lab['offset']}"
            )
        before = turns[at[0] - 1]["session_ask"]
        if not before:
            raise SystemExit(f"{lab['id']}: the store has no Session ask before this turn")
        updates = run.updates(turns[at[0]])
        if not asked_text(updates):
            raise SystemExit(f"{lab['id']}: the turn has no message the Request reads")
        items.append({**lab, "before": before, "updates": updates})
    turns_md = ["# Labelled turns", ""]
    for it in items:
        turns_md += [
            f"## {it['id']}: {it.get('label', '?')} ({it.get('kind', '')})",
            "",
            f"- Session ask before: {_cell(it['before'])}",
            f"- asked: {_cell(render(asked_text(it['updates'])))[:600]}",
            "",
        ]
    (out / "turns.md").write_text("\n".join(turns_md) + "\n")
    if not variants:
        print(f"wrote {out / 'turns.md'} for {len(items)} turns; no model calls")
        return
    # Each answer is cached by prompt text, variant, turn and sample: an edited prompt is asked
    # again, and a rerun costs nothing.
    cache_path = out / "labelled-cache.jsonl"
    cache: dict[tuple[str, str, str, int], dict[str, Any]] = {}
    if cache_path.exists():
        for line in cache_path.read_text().splitlines():
            row = json.loads(line)
            cache[(row["variant"], row["sha"], row["id"], row.get("sample", 1))] = row
    shas = {v: hashlib.sha1(prompt(v).encode()).hexdigest()[:10] for v in variants}
    with cache_path.open("a") as log:
        for sample in range(1, samples + 1):
            for variant in variants:
                for it in items:
                    key = (variant, shas[variant], it["id"], sample)
                    if key in cache:
                        continue
                    got = step(run, prompt(variant), SESSION_ASK_WORDS, it["updates"], it["before"])
                    row = {
                        "variant": variant,
                        "sha": shas[variant],
                        "id": it["id"],
                        "sample": sample,
                        "ask": got.ask,
                        "rejected": got.rejected,
                        "cost": got.cost or 0.0,
                    }
                    cache[key] = row
                    log.write(json.dumps(row) + "\n")
                    log.flush()
                    print(f"{variant} {it['id']} sample {sample}", file=sys.stderr)
    rows = {
        (v, s): {it["id"]: cache[(v, shas[v], it["id"], s)] for it in items}
        for v in variants
        for s in range(1, samples + 1)
    }
    for by_id in rows.values():
        for it in items:
            by_id[it["id"]]["changed"] = moved(it["before"], by_id[it["id"]]["ask"])
    spent = sum(r["cost"] for by_id in rows.values() for r in by_id.values())
    (out / "labelled.jsonl").write_text(
        "".join(
            json.dumps(
                {
                    "id": it["id"],
                    "label": it.get("label"),
                    "variant": v,
                    "sample": s,
                    **rows[(v, s)][it["id"]],
                }
            )
            + "\n"
            for it in items
            for v in variants
            for s in range(1, samples + 1)
        )
    )
    keeps = sum(it.get("label") == "keep" for it in items)
    replaces = sum(it.get("label") == "replace" for it in items)
    lines = [
        "# Labelled turns: Session ask keep or replace",
        "",
        f"{len(items)} turns ({keeps} keep, {replaces} replace); {samples} sample(s) per variant;"
        f" ${spent:.4f} for the answers in the cache.",
        "",
        "A keep turn is wrong when the Session ask moves (a wrong replace): a word added, or a"
        " Jaccard similarity under 0.5. A replace turn is wrong when the ask stays (a missed"
        " replace). A dropped word is not a move.",
        "",
        "| variant | prompt sha | sample | missed replace | wrong replace | replies rejected |",
        "|---|---|---|---|---|---|",
    ]
    for v in variants:
        for s in range(1, samples + 1):
            rs = rows[(v, s)]
            missed = sum(
                1 for it in items if it.get("label") == "replace" and not rs[it["id"]]["changed"]
            )
            wrong = sum(1 for it in items if it.get("label") == "keep" and rs[it["id"]]["changed"])
            rejected = sum(r["rejected"] for r in rs.values())
            lines.append(f"| {v} | {shas[v]} | {s} | {missed} | {wrong} | {rejected} |")
    lines += [
        "",
        "| rule | sample | turns it fixes | turns it breaks | adds a wrong replace |"
        " decision by the rule |",
        "|---|---|---|---|---|---|",
    ]
    for rule in RULES:
        for s in range(1, samples + 1):
            if ("current", s) not in rows or (f"without-{rule}", s) not in rows:
                continue
            cur, off = rows[("current", s)], rows[(f"without-{rule}", s)]
            fixed = sum(
                1
                for it in items
                if it.get("label") == "keep"
                and off[it["id"]]["changed"]
                and not cur[it["id"]]["changed"]
            )
            broken = sum(
                1
                for it in items
                if it.get("label") == "replace"
                and not cur[it["id"]]["changed"]
                and off[it["id"]]["changed"]
            )
            added = sum(
                1
                for it in items
                if it.get("label") == "keep"
                and cur[it["id"]]["changed"]
                and not off[it["id"]]["changed"]
            )
            verdict = "remove" if broken > fixed else "keep"
            lines.append(f"| {rule} | {s} | {fixed} | {broken} | {added} | {verdict} |")
    if samples > 1:
        for v in variants:
            noise = [
                it["id"]
                for it in items
                if rows[(v, 1)][it["id"]]["changed"] != rows[(v, 2)][it["id"]]["changed"]
            ]
            lines += [
                "",
                f"Noise floor, {v}: samples 1 and 2 disagree on {len(noise)} of {len(items)} turns"
                f" ({', '.join(noise)}).",
            ]
    lines += ["", "| id | label | kind | before | " + " | ".join(variants) + " |"]
    lines.append("|---|---|---|---|" + "---|" * len(variants))
    for it in items:
        cells = [
            it["id"],
            it.get("label", ""),
            it.get("kind", ""),
            _cell(_clip(it["before"], 80)),
        ] + [
            _cell(_clip(rows[(v, 1)][it["id"]]["ask"] or "—", 80))
            + (" *" if rows[(v, 1)][it["id"]]["changed"] else "")
            for v in variants
        ]
        lines.append("| " + " | ".join(cells) + " |")
    (out / "labelled.md").write_text("\n".join(lines) + "\n")
    print(f"wrote {out / 'labelled.md'}: {run.total()}")


class ScriptModel:
    """The daemon's model as the extension sees it: `complete` adds the call's cost up."""

    def __init__(self, run: Run) -> None:
        self.run = run

    def complete(self, system: str, user: str, kind: str | None = None) -> str:
        reply = self.run.driver.complete(system, user)
        self.run.measure()
        return reply

    def render(self, updates: list[dict[str, Any]]) -> str:
        return render(updates)


class SizedModel(ScriptModel):
    """A ScriptModel that also keeps the bytes of the last user message it sent."""

    sent = 0

    def complete(self, system: str, user: str, kind: str | None = None) -> str:
        self.sent = len(user.encode())
        return super().complete(system, user, kind)


def _content(text: str | None) -> set[str]:
    words = re.findall(r"[a-z0-9][a-z0-9_.-]*", (text or "").lower())
    return {w for w in words if len(w) > 2 and w not in SUBJECT_STOP_WORDS}


def _share(part: set[str], whole: set[str]) -> float:
    return len(part & whole) / len(part) if part else 0.0


def _alike(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _subject_tasks(run: Run, names: list[str]) -> list[sqlite3.Row]:
    if names:
        marks = ",".join("?" * len(names))
        return run.db.execute(
            f"""SELECT t.task_id, t.name, t.description FROM task t
                WHERE t.name IN ({marks})""",
            names,
        ).fetchall()
    return run.db.execute(
        """SELECT t.task_id, t.name, t.description FROM task t
           JOIN session s USING (task_id) GROUP BY t.task_id
           ORDER BY COUNT(*) DESC LIMIT ?""",
        (SUBJECT_TASKS,),
    ).fetchall()


def _whole_transcript(run: Run, s: sqlite3.Row) -> list[dict[str, Any]] | None:
    adapter = run.adapters.get(s["agent_type"])
    if adapter is None or not s["transcript_path"] or not os.path.exists(s["transcript_path"]):
        return None
    try:
        return adapter.read_session(s["transcript_path"], None, WHOLE_FILE).updates
    except Exception as exc:  # noqa: BLE001
        print(f"skip {s['session_id']}: {exc}", file=sys.stderr)
        return None


def _said(updates: list[dict[str, Any]]) -> list[str]:
    lines = render(asked_text(updates)).splitlines()
    if len(lines) > 5:
        lines = lines[:3] + ["…"] + lines[-2:]
    return [_clip(line, 160) for line in lines]


def _metrics(items: list[dict[str, Any]], field: str) -> list[str]:
    subjects = [(i["task"], i["description"], i[field]) for i in items if i[field]]
    counts = [words(title) for _, _, title in subjects]
    shares = [_share(_content(title), _content(desc)) for _, desc, title in subjects if desc]
    by_task: dict[str, list[str]] = {}
    for task, _, title in subjects:
        by_task.setdefault(task, []).append(title)
    distinct = sum(len({t.lower() for t in titles}) for titles in by_task.values())
    sessions = sum(len(titles) for titles in by_task.values())
    pairs = [
        _alike(_content(a), _content(b))
        for titles in by_task.values()
        for i, a in enumerate(titles)
        for b in titles[i + 1 :]
    ]
    return [
        f"{len(subjects)} Subjects, {len(items) - len(subjects)} with none;"
        f" mean {sum(counts) / max(len(counts), 1):.1f} words, max {max(counts, default=0)}.",
        f"Repeats its task (at least half its words are the task's): "
        f"{sum(s >= 0.5 for s in shares)} of {len(shares)};"
        f" mean share {sum(shares) / max(len(shares), 1):.2f}.",
        f"Distinct within a task: {distinct} of {sessions} Subjects are different text;"
        f" mean word overlap between two Subjects of one task"
        f" {sum(pairs) / max(len(pairs), 1):.2f} ({len(pairs)} pairs).",
    ]


def subjects_check(out: Path, names: list[str], per_task: int, seed: int, max_bytes: int) -> None:
    """Sampled sessions of a few tasks: the Subject before #625 and now, each on the whole
    transcript, through the daemon's own `subject_title` (with the old prompt patched in).
    A transcript that renders past `max_bytes` is left out: it is a cost, not a sample."""
    spec = importlib.util.spec_from_file_location(
        "inferred_625", BUILTINS / "inferred" / "daemon.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    run = Run(out)
    rng = random.Random(seed)
    model = ScriptModel(run)
    items: list[dict[str, Any]] = []
    key: dict[str, dict[str, str]] = {}
    left_out: list[str] = []
    detail = (out / "subjects.jsonl").open("w")
    for task in _subject_tasks(run, names):
        sessions = run.db.execute(
            """SELECT session_id, agent_type, transcript_path, cwd, name FROM session
               WHERE task_id = ? AND transcript_path IS NOT NULL ORDER BY session_id""",
            (task["task_id"],),
        ).fetchall()
        rng.shuffle(sessions)
        kept = 0
        for s in sessions:
            if kept >= per_task:
                break
            updates = _whole_transcript(run, s)
            if updates is None:
                continue
            size = len(render(updates).encode())
            if size < mod.MIN_SUBJECT_BYTES:
                continue
            if size > max_bytes:
                left_out.append(f"{task['name']}: {s['session_id']} renders {size} bytes")
                continue
            before = run.cost
            with mock.patch.object(mod, "SUBJECT_SYSTEM", PRIOR_SUBJECT_SYSTEM):
                old = mod.subject_title(model, updates)
            description = task["description"] or ""
            new = mod.subject_title(
                model, updates, " ".join(description.split())[: mod.TASK_CHARS] or None
            )
            label = f"S{len(items) + 1}"
            pair = [("old", old), ("new", new)]
            rng.shuffle(pair)
            key[label] = {
                "A": pair[0][0],
                "B": pair[1][0],
                "session": s["session_id"],
                "task": task["name"],
            }
            items.append(
                {
                    "label": label,
                    "session": s["session_id"],
                    "task": task["name"],
                    "description": description,
                    "cwd": Path(s["cwd"] or "").name,
                    "name": s["name"] or "",
                    "said": _said(updates),
                    "old": old,
                    "new": new,
                    "A": pair[0][1],
                    "B": pair[1][1],
                    "cost": run.cost - before,
                }
            )
            kept += 1
            detail.write(json.dumps(items[-1]) + "\n")
            detail.flush()
            print(f"{len(items)} sessions; {run.total()}", file=sys.stderr)
    detail.close()
    stats = [
        "# Subject: before #625 vs now (the task in the prompt)",
        "",
        f"{len(items)} sessions in {len({i['task'] for i in items})} tasks; {run.total()}.",
        f"Left out, over {max_bytes} bytes rendered: {len(left_out)}"
        + "".join(f"\n- {line}" for line in left_out),
        "",
    ]
    for field, label in (
        ("old", "Before #625 (no task line)"),
        ("new", "Now (task description first)"),
    ):
        stats += [f"## {label}", ""] + [f"- {m}" for m in _metrics(items, field)] + [""]
    (out / "stats.md").write_text("\n".join(stats))
    lines = [
        "# Subject: two blinded Subjects per session",
        "",
        "For each session: which Subject is right for the session, does it repeat the task's words,"
        " and can two Subjects of one task be told apart? `key.json` says which is which; read it"
        " after you rate.",
        "",
        f"{len(items)} sessions; {run.total()}.",
    ]
    for item in items:
        lines += [
            "",
            f"## {item['label']} · task {item['task']} · {item['cwd']} {item['name']}".rstrip(),
            "",
            f"- task: {_cell(_clip(item['description'], 200)) or '—'}",
        ]
        lines += [f"- you said: {_cell(m)}" for m in item["said"]]
        lines += [f"- **A:** {_cell(item['A'] or '—')}", f"- **B:** {_cell(item['B'] or '—')}"]
    (out / "subjects.md").write_text("\n".join(lines) + "\n")
    (out / "key.json").write_text(json.dumps(key, indent=2) + "\n")
    print(f"wrote {out / 'subjects.md'}, {out / 'stats.md'}: {run.total()}")


def _daemon_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "inferred_836", BUILTINS / "inferred" / "daemon.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sizes_check(out: Path) -> None:
    """Every session's whole transcript as the Subject call renders it, and how many of those
    pass the Subject budget. Reads the copy and the transcripts; no model call."""
    mod = _daemon_module()
    run = Run(out)
    sized: list[dict[str, Any]] = []
    for s in run.db.execute(
        """SELECT session_id, agent_type, transcript_path, cwd, name, task_id FROM session
           WHERE transcript_path IS NOT NULL"""
    ).fetchall():
        updates = _whole_transcript(run, s)
        if updates is None:
            continue
        sized.append({"session": s["session_id"], "bytes": len(render(updates).encode())})
    (out / "sizes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in sized))
    usable = sorted(r["bytes"] for r in sized if r["bytes"] >= mod.MIN_SUBJECT_BYTES)
    over = [b for b in usable if b > mod.SUBJECT_BUDGET]
    lines = [
        "# Subject: render sizes against the budget",
        "",
        f"Budget `SUBJECT_BUDGET`: {mod.SUBJECT_BUDGET} bytes. Read {len(sized)} sessions with a"
        f" transcript; {len(usable)} render past MIN_SUBJECT_BYTES ({mod.MIN_SUBJECT_BYTES}).",
        f"Over the budget: {len(over)} of {len(usable)}.",
        f"Largest: {usable[-1] if usable else 0} bytes; median of the usable:"
        f" {usable[len(usable) // 2] if usable else 0} bytes.",
        f"Bytes rendered, all usable sessions: {sum(usable)}; bytes the call sends with the budget:"
        f" {sum(min(b, mod.SUBJECT_BUDGET) for b in usable)}.",
        f"Over-budget sessions: median {over[len(over) // 2] if over else 0} bytes,"
        f" largest {over[-1] if over else 0} bytes.",
    ]
    (out / "sizes.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def limit_check(out: Path, count: int, seed: int) -> None:
    """The Subject of sessions over the budget, with the budget and with it lifted, each on the
    whole transcript and the session's own task line, blinded in `limit.md`."""
    mod = _daemon_module()
    run = Run(out)
    over = [
        r
        for r in map(json.loads, (out / "sizes.jsonl").read_text().splitlines())
        if r["bytes"] > mod.SUBJECT_BUDGET
    ]
    over.sort(key=lambda r: r["bytes"])
    if not over:
        raise SystemExit("no session renders past the budget")
    if count >= len(over):
        picked = over
    else:
        picked = [over[round(i * (len(over) - 1) / (count - 1))] for i in range(count)]
    rng = random.Random(seed)
    model = SizedModel(run)
    items: list[dict[str, Any]] = []
    key: dict[str, dict[str, Any]] = {}
    detail = (out / "limit.jsonl").open("w")
    for r in picked:
        s = run.db.execute(
            """SELECT session_id, agent_type, transcript_path, cwd, name, task_id FROM session
               WHERE session_id = ?""",
            (r["session"],),
        ).fetchone()
        updates = _whole_transcript(run, s)
        task = (
            run.db.execute(
                "SELECT name, description FROM task WHERE task_id = ?", (s["task_id"],)
            ).fetchone()
            if s["task_id"]
            else None
        )
        description = (task["description"] or "") if task else ""
        task_line = " ".join(description.split())[: mod.TASK_CHARS] or None
        results = []
        for name, budget in (("limited", mod.SUBJECT_BUDGET), ("full", 1 << 40)):
            before = run.cost
            error = None
            model.sent = 0
            with mock.patch.object(mod, "SUBJECT_BUDGET", budget):
                try:
                    title = mod.subject_title(model, updates, task_line)
                except Exception as exc:  # noqa: BLE001
                    title, error = None, f"{type(exc).__name__}: {str(exc)[:200]}"
            results.append(
                {
                    "name": name,
                    "title": title,
                    "error": error,
                    "sent": model.sent,
                    "cost": run.cost - before,
                }
            )
            print(f"{name}: {run.total()}", file=sys.stderr)
        pair = list(results)
        rng.shuffle(pair)
        label = f"S{len(items) + 1}"
        key[label] = {
            "A": pair[0]["name"],
            "B": pair[1]["name"],
            "session": s["session_id"],
            "task": task["name"] if task else "",
            "bytes": r["bytes"],
        }
        item = {
            "label": label,
            "session": s["session_id"],
            "task": task["name"] if task else "",
            "description": description,
            "cwd": Path(s["cwd"] or "").name,
            "name": s["name"] or "",
            "bytes": r["bytes"],
            "said": _said(updates),
            "results": results,
            "A": pair[0]["title"],
            "B": pair[1]["title"],
        }
        items.append(item)
        detail.write(json.dumps(item) + "\n")
        detail.flush()
    detail.close()
    lines = [
        "# Subject over the budget: two blinded Subjects per session",
        "",
        "For each session: which Subject is right for the session. `key.json` says which is which;"
        " read it after you rate.",
        "",
        f"{len(items)} sessions; {run.total()}.",
    ]
    for item in items:
        lines += [
            "",
            f"## {item['label']} · {item['bytes']} bytes · task {item['task']}"
            f" · {item['cwd']} {item['name']}".rstrip(),
            "",
            f"- task: {_cell(_clip(item['description'], 200)) or '—'}",
        ]
        lines += [f"- you said: {_cell(m)}" for m in item["said"]]
        lines += [f"- **A:** {_cell(item['A'] or '—')}", f"- **B:** {_cell(item['B'] or '—')}"]
    (out / "limit.md").write_text("\n".join(lines) + "\n")
    (out / "key.json").write_text(json.dumps(key, indent=2) + "\n")
    stats = [
        "# Subject over the budget: the budget vs the whole transcript",
        "",
        f"{len(items)} sessions; {run.total()}.",
        "",
        "| session | bytes | limited: sent | limited: cost | full: sent | full: cost | error |",
        "|---|---|---|---|---|---|---|",
    ]
    for item in items:
        lim, full = item["results"]
        errors = "; ".join(x["error"] for x in item["results"] if x["error"]) or "—"
        stats.append(
            f"| {item['label']} | {item['bytes']} | {lim['sent']} | ${lim['cost']:.4f}"
            f" | {full['sent']} | ${full['cost']:.4f} | {_cell(errors)} |"
        )
    stats.append(
        f"| total | | | ${sum(i['results'][0]['cost'] for i in items):.4f}"
        f" | | ${sum(i['results'][1]['cost'] for i in items):.4f} | |"
    )
    (out / "limit-stats.md").write_text("\n".join(stats) + "\n")
    print(f"wrote {out / 'limit.md'} and {out / 'limit-stats.md'}: {run.total()}")


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="step", required=True)
    c = sub.add_parser("copy")
    c.add_argument("out", type=Path)
    c.add_argument("--db", type=Path, default=Path.home() / ".hage" / "hage.db")
    for name in ("request", "asks", "labelled"):
        s = sub.add_parser(name)
        s.add_argument("out", type=Path)
        s.add_argument("--store", type=Path, help="a copy of the store (default OUT/hage.db)")
        s.add_argument("--workers", type=int, default=6, help="sessions answered at once")
    r = sub.choices["request"]
    r.add_argument("--turns", type=int, default=60)
    r.add_argument("--per-session", type=int, default=6)
    a = sub.choices["asks"]
    a.add_argument("--sessions", type=int, default=20)
    a.add_argument("--min-turns", type=int, default=2)
    a.add_argument("--max-turns", type=int, default=12)
    a.add_argument("--skip", type=Path, help="an earlier key.json whose sessions to leave out")
    a.add_argument("--only", type=Path, help="a file of session ids, one per line, to keep")
    a.add_argument("--seed", type=int, default=576)
    for s in (r, a):
        s.add_argument("--current", default="current", help="the prompt variant that is new")
        s.add_argument(
            "--prior", default="prior-623", help="the prompt variant it is compared with"
        )
    lb = sub.choices["labelled"]
    lb.add_argument("--labels", type=Path, required=True, help="the labelled turns file; keep it outside the repo")
    lb.add_argument("--variants", default="", help="comma-separated prompt variants to run")
    lb.add_argument("--samples", type=int, default=1, help="answers per turn and variant")
    s = sub.add_parser("subjects")
    s.add_argument("out", type=Path)
    s.add_argument("--task", action="append", default=[], help="a task's name; repeat for more")
    s.add_argument("--per-task", type=int, default=5)
    s.add_argument("--seed", type=int, default=625)
    s.add_argument("--max-bytes", type=int, default=150_000)
    z = sub.add_parser("sizes")
    z.add_argument("out", type=Path)
    lm = sub.add_parser("limit")
    lm.add_argument("out", type=Path)
    lm.add_argument("--count", type=int, default=10)
    lm.add_argument("--seed", type=int, default=836)
    args = p.parse_args()
    store = getattr(args, "store", None) or (args.out / COPY)
    if args.step == "copy":
        copy(args.out, args.db)
    elif args.step == "sizes":
        sizes_check(args.out)
    elif args.step == "limit":
        limit_check(args.out, args.count, args.seed)
    elif args.step == "subjects":
        subjects_check(args.out, args.task, args.per_task, args.seed, args.max_bytes)
    elif args.step == "request":
        request_check(
            args.out, store, args.turns, args.per_session, args.current, args.prior, args.workers
        )
    elif args.step == "asks":
        skip = (
            {v["session"] for v in json.loads(args.skip.read_text()).values()}
            if args.skip
            else set()
        )
        asks_check(
            args.out,
            store,
            args.sessions,
            args.min_turns,
            args.max_turns,
            args.seed,
            skip,
            args.current,
            args.prior,
            args.workers,
            only=set(args.only.read_text().split()) if args.only else None,
        )
    else:
        names = [v for v in args.variants.split(",") if v]
        labelled_check(args.out, store, args.labels, names, args.samples)


if __name__ == "__main__":
    main()
