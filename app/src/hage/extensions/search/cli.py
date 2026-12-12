"""`hage search`: the words of the command, and the text it prints. The methods it calls are in
daemon.py; a usage error exits 2, a refusal of the method exits 1."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from hage.extension_api import CommandResult

VERBS = ("context", "index", "unindex", "resume")
HELP = ("-h", "--help")
SEARCH_VALUES = (
    "--session",
    "--kind",
    "--task",
    "--state",
    "--since",
    "--limit",
    "--sort",
    "--page",
)
SORTS = ("best", "recent")
LEVEL_TITLE = {"exact": "Exact words", "related": "Related"}
TAG = {"exact": "exact", "words": "all words", "meaning": "meaning"}
UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
USAGE = """usage: hage search <query> [--session S] [--kind K] [--task T] [--state S] [--since 7d]
                [--sort best|recent] [--limit N] [--page N] [--json]
       hage search context <key> [--around N] [--json]
       hage search index <path|key|folder>...
       hage search unindex <path|key>...
       hage search resume <key> [--model M] [--effort E]
  --sort best (default): the exact words first, then the closest topic. --sort recent: the latest
  activity first. --page N shows the Nth --limit hits of each kind.
  --kind and --state take a comma list or repeat. --task repeats: a hit in any of the tasks. --since takes a number and s, m, h, d or w.
  After `--`, every word is part of the query: `hage search -- index`."""


class Usage(Exception):
    """A word or flag that `hage search` does not take."""


def command(argv: list[str], calls: dict[str, Callable[[dict[str, Any]], Any]]) -> CommandResult:
    try:
        verb, params, as_json = parse(argv)
    except Usage as exc:
        return CommandResult(text=f"hage search: {exc}\n{USAGE}", exit=2)
    if verb == "help":
        return CommandResult(text=USAGE)
    try:
        result = calls[verb](params)
    except ValueError as exc:
        return CommandResult(text=f"hage search: {exc}", exit=1)
    return render(verb, result, params["query"] if verb == "search" else "", as_json)


def parse(argv: list[str]) -> tuple[str, dict[str, Any], bool]:
    """The verb, its method's params, and whether `--json` was given."""
    if not argv or any(word in HELP for word in argv):
        return "help", {}, False
    if argv[0] in VERBS:
        verb, body = argv[0], argv[1:]
    else:
        verb, body = "search", argv
    if verb == "search":
        return _search(body)
    if verb == "context":
        return _context(body)
    if verb == "resume":
        return _resume(body)
    words, _ = _split(body, set(), set())
    if not words:
        raise Usage(f"{verb} takes at least one path or key")
    return verb, {"targets": words}, False


def _search(body: list[str]) -> tuple[str, dict[str, Any], bool]:
    words, opts = _split(body, set(SEARCH_VALUES), {"--json"})
    filters: dict[str, Any] = {}
    if "--task" in opts:
        filters["task"] = opts["--task"]
    if "--state" in opts:
        filters["state"] = _list(opts["--state"])
    if "--kind" in opts:
        filters["kind"] = _list(opts["--kind"])
    if "--since" in opts:
        filters["lastActivity"] = _duration(opts["--since"][-1])
    sort = opts.get("--sort", ["best"])[-1]
    if sort not in SORTS:
        raise Usage(f"--sort is best or recent, not {sort!r}")
    limit = _number(opts, "--limit", 20, 1, 200)
    params = {
        "query": " ".join(words),
        "scope": opts.get("--session", ["all"])[-1],
        "filters": filters,
        "limitPerKind": limit,
        "offset": (_number(opts, "--page", 1, 1, 100_000) - 1) * limit,
        "sort": sort,
    }
    return "search", params, "--json" in opts


def _context(body: list[str]) -> tuple[str, dict[str, Any], bool]:
    words, opts = _split(body, {"--around"}, {"--json"})
    if len(words) != 1:
        raise Usage("context takes one message key, from a search hit")
    around = _number(opts, "--around", 3, 0, 50)
    return (
        "context",
        {"hit": {"key": words[0]}, "before": around, "after": around},
        "--json" in opts,
    )


def _resume(body: list[str]) -> tuple[str, dict[str, Any], bool]:
    words, opts = _split(body, {"--model", "--effort"}, set())
    if len(words) != 1:
        raise Usage("resume takes one session key: agent/agentSessionId")
    params = {
        "key": words[0],
        "model": opts["--model"][-1] if "--model" in opts else None,
        "effort": opts["--effort"][-1] if "--effort" in opts else None,
    }
    return "resume", params, False


def _split(
    argv: list[str], values: set[str], switches: set[str]
) -> tuple[list[str], dict[str, list[str]]]:
    words: list[str] = []
    opts: dict[str, list[str]] = {}
    i = 0
    while i < len(argv):
        word = argv[i]
        i += 1
        if word == "--":
            words.extend(argv[i:])
            break
        if word in switches:
            opts.setdefault(word, [])
        elif word in values:
            if i == len(argv):
                raise Usage(f"{word} needs a value")
            opts.setdefault(word, []).append(argv[i])
            i += 1
        elif word.startswith("--"):
            raise Usage(f"no flag {word}")
        else:
            words.append(word)
    return words, opts


def _list(values: list[str]) -> list[str]:
    return [item for value in values for item in value.split(",") if item]


def _duration(text: str) -> float:
    match = re.fullmatch(r"(\d+)([smhdw])", text)
    if match is None:
        raise Usage(f"--since takes a number and a unit: s, m, h, d or w, such as 7d; not {text!r}")
    return int(match[1]) * UNITS[match[2]]


def _number(opts: dict[str, list[str]], flag: str, default: int, low: int, high: int) -> int:
    if flag not in opts:
        return default
    text = opts[flag][-1]
    if not text.isdigit() or not low <= int(text) <= high:
        raise Usage(f"{flag} takes a number from {low} to {high}")
    return int(text)


def render(verb: str, result: Any, query: str, as_json: bool) -> CommandResult:
    if as_json:
        return CommandResult(text=json.dumps(result, indent=1))
    if verb == "search":
        return CommandResult(text=_search_text(result, query))
    if verb == "context":
        return CommandResult(text=_context_text(result))
    if verb == "index":
        return _index_text(result)
    if verb == "unindex":
        return _unindex_text(result)
    return CommandResult(text=_resumed_text(result))


def _search_text(result: dict[str, Any], query: str) -> str:
    notes: list[str] = []
    lines: list[str] = []
    meaning = result.get("meaning")
    if meaning is not None and not meaning["on"]:
        notes.append(_meaning_off_text(meaning["reason"]))
    for kind, section in result.items():
        if kind == "meaning":
            continue
        progress = section.get("progress")
        if progress and progress["done"] < progress["total"]:
            notes.append(
                f"Indexing {progress['done']:,} of {progress['total']:,} sessions:"
                " results may be partial"
            )
        hits, count, offset = section["hits"], section["count"], section.get("offset", 0)
        if not hits:
            if count and offset:
                lines.extend([f"{kind}  {count} hits, none from {offset + 1}", ""])
            continue
        if count == len(hits):
            shown = ""
        elif offset == 0:
            shown = f", first {len(hits)} shown"
        else:
            shown = f", {offset + 1}–{offset + len(hits)} shown"
        lines.append(f"{kind}  {count} hits{shown}")
        totals = {"exact": section.get("exactTotal", 0), "related": section.get("relatedTotal", 0)}
        apart = all(totals.values())
        last = None
        for hit in hits:
            group = "exact" if hit.get("level") == "exact" else "related"
            if apart and group != last:
                lines.append(f"  {LEVEL_TITLE[group]} · {totals[group]}")
            last = group
            lines.append(f"  {hit['key']}  {_meta(kind, hit)}{_tag(hit)}  {hit['title']}")
            if hit["snippet"]:
                lines.append(f"      {hit['snippet']}")
        lines.append("")
    if not lines:
        lines.append(f"no hits for {query!r}" if query else "no hits")
    return "\n".join([*notes, *lines]).rstrip("\n")


def _tag(hit: dict[str, Any]) -> str:
    """ " · exact · 62%": how the hit matched, and its meaning score."""
    tag = TAG.get(hit.get("level") or "")
    if tag is None:
        return ""
    score = hit.get("score")
    return f" · {tag}" if score is None else f" · {tag} · {round(score * 100)}%"


def _meaning_off_text(reason: str | None) -> str:
    return f"meaning search off: {reason}" if reason else "meaning search off"


def _meta(kind: str, hit: dict[str, Any]) -> str:
    if kind == "sessions":
        return hit["place"]
    if kind == "tasks":
        return f"{hit['sessionCount']} sessions"
    if kind == "messages":
        gone = " · transcript gone" if hit.get("transcriptGone") else ""
        return f"turn {hit['turn']} {hit['role']}{gone}"
    missing = " · file missing" if hit.get("missing") else ""
    return f"{hit['status']}{missing}"


def _context_text(result: dict[str, Any]) -> str:
    lines = [
        f"{'>' if message['hit'] else ' '} turn {message['turn']} {message['role']}:"
        f" {message['text']}"
        for message in result["messages"]
    ]
    if result["transcriptGone"]:
        lines.append("transcript gone: the indexed text is shown")
    return "\n".join(lines)


def _index_text(result: dict[str, Any]) -> CommandResult:
    lines = [f"indexed {key}" for key in result["picked"]]
    lines += [f"not indexed: {s['target']} ({s['reason']})" for s in result["skipped"]]
    return CommandResult(text="\n".join(lines), exit=1 if result["skipped"] else 0)


def _unindex_text(result: dict[str, Any]) -> CommandResult:
    lines = [f"removed {key}" for key in result["removed"]]
    lines += [f"not in the index set: {target}" for target in result["unknown"]]
    return CommandResult(text="\n".join(lines), exit=1 if result["unknown"] else 0)


def _resumed_text(result: dict[str, Any]) -> str:
    how = "adopted, then resumed" if result["adopted"] else "resumed"
    lines = [f"{how} {result['sessionId']}"]
    if result.get("warning"):
        lines.append(f"warning: {result['warning']}")
    if result["pending"]:
        lines.append("still starting: `hage ls` shows it when it is up")
    return "\n".join(lines)
