"""Advisory lint for hazard patterns in added lines (`just concern-lint [BASE]`).

Each rule names the concern in docs/agents/cross-cutting-concerns.md that it guards. The lint reads
only the lines a change adds: committed since BASE (default `main`), uncommitted, and untracked
files. It prints each hit as `path:line: concern N: message` and always exits 0. `--all` reads every
tracked line, to measure a rule on the whole tree. A line with `concern-lint:` and a reason in a
comment is waived.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from concern_diff import (
    added_lines,
    header,
    line_count,
    no_base,
    resolve_base,
    tracked_files,
)

ROOT = Path(__file__).resolve().parents[1]
WAIVER = "concern-lint:"

Hit = tuple[int, str]


@dataclass(frozen=True)
class Rule:
    concern: int
    applies: Callable[[str], bool]
    find: Callable[[str, set[int]], list[Hit]]
    skip_in_all: frozenset[str] = frozenset()


def all_lines() -> dict[str, set[int]]:
    paths = (path for path in tracked_files() if path.endswith(".py"))
    return {path: set(range(1, line_count(path) + 1)) for path in paths}


def lint(added: dict[str, set[int]], whole_tree: bool = False) -> list[str]:
    out: list[str] = []
    for path in sorted(added):
        full = ROOT / path
        if not path.endswith(".py") or not full.is_file():
            continue
        source = full.read_text(errors="replace")
        lines = source.splitlines()
        for rule in RULES:
            if not rule.applies(path) or (whole_tree and path in rule.skip_in_all):
                continue
            for number, message in sorted(rule.find(source, added[path])):
                if WAIVER not in lines[number - 1]:
                    out.append(f"{path}:{number}: concern {rule.concern}: {message}")
    return out


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _parse(source: str) -> ast.AST | None:
    try:
        return ast.parse(source)
    except SyntaxError:
        return None


# Concern 30: a sync file or process call in an async def blocks the loop.
BLOCKING_CALLS = frozenset(
    {"open", "time.sleep", "subprocess.run", "subprocess.check_output", "subprocess.Popen"}
)
BLOCKING_METHODS = frozenset({"read_text", "write_text"})


class _LoopCalls(ast.NodeVisitor):
    def __init__(self, added: set[int]) -> None:
        self.added = added
        self.scopes: list[ast.AST] = []
        self.hits: list[Hit] = []

    def _scope(self, node: ast.AST) -> None:
        self.scopes.append(node)
        self.generic_visit(node)
        self.scopes.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _scope

    def visit_Call(self, node: ast.Call) -> None:
        name = _dotted(node.func)
        method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        scope = self.scopes[-1] if self.scopes else None
        if (
            node.lineno in self.added
            and isinstance(scope, ast.AsyncFunctionDef)
            and (name in BLOCKING_CALLS or method in BLOCKING_METHODS)
        ):
            self.hits.append(
                (
                    node.lineno,
                    f"sync {name or '.' + method}() in async def {scope.name}: use "
                    "asyncio.to_thread, or keep the result in memory and refresh it off the loop",
                )
            )
        self.generic_visit(node)


def loop_sync_calls(source: str, added: set[int]) -> list[Hit]:
    if "async def" not in source:
        return []
    tree = _parse(source)
    if tree is None:
        return []
    finder = _LoopCalls(added)
    finder.visit(tree)
    return finder.hits


# Concern 6: a test reaches the live home. The opt-in real-agent and real-launchd tests do so on
# purpose (REAL_AGENTS.md), so they are not scanned.
REAL_TEST_GLOBS = ("app/tests/test_real_*.py", "app/tests/*_real.py", "app/tests/*_real_*.py")
LIVE_HOME = "~/.hage"


class _LiveHome(ast.NodeVisitor):
    def __init__(self, added: set[int]) -> None:
        self.added = added
        self.hits: list[Hit] = []

    def visit_Constant(self, node: ast.Constant) -> None:
        if (
            node.lineno in self.added
            and isinstance(node.value, str)
            and node.value.startswith(LIVE_HOME)
        ):
            self.hits.append((node.lineno, f"literal {LIVE_HOME} path in a test: use a test home"))

    def visit_Call(self, node: ast.Call) -> None:
        if node.lineno in self.added and _dotted(node.func) in {"Path.home", "pathlib.Path.home"}:
            self.hits.append((node.lineno, "Path.home() in a test: use a test home"))
        self.generic_visit(node)


def live_home_uses(source: str, added: set[int]) -> list[Hit]:
    if LIVE_HOME not in source and "Path.home" not in source:
        return []
    tree = _parse(source)
    if tree is None:
        return []
    finder = _LiveHome(added)
    finder.visit(tree)
    return finder.hits


# Concern 3: a Herdr call in core needs its per-host behaviour stated in the concern.
HERDR_CALL = re.compile(
    r"\bherdr\.\w+\(|\brun_herdr\(|\bHerdr(?:Cli|Error)\b"
    r"|\bfrom [.\w]*herdr import\b|[\"']herdr[\"']"
)
# The files that name Herdr today. `--all` skips them: their lines are too many to waive.
HERDR_OWNERS = (
    "app/src/hage/herdr.py",
    "app/src/hage/web/terminal.py",
    "app/src/hage/web/__init__.py",
    "app/src/hage/daemon.py",
    "app/src/hage/cli.py",
    "app/src/hage/adapters/base.py",
    "app/src/hage/hook_shim.py",
    "app/src/hage/preflight.py",
)


def herdr_calls(source: str, added: set[int]) -> list[Hit]:
    return [
        (
            number,
            "Herdr call in a core file that does not use Herdr today: say what it does per host",
        )
        for number, text in enumerate(source.splitlines(), start=1)
        if number in added and HERDR_CALL.search(text)
    ]


def _core_file(path: str) -> bool:
    return path.startswith("app/src/hage/") and not path.startswith("app/src/hage/extensions/")


def _loop_file(path: str) -> bool:
    return path.startswith("app/src/hage/") and path.endswith(".py")


def _test_file(path: str) -> bool:
    return path.startswith("app/tests/") and not any(
        fnmatchcase(path, glob) for glob in REAL_TEST_GLOBS
    )


RULES: tuple[Rule, ...] = (
    Rule(30, _loop_file, loop_sync_calls),
    Rule(6, _test_file, live_home_uses),
    Rule(3, _core_file, herdr_calls, skip_in_all=frozenset(HERDR_OWNERS)),
)


def report(added: dict[str, set[int]], whole_tree: bool = False) -> str:
    hits = lint(added, whole_tree)
    return "".join(f"{hit}\n" for hit in hits) or "No advisory hits.\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "base", nargs="?", default="main", help="ref to diff against (default: main)"
    )
    parser.add_argument(
        "--all", action="store_true", help="read every tracked line, not only the added ones"
    )
    args = parser.parse_args(argv)
    if args.all:
        sys.stdout.write("Scope: every tracked line (--all).\n")
        sys.stdout.write(report(all_lines(), whole_tree=True))
        return 0
    ref = resolve_base(args.base)
    if ref is None:
        sys.stdout.write(no_base(args.base))
        return 0
    sys.stdout.write(header(ref))
    sys.stdout.write(report(added_lines(ref)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
