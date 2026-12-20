"""Input to a Toad view in the Conversation tab (#560): Toad tells the tab when its prompt and
replay are ready, and keeps the unsent prompt of a session across a new Toad."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from test_conversation import toads_python

from hage.web.views import TOAD_PATCH

needs_toad = pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")

AGENT = """
import json, sys
how = sys.argv[1]
def send(m):
    print(json.dumps(m), flush=True)
def update(text, meta=None):
    params = {"sessionId": "s", "update": {"sessionUpdate": "agent_message_chunk",
              "content": {"type": "text", "text": text}}}
    if meta:
        params["_meta"] = meta
    send({"jsonrpc": "2.0", "method": "session/update", "params": params})
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        send({"jsonrpc": "2.0", "id": message["id"], "result":
              {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": []}})
    elif message.get("method") == "session/new":
        if how == "fail":
            send({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32000,
                  "message": "no", "data": {"reason": "refused", "details": "by test"}}})
            continue
        send({"jsonrpc": "2.0", "id": message["id"], "result": {"sessionId": "s"}})
        update("replayed")
        if how == "live":
            update("live from here", {"hage": {"live": True}})
        if how == "commands":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s",
                  "update": {"sessionUpdate": "available_commands_update", "availableCommands": [
                      {"name": "synced-" + "0" * 36 + "_" + "1" * 36 + "-built-in-browser",
                       "description": "Open the built-in browser of a synced plugin"}]}}})
            update("live from here", {"hage": {"live": True}})
    elif message.get("method") == "session/prompt":
        with open(sys.argv[2], "a") as log:
            log.write(json.dumps(message["params"]["prompt"]) + "\\n")
        send({"jsonrpc": "2.0", "id": message["id"], "result": {"stopReason": "end_turn"}})
"""

RUN = """
import asyncio, sys
from textual.drivers.headless_driver import HeadlessDriver
from toad.app import ToadApp
from toad.widgets.conversation import Conversation

how, web = sys.argv[2], sys.argv[3] == "web"
HeadlessDriver.is_web = property(lambda self: web)
agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {},
         "run_command": {"*": f"{sys.executable} {sys.argv[1]} {how} {sys.argv[5]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[4])
    def open_url(url, new_tab=True):
        conversation = app.screen.query_one(Conversation)
        print("signal", url, new_tab, conversation.agent_ready)
    app.open_url = open_url
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause(2)
asyncio.run(main())
"""


def run_toad(tmp_path: Path, script: str, *args: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "agent.py").write_text(AGENT)
    (tmp_path / "run.py").write_text(script)
    (tmp_path / "project").mkdir(exist_ok=True)
    env = {
        "PYTHONPATH": str(TOAD_PATCH),
        "PATH": "/usr/bin:/bin",
        "HAGE_TOAD_DRAFT": str(tmp_path / "draft.txt"),
        **{n: str(tmp_path / n) for n in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")},
    }
    return subprocess.run(
        [toads_python() or "", str(tmp_path / "run.py"), str(tmp_path / "agent.py"), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.slow
@needs_toad
@pytest.mark.parametrize(
    ("how", "web", "signals"),
    [
        ("live", "web", ["signal #hage:ready False True"]),
        ("replay", "web", []),
        ("live", "terminal", []),
        ("fail", "web", ["signal #hage:failed?reason=refused False True"]),
    ],
)
def test_a_web_toad_says_once_when_its_prompt_and_replay_are_ready(
    tmp_path: Path, how: str, web: str, signals: list[str]
) -> None:
    out = run_toad(
        tmp_path, RUN, how, web, str(tmp_path / "project"), str(tmp_path / "prompts.jsonl")
    )
    got = [
        line
        for line in out.stdout.splitlines()
        if line.startswith("signal") and "#hage:pid" not in line
    ]
    assert got == signals, out.stderr[-2000:]


FLASH = """
import asyncio, sys
from textual.drivers.headless_driver import HeadlessDriver
from toad.app import ToadApp
from toad.widgets.conversation import Conversation
from toad.widgets.flash import Flash

web = sys.argv[2] == "web"
HeadlessDriver.is_web = property(lambda self: web)
agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {},
         "run_command": {"*": f"{sys.executable} {sys.argv[1]} live {sys.argv[4]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[3])
    app.open_url = lambda url, new_tab=True: None
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause(1.5)
        conversation = app.screen.query_one(Conversation)
        flash = app.screen.query_one(Flash)
        print("ready", conversation.agent_ready)
        print("flash", flash.visible, str(flash.render()).strip() if flash.visible else "")
        conversation.flash("Copied to clipboard")
        await pilot.pause(0.1)
        print("flash", flash.visible, str(flash.render()).strip())
asyncio.run(main())
"""


@pytest.mark.slow
@needs_toad
@pytest.mark.parametrize(
    ("web", "connected"),
    [("web", "flash False "), ("terminal", "flash True fake connected")],
)
def test_a_web_toad_shows_no_connected_flash_but_shows_later_ones(
    tmp_path: Path, web: str, connected: str
) -> None:
    """The flash showed just after the swap from the recent text to the Toad view (#602)."""
    out = run_toad(tmp_path, FLASH, web, str(tmp_path / "project"), str(tmp_path / "prompts.jsonl"))
    got = [line for line in out.stdout.splitlines() if line.startswith(("ready", "flash"))]
    assert got == ["ready True", connected, "flash True Copied to clipboard"], out.stderr[-2000:]


DRAFT = """
import asyncio, sys
from toad.app import ToadApp
from toad.widgets.conversation import Conversation

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {},
         "run_command": {"*": f"{sys.executable} {sys.argv[1]} live {sys.argv[4]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[3])
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause(1.5)
        prompt = app.screen.query_one(Conversation).prompt
        print("shown", repr(prompt.text), "list", prompt.show_slash_complete)
        prompt.prompt_text_area.focus()
        for key in sys.argv[2].split(","):
            if key:
                await pilot.press(key)
        await pilot.pause(0.5)
        print("left", repr(prompt.text), "list", prompt.show_slash_complete)
asyncio.run(main())
"""


def draft_run(tmp_path: Path, keys: str) -> list[str]:
    out = run_toad(
        tmp_path, DRAFT, keys, str(tmp_path / "project"), str(tmp_path / "prompts.jsonl")
    )
    lines = [
        line.removesuffix(" list False").removesuffix(" list True")
        for line in out.stdout.splitlines()
        if line.startswith(("shown", "left"))
    ]
    assert len(lines) == 2, out.stderr[-2000:]
    return lines


def sent(tmp_path: Path) -> list[str]:
    log = tmp_path / "prompts.jsonl"
    return log.read_text().splitlines() if log.exists() else []


@pytest.mark.slow
@needs_toad
def test_the_unsent_prompt_of_a_session_comes_back_in_its_next_toad_and_is_never_sent_by_itself(
    tmp_path: Path,
) -> None:
    typed = ",".join([*"one", "ctrl+j", *"two"])
    assert draft_run(tmp_path, typed) == ["shown ''", "left 'one\\ntwo'"]
    assert (tmp_path / "draft.txt").read_text() == "one\ntwo"
    # A new Toad, as after an eviction, a lost socket or a bridge restart.
    assert draft_run(tmp_path, "") == ["shown 'one\\ntwo'", "left 'one\\ntwo'"]
    assert sent(tmp_path) == []
    assert draft_run(tmp_path, "enter") == ["shown 'one\\ntwo'", "left ''"]
    assert sent(tmp_path) == ['[{"type": "text", "text": "one\\ntwo"}]']
    assert not (tmp_path / "draft.txt").exists()
    assert draft_run(tmp_path, "") == ["shown ''", "left ''"]


@pytest.mark.slow
@needs_toad
def test_a_draft_of_only_a_slash_is_not_kept_so_a_typed_slash_opens_the_command_list(
    tmp_path: Path,
) -> None:
    (tmp_path / "draft.txt").write_text("/")
    out = run_toad(
        tmp_path, DRAFT, "slash", str(tmp_path / "project"), str(tmp_path / "prompts.jsonl")
    )
    lines = [line for line in out.stdout.splitlines() if line.startswith(("shown", "left"))]
    assert lines == ["shown '' list False", "left '/' list True"], out.stderr[-2000:]
    assert not (tmp_path / "draft.txt").exists()


SLASH_LIST = """
import asyncio, sys
from toad.app import ToadApp
from toad.widgets.conversation import Conversation

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {},
         "run_command": {"*": f"{sys.executable} {sys.argv[1]} commands {sys.argv[3]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[2])
    async with app.run_test(size=(60, 30)) as pilot:
        await pilot.pause(1.5)
        prompt = app.screen.query_one(Conversation).prompt
        prompt.prompt_text_area.focus()
        for key in ["slash", "s", "y", "n", "c"]:
            await pilot.press(key)
        await pilot.pause(0.5)
        print("list", prompt.show_slash_complete)
        for strip in app.screen._compositor.render_strips():
            print("row", strip.text.rstrip())
asyncio.run(main())
"""


@pytest.mark.slow
@needs_toad
def test_a_command_name_wider_than_the_list_wraps_and_leaves_room_for_its_description(
    tmp_path: Path,
) -> None:
    out = run_toad(tmp_path, SLASH_LIST, str(tmp_path / "project"), str(tmp_path / "prompts.jsonl"))
    assert out.returncode == 0, out.stderr[-2000:]
    assert "list True" in out.stdout.splitlines()
    screen = "\n".join(line[4:] for line in out.stdout.splitlines() if line.startswith("row "))
    assert "/synced-0" in screen and "-built-in-" in screen, screen
    assert "Open the" in screen and "synced plugin" in screen, screen


COLUMN_WIDTHS = """
from textual.style import Style
from toad.visuals.columns import Columns
import sitecustomize

def starts(columns, width, *words):
    first = columns.render(0, width, Style.null())[0].text
    return [first.index(word) for word in words]

wide = Columns("auto", "flex")
wide.add_row("/" + "x" * 97, "Open the built-in browser")
wide.add_row("/clear", "Clear the conversation")
print("wide", starts(wide, 94, "Open"), starts(wide, 41, "Open"))
print("all", all(
    {strip.cell_length for row in range(2) for strip in wide.render(row, width, Style.null())}
    == {width} for width in range(1, 120)))
short = Columns("auto", "flex")
short.add_row("/clear", "Clear the conversation")
print("short", starts(short, 41, "Clear"))
modes = Columns("auto", "auto", "flex")
modes.add_row("✔", "Bypass permissions", "Runs every tool with no question")
print("modes", starts(modes, 40, "Bypass", "Runs"))
"""


def test_a_flex_column_keeps_a_fair_share_and_no_column_gets_less_than_a_cell():
    out = subprocess.run(
        [toads_python() or "", "-c", COLUMN_WIDTHS],
        env={"PYTHONPATH": str(TOAD_PATCH), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.stdout.splitlines() == [
        "wide [47] [21]",
        "all True",
        "short [7]",
        "modes [2, 21]",
    ], out.stderr[-2000:]


def test_the_toad_page_loads_hages_input_script_before_textual_serves_own():
    from hage.web.conversation import rewrite_index
    from hage.web.views import Served, View

    page = (
        b'<head><script src="http://127.0.0.1:9/static/js/textual.js"></script></head>'
        b"<body><script>window.x = 1</script></body>"
    )
    view = View(key="k", served=Served(session_id="s_1", port=9, process=None))
    html = rewrite_index(page, view, "127.0.0.1:8765", {"bg": "#282a36"}).decode()
    assert html.index('<script src="/static/toad-view.js"></script>') < html.index(
        '<script src="/conversation/k/static/js/textual.js">'
    )
    assert html.count("toad-view.js") == 1


def test_each_web_view_keeps_its_unsent_prompt_in_its_session_toad_folder(paths):
    from hage.web.views import toad_env

    first, second = toad_env(paths, "s_1"), toad_env(paths, "s_2")
    assert first["HAGE_TOAD_DRAFT"] == str(paths.home / "toad/sessions/s_1/hage-draft.txt")
    assert second["HAGE_TOAD_DRAFT"] == str(paths.home / "toad/sessions/s_2/hage-draft.txt")


def test_a_terminal_toad_keeps_no_draft_file(paths):
    from hage import toad

    assert "HAGE_TOAD_DRAFT" not in toad.xdg(paths, "s_1")


BURST = """
import asyncio, sys
from textual import events
from toad.app import ToadApp
from toad.widgets.conversation import Conversation

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {},
         "run_command": {"*": f"{sys.executable} {sys.argv[1]} live {sys.argv[3]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[2])
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause(1.5)
        prompt = app.screen.query_one(Conversation).prompt
        prompt.prompt_text_area.focus()
        await pilot.pause(0.2)
        # As textual-serve gives them: one key after the other, with no wait between.
        for key, char in [("o", "o"), ("ctrl+j", "\\n"), ("t", "t"), ("shift+enter", None), ("w", "w")]:
            app.post_message(events.Key(key, char))
        await pilot.pause(0.5)
        print(repr(prompt.text))
asyncio.run(main())
"""


@pytest.mark.slow
@needs_toad
def test_a_new_line_key_typed_between_letters_stays_between_them(tmp_path: Path) -> None:
    """Toad runs its new-line binding after the letters typed after it, so fast typing (or a held
    draft put in at once) moved each line break to the end of the prompt."""
    out = run_toad(tmp_path, BURST, str(tmp_path / "project"), str(tmp_path / "prompts.jsonl"))
    assert out.stdout.strip().splitlines()[-1:] == [repr("o\nt\nw")], out.stderr[-2000:]


SUGGEST = """
import asyncio, sys
from toad.app import ToadApp
from toad.messages import PromptSuggestion
from toad.widgets.conversation import Conversation

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {},
         "run_command": {"*": f"{sys.executable} {sys.argv[1]} live {sys.argv[3]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[2])
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause(1.5)
        prompt = app.screen.query_one(Conversation).prompt
        prompt.prompt_text_area.suggestion = ""
        prompt.path_search.post_message(PromptSuggestion("."))
        await pilot.pause(0.3)
        print(repr(prompt.prompt_text_area.suggestion))
        prompt.show_path_search = True
        await pilot.pause(0.3)
        prompt.path_search.post_message(PromptSuggestion("src"))
        await pilot.pause(0.3)
        print(repr(prompt.prompt_text_area.suggestion))
asyncio.run(main())
"""


@pytest.mark.slow
@needs_toad
def test_the_hidden_path_search_offers_no_completion_to_the_prompt(tmp_path: Path) -> None:
    """Its tree's root ("."), offered once it loaded, made Enter put in ". " and not send, also
    on a restored prompt."""
    out = run_toad(tmp_path, SUGGEST, str(tmp_path / "project"), str(tmp_path / "prompts.jsonl"))
    assert out.stdout.strip().splitlines()[-2:] == ["''", "'src'"], out.stderr[-2000:]


SEND_BURST = """
import asyncio, sys
from textual import events
from toad.app import ToadApp
from toad.widgets.conversation import Conversation

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {},
         "run_command": {"*": f"{sys.executable} {sys.argv[1]} live {sys.argv[3]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[2])
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause(1.5)
        prompt = app.screen.query_one(Conversation).prompt
        prompt.prompt_text_area.focus()
        await pilot.pause(0.2)
        for char in "one two":
            app.post_message(events.Key("space" if char == " " else char, char))
        app.post_message(events.Key("enter", "\\r"))
        await pilot.pause(1)
        print(repr(prompt.text))
asyncio.run(main())
"""


@pytest.mark.slow
@needs_toad
def test_enter_typed_right_after_letters_sends_them_all(tmp_path: Path) -> None:
    """Toad's Enter binding ran before the letters queued ahead of it, so fast typing sent a cut
    prompt and left its end in the prompt."""
    out = run_toad(tmp_path, SEND_BURST, str(tmp_path / "project"), str(tmp_path / "prompts.jsonl"))
    assert out.stdout.strip().splitlines()[-1:] == ["''"], out.stderr[-2000:]
    assert sent(tmp_path) == ['[{"type": "text", "text": "one two"}]']


def start_toad_like(env: dict[str, str]) -> Path:
    """What Toad does at start with TOAD_LOG: drop the old file, then append to it."""
    log = Path(env["TOAD_LOG"])
    log.parent.mkdir(parents=True, exist_ok=True)
    log.unlink(missing_ok=True)
    with log.open("a") as out:
        out.write("[agent] replay\n")
    return log


def logs_under(env: dict[str, str]) -> list[Path]:
    return list((Path(env["XDG_STATE_HOME"]) / "toad/logs").glob("*"))


def test_starting_toad_again_for_a_session_keeps_one_agent_log(paths):
    from hage import toad
    from hage.web.views import toad_env

    for _ in range(3):
        start_toad_like(toad.xdg(paths, "s_1"))
        start_toad_like(toad_env(paths, "s_1"))
    assert len(logs_under(toad.xdg(paths, "s_1"))) == 1


def test_agent_logs_of_many_sessions_stay_bounded_and_keep_the_newest(paths):
    import os

    from hage import toad

    logs = []
    for n in range(toad.KEPT_LOGS * 3):
        log = start_toad_like(toad.xdg(paths, f"s_{n}"))
        os.utime(log, (1000 + n, 1000 + n))
        logs.append(log)
    env = toad.xdg(paths, "s_new")
    assert len(logs_under(env)) <= toad.KEPT_LOGS
    assert logs[-1].exists()
    assert not logs[0].exists()


def test_agent_log_pruning_removes_files_toad_wrote_before_hage_set_a_path(paths):
    import os

    from hage import toad

    env = toad.xdg(paths, "s_1")
    old = Path(env["XDG_STATE_HOME"]) / "toad/logs/acp-proxy-20261016.txt"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("x")
    os.utime(old, (1, 1))
    for n in range(toad.KEPT_LOGS):
        start_toad_like(toad.xdg(paths, f"s_{n}"))
    assert not old.exists()
