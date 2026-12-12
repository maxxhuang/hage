"""A form elicitation (ACP `elicitation/create`, mode `form`) as a Question ask.

The form's JSON Schema is read once, here, into typed fields. The ask then has the Question
shape the CLI and hage web already draw (`answer` with `questions`, plus a decline), and the
human's answers go back as the content the schema asked for. claude-agent-acp sends
`AskUserQuestion` as one such form: `question_<n>` per question, `oneOf` for one choice,
`array` for many, and a free-text `question_<n>_custom` beside each (its "Other" box).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Literal

from acp.schema import (
    AcceptElicitationResponse,
    CancelElicitationResponse,
    DeclineElicitationResponse,
)

from .base import PermissionGate

FieldKind = Literal["choice", "choices", "text", "number", "integer", "boolean"]

# JSON Schema `type` → how the field shows. A string with `oneOf` or `enum` is a `choice`.
KINDS: dict[str, FieldKind] = {
    "string": "text",
    "number": "number",
    "integer": "integer",
    "boolean": "boolean",
    "array": "choices",
}
BOOLEAN_CHOICES: dict[str, Any] = {"Yes": True, "No": False}
# The free-text companion of a select field, by name: `<field>_custom`.
CUSTOM = "_custom"
ANSWER, DECLINE = "answer", "decline"
NAME = "question"


@dataclass(frozen=True)
class Field:
    key: str
    kind: FieldKind
    question: str
    header: str = ""
    # Shown label → the value the schema takes (an enum option's `const`).
    choices: dict[str, Any] = field(default_factory=dict)
    custom_key: str | None = None

    @property
    def multi(self) -> bool:
        return self.kind == "choices"

    @property
    def selects(self) -> bool:
        return self.kind in ("choice", "choices")


def fields(schema: dict[str, Any], message: str) -> list[Field]:
    """The form's fields, in schema order. A `<key>_custom` string beside a select field
    `<key>` is that field's own-words slot, not a question of its own."""
    props = schema.get("properties") or {}
    customs = {k for k in props if k.endswith(CUSTOM) and k[: -len(CUSTOM)] in props}
    asked = [k for k in props if k not in customs]
    out = []
    for key in asked:
        prop = props[key]
        kind = _kind(prop)
        custom = f"{key}{CUSTOM}"
        title = prop.get("title") or ""
        # claude carries a lone question in the message, with the field titled by its header;
        # a form of several fields puts each question in its field's description.
        question = prop.get("description") or (message if len(asked) == 1 else title or key)
        out.append(
            Field(
                key=key,
                kind=kind,
                question=question,
                header=title if title != question else "",
                choices=_choices(prop, kind),
                custom_key=custom if custom in customs and kind in ("choice", "choices") else None,
            )
        )
    return _distinct(out)


def _kind(prop: dict[str, Any]) -> FieldKind:
    kind = KINDS.get(str(prop.get("type")), "text")
    if kind == "text" and (prop.get("oneOf") or prop.get("enum")):
        return "choice"
    return kind


def _choices(prop: dict[str, Any], kind: FieldKind) -> dict[str, Any]:
    if kind == "boolean":
        return dict(BOOLEAN_CHOICES)
    source = prop.get("items") or {} if kind == "choices" else prop
    options = source.get("oneOf") or source.get("anyOf") or []
    if options:
        return {
            str(o.get("title") or o.get("const")): o.get("const")
            for o in options
            if isinstance(o, dict) and "const" in o
        }
    return {str(v): v for v in source.get("enum") or []}


def _distinct(found: list[Field]) -> list[Field]:
    """Answers are keyed by question text, so two fields never share one."""
    seen: dict[str, int] = {}
    out = []
    for f in found:
        seen[f.question] = seen.get(f.question, 0) + 1
        out.append(
            f
            if seen[f.question] == 1
            else Field(**{**f.__dict__, "question": f"{f.question} ({f.key})"})
        )
    return out


def questions(found: list[Field]) -> list[dict[str, Any]]:
    """The `questions` of the Question option: what `hage answer` and hage web draw."""
    return [
        {
            "question": f.question,
            "header": f.header,
            "choices": list(f.choices),
            "multiSelect": f.multi,
            "field": f.key,
            "kind": f.kind,
        }
        for f in found
    ]


def options(found: list[Field]) -> list[dict[str, Any]]:
    return [
        {"optionId": ANSWER, "name": "Answer", "kind": "answer", "questions": questions(found)},
        {"optionId": DECLINE, "name": "Decline to answer", "kind": "reject_once"},
    ]


def tool_call(message: str, key: str, schema: dict[str, Any], found: list[Field]) -> dict[str, Any]:
    return {
        "toolCallId": key,
        "kind": "other",
        "name": NAME,
        "title": message,
        "status": "pending",
        "rawInput": {"message": message, "requestedSchema": schema},
        "questions": [f.question for f in found],
    }


def content(found: list[Field], answers: dict[str, str]) -> dict[str, Any]:
    """The accept content: each answered field as the value its schema takes."""
    out: dict[str, Any] = {}
    for f in found:
        said = (answers.get(f.question) or "").strip()
        if said:
            out.update(_value(f, said))
    return out


def _value(f: Field, said: str) -> dict[str, Any]:
    if f.kind == "text":
        return {f.key: said}
    if f.kind in ("number", "integer"):
        return {f.key: _number(said, f.kind)}
    if f.kind == "boolean":
        return {f.key: f.choices[said]} if said in f.choices else {f.key: said}
    parts = [said] if said in f.choices else [p.strip() for p in said.split(",") if p.strip()]
    picked = [f.choices[p] for p in parts if p in f.choices]
    other = ", ".join(p for p in parts if p not in f.choices)
    if f.multi:
        out: dict[str, Any] = {}
        if f.custom_key is None and other:
            picked.append(other)
        if picked:
            out[f.key] = picked
        if f.custom_key is not None and other:
            out[f.custom_key] = other
        return out
    if not picked:
        return {f.custom_key or f.key: other}
    out = {f.key: picked[0]}
    if f.custom_key is not None and other:
        out[f.custom_key] = other
    return out


def _number(said: str, kind: FieldKind) -> Any:
    try:
        return int(said) if kind == "integer" else float(said)
    except ValueError:
        return said


def reply(found: list[Field], choice: str | None) -> Any:
    """Every ending of the ask, as the one reply the agent gets: a human's answers → accept,
    a human's decline → decline, and no decision (an interrupt, a stop, a withdrawn request,
    a daemon stop) → cancel."""
    if choice is None:
        return CancelElicitationResponse()
    if choice == DECLINE:
        return DeclineElicitationResponse()
    answers = getattr(choice, "answers", None) or {}
    return AcceptElicitationResponse(content=content(found, answers))


async def ask_form(gate: PermissionGate, message: str, key: str, schema: dict[str, Any]) -> Any:
    """Carry the form out as a Question ask and the answer back, deciding nothing."""
    found = fields(schema, message)
    try:
        choice = await gate(tool_call(message, key, schema, found), options(found))
    except asyncio.CancelledError:
        # The turn went away under the form. Not a decision about it.
        return CancelElicitationResponse()
    return reply(found, choice)
