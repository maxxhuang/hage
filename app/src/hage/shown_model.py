"""The shown-value rule (#579): the one model and effort hage shows for a session, from the
raw `config`, `configAt`, `reported` and `heldConfig` of a `session.list` row. `session.list`
sends no computed value; `hage ls`, `hage config` and hage web each apply this rule.
`web/static/shown-model.js` is its copy for the page; both pass
`app/tests/fixtures/shown_model.json`, so change the two and that table together."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

# What a session's model config holds, and what a live change may change, in the order hage
# states it: an effort id can depend on the model.
MODEL_KEYS = ("model", "effort")
# A pane session's agent runs its own dialog: hage neither changes nor marks its model.
PANE_CONFIG_REFUSAL = "Runs in a pane: change it there with /model"
SNAPSHOT = re.compile(r"-(\d{8}|\d{4}-\d{2}-\d{2})")
Mark = Literal["stated", "applying", "next turn"]


@dataclass(frozen=True)
class Shown:
    model: str | None
    effort: str | None
    # `stated`: the agent reported after the change and still runs another value.
    # `applying`: the config changed after the agent's last report. `next turn`: held.
    mark: Mark | None = None
    # What the mark names: the stated or held values that differ (None: agent default).
    target: dict[str, str | None] = field(default_factory=dict)

    @property
    def text(self) -> str:
        """`hage ls`: `model/effort`, `*` for stated, `>` for applying or held, `-` for none."""
        if self.model is None and self.effort is None:
            return "-"
        value = "/".join(v for v in (self.model, self.effort) if v)
        return value + {"stated": "*", "applying": ">", "next turn": ">"}.get(self.mark or "", "")


def shown(row: dict[str, Any]) -> Shown:
    config = row.get("config") or {}
    reported = row.get("reported")
    held = row.get("heldConfig") or {}
    if row.get("runsIn") == "pane":
        if not reported:
            return Shown(None, None)
        return Shown(reported.get("model"), reported.get("effort"))
    if not reported:
        return Shown(config.get("model"), config.get("effort"), "next turn" if held else None, held)
    model = reported.get("model") or config.get("model")
    effort = reported.get("effort") or config.get("effort")
    if held:
        return Shown(model, effort, "next turn", dict(held))
    differ = {
        key: config[key]
        for key in MODEL_KEYS
        if config.get(key) and reported.get(key) and not _runs(key, config[key], reported)
    }
    if not differ:
        return Shown(model, effort)
    changed_at, reported_at = row.get("configAt"), reported.get("at")
    if changed_at is not None and (reported_at is None or changed_at > reported_at):
        return Shown(model, effort, "applying", differ)
    return Shown(model, effort, "stated", differ)


def _runs(key: str, stated: str, reported: dict[str, Any]) -> bool:
    """agy reports a suffixed id (`gemini-4-argon-high`) as its base and its effort."""
    if _same(key, stated, reported[key]):
        return True
    effort = reported.get("effort")
    return key == "model" and bool(effort) and _same(key, stated, f"{reported[key]}-{effort}")


def _same(key: str, stated: str, reported: str) -> bool:
    """The reported id is the stated id, or the stated id is an alias that is one of its `-`
    parts (`opus`, `claude-opus-5-5`), or the reported id adds a dated snapshot
    (`claude-x-1-20250514`, `gpt-6.1-sol-2026-10-01`). Any other added part is another model."""
    a, b = _norm(stated), _norm(reported)
    if a == b or key != "model":
        return a == b
    if "-" not in a and a in b.split("-"):
        return True
    return b.startswith(a) and SNAPSHOT.fullmatch(b[len(a) :]) is not None


def _norm(value: str) -> str:
    return "-".join(p for p in re.split(r"[-_\s]+", value.lower()) if p)
