from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from hage.agent_api import ProcessHandle, ProcessSignature

Kind = Literal["server", "tui", "run", "acp", "other"]

NAMES = ("opencode", "opencode-cli")
STORE_FILES = "*/opencode*.db"
DESKTOP = "opencode-cli"
CLIENTS = ("tui", "run", "acp")
# `opencode --help` (2.6.6). Any other first word is the TUI's `[<directory>]`.
SUBCOMMANDS: dict[str, Kind] = {"serve": "server", "run": "run", "acp": "acp", "mini": "tui"}
OTHER_SUBCOMMANDS = frozenset(
    "upgrade update uninstall api debug auth mcp plugin models stats session service"
    " reload machine pair".split()
)
VALUE_FLAGS = frozenset(
    {"--server", "--session", "-s", "--prompt", "-p", "--log-level", "--completions"}
)
SESSION_FLAGS = ("-s", "--session")
FORK_FLAG = "--fork"
# hage splits `ps` args on spaces, so the desktop's `…/Application Support/…/opencode-cli` is in pieces.
SPLIT_PATH_PIECES = 4


@dataclass(frozen=True)
class Invocation:
    """A server holds the store; a client (the TUI, `mini`, `run`, `acp`) holds none and names a
    session only with `-s <id>`, and not with `--fork`, which makes a new session."""

    kind: Kind
    session: str | None = None


def invocation(argv: Sequence[str]) -> Invocation | None:
    start = _program(argv)
    if start is None:
        return None
    args = argv[start + 1 :]
    kind = _kind(args)
    return Invocation(kind, _session(args) if kind in ("tui", "run") else None)


def _program(argv: Sequence[str]) -> int | None:
    if not argv:
        return None
    if _is_program(argv[0]):
        return 0
    if not argv[0].startswith("/"):
        return None
    for i, token in enumerate(argv[1:SPLIT_PATH_PIECES], 1):
        if token.startswith(("-", "/")):
            return None
        if token.endswith("/" + DESKTOP):
            return i
    return None


def _is_program(token: str) -> bool:
    return any(token == name or token.endswith("/" + name) for name in NAMES)


def _kind(args: Sequence[str]) -> Kind:
    skip = False
    for token in args:
        if skip:
            skip = False
        elif token in VALUE_FLAGS:
            skip = True
        elif not token.startswith("-"):
            if token in SUBCOMMANDS:
                return SUBCOMMANDS[token]
            return "other" if token in OTHER_SUBCOMMANDS else "tui"
    return "tui"


def _session(args: Sequence[str]) -> str | None:
    if FORK_FLAG in args:
        return None
    for i, token in enumerate(args):
        if token in SESSION_FLAGS:
            return args[i + 1] if i + 1 < len(args) else None
        for flag in SESSION_FLAGS:
            if token.startswith(flag + "="):
                return token[len(flag) + 1 :]
    return None


def same_file(path: str, other: str) -> bool:
    """`lsof` gives real paths, and a home may be reached through a link."""
    if path == other:
        return True
    return os.path.basename(path) == os.path.basename(other) and os.path.realpath(
        path
    ) == os.path.realpath(other)


@dataclass(frozen=True)
class OpencodeSignature(ProcessSignature):
    store: str | None = None

    def invocation(self, handle: ProcessHandle) -> Invocation | None:
        return invocation(handle.argv)

    def matches(self, handle: ProcessHandle) -> bool:
        found = self.invocation(handle)
        return found is not None and found.kind in CLIENTS

    def holds(self, path: str) -> bool:
        return super().holds(path) or (self.store is not None and same_file(path, self.store))

    def holds_store(self, handle: ProcessHandle) -> bool:
        return self.store is not None and any(same_file(p, self.store) for p in handle.open_files)
