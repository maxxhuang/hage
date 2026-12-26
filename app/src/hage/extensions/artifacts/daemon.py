"""The artifacts finder: the files and URLs of a session, from its message feed.

- `file`: the files the agent names in its text. Not the paths of its tool calls: those are
  mostly its own scripts and scratch files; the tool calls are only evidence. A name becomes a
  full path by plain rules: an absolute path, a file under the message's cwd, or under a folder
  the session's tool calls worked in. A file like ones the human decided before (see `Marks`)
  follows them: like kept files, it is offered with no other test; like dismissed files, it is
  stored `hidden`, with the reason in `how`; a placed file that Jev rejects is stored `hidden`
  too, so the human can Keep it. A file in a place that holds no results for the
  human (see `NOT_RESULTS`: an agent's own home folders, temp folders, test files, its notes and
  helper scripts) is dropped, with or without a key, unless the marks keep it. With a Jev key,
  Jev judges each file that the marks leave open (one request per
  batch, each file once, again on a later mention while it has not passed, at most
  `JUDGE_TRIES` times): is it a result the human wants to open again? A file is kept at the
  `fileJudge` score (percent) or above. Without a key every placed file is kept, and the page
  header says so. With the `fileModel` switch on, the model is asked (one call per batch) where
  the kept names that no rule placed are. A path is kept only if it is a file.
Each find has a `context`, no model: the sentence (or line) of the text around it, without
the URL or path itself. A log line, a table row, or a sentence of under three words gives no
context. A Markdown file's `title` is its first heading.

- `url`: `http(s)` URLs in user and agent text; with the `shortRefs` switch on, also the
  GitHub references `#n` and `owner/repo#n`, made full by the `git remote` of the message's cwd.
  A link the human gave is kept, also one typed as a slash command's arguments; not one in a
  skill's expanded text, command output, a scheduled prompt, or a subagent's or another
  session's message. With a Jev key, every other link is judged as a file is (is it a result
  the human wants to open again?), with the fact whether a shell command of the session printed
  it, and kept at the `urlJudge` score (percent) or above.

- `open`: the Open buttons. The page sends an artifact id; the path or URL comes from the store.
  A set command (`editorCommand`, `urlCommand`) is split as a shell does, takes the path or URL
  as its last word, and runs with no shell; else the OS default (see `launch_for`), which shows
  a program (see `PROGRAMS`) in its folder and never runs it.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple

from pydantic import BaseModel

from hage.extension_api import Batch, Finds, Found, Hage, ModelUnavailable, local_path

GIT_TIMEOUT = 5.0


def files(
    messages: list[dict[str, Any]],
    seen: dict[str, Any] | None = None,
    model: Any = None,
    judge: Any = None,
    threshold: float = 0.5,
    marks: Callable[[], Marks] | None = None,
    keys: ShellKeys | None = None,
) -> list[dict[str, Any]]:
    """`seen`: what the session's tool calls showed and which files were judged, brought up to
    date in place. `judge(state, questions)`: Jev's yes-probabilities, or None when it cannot
    answer; without it, every placed file is kept. `model`: asked for the kept names no plain
    rule finds. `marks()`: the human's marks, read when a file is named; a file like marked
    ones is decided by them, before the places and Jev."""
    seen = seen if seen is not None else {}
    _note_calls(messages, seen, keys or SHELL_KEYS)
    named = [
        (m, word, at)
        for m in messages
        if m["type"] == "text" and m["role"] == "agent"
        for word, at in _words_in(m["text"])
    ]
    named = [(m, word, at, _plain_path(word, m["cwd"], seen)) for m, word, at in named]
    named = [n for n in named if n[3] or not _not_a_file(n[1], n[0]["cwd"], seen)]
    known = marks() if marks and named else None
    verdicts: dict[str, Verdict | None] = {}

    def liked(path: str | None) -> Verdict | None:
        if known is None or not path:
            return None
        if path not in verdicts:
            verdicts[path] = known.verdict(path)
        return verdicts[path]

    def dropped(path: str) -> bool:
        verdict = liked(path)
        return not_a_result(path) is not None and not (verdict and verdict.status == "kept")

    named = [n for n in named if not (n[3] and dropped(n[3]))]
    passed = _judged([n for n in named if not liked(n[3])], messages, seen, judge, threshold)
    kept = lambda path, word: bool(liked(path)) or passed(path, word)  # noqa: E731
    left = {word: m for m, word, at, path in named if path is None and kept(path, word)}
    found = _ask(model, left, seen) if left and model is not None else {}
    out = []
    for m, word, at, placed in named:
        path = placed or found.get(word)
        rejected = bool(path) and not kept(placed, word)
        if not path or (rejected and not placed) or dropped(path):
            continue
        verdict = liked(path)
        words = {"title": _heading(path), "context": _sentence(m["text"], at)}
        if verdict and verdict.status == "dismissed":
            words.update(status="hidden", how=f"like {verdict.status} {_shown(verdict.like)}")
        elif rejected:
            score = seen["judged"][path][2:]
            words.update(
                status="hidden",
                how="Jev: " + (f"{score[0]:.0%}, " if score else "") + f"below {threshold:.0%}",
            )
        out.append(_file(path, m, **words))
    return out


class Similar(NamedTuple):
    name: str
    key: Callable[[str], tuple[str, ...]]


def _extension(path: str) -> str:
    return os.path.splitext(path)[1]


# Most alike first. Measured on the human's marks: the first one with a vote was right on 56
# of 58 later marks, and dropped no kept file.
SIMILAR = (
    Similar(
        "the same folder and extension", lambda path: (os.path.dirname(path), _extension(path))
    ),
    Similar("the same folder", lambda path: (os.path.dirname(path),)),
    Similar(
        "the same parent folder and extension",
        lambda path: (os.path.dirname(os.path.dirname(path)), _extension(path)),
    ),
)


class Verdict(NamedTuple):
    status: str
    like: str


class Marks:
    """What the human decided about files: `kept` or `dismissed`, each indexed by every
    `SIMILAR` key. Only these two are the human's, so a hidden or found file never votes."""

    def __init__(self, marked: Iterable[tuple[str, str]]) -> None:
        self._index: list[defaultdict[tuple[str, ...], list[tuple[str, str]]]] = [
            defaultdict(list) for _ in SIMILAR
        ]
        for path, status in marked:
            for index, similar in zip(self._index, SIMILAR, strict=True):
                index[similar.key(path)].append((path, status))

    @classmethod
    def of(cls, rows: Iterable[dict[str, Any]]) -> Marks:
        """The marks in rows of the artifact store, newest first."""
        return cls(
            (r["value"], r["status"])
            for r in rows
            if r["extractor"] == "artifacts.file" and r["status"] in MARKS
        )

    def verdict(self, path: str) -> Verdict | None:
        """The majority of the marks on the files alike `path`, by the first `SIMILAR` key
        that has any; None when the marks tie or there are none. Never its own marks."""
        for index, similar in zip(self._index, SIMILAR, strict=True):
            votes = [(p, s) for p, s in index.get(similar.key(path), ()) if p != path]
            if not votes:
                continue
            tally = Counter(s for _, s in votes).most_common()
            if len(tally) > 1 and tally[0][1] == tally[1][1]:
                return None
            return Verdict(tally[0][0], next(p for p, s in votes if s == tally[0][0]))
        return None


MARKS = ("kept", "dismissed")


class Place(NamedTuple):
    name: str
    holds: Callable[[str, str], bool]


def _pattern(pattern: str) -> Callable[[str, str], bool]:
    found = re.compile(pattern).search
    return lambda path, shown: bool(found(shown))


def temp_roots() -> tuple[str, ...]:
    return (
        "/tmp",
        "/private/tmp",
        "/var/folders",
        "/private/var/folders",
        os.path.realpath(tempfile.gettempdir()),
    )


def _in_temp(path: str, shown: str) -> bool:
    return path.startswith(tuple(f"{root}/" for root in temp_roots()))


# `holds(path, shown)`: `shown` is the path with the home folder written `~`. A file in one of
# these places is never offered. The home rule leaves two places a person may open: babysitter
# process files and a project's memory notes. The helper-script rule leaves a project's skills.
NOT_RESULTS = (
    Place(
        "agent home", _pattern(r"^~/\.(?!a5c/processes/|claude/projects/[^/]+/memory/)[^/]+(?:/|$)")
    ),
    Place("temp folder", _in_temp),
    Place(
        "test file",
        _pattern(
            r"(?:^|/)(?:tests?|__tests__)/|/(?:test_[^/]*\.py|[^/]*_test\.(?:py|go)"
            r"|[^/]*\.(?:test|spec)\.[jt]sx?|[^/]*Tests?\.(?:java|kt|cs))$"
        ),
    ),
    Place("agent notes", _pattern(r"/(?:KNOWLEDGE|GLOSSARY|GLOSSARY-MAP|RULES)\.md$|/kb\.index$")),
    Place("helper script", _pattern(r"^(?!.*/\.claude/).*/scripts/[^/]+\.(?:py|sh)$")),
)


def _shown(path: str) -> str:
    home = os.path.expanduser("~").rstrip("/")
    return "~" + path[len(home) :] if home and path.startswith(home + "/") else path


def not_a_result(path: str) -> str | None:
    """The name of the `NOT_RESULTS` place that holds `path`, else None."""
    shown = _shown(path)
    return next((place.name for place in NOT_RESULTS if place.holds(path, shown)), None)


JUDGE_TRIES = 3
AROUND = 300
STATE_CHARS = 4000
JUDGE_QUESTION = (
    "Is `file` a result of the agent's work that the human would want to find and "
    "open again later? Use `text_around_it` and `the_session_tool_calls_wrote_it`."
)
JUDGE_CRITERIA = {
    "true": "A report, document, page, data or results file, SQL, or project code that the agent "
    "made or changed for the human's task, in this turn or earlier in the session. A "
    "file the session's tool calls wrote is usually one, also when this text only lists "
    "it.",
    "false": "A file the agent only read, cited or ran and did not make; a helper script, sample "
    "or scratch file the agent made for its own work (to measure, test or convert), also "
    "one it keeps for a later step; a file named only to say to keep, remove or clean it "
    "up; a backup or old copy; a style or asset file of a page; a config or environment "
    "file; a file it only plans to write.",
}


LINK_QUESTION = (
    "Is `link` a result of the agent's work that the human would want to find and "
    "open again later? Use `text_around_it` and "
    "`a_shell_command_of_the_session_printed_it`."
)
LINK_CRITERIA = {
    "true": "A ticket, comment, pull request or page the agent created, changed or published for "
    "the human's task, in this turn or earlier in the session; a link it built for the "
    "human to open; or a page it hands the human to act on.",
    "false": "A link the agent only cites or read: documentation, a paper, an existing ticket it "
    "refers to, an API endpoint in code or a command, a health check, a generic local "
    "address.",
}


def _judged(
    named: list[tuple[dict[str, Any], str, tuple[int, int], str | None]],
    messages: list[dict[str, Any]],
    seen: dict[str, Any],
    judge: Any,
    threshold: float,
) -> Any:
    """`kept(path, word)`: whether a file (by its path, else by its name) passed."""
    if judge is None:
        return lambda path, word: True
    marks = seen.setdefault("judged", {})
    wrote = set(seen.get("made", []))
    asked = {}
    for m, word, at, path in named:
        asked.setdefault(
            path or f"?{word}",
            {
                "question": JUDGE_QUESTION,
                "file": word,
                "text_around_it": _around(m["text"], at),
                "the_session_tool_calls_wrote_it": bool(
                    path in wrote if path else any(p.endswith("/" + word) for p in wrote)
                ),
            },
        )
    if not _verdicts(asked, marks, messages, judge, threshold):
        return lambda path, word: True
    return lambda path, word: marks.get(path or f"?{word}", [0, False])[1]


def _verdicts(
    asked: dict[str, dict[str, Any]],
    marks: dict[str, list[Any]],
    messages: list[dict[str, Any]],
    judge: Any,
    threshold: float,
) -> bool:
    """Jev's verdict in `marks` (`[tries, passed, score]`; an old entry has no score) for each
    key of `asked` that has not passed and has tries left; False when Jev could not answer, so
    the batch keeps everything."""
    asked = {
        k: q
        for k, q in asked.items()
        if not marks.get(k, [0, False])[1] and marks.get(k, [0, False])[0] < JUDGE_TRIES
    }
    if not asked:
        return True
    request = next(
        (m["text"] for m in reversed(messages) if m["type"] == "text" and m["role"] == "user"), ""
    )
    said = "\n\n".join(m["text"] for m in messages if m["type"] == "text" and m["role"] == "agent")
    yes = judge({"request": request[:800], "agent_text": said[-STATE_CHARS:]}, list(asked.values()))
    if yes is None:
        return False
    for key, p in zip(asked, yes, strict=False):
        marks[key] = [marks.get(key, [0, False])[0] + 1, p >= threshold, p]
    return True


def _around(text: str, at: tuple[int, int]) -> str:
    return text[max(0, at[0] - AROUND) : at[1] + AROUND]


# Not after a word, `/`, `:` or `.`: so not the path part of a URL. A relative path has a
# `/` or a file extension, so a plain word is not looked up.
_PATH = re.compile(
    r"(?<![\w/:.~%-])(?:(?:file://)?~?/[^\s`'\"<>()\[\]{}|,;*]+"
    r"|(?:\.\.?/)?[\w.-]+(?:/[\w.-]+)*)"
)
_LINE = re.compile(r"(?::\d+)+$")
_FILE_LIKE = re.compile(r"/|\.[A-Za-z]\w{0,7}$")


def _words_in(text: str) -> list[tuple[str, tuple[int, int]]]:
    out = []
    for raw in _PATH.finditer(text):
        word = _LINE.sub("", raw[0].rstrip(".:!?"))
        if _FILE_LIKE.search(word) and not word.endswith("/"):
            out.append((word, raw.span()))
    return out


def _plain_path(word: str, cwd: str, seen: dict[str, Any]) -> str | None:
    absolute = word.startswith(("/", "~", "file://"))
    tries = [local_path(word, cwd)]
    if not absolute:
        tries += [os.path.join(folder, word) for folder in reversed(seen.get("folders", []))]
        tries += [p for p in reversed(seen.get("wrote", [])) if p.endswith("/" + word)]
    return next((os.path.normpath(p) for p in tries if os.path.isfile(p)), None)


_VERSION = re.compile(r"v\d+$")
# Loads the system types now, not at the first guess_type, and knows .sql where no system file does.
mimetypes.add_type("application/sql", ".sql")


def _not_a_file(word: str, cwd: str, seen: dict[str, Any]) -> bool:
    """A word no rule placed that cannot be a file name: a bare extension cut off a longer
    name (`.html`, `.v1.html`, `.sql.old`), or a folder."""
    if word.startswith(".") and "/" not in word:
        first = word[1:].split(".")[0].lower()
        if f".{first}" in mimetypes.types_map or _VERSION.match(first):
            return True
    folders = [cwd, *seen.get("folders", [])]
    return any(os.path.isdir(local_path(word, f)) for f in folders)


SEEN_MAX = 40
MADE_MAX = 500
CALL_CHARS = 300


class ShellKeys(NamedTuple):
    """The keys of a shell call's `rawInput` that hold its command line and its folder."""

    command: tuple[str, ...]
    cwd: tuple[str, ...]


# When no agent names its own keys.
SHELL_KEYS = ShellKeys(("command",), ("cwd",))
# The `cd`s and the write targets (`>`, `>>`, `tee`) of a command line, in order.
_STEP = re.compile(
    r"(?:^|[;&|\n(]\s*)cd\s+(?P<cd>\"[^\"]+\"|'[^']+'|[^\s;&|)]+)"
    r"|(?<![<0-9&>])(?:>>?|\btee(?:\s+-a)?)\s*(?P<to>\"[^\"]+\"|'[^']+'|[^\s;&|<>()]+)"
)


def _note_calls(messages: list[dict[str, Any]], seen: dict[str, Any], keys: ShellKeys) -> None:
    """The folders the session's tool calls worked in and the files they wrote, newest last:
    the plain rules and the model resolve names against them."""
    folders, wrote, calls, made = (
        seen.setdefault(k, []) for k in ("folders", "wrote", "calls", "made")
    )
    for m in messages:
        if m["type"] != "tool":
            continue
        wrote += m["paths"]
        made += m["paths"]
        folders += [os.path.dirname(p) for p in m["paths"]]
        given = m.get("input") if isinstance(m.get("input"), dict) else {}
        command = next((given[k] for k in keys.command if isinstance(given.get(k), str)), None)
        if command is None:
            continue
        cwd = next((given[k] for k in keys.cwd if isinstance(given.get(k), str)), m["cwd"])
        folders.append(cwd)
        for step in _STEP.finditer(_without_heredocs(command)):
            if step["cd"]:
                cwd = local_path(step["cd"].strip("\"'"), cwd)
                folders.append(cwd)
            elif not step["to"].startswith(("/dev/", "&")):
                made.append(local_path(step["to"].strip("\"'"), cwd))
        calls.append(f"in {m['cwd']}: {command[:CALL_CHARS]}")
    for key, items, most in (
        ("folders", folders, SEEN_MAX),
        ("wrote", wrote, SEEN_MAX),
        ("calls", calls, SEEN_MAX),
        ("made", made, MADE_MAX),
    ):
        seen[key] = list(dict.fromkeys(items))[-most:]


_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", re.S | re.M)


def _without_heredocs(command: str) -> str:
    """A heredoc's body is text, not commands: its `>` writes nothing."""
    return _HEREDOC.sub(lambda m: m[0].split("\n", 1)[0], command)


MODEL_SYSTEM = """You are given file names that an AI coding agent wrote in its messages, the
folder the agent works in, and its recent tool calls (shell commands and the files they wrote).

For each name, give up to 3 absolute paths where the file most likely is, best first, from
what the tool calls show: for example the folder a command changed to, or an output folder it
named. Each path is checked on disk, so a likely path is better than none. Give an empty
list only if the calls give no clue.

Reply with JSON only: {"paths": {"<name>": ["<absolute path>", ...]}}"""
GUESSES_MAX = 3
_JSON = re.compile(r"\{.*\}", re.S)


def _ask(model: Any, left: dict[str, dict[str, Any]], seen: dict[str, Any]) -> dict[str, str]:
    """The names the model placed at an existing file; none when it cannot answer."""
    cwds = sorted({m["cwd"] for m in left.values()})
    user = "\n".join(
        [
            f"Agent folder: {', '.join(cwds)}",
            "Names:",
            *(f"- {word}" for word in left),
            "Recent tool calls, oldest first:",
            *(f"- {c}" for c in seen.get("calls", [])),
            *(f"- wrote {p}" for p in seen.get("wrote", [])),
        ]
    )
    try:
        reply = _JSON.search(model.complete(MODEL_SYSTEM, user) or "")
        said = json.loads(reply.group(0)).get("paths") if reply else None
    except ModelUnavailable, ValueError, AttributeError:
        return {}
    if not isinstance(said, dict):
        return {}
    out = {}
    for word, paths in said.items():
        paths = [paths] if isinstance(paths, str) else paths
        if word not in left or not isinstance(paths, list):
            continue
        hit = next(
            (
                p
                for p in paths[:GUESSES_MAX]
                if isinstance(p, str) and p.startswith(("/", "~")) and os.path.isfile(local_path(p))
            ),
            None,
        )
        if hit is not None:
            out[word] = local_path(hit)
    return out


def _file(path: str, m: dict[str, Any], **words: str | None) -> dict[str, Any]:
    out = {"value": path, "kind": "file", "how": "mentioned", "ref": m["ref"]}
    media, _ = mimetypes.guess_type(path, strict=False)
    if media:
        out["mediaType"] = media
    out.update({k: v for k, v in words.items() if v})
    return out


CONTEXT_MAX = 160
HEAD_BYTES = 65536
_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$", re.MULTILINE)
_SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)")
_MARKS = [
    (re.compile(r"!?\[([^\]]*)\]\([^)\s]*\)"), r"\1"),
    (re.compile(r"<(https?://[^>\s]+)>"), r"\1"),
    (re.compile(r"\*+|`+|~~"), ""),
    (re.compile(r"^\s*(?:#{1,6}|[-+>]|\d+[.)])\s+"), ""),
]


def _plain(text: str) -> str:
    for mark, to in _MARKS:
        text = mark.sub(to, text)
    return " ".join(text.split())


def _cut(text: str, limit: int = CONTEXT_MAX) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > limit // 2 else cut).rstrip(" ,;:") + "…"


_LOG_STAMP = re.compile(r"^\s*(?:\[?\d{4}-\d\d-\d\d[T ]\d\d:\d\d|\[\d\d:\d\d(?::\d\d)?\])")
_TABLE_ROW = re.compile(r"^\s*\|")
_LOOSE_MARK = re.compile(r"\s+([,.;:!?])")
_DOUBLE_MARK = re.compile(r"[,;:]\s*([,.;:!?])")
MIN_CONTEXT_WORDS = 3


def _sentence(text: str, span: tuple[int, int]) -> str | None:
    """The sentence of `text`'s line around `span`, in plain words, without the value at
    `span`; None for a log line, a table row, or noise."""
    start, end = span
    line_at = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    line = text[line_at : line_end if line_end >= 0 else len(text)]
    if _LOG_STAMP.match(line) or _TABLE_ROW.match(line):
        return None
    a, b = start - line_at, end - line_at
    s0 = max((m.end() for m in _SENTENCE_END.finditer(line, 0, a)), default=0)
    stop = _SENTENCE_END.search(line, b)
    s1 = stop.end() if stop else len(line)
    lead = ""
    if s1 - s0 > CONTEXT_MAX + 40 and a - s0 > CONTEXT_MAX // 2:
        s0 = line.find(" ", a - CONTEXT_MAX // 2) + 1 or s0
        lead = "…"
    words = _plain(line[s0:a] + "\u0000" + line[b:s1])
    words = re.sub(r"[`<\[(]*\u0000[`>\])]*", "", words)
    words = _DOUBLE_MARK.sub(r"\1", _LOOSE_MARK.sub(r"\1", " ".join(words.split())))
    words = words.strip(" ,;:")
    if len(re.findall(r"\w{2,}", words)) < MIN_CONTEXT_WORDS:
        return None
    return _cut(lead + words)


def _heading(path: str) -> str | None:
    """A Markdown file's first heading: its title."""
    if mimetypes.guess_type(path, strict=False)[0] != "text/markdown":
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(HEAD_BYTES)
    except OSError:
        return None
    found = _HEADING.search(head)
    return _cut(_plain(found[1])) if found else None


# A URL first, so that its own `#9` is not a short reference.
_LINK = re.compile(
    r"(?P<url>\bhttps?://[^\s<>\"'`\[\]{}|\\^]+)"
    r"|(?<![\w/.&#-])(?:(?P<repo>[\w.-]+/[\w.-]+))?#(?P<n>[1-9]\d*)\b"
)
_REMOTE = re.compile(
    r"^(?:\w+://)?(?:[^@/]+@)?(?P<host>[^/:]+)(?::\d+)?[:/]"
    r"(?P<repo>[\w.-]+/[\w.-]+?)(?:\.git)?/?$"
)


def urls(
    messages: list[dict[str, Any]],
    short_refs: bool = True,
    seen: dict[str, Any] | None = None,
    judge: Any = None,
    threshold: float = 0.5,
) -> list[dict[str, Any]]:
    """The links in what the human and the agent say. A link the human gave is kept; with
    `judge`, a link only the agent names is kept if Jev passes it (each link once, again in a
    later batch while it has not passed). `seen`: the links the human gave and the session's
    shell commands printed, and the verdicts, brought up to date in place."""
    seen = seen if seen is not None else {}
    _note_printed(messages, seen)
    remotes: dict[str, tuple[str, str] | None] = {}
    named = []
    for m in messages:
        if m["type"] != "text":
            continue
        for link in _LINK.finditer(m["text"]):
            if link["url"]:
                url = _trimmed(link["url"])
                span = (link.start(), link.start() + len(url))
            else:
                if not short_refs:
                    continue
                if m["cwd"] not in remotes:
                    remotes[m["cwd"]] = _github_remote(m["cwd"])
                remote = remotes[m["cwd"]]
                if remote is None:
                    continue
                host, repo = remote
                url = f"https://{host}/{link['repo'] or repo}/issues/{link['n']}"
                span = link.span()
            named.append((m, url, span))
    given = seen.setdefault("given", [])
    given += [
        url
        for m, url, span in named
        if m["role"] == "user" and m.get("said") not in NOT_HUMAN_PROVENANCE
    ]
    seen["given"] = list(dict.fromkeys(given))[-LINKS_MAX:]
    kept = lambda url: True  # noqa: E731
    if judge is not None:
        marks = seen.setdefault("links", {})
        printed = set(seen.get("printed", []))
        asked = {
            url: {
                "question": LINK_QUESTION,
                "link": url,
                "text_around_it": _around(m["text"], span),
                "a_shell_command_of_the_session_printed_it": url in printed,
            }
            for m, url, span in named
            if url not in seen["given"]
        }
        if _verdicts(asked, marks, messages, judge, threshold):
            kept = lambda url: url in seen["given"] or marks.get(url, [0, False])[1]  # noqa: E731
    found = []
    for m, url, span in named:
        if not kept(url):
            continue
        find = {"value": url, "kind": "url", "ref": m["ref"]}
        context = _sentence(m["text"], span)
        if context:
            find["context"] = context
        found.append(find)
    return found


LINKS_MAX = 500
# Provenances of user text the human did not write.
NOT_HUMAN_PROVENANCE = ("injected", "follow-up", "subagent", "scheduled")


def _note_printed(messages: list[dict[str, Any]], seen: dict[str, Any]) -> None:
    """The links in the output of the session's shell commands, as `gh pr create` prints the
    new pull request's: evidence that the session made them."""
    runs, printed = seen.setdefault("runs", []), seen.setdefault("printed", [])
    for m in messages:
        if m["type"] == "tool" and m["effect"] == "run":
            runs.append(m["toolCallId"])
        elif m["type"] == "result" and m["toolCallId"] in runs:
            printed += [_trimmed(u["url"]) for u in _LINK.finditer(m["text"] or "") if u["url"]]
    seen["runs"] = runs[-SEEN_MAX:]
    seen["printed"] = list(dict.fromkeys(printed))[-LINKS_MAX:]


def _trimmed(url: str) -> str:
    url = url.rstrip(".,:;!?*")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1].rstrip(".,:;!?*")
    return url


def _github_remote(cwd: str) -> tuple[str, str] | None:
    """(host, owner/repo) of the GitHub remote of the repo at `cwd`: `origin`, else the first."""
    if not os.path.isdir(cwd):
        return None
    names = _git(cwd, "remote").split()
    if not names:
        return None
    url = _git(cwd, "remote", "get-url", "origin" if "origin" in names else names[0]).strip()
    remote = _REMOTE.match(url)
    if remote is None or "github" not in remote["host"]:
        return None
    return remote["host"], remote["repo"]


def _git(cwd: str, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", cwd, *args], capture_output=True, text=True, timeout=GIT_TIMEOUT
        )
    except OSError, subprocess.SubprocessError:
        return ""
    return done.stdout if done.returncode == 0 else ""


JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_KEYS = ("JEV_API_KEY", "TYPESAFE_API_KEY")
JEV_TIMEOUT = 20.0
NO_KEY = (
    "Artifacts: no Jev key, so files and links are not filtered. Set JEV_API_KEY to keep"
    " only the ones the agent made for you."
)
REFUSED = "Artifacts: Jev refused the key, so files and links are not filtered. Check JEV_API_KEY."


def jev_key() -> str | None:
    return next((os.environ[k] for k in JEV_KEYS if os.environ.get(k)), None)


class Refused(Exception):
    """Jev said no to the key (401 or 403)."""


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


def jev_judge(
    key: str,
    state: dict[str, Any],
    questions: list[dict[str, Any]],
    criteria: dict[str, str] = JUDGE_CRITERIA,
    log: Any = None,
) -> list[float] | None:
    """One Noul per question; None when Jev cannot answer (the caller keeps everything)."""
    asked = {
        f"q{i}": {"type": "noul", "instructions": q, "criteria": criteria}
        for i, q in enumerate(questions)
    }
    try:
        answers = jev_post(key, {"model": "jev-latest", "state": state, "questions": asked})[
            "answers"
        ]
        return [float(answers[k]["noul"]) for k in asked]
    except Refused:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if log is not None:
            log.warning("Jev did not answer: %s: %s", type(exc).__name__, exc)
        return None


# -- open -------------------------------------------------------------------------------

HTML = (".html", ".htm")
WEB = re.compile(r"^https?://", re.I)
EDITOR, URL_COMMAND = "Editor command", "URL command"
REVEAL = {"darwin": "Show in Finder", "win32": "Show in Explorer"}


class CannotOpen(Exception):
    pass


class Launch(NamedTuple):
    # run: argv with no shell; startfile: as a double-click (Windows); browser: a browser tab.
    how: str
    argv: list[str]
    # The setting to name when the command does not start.
    setting: str = EDITOR


def reveal_label(platform: str) -> str:
    return REVEAL.get(platform, "Show in folder")


def _default_opener(platform: str) -> str | None:
    return None if platform == "win32" else "open" if platform == "darwin" else "xdg-open"


def _words(setting: str, command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError as exc:
        raise CannotOpen(f"{setting} {command!r} does not split into words: {exc}") from None


# Names the OS default runs as a program on a double-click. The agent chooses the path, so
# Open shows such a file in its folder instead.
PROGRAMS = {
    "darwin": {
        ".app", ".command", ".terminal", ".tool", ".workflow", ".action", ".pkg", ".mpkg",
        ".jar", ".sh", ".prefpane", ".saver", ".qlgenerator", ".mdimporter", ".kext",
    },
    "linux": {".desktop", ".appimage", ".run", ".bin", ".sh", ".jar"},
    "win32": {
        ".exe", ".bat", ".cmd", ".com", ".lnk", ".ps1", ".psm1", ".scr", ".msi", ".msp",
        ".jar", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".cpl", ".pif",
        ".reg", ".url", ".msc", ".py", ".pyw", ".appref-ms", ".application", ".gadget",
        ".inf", ".scf", ".sh",
    },
}  # fmt: skip


def _a_program(path: str, platform: str) -> bool:
    if os.path.splitext(path.rstrip("/\\"))[1].lower() in PROGRAMS.get(platform, set()):
        return True
    return platform != "win32" and os.path.isfile(path) and os.access(path, os.X_OK)


def _reveal(value: str, platform: str) -> Launch:
    if platform == "win32":
        return Launch("run", ["explorer", f"/select,{value}"])
    if platform == "darwin":
        return Launch("run", ["open", "-R", value])
    return Launch("run", ["xdg-open", os.path.dirname(value) or "/"])


def launch_for(
    art: dict[str, Any], *, reveal: bool, editor: str, url_command: str, platform: str
) -> Launch:
    """What Open (or Show in folder, with `reveal`) runs for an artifact on `platform`."""
    value = art["value"]
    if art["kind"] == "url":
        if reveal:
            raise CannotOpen("only a file has a folder to show")
        if not WEB.match(value):
            raise CannotOpen(f"{value} is not a web address")
        if url_command.strip():
            return Launch("run", [*_words(URL_COMMAND, url_command), value], URL_COMMAND)
        return Launch("browser", [value], URL_COMMAND)
    if art["kind"] != "file":
        raise CannotOpen("only a file or a URL opens")
    if not os.path.exists(value):
        raise CannotOpen("the file is gone")
    if reveal:
        return _reveal(value, platform)
    # Agent HTML opens in a browser outside hage, never from hage's origin.
    setting, command = (
        (URL_COMMAND, url_command) if value.lower().endswith(HTML) else (EDITOR, editor)
    )
    if command.strip():
        return Launch("run", [*_words(setting, command), value], setting)
    if _a_program(value, platform):
        return _reveal(value, platform)
    opener = _default_opener(platform)
    if opener is None:
        return Launch("startfile", [value], setting)
    return Launch("run", [opener, value], setting)


def _start(launch: Launch) -> None:
    if launch.how == "browser":
        import webbrowser

        if not webbrowser.open_new_tab(launch.argv[0]):
            raise CannotOpen("no browser was found")
        return
    if launch.how == "startfile":
        os.startfile(launch.argv[0])  # type: ignore[attr-defined]  # Windows only
        return
    try:
        proc = subprocess.Popen(
            launch.argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise CannotOpen(
            f"{launch.argv[0]} did not start ({exc.strerror or exc}): set {launch.setting} in"
            " Settings → Artifacts"
        ) from None
    # Reaped in the background: an editor can run for hours.
    threading.Thread(target=proc.wait, daemon=True).start()


def command_found(setting: str, command: str, platform: str, which: Callable[[str], Any]) -> Found:
    """The doctor's look at a set command's first word, or at the OS default when empty."""
    try:
        words = shlex.split(command)
    except ValueError:
        return Found("missing", f"{setting}: {command}", reason="it does not split into words")
    program = words[0] if words else _default_opener(platform)
    if program is None:
        return Found("ok", f"{setting}: empty, as a double-click", "os.startfile")
    looked_for = f"{setting}: {program}" + ("" if words else " (empty = the OS default)")
    path = which(program)
    return Found("ok", looked_for, path) if path else Found("missing", looked_for)


class OpenParams(BaseModel):
    id: int
    reveal: bool = False


class Opened(BaseModel):
    opened: str | None
    refused: str | None


class Opener(BaseModel):
    reveal: str


def register(hage: Hage) -> None:
    def extractor(key: str, find: Any) -> None:
        def handler(batch: Batch, store: Finds) -> None:
            if hage.settings.get(key):
                store.put(find(batch))

        hage.messages.extractor(key, handler)

    refused = False

    def warn(_: Any = None) -> None:
        hage.status("jev", REFUSED if refused else None if key else NO_KEY, tone="caution")

    def judge(criteria: dict[str, str]) -> Any:
        def ask(state: dict[str, Any], questions: list[dict[str, Any]]) -> list[float] | None:
            nonlocal refused
            try:
                return jev_judge(key, state, questions, criteria, hage.log)
            except Refused:
                refused = True
                warn()
                return None

        return ask if key else None

    def threshold(setting: str) -> float:
        return (hage.settings.get(setting) or 0) / 100

    def shell_keys(session_id: str) -> ShellKeys:
        row = hage.sessions.get(session_id)
        adapter = hage.agents.get(row["agent"]) if row else None
        return ShellKeys(adapter.command_keys, adapter.cwd_keys) if adapter else SHELL_KEYS

    def file(batch: Batch) -> list[dict[str, Any]]:
        warn()
        state_key = f"{batch.session_id}:seen"
        seen = hage.state.get(state_key) or {}
        found = files(
            batch.messages,
            seen,
            hage.model if hage.settings.get("fileModel") else None,
            judge(JUDGE_CRITERIA),
            threshold("fileJudge"),
            lambda: Marks.of(hage.artifacts.list(status=list(MARKS))),
            shell_keys(batch.session_id),
        )
        hage.state.put(state_key, seen)
        return found

    def url(batch: Batch) -> list[dict[str, Any]]:
        warn()
        state_key = f"{batch.session_id}:links"
        seen = hage.state.get(state_key) or {}
        found = urls(
            batch.messages,
            bool(hage.settings.get("shortRefs")),
            seen,
            judge(LINK_CRITERIA),
            threshold("urlJudge"),
        )
        hage.state.put(state_key, seen)
        return found

    def forgotten(event: Any) -> None:
        for kind in ("seen", "links"):
            hage.state.delete(f"{event.sessionId}:{kind}")

    def text_setting(key: str) -> str:
        return hage.settings.get(key) or ""

    def open_artifact(p: OpenParams, _call: Any) -> Opened:
        art = hage.artifacts.get(p.id)
        if art is None:
            return Opened(opened=None, refused=f"no artifact {p.id}")
        editor, url_command = text_setting("editorCommand"), text_setting("urlCommand")
        try:
            launch = launch_for(
                art, reveal=p.reveal, editor=editor, url_command=url_command, platform=sys.platform
            )
            _start(launch)
        except CannotOpen as no:
            return Opened(opened=None, refused=str(no))
        return Opened(opened=shlex.join(launch.argv), refused=None)

    hage.rpc("open", open_artifact, params=OpenParams, result=Opened, web=True, public=True)
    hage.rpc(
        "opener",
        lambda _p, _c: Opener(reveal=reveal_label(sys.platform)),
        result=Opener,
        web=True,
        public=True,
    )
    for name, setting, key in (
        ("editor-command", EDITOR, "editorCommand"),
        ("url-command", URL_COMMAND, "urlCommand"),
    ):
        hage.doctor.check(
            name,
            lambda setting=setting, key=key: command_found(
                setting, text_setting(key), sys.platform, shutil.which
            ),
            kind="binary",
            fix=f"Settings → Artifacts: set {setting} to a command on PATH, or empty for the OS"
            " default (Linux: install xdg-utils for xdg-open)",
            feature=hage.doctor.Feature(
                f"Artifacts: Open with the {setting}",
                "the Open button of an artifact row does not open it",
            ),
        )

    key = jev_key()
    hage.on("sweep.done", warn)

    extractor("file", file)
    extractor("url", url)
    hage.on("session.forgotten", forgotten)
    hage.doctor.check(
        "jev-key",
        _jev_key_set,
        kind="other",
        fix="set JEV_API_KEY (a TypeSafe key) in the daemon's environment",
        feature=hage.doctor.Feature(
            "Artifacts: only the files and links the agent made for you",
            "every file and link the agent names is offered, also the ones it only read or cites",
        ),
    )
    hage.doctor.feature(
        "fileModel",
        "Artifacts: full paths of the files an agent names",
        impact="a file the agent names by its name only, in a folder no plain"
        " rule finds, is not found",
        needs=("model",),
        group="inference",
    )
    hage.doctor.check(
        "git",
        _git_on_path,
        kind="binary",
        fix="install git (macOS: `xcode-select --install`)",
        feature=hage.doctor.Feature(
            "Artifacts: GitHub links from #n references",
            "a #n or owner/repo#n in a session is not made a GitHub link",
        ),
    )


def _git_on_path() -> Found:
    path = shutil.which("git")
    return Found("ok", "git on PATH", path) if path else Found("missing", "git on PATH")


def _jev_key_set() -> Found:
    looked_for = " or ".join(JEV_KEYS)
    return Found("ok", looked_for, "set") if jev_key() else Found("missing", looked_for)
