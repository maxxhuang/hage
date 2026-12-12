"""Headless Toad on `vh hage acp-proxy <session>`: tool cards, then one typed prompt.

Run with Toad's own Python (`head -1 "$(command -v toad)"`), `HV_ROOT` set, and hage's patch on
`PYTHONPATH` (`app/src/hage/web/toad_patch`), from the worktree root:

    PYTHONPATH=app/src/hage/web/toad_patch <toad python> \\
        .agents/skills/verify/scripts/toad_tool_cards.py <session> <out dir> <prompt text>

Writes `<out dir>/toad-cards.json` (each card: header, widgets built while closed, the tail of
what it shows when open, and the prompt the fake codex got) and the screen as text and SVG.
Toad runs a prompt that starts with a shell word (`echo:…`) as a shell command: type plain text.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

session, out, prompt = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
scratch = Path(tempfile.mkdtemp(prefix="toad-cards-"))
for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
    os.environ[name] = str(scratch / name)
(scratch / "XDG_CONFIG_HOME/toad").mkdir(parents=True)
# hage's own Toad setting (`hage.toad.CONFIG`).
(scratch / "XDG_CONFIG_HOME/toad/toad.json").write_text('{"tools": {"expand": "never"}}')

from textual.keys import _character_to_key  # noqa: E402
from textual.widgets import Markdown, Static  # noqa: E402
from toad.app import ToadApp  # noqa: E402
from toad.widgets.conversation import Conversation  # noqa: E402
from toad.widgets.tool_call import ToolCall  # noqa: E402

VH = Path.cwd() / ".agents/skills/verify/scripts/vh"
AGENT = {
    "identity": "hage.verify", "name": "hage", "short_name": "hage", "url": "",
    "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
    "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
    "actions": {}, "run_command": {"*": f"cd {Path.cwd()} && {VH} hage acp-proxy {session}"},
}


def shown(card):
    texts = []
    for widget in card.query_one("#tool-content").children:
        if isinstance(widget, Markdown):
            texts.append(widget.source)
        elif isinstance(widget, Static):
            texts.append(str(widget.content))
    return "\n".join(texts)


async def main():
    app = ToadApp(agent_data=AGENT, project_dir=str(scratch))
    async with app.run_test(size=(110, 40)) as pilot:
        conversation = app.screen.query_one(Conversation)

        def text():
            return "\n".join(str(getattr(w, "source", "")) for w in conversation.query("Markdown"))

        async def until(ready, what):
            deadline = time.monotonic() + 60
            while not ready():
                if time.monotonic() > deadline:
                    raise TimeoutError(what)
                await pilot.pause(0.05)

        def screen(name):
            conversation.window.scroll_end(animate=False)
            strips = "\n".join(s.text for s in app.screen._compositor.render_strips())
            (out / f"toad-{name}.txt").write_text(strips)
            app.save_screenshot(filename=f"toad-{name}.svg", path=str(out))

        await until(lambda: "live from here" in text(), "the replay did not end")
        await pilot.pause(0.5)
        cards = list(conversation.query(ToolCall))
        report = {"cards": []}
        for card in cards:
            report["cards"].append({
                "header": str(card.tool_call_header_content),
                "builtWhileClosed": len(list(card.query_one("#tool-content").walk_children())),
            })
        await pilot.pause(0.1)
        screen("closed")
        for card, row in zip(cards, report["cards"]):
            card.expanded = True
            row["loadingAtOpen"] = any(
                "-hage-loading" in w.classes for w in card.query_one("#tool-content").children
            )
            await until(lambda: not any(
                "-hage-loading" in w.classes for w in card.query_one("#tool-content").children
            ), "a card stays loading")
            body = shown(card)
            row["openChars"] = len(body)
            row["openTail"] = body[-40:]
            if card is not cards[-1]:
                card.expanded = False
        await pilot.pause(0.2)
        screen("last-open")
        area = conversation.prompt.prompt_text_area
        area.focus()
        await until(lambda: app.focused is area, "the prompt did not take focus")
        await pilot.press(*[_character_to_key(c) for c in prompt])
        await pilot.press("enter")
        log = Path(os.environ["HV_ROOT"]) / "fake-codex.jsonl"

        watch_at = [0.0]

        def received():
            for line in log.read_text().splitlines():
                request = json.loads(line)
                if request.get("method") == "turn/start":
                    sent = [i.get("text") for i in request["params"].get("input", [])]
                    if prompt in sent:
                        report["receivedPrompt"] = sent
                        return True
            if time.monotonic() < watch_at[0]:
                return False
            watch_at[0] = time.monotonic() + 1
            try:
                watch = subprocess.run(
                    [str(VH), "hage", "watch", session, "--no-follow"],
                    capture_output=True, text=True, check=False, timeout=10,
                ).stdout
            except subprocess.TimeoutExpired:
                return False
            if watch.count(prompt) == 1:
                report["receivedPrompt"] = "hage watch: the prompt once"
                return True
            return False

        await until(received, "the prompt did not reach the agent")
        await pilot.pause(0.3)
        screen("after-prompt")
        (out / "toad-cards.json").write_text(json.dumps(report, indent=1))
        print(json.dumps(report))


try:
    asyncio.run(main())
finally:
    shutil.rmtree(scratch, ignore_errors=True)
