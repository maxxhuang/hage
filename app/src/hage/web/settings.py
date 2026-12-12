"""The page's display settings, kept by the bridge in one file so every browser and run sees them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..jsonfile import read_object, write_atomic

# The first option of each is its default.
OPTIONS: dict[str, tuple[str, ...]] = {
    # How the page is laid out. Each layout joins this list when it is built.
    "layout": ("glass", "panes", "focus"),
    "placement": ("anchored", "docked", "floating"),
    "highlight": ("slate", "wash", "lift"),
    "theme": ("light", "dark"),
    "activityHalo": ("5", "3", "10", "off"),
    # Needs you (the key keeps its first name): a folded strip over the list, or a badge in the header.
    "waitsBar": ("badge", "strip"),
    "hover": ("panel", "card", "off"),
    "tempDirs": ("hide", "show"),
    "historyStyle": ("list", "rail", "pairs"),
    # How the Constellation draws a spawned session under its parent.
    "lineage": ("stack", "orbit", "branch", "tray"),
    # The Constellation's lines from the fleet to the tasks: always, or while a task's node is pressed.
    "fleetLines": ("show", "press"),
    # Subagents under their session in the Constellation and the Ledger, and how they are drawn.
    "subagentsTree": ("recent", "off", "running", "all"),
    "subagentNodes": ("rail", "tab", "beads"),
    # Skill uses on a session's node in the Constellation: which show, and how they are drawn.
    "skillsTree": ("all", "recent", "off"),
    "skillNodes": ("rail", "tab"),
    "spawnForm": ("popover", "sheet", "composer"),
    # Where a new session's agent runs: its own CLI in a Herdr pane, or driven by hage.
    "runIn": ("hage", "pane"),
    # Where the Constellation puts the prompt box; the Ledger always puts it in the panel.
    "promptPlace": ("panel", "row", "both", "composer"),
    # Whether the panel's prompt box stays under the Conversation tab, where Toad has its own.
    "convPrompt": ("hide", "show"),
    "sendKey": ("enter", "mod"),
    # What Watch in Herdr runs: Toad through `hage acp-proxy` (hage watch when hage finds no Toad).
    "terminalView": ("toad", "watch"),
    # The key that closes the session panel from inside Toad, which keeps plain Esc. Auto is per OS.
    "toadCloseKey": ("auto", "shift", "ctrl", "alt", "off"),
}
# The status glow's colour for each state: a named swatch (a light and a dark value in
# style.css), or off. Crimson and violet each mean one thing on the page, so they are not offered.
GLOW_SWATCHES = ("lime", "gold", "ember", "rose", "mint", "sky", "lavender", "pearl", "silver")
for _key, _first in {
    "glowRunning": "lime",
    "glowDecision": "sky",
    "glowError": "ember",
    "glowAction": "lavender",
    "glowOffer": "gold",
    "glowResult": "silver",
    "glowJob": "mint",
}.items():
    OPTIONS[_key] = (_first, *(s for s in GLOW_SWATCHES if s != _first), "off")
# The node text length: a number of characters, or empty for the whole text.
TEXT_LENGTH = range(10, 1000)
# Whole numbers and their unit. The Conversation tab's default size (a drag changes it per
# browser), Toad's font size, how many Toad views a browser tab keeps (the one on show
# included), how long a hidden one is kept, and the memory the kept views may use.
NUMBERS = {
    "convWidth": (range(400, 4001), "pixels"),
    "convHeight": (range(200, 4001), "pixels"),
    "convFontSize": (range(8, 41), "pixels"),
    "convKeepViews": (range(1, 21), "views"),
    "convKeepMinutes": (range(1, 241), "minutes"),
    "convMemoryMb": (range(256, 32769), "MiB"),
}
# What empty means for an optional number. Empty age: count and memory pressure end hidden views.
# Empty memory: a tenth of RAM, from 1 to 4 GiB. A value chosen before is kept.
EMPTY = {"convKeepMinutes": "no limit", "convMemoryMb": "a tenth of RAM, from 1 to 4 GiB"}
DEFAULTS = {
    **{key: options[0] for key, options in OPTIONS.items()},
    "textLength": "80",
    "convWidth": "980",
    "convHeight": "640",
    "convFontSize": "16",
    "convKeepViews": "5",
    "convKeepMinutes": "",
    "convMemoryMb": "",
}


def _whole(value: Any, allowed: range) -> bool:
    return isinstance(value, str) and value.isascii() and value.isdigit() and int(value) in allowed


def _valid(key: str, value: Any) -> bool:
    if key == "textLength":
        return value == "" or _whole(value, TEXT_LENGTH)
    if key in NUMBERS:
        return (key in EMPTY and value == "") or _whole(value, NUMBERS[key][0])
    return value in OPTIONS[key]


class BadSetting(ValueError):
    pass


# Needs you: a dismissed problem's key → its fingerprint, kept beside the settings.
DISMISSED = "dismissed"
DISMISSED_TEXT = 256
DISMISSED_MAX = 500


def _stored(path: Path) -> dict[str, Any]:
    return {
        key: value
        for key, value in read_object(path).items()
        if key in DEFAULTS and _valid(key, value)
    }


def _is_short_text(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= DISMISSED_TEXT


def load_dismissed(path: Path) -> dict[str, str]:
    stored = read_object(path).get(DISMISSED)
    if not isinstance(stored, dict):
        return {}
    return {
        key: value for key, value in stored.items() if _is_short_text(key) and _is_short_text(value)
    }


def load(path: Path) -> dict[str, str]:
    """A missing, unreadable or partly wrong file falls back to the default, key by key."""
    return {**DEFAULTS, **_stored(path)}


def save(path: Path, changes: dict[str, Any]) -> dict[str, str]:
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise BadSetting(f"{key!r} is not a setting; the settings are {', '.join(DEFAULTS)}")
        if key == "textLength" and not _valid(key, value):
            raise BadSetting(
                f"textLength cannot be {value!r}; give a whole number of characters from "
                f"{TEXT_LENGTH.start} to {TEXT_LENGTH.stop - 1}, or empty for the whole text"
            )
        if key in NUMBERS and not _valid(key, value):
            allowed, unit = NUMBERS[key]
            empty = f", or empty for {EMPTY[key]}" if key in EMPTY else ""
            raise BadSetting(
                f"{key} cannot be {value!r}; give a whole number of {unit} from "
                f"{allowed.start} to {allowed.stop - 1}{empty}"
            )
        if not _valid(key, value):
            raise BadSetting(f"{key} cannot be {value!r}; choose {', '.join(OPTIONS[key])}")
    # Only chosen keys go to the file, so a later change of a default still reaches the user.
    merged = {**_stored(path), **changes}
    dismissed = load_dismissed(path)
    write_atomic(path, {**merged, DISMISSED: dismissed} if dismissed else merged)
    return {**DEFAULTS, **merged}


def save_dismissed(path: Path, change: Any) -> dict[str, str]:
    """`dismiss` adds key → fingerprint; `forget` removes keys."""
    if not isinstance(change, dict) or not change or set(change) - {"dismiss", "forget"}:
        raise BadSetting(
            "give dismiss (a map of key to fingerprint) and/or forget (a list of keys)"
        )
    dismiss = change.get("dismiss", {})
    forget = change.get("forget", [])
    if not isinstance(dismiss, dict) or not all(
        _is_short_text(k) and _is_short_text(v) for k, v in dismiss.items()
    ):
        raise BadSetting(
            f"dismiss maps a key to a fingerprint, each text of at most {DISMISSED_TEXT} characters"
        )
    if not isinstance(forget, list) or not all(isinstance(k, str) for k in forget):
        raise BadSetting("forget is a list of keys")
    kept = {k: v for k, v in load_dismissed(path).items() if k not in forget}
    kept.update(dismiss)
    if len(kept) > DISMISSED_MAX:
        raise BadSetting(f"at most {DISMISSED_MAX} dismissed problems are kept")
    data = _stored(path)
    if kept:
        data[DISMISSED] = kept
    write_atomic(path, data)
    return kept
