"""Who may spawn `ps`. Each reader had its own failure convention (`[]`, `""`, None, the rows of
a cut read), and callers took a failed read for "the process is gone" (#1001, #1008, #1018).
Core reads the whole table through `hage.discovery.table()`, None when `ps` failed; an
extension, which may not import core, through its own owner module."""

from __future__ import annotations

import ast
import os
from functools import cache
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "hage"

# The modules that spawn `ps`, with why. It only shrinks. `pid`: only `ps -p <pid>` lookups,
# which answer for the listed pids and are not a process table.
OWNERS = {
    "discovery.py": "owner",
    "extensions/cursor/processes.py": "owner",
    "web/retention.py": "rss",
    "web/servers.py": "lstart",
    "web/terminal.py": "pid",
    "extensions/codex/hook.py": "pid",
    "extensions/agy/policy.py": "pid",
}

SPAWNS = {
    "run",
    "call",
    "check_call",
    "check_output",
    "getoutput",
    "getstatusoutput",
    "Popen",
    "create_subprocess_exec",
    "create_subprocess_shell",
}


def _is_ps(node: ast.AST) -> bool:
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        return False
    words = node.value.split()
    return bool(words) and os.path.basename(words[0]) == "ps"


def _callee(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _wrappers(trees: dict[str, ast.Module]) -> set[str]:
    """The functions that spawn a process, so `_run(["ps", ...])` counts as a spawn."""
    found = set()
    for tree in trees.values():
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef) and any(
                isinstance(c, ast.Call) and _callee(c) in SPAWNS for c in ast.walk(fn)
            ):
                found.add(fn.name)
    return found


def _ps_spawns(tree: ast.Module, spawners: set[str]) -> list[tuple[int, list[ast.AST]]]:
    """Each `ps` argv: a spawn call whose first argument is `ps`, or a list or tuple that starts
    with it. Each comes with its line and its argv items."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.List | ast.Tuple) and node.elts and _is_ps(node.elts[0]):
            found.append((node.lineno, list(node.elts)))
        elif isinstance(node, ast.Call) and _callee(node) in spawners and node.args:
            if _is_ps(node.args[0]):
                found.append((node.lineno, list(node.args)))
    return found


def _modules() -> dict[str, ast.Module]:
    return {
        path.relative_to(SRC).as_posix(): ast.parse(path.read_text(), str(path))
        for path in sorted(SRC.rglob("*.py"))
    }


def _reader_for(module: str) -> str:
    parts = module.split("/")
    if parts[0] != "extensions" or len(parts) < 3:
        return "read the process table through `hage.discovery.table()` (None when `ps` failed)"
    owner = next((m for m in OWNERS if m.startswith(f"extensions/{parts[1]}/")), None)
    if owner is not None and OWNERS[owner] == "owner":
        return f"read the process table through the extension's owner module `{owner}`"
    return (
        f"give `extensions/{parts[1]}/` one owner module whose reader returns None when `ps`"
        " fails, and list it in OWNERS (an extension may not import hage core)"
    )


@cache
def _spawns_by_module() -> dict[str, list[tuple[int, list[ast.AST]]]]:
    trees = _modules()
    spawners = SPAWNS | _wrappers(trees)
    return {m: spawns for m, tree in trees.items() if (spawns := _ps_spawns(tree, spawners))}


def test_only_the_owner_modules_spawn_ps():
    found = _spawns_by_module()
    errors = [
        f"hage/{module}:{line} spawns `ps`: {_reader_for(module)}."
        for module, spawns in found.items()
        if module not in OWNERS
        for line, _ in spawns
    ]
    errors += [
        f"hage/{module}:{line} reads a process table, but its OWNERS reason is `pid` (`ps -p`"
        f" lookups only): {_reader_for(module)}."
        for module, spawns in found.items()
        if OWNERS.get(module) == "pid"
        for line, argv in spawns
        if not any(isinstance(a, ast.Constant) and a.value == "-p" for a in argv)
    ]
    assert not errors, "\n".join(errors)


def test_each_owner_still_spawns_ps():
    found = _spawns_by_module()
    stale = [m for m in OWNERS if m not in found]
    assert not stale, f"no `ps` spawn left in {stale}: remove them from OWNERS"
