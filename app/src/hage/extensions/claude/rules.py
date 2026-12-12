"""claude's `ask` permission rules: a call one of them names is decided at claude's dialog.

Measured on 2.1.285 (#123): under a matching `ask` rule claude ignores a hook's `allow`
and keeps its dialog open, while a hook's `deny` still applies. The hook payload names
no rule, so hage reads the rules itself.

Matching is wider than claude's on purpose. A false match only takes the Allow button
away; a missed one records an answer claude never applied.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from hage.agent_api import read_json

# Settings the organization pushes from the server; claude caches them here.
REMOTE_SETTINGS = "~/.claude/remote-settings.json"
REMOTE_ENV = "HAGE_CLAUDE_REMOTE_SETTINGS"


def ask_rule_for(payload: dict[str, Any]) -> tuple[str, str] | None:
    """The first `ask` rule that names this call, and the file it is in."""
    tool = payload.get("tool_name") or ""
    raw = payload.get("tool_input") or {}
    for path, settings in _sources(payload.get("cwd")):
        rules = (settings.get("permissions") or {}).get("ask") or []
        for rule in rules:
            if isinstance(rule, str) and _matches(rule, tool, raw):
                return rule, path
    return None


def _sources(cwd: str | None) -> list[tuple[str, dict[str, Any]]]:
    from . import hook as claude_hook

    remote = os.environ.get(REMOTE_ENV) or os.path.expanduser(REMOTE_SETTINGS)
    managed = [_read(p) for p in (remote, *claude_hook.managed_paths())]
    managed = [m for m in managed if m[1]]
    if any(s.get("allowManagedPermissionRulesOnly") is True for _, s in managed):
        return managed
    local = [str(claude_hook.settings_path())]
    if cwd:
        local += [
            str(Path(cwd) / ".claude" / name) for name in ("settings.json", "settings.local.json")
        ]
    return managed + [m for m in map(_read, local) if m[1]]


def _read(path: str) -> tuple[str, dict[str, Any]]:
    try:
        settings = read_json(Path(path))
    except OSError, ValueError:
        return path, {}
    return path, settings if isinstance(settings, dict) else {}


def _matches(rule: str, tool: str, raw: dict[str, Any]) -> bool:
    found = re.fullmatch(r"\s*([^()\s]+)\s*(?:\((.*)\))?\s*", rule)
    if not found:
        return False
    name, spec = found.groups()
    if name != tool and not (name.startswith("mcp__") and tool.startswith(name + "__")):
        return False
    if spec is None:
        return True
    if tool != "Bash":
        return True
    return _names_command(spec, str(raw.get("command") or ""))


def _names_command(spec: str, command: str) -> bool:
    """The rule's text before its first `*`, found anywhere in the command. This covers
    every part of a compound command, `sudo`, and a substitution, at the price of
    sometimes matching where claude would not."""
    literal = spec[:-2] if spec.endswith(":*") else spec.split("*", 1)[0]
    literal = _spaces(literal)
    return not literal.strip() or literal in _spaces(command)


def _spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text)
