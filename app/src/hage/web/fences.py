"""Syntax colours for the fences of the recent text (#604), as Toad gives them.

Toad draws a fence with Textual's `highlight()`: the Pygments lexer named by the fence's info
string, or the one `guess_lexer` picks for an unlabelled fence, and a style for the first of a
token's types, its own then its parents', that has one. hage does the same and gives only token
classes (Pygments short classes); the page colours each class from the Toad theme in use.
"""

from __future__ import annotations

import re
from typing import Any

from pygments.lexer import Lexer
from pygments.lexers import get_lexer_by_name, guess_lexer
from pygments.token import STANDARD_TYPES
from pygments.util import ClassNotFound

from hage.toad import THEMES

_OPEN = re.compile(r"^( *)(`{3,}|~{3,})[ \t]*([^`]*?)[ \t]*$")
_STYLED = {t: cls for t, cls in STANDARD_TYPES.items() if cls in THEMES["tokens"]}


def fences(text: str) -> list[dict[str, Any]]:
    """`[{code, spans}]` for each fence in `text`; a span is `[start, end, class, styles]`, with
    `styles` from b (bold), i (italic) and u (underline). An unclosed fence runs to the end."""
    found = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        opened = _OPEN.match(lines[i])
        i += 1
        if not opened:
            continue
        indent, mark, info = opened.groups()
        close = re.compile(rf"^ *{re.escape(mark[0])}{{{len(mark)},}}[ \t]*$")
        body = []
        while i < len(lines) and not close.match(lines[i]):
            body.append(re.sub(rf"^ {{0,{len(indent)}}}", "", lines[i]))
            i += 1
        i += 1
        code = "\n".join(body).rstrip()
        found.append({"code": code, "spans": _spans(code, info)})
    return found


def _lexer(code: str, info: str) -> Lexer:
    options = {"stripnl": False, "ensurenl": True, "tabsize": 8}
    name = info or _guess(code)
    try:
        return get_lexer_by_name(name, **options)
    except ClassNotFound:
        return get_lexer_by_name("text", **options)


def _guess(code: str) -> str:
    try:
        lexer = guess_lexer(code) if code else None
    except Exception:
        lexer = None
    if lexer is None:
        return "default"
    return lexer.aliases[0] if lexer.aliases else lexer.name


def _spans(code: str, info: str) -> list[list[Any]]:
    spans = []
    start = 0
    for token_type, token in _lexer(code, info).get_tokens(code):
        end = start + len(token)
        kind = token_type
        while kind is not None and kind not in _STYLED:
            kind = kind.parent
        if kind is not None and end > start:
            cls = _STYLED[kind]
            spans.append([start, min(end, len(code)), cls, THEMES["tokens"][cls]])
        start = end
    return [s for s in spans if s[0] < s[1]]
