"""Toad keeps reply text and its own formatting when Assistant marks change."""

import os
import subprocess

import pytest
from test_conversation import toads_python

from hage.web.views import TOAD_PATCH

pytestmark = pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")


def test_a_removed_mark_does_not_leave_its_style_on_a_reused_paragraph():
    code = """
from textual.content import Content
from textual.widgets._markdown import MarkdownParagraph
from toad.widgets.agent_response import AgentResponse
import sitecustomize

class Block:
    def __init__(self):
        self._markdown = AgentResponse()
    def update(self, content):
        self.content = content

block = Block()
block._markdown._hage_parts = [{'kind': 'decision', 'quote': 'Shall I **run**?'}]
plain = Content('Shall I run?').stylize('bold #ffffff on #103649', 8, 11)
MarkdownParagraph.set_content(block, plain)
marked = block.content
assert marked.plain == plain.plain
assert any(not isinstance(span.style, str) and span.style.meta.get('hage-assistant-mark') for span in marked.spans)
block._markdown._hage_parts = []
MarkdownParagraph.set_content(block, marked)
assert block.content.plain == plain.plain
assert block.content.spans == plain.spans
untouched = Content('ordinary')
MarkdownParagraph.set_content(block, untouched)
assert block.content is untouched
"""
    env = {**os.environ, "PYTHONPATH": str(TOAD_PATCH)}
    subprocess.run(
        [toads_python(), "-c", code], env=env, check=True, capture_output=True, text=True
    )


def test_mark_colors_follow_the_selected_swatch_and_theme(tmp_path):
    path = tmp_path / "settings.json"
    code = """
import json, os
from pathlib import Path
import sitecustomize
path = Path(os.environ['HAGE_TOAD_MARK_SETTINGS'])
def styles(theme, swatch):
    path.write_text(json.dumps({'theme': theme, 'glowDecision': swatch}))
    return sitecustomize._mark_styles()['decision']
default = styles('light', 'sky')
assert styles('light', 'off') == default
assert styles('light', 'rose') != default
assert styles('dark', 'rose') != styles('light', 'rose')
"""
    env = {**os.environ, "PYTHONPATH": str(TOAD_PATCH), "HAGE_TOAD_MARK_SETTINGS": str(path)}
    subprocess.run(
        [toads_python(), "-c", code], env=env, check=True, capture_output=True, text=True
    )


def test_mark_colors_match_the_assistant_quote_mark(tmp_path):
    path = tmp_path / "settings.json"
    code = """
import json, os
from pathlib import Path
import sitecustomize
path = Path(os.environ['HAGE_TOAD_MARK_SETTINGS'])
def colors(theme):
    path.write_text(json.dumps({'theme': theme, 'glowAction': 'lavender'}))
    style = sitecustomize._mark_styles()['action']
    return style.foreground.hex.lower(), style.background.hex.lower()
assert colors('light') == ('#1d1d1f', '#d4cce7'), colors('light')
assert colors('dark') == ('#f5f5f7', '#463c58'), colors('dark')
"""
    env = {**os.environ, "PYTHONPATH": str(TOAD_PATCH), "HAGE_TOAD_MARK_SETTINGS": str(path)}
    subprocess.run(
        [toads_python(), "-c", code], env=env, check=True, capture_output=True, text=True
    )


def test_heading_marks_arrive_and_leave_without_changing_text():
    code = """
import asyncio
from textual.app import App, ComposeResult
from textual.widgets._markdown import MarkdownH2
from toad.widgets.agent_response import AgentResponse
import sitecustomize

class TestApp(App):
    def compose(self) -> ComposeResult:
        yield AgentResponse()

async def main():
    app = TestApp()
    async with app.run_test() as pilot:
        response = app.query_one(AgentResponse)
        await response.update('## Please choose the light palette.')
        await pilot.pause()
        heading = response.query_one(MarkdownH2)
        original = heading._content
        sitecustomize._refresh_response(response, [{'kind':'decision', 'quote':'Please choose the light palette.'}])
        marked = heading._content
        assert marked.plain == original.plain == 'Please choose the light palette.'
        assert any(not isinstance(span.style, str) and span.style.meta.get('hage-assistant-mark') for span in marked.spans)
        sitecustomize._refresh_response(response, [])
        assert heading._content.plain == original.plain
        assert heading._content.spans == original.spans
        plain = heading._content
        heading.set_content(plain)
        assert heading._content is plain

asyncio.run(main())
"""
    env = {**os.environ, "PYTHONPATH": str(TOAD_PATCH)}
    subprocess.run(
        [toads_python(), "-c", code], env=env, check=True, capture_output=True, text=True
    )


def test_marks_find_quotes_the_detector_shortened_or_joined():
    # The detector's model writes "words" that join a heading with its list items, drop the
    # Markdown, or cut the middle with "...": each must still mark the place it starts.
    code = r'''
import asyncio
from textual.app import App, ComposeResult
from textual.widgets._markdown import MarkdownBlock
from toad.widgets.agent_response import AgentResponse
import sitecustomize

REPLY = """\
❓ **Q1** - **The term**: What do we call this? I propose **update notice**: a Notice that a newer hage is available.

---

❓ **Q2** - **Where it shows**: There are three places:
- (a) **CLI**: one line on stderr after the command's output.
- (b) **hage web**: a Notice in the attention list.
- (c) **`hage doctor`**: an "update" row that is always there.

---

❓ **Q3** - **Where hage reads the latest version**:
- **release**: the PyPI JSON API (`https://pypi.org/pypi/hage/json`), reading `info.version`.
- **source**: `git fetch origin main`, which changes only the remote-tracking ref.
- **unmanaged**: no check and no notice.

---

❓ **Q4** - **Who checks, how often, where the result goes**: The **daemon** does the check. It runs once at start and then every 24 h, and it writes the result to `~/.hage/update-check.json`.

---

❓ **Q5** - **How to turn it off**: Use the env var `HAGE_NO_UPDATE_CHECK=1` and a setting `update_check` (on/off) in daemon settings.

---

❓ **Q6** - **The text for each channel**:
- **release**: `hage 0.3.0 is available (installed 0.2.1). Run: hage update`.
- **source, on clean `main`**: `origin/main is 12 commits ahead of your checkout (main@abc1234).`
"""

QUOTES = [
    "Q1 - The term: What do we call this? I propose update notice",
    "Q2 - Where it shows: There are three places: (a) CLI, (b) hage web, (c) hage doctor",
    "Q3 - Where hage reads the latest version: release: the PyPI JSON API; source: git fetch origin main; unmanaged: no check",
    "Q4 - Who checks, how often, where the result goes: The daemon does the check... every 24 h",
    "Q5 - How to turn it off: Use the env var HAGE_NO_UPDATE_CHECK=1 and a setting update_check",
    "Q6 - The text for each channel: release, source on clean main, source on another branch or dirty tree",
]

class TestApp(App):
    def compose(self) -> ComposeResult:
        yield AgentResponse()

def marked_text(block):
    content = block._content
    return [
        content.plain[span.start:span.end]
        for span in content.spans
        if not isinstance(span.style, str) and span.style.meta.get('hage-assistant-mark')
    ]

async def main():
    app = TestApp()
    async with app.run_test() as pilot:
        response = app.query_one(AgentResponse)
        await response.update(REPLY)
        await pilot.pause()
        sitecustomize._refresh_response(response, [{'kind': 'decision', 'quote': q} for q in QUOTES])
        marks = [m for block in response.query(MarkdownBlock) for m in marked_text(block)]
        unmarked = [q for q in QUOTES if not any(m.startswith(q.split(':')[0]) for m in marks)]
        assert not unmarked, (unmarked, marks)
        assert 'every 24 h' in marks, marks

asyncio.run(main())
'''
    env = {**os.environ, "PYTHONPATH": str(TOAD_PATCH)}
    result = subprocess.run([toads_python(), "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
