"""Loaded by every Python of a Toad that hage starts, in the web or in Herdr (on PYTHONPATH).

- Toad's prompt swaps its keys once the text holds a line break: Enter then makes a new line and
  Ctrl+J (Shift+Enter) sends. Here Enter always sends and Shift+Enter always makes a new line,
  as in hage's own prompt box.
- Toad's new-line key runs after the keys typed after it, and its Enter before the keys typed
  ahead of it: fast typing moved line breaks to the end and sent a cut prompt. Each key now
  acts in the order it was typed.
- The hidden path search offers its tree's root (".") to the prompt as a completion, so Enter
  put in ". " and did not send: only the shown path search offers one.
- Toad's Down never leaves a history prompt that wraps: Up and Down go to the history from the
  first and the last wrapped row.
- Toad shows a sent prompt as Markdown, which joins single line breaks: each line is shown.
- Toad's busy bar runs only while its own prompt runs: it also runs while a turn another view
  started is open, which hage acp-proxy shows as a `hage-turn-` card.
- A code block scrolls sideways with no scroll bar and a table cell ends in "…": a long line
  wraps, so all of it shows.
- A block with a side margin, such as an agent's message, can lose its last line when one more
  line wraps at its own width: each block gets the height of all its lines.
- Toad shows each thought open, in a tinted box: a thought is one closed line, "▶ Thought: …",
  which a click on that line or Space on the block cursor opens, as a tool card.
- A closed tool card shows each line of its title, such as a heredoc in a shell command: it
  shows the first line and "…"; the open card shows all of the title.
- Toad builds the content of each tool card, also a closed one, so a long history spends seconds
  on output nobody sees: a closed card builds it when it opens ("Loading details…" until then),
  and a failure shows in the card, with a retry at the next open.
- A click on a dialog choice only moves the cursor to it, and Enter sends it: a click or Space on a
  check box choice (☐ or ☑, from hage acp-proxy) sends it, so it checks or clears it. The dialog
  that opens next keeps the cursor on that choice, not on the first line.
- A dialog's text gets at most half the screen, and only the mouse wheel scrolls the rest: it gets
  all the free rows above the dialog, and PageUp and PageDown scroll it.
- Toad refreshes its project tree once for each file event in the project folder, so a merge that
  changes thousands of files freezes it for minutes: a burst of events is one refresh, 0.5 s after
  the last event, or 5 s after the first while events do not stop.
- Toad makes a tool card's widget id from the hex of each character of its tool call id, padded
  with a space: a control character, such as the line break in a Cursor tool call id, gave an id
  Textual refuses, and Toad ended. Each character is two or more hex digits.
- Toad's slash list gives a command name all the width it needs, so a name wider than the list,
  as Cursor sends, left its description no width, and Toad ended: a name column wider than half
  the list wraps in a half.

- Toad lays out and paints its screen again after each replayed update, so a long history spends
  seconds on screens nobody sees: while it draws the updates that hage acp-proxy marks as replay,
  it paints once per slice of REPLAY_SLICE_SECONDS, and at once when it has no more to draw.
  A live update, a dialog, an error or a slice held longer than REPLAY_STUCK_SECONDS ends the hold.

- In the web, the Conversation tab cannot see when Toad takes input: Toad tells it, once its
  prompt is ready and hage acp-proxy has marked the end of the replay, or when its agent failed.
- In the web, Toad flashes "<agent> connected" just after the swap from the recent text to its
  view: the web Toad does not flash it.
- In the web, textual-serve pings hage web every 15 s and ends the Toad app when no answer comes
  in 7.5 s, so a pause of hage web, such as a slow wake from sleep, ends every kept view:
  textual-serve's socket sends no ping.
- In the web, an unsent prompt is lost with its Toad: it is kept per session in $HAGE_TOAD_DRAFT
  (set only for the web), put back in the prompt of the next Toad, never sent by itself, and
  removed once the prompt is empty or holds only "/".

- With hage web's open trace on (HAGE_TRACE_DIR), the web Toad app takes the open id that hage
  web left for its socket (HAGE_TRACE_CLAIM), passes it to its proxy (HAGE_TRACE_OPEN) and marks
  its own steps: start, imports, first paint, first and last replayed paint, ready, and the
  first key its prompt takes (#742).

A Python that never imports these Toad modules, such as `hage acp-proxy`, is not changed.
"""

import asyncio
import contextvars
import copy
import functools
import importlib.abc
import importlib.util
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import types
import weakref
from pathlib import Path

_STARTED = time.time()
_OPEN_ID = re.compile(r"[0-9a-f]{12}")


def _claim(claim):
    if not claim:
        return None
    taken = f"{claim}.{os.getpid()}"
    try:
        os.rename(claim, taken)
    except OSError:
        return None
    try:
        with open(taken) as f:
            return f.read().strip()
    except OSError:
        return None
    finally:
        try:
            os.unlink(taken)
        except OSError:
            pass


class _Trace:
    """hage's open trace in the Toad app (`hage.open_trace`): marks go to the open's marks file
    from a thread, the first time each. With the trace off, nothing is set up."""

    def __init__(self):
        self.path = None
        self._begun = False
        self._seen = set()
        self._lines = queue.Queue()

    def begin(self):
        if self._begun:
            return
        self._begun = True
        directory = os.environ.get("HAGE_TRACE_DIR")
        if not directory:
            return
        open_id = os.environ.get("HAGE_TRACE_OPEN")
        # The server (`toad --serve`) never takes the claim: only the app of a socket does.
        if not open_id and "web_driver" in os.environ.get("TEXTUAL_DRIVER", ""):
            open_id = _claim(os.environ.get("HAGE_TRACE_CLAIM"))
        if not open_id or not _OPEN_ID.fullmatch(open_id):
            return
        self.start_open(directory, open_id)
        self.mark("appStart", _STARTED)

    def start_open(self, directory, open_id):
        os.environ["HAGE_TRACE_OPEN"] = open_id
        self.path = Path(directory) / "marks" / f"{open_id}.jsonl"
        threading.Thread(target=self._write, name="hage-trace", daemon=True).start()

    def bind_open(self, open_id):
        """A spare's app takes its open at its bind, not at its start (#745)."""
        directory = os.environ.get("HAGE_TRACE_DIR")
        if not directory or self.path is not None or not _OPEN_ID.fullmatch(open_id or ""):
            return
        self.start_open(directory, open_id)
        self.mark("bound")

    @property
    def on(self):
        return self.path is not None

    def wants(self, name):
        return self.path is not None and name not in self._seen

    def mark(self, name, at=None):
        if not self.wants(name):
            return
        self._seen.add(name)
        stamp = time.time() if at is None else at
        self._lines.put(json.dumps({"mark": name, "at": stamp, "by": "app"}))

    def _write(self):
        while True:
            line = self._lines.get()
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a") as f:
                    f.write(line + "\n")
            except OSError:
                pass


_TRACE = _Trace()


def _keys(module):
    area = getattr(module, "PromptTextArea", None)
    toads = getattr(area, "check_action", None)
    if toads is None:
        return

    def check_action(self, action, parameters):
        if action in ("submit", "newline"):
            return True
        if action == "multiline_submit":
            return False
        return toads(self, action, parameters)

    area.check_action = check_action

    # Toad's new-line binding runs after the keys already queued behind it, so a line break
    # typed fast (or put in with a held draft) lands at the end. Insert it with the key.
    on_key = getattr(area, "on_key", None)

    def new_line_now(self, event):
        _TRACE.mark("keyTaken")
        if event.key in ("ctrl+j", "shift+enter") and not self.read_only:
            event.prevent_default()
            event.stop()
            self.insert("\n")
            return None
        return on_key(self, event) if on_key else None

    area.on_key = new_line_now

    # Enter is a priority binding: it runs before the keys queued ahead of it reach the prompt,
    # so fast typing (or a held draft put in at once) sent a cut prompt. Send after them.
    submit = getattr(area, "action_submit", None)
    if submit is not None:

        def action_submit(self):
            self.call_later(submit, self)

        area.action_submit = action_submit

    move = getattr(getattr(module, "messages", None), "HistoryMove", None)
    if move is None:
        return

    # Toad compares the cursor's line with the count of wrapped rows, so on a prompt that wraps
    # Down never reaches the history. Compare the cursor's wrapped row.
    def history_move(self, select, direction):
        if not self.selection.is_empty or select:
            return False
        row = self.wrapped_document.location_to_offset(self.cursor_location).y
        if row != (0 if direction < 0 else self.wrapped_document.height - 1):
            return False
        self.post_message(move(direction, self.shell_mode, self.text))
        return True

    def action_cursor_up(self, select=False):
        if not history_move(self, select, -1):
            super(area, self).action_cursor_up(select)

    def action_cursor_down(self, select=False):
        if not history_move(self, select, +1):
            super(area, self).action_cursor_down(select)

    area.action_cursor_up = action_cursor_up
    area.action_cursor_down = action_cursor_down


def _draft(text):
    """A lone "/" is no draft: put back, it opens the command list before the agent is ready."""
    return "" if text == "/" else text


def _drafts(module):
    area = getattr(module, "PromptTextArea", None)
    mounted = getattr(area, "on_mount", None)
    if mounted is None or not os.environ.get("HAGE_TOAD_DRAFT"):
        return

    def on_mount(self):
        mounted(self)
        try:
            kept = _draft(Path(os.environ["HAGE_TOAD_DRAFT"]).read_text())
        except OSError:
            kept = ""
        if kept and not self.text:
            self.text = kept
            self.move_cursor(self.document.end)
            # A completion offered for the empty prompt would be taken by Enter.
            self.suggestion = ""
        self._hage_drafts = True

    def on_text_area_changed(self, event):
        if not self.__dict__.get("_hage_drafts"):
            return
        text = _draft(self.text)
        draft = Path(os.environ["HAGE_TOAD_DRAFT"])
        try:
            if not text:
                draft.unlink(missing_ok=True)
                return
            draft.parent.mkdir(parents=True, exist_ok=True)
            written = draft.with_suffix(".tmp")
            written.touch(mode=0o600)
            written.write_text(text)
            written.replace(draft)
        except OSError:
            pass

    area.on_mount = on_mount
    area.on_text_area_changed = on_text_area_changed


SPARE_ENV = "HAGE_TOAD_SPARE"
BIND_POLL = 0.05


def _await_bind(path: Path) -> dict:
    """Waits off the loop until the bind file is whole, then takes it (#745)."""
    while True:
        try:
            bind = json.loads(path.read_text())
        except OSError, ValueError:
            time.sleep(BIND_POLL)
            continue
        path.unlink(missing_ok=True)
        return bind


def _spare(module):
    """A spare Toad (#745) waits with no session and builds no screen until its bind file comes:
    the bind names the session, its cwd, its per-session env and its open. Then its first
    screen is built, as a Toad for that session."""
    app = getattr(module, "ToadApp", None)
    original = getattr(app, "new_session_screen", None)
    if original is None or not os.environ.get(SPARE_ENV):
        return
    from toad.screens.main import MainScreen

    async def bind_app(self, bind):
        cwd = bind["cwd"]
        os.chdir(cwd)
        os.environ.update(bind["env"])
        _TRACE.bind_open(bind.get("openId"))

        def screen():
            return MainScreen(Path(cwd).resolve(), self.agent_data, bind["sessionId"]).data_bind(
                column=type(self).column,
                column_width=type(self).column_width,
                scrollbar=type(self).scrollbar,
            )

        await original(self, screen)

    async def new_session_screen(self, get_screen):
        if self.__dict__.get("_hage_waiting"):
            return None
        self._hage_waiting = True
        loop = asyncio.get_running_loop()
        # The bind runs in this context: Textual finds the app's message pump in it.
        context = contextvars.copy_context()
        path = Path(os.environ[SPARE_ENV])

        def wait_then_bind():
            bind = _await_bind(path)
            loop.call_soon_threadsafe(context.run, asyncio.ensure_future, bind_app(self, bind))

        threading.Thread(target=wait_then_bind, daemon=True).start()
        return None

    app.new_session_screen = new_session_screen


def _hidden_search(module):
    search = getattr(module, "PathSearch", None)
    toads = getattr(search, "post_message", None)
    if toads is None:
        return
    from toad.messages import PromptSuggestion

    # The hidden path search highlights its tree's root once it loads, and offers it (".") to the
    # prompt as a completion; Enter then puts in ". " and does not send.
    def post_message(self, message):
        if isinstance(message, PromptSuggestion):
            node = self.parent
            while node is not None and not hasattr(node, "show_path_search"):
                node = node.parent
            if node is not None and not node.show_path_search:
                return False
        return toads(self, message)

    search.post_message = post_message


def _prompt(module):
    _keys(module)
    _announce_pid(module)
    _drafts(module)


def _announce_pid(module):
    # hage web counts this app's memory by its pid (#747); a page without the script ignores it.
    area = getattr(module, "PromptTextArea", None)
    mounted = getattr(area, "on_mount", None)
    if mounted is None:
        return

    def on_mount(self):
        _signal(self.app, f"#hage:pid?pid={os.getpid()}")
        mounted(self)

    area.on_mount = on_mount


def _hard_breaks(text):
    """A Markdown hard break at each line end outside a code block; the code stays as written."""
    lines, fenced = text.split("\n"), False
    for i, line in enumerate(lines[:-1]):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced and line.strip() and lines[i + 1].strip():
            lines[i] = line + "  "
    return "\n".join(lines)


def _lines(module):
    widget = getattr(module, "UserInput", None)
    toads = getattr(widget, "compose", None)
    if toads is None:
        return

    def compose(self):
        content = self.content
        self.content = _hard_breaks(content)
        try:
            yield from toads(self)
        finally:
            # Copy (get_block_content) gives the prompt as it was written.
            self.content = content

    widget.compose = compose


def _busy(module):
    agent = getattr(module, "Agent", None)
    toads = getattr(agent, "post_message", None)
    if toads is None:
        return
    from toad.messages import WorkFinished, WorkStarted

    def post_message(self, message):
        call = getattr(message, "tool_call", None)
        call_id = call.get("toolCallId") if isinstance(call, dict) else None
        if isinstance(call_id, str) and call_id.startswith("hage-turn-"):
            open_turns = self.__dict__.setdefault("_hage_turns", set())
            status = call.get("status")
            if status in ("pending", "in_progress") and call_id not in open_turns:
                open_turns.add(call_id)
                toads(self, WorkStarted())
            elif status in ("completed", "failed") and call_id in open_turns:
                open_turns.discard(call_id)
                toads(self, WorkFinished())
        return toads(self, message)

    agent.post_message = post_message


def _signal(app, url):
    # textual-serve sends an open_url to its page, in order with the screen; hage's script there
    # takes it. Without that script the page only goes to a fragment of itself. A terminal Toad
    # would open a browser.
    if getattr(getattr(app, "_driver", None), "is_web", False):
        app.open_url(url, new_tab=False)


_ARMED = "armed"
_DONE = "done"


def _send_page(target, url):
    # The page is told ready only after the first replayed paint.
    if url == "#hage:ready" and target.__dict__.get("_hage_first_paint") == _ARMED:
        target._hage_ready_waiting = True
        return
    _signal(target.app, url)
    if _TRACE.on and url == "#hage:ready":
        _told_now(target)


def _told_now(target):
    _TRACE.mark("told")
    target.call_after_refresh(_TRACE.mark, "lastPainted")


def _first_painted(target):
    _TRACE.mark("firstPainted")
    target._hage_first_paint = _DONE
    if target.__dict__.pop("_hage_ready_waiting", False):
        _send_page(target, "#hage:ready")


def _tell_page(target, url, now=False):
    if now:
        # Queued messages come before a call_later, and a fill's messages are already queued.
        _send_page(target, url)
        return
    target.call_later(_send_page, target, url)


def _meta_marks(module):
    """hage acp-proxy's `_meta.hage` on an update: with `replay`, each message Toad's agent posts
    for it is marked as replay; `live` ends the replay, and with Toad's prompt ready the page is
    told that Toad takes input."""
    agent = getattr(module, "Agent", None)
    updates = getattr(agent, "rpc_session_update", None)
    toads = getattr(agent, "post_message", None)
    if updates is None or toads is None:
        return
    from urllib.parse import urlencode

    from textual.message import Message
    from toad.agent import AgentFail, AgentReady

    class Marks(Message):
        def __init__(self, marks):
            super().__init__()
            self.marks = marks

    class FillEnd(Message):
        """The older history of a latest-first replay is all in (#746)."""

    class ReplayEnd(Message):
        """A top-to-bottom replay's live mark: its widgets are all in (#746)."""

    class AgentEnded(Message):
        """The agent's process is gone: a fill still open ends (#746)."""

    class TailDone(Message):
        """The tail of a latest-first replay is in; `then` runs once it is painted."""

        def __init__(self, then):
            super().__init__()
            self.then = then

    def tell(self, url):
        if self.__dict__.get("_hage_told"):
            return
        tail = self.__dict__.get("_hage_tail")
        # The page takes input once the tail shows, not once the older history is in (#746).
        if tail and not self.__dict__.get("_hage_tail_painted"):
            return
        # The page says ready once the agent is there, and the prompt takes input with it (#746).
        if url == "#hage:ready" and not self.__dict__.get("_hage_prompt"):
            return
        self._hage_told = True
        if url == "#hage:ready":
            self._message_target.prompt.agent_ready = True
        _tell_page(self._message_target, url, now=bool(tail))

    def tail_painted(self):
        self._hage_tail_painted = True
        tell(self, "#hage:ready")

    @functools.wraps(updates)
    def rpc_session_update(self, sessionId, update, _meta=None):
        hage = _meta.get("hage") if isinstance(_meta, dict) else None
        hage = hage if isinstance(hage, dict) else {}
        if "marks" in hage:
            self._message_target.post_message(Marks(hage["marks"]))
            return None
        if hage.get("fillEnd"):
            self._message_target.post_message(FillEnd())
            return None
        self._hage_replayed = hage.get("replay") is True
        self._hage_filled = hage.get("fill") is True
        self._hage_turn = hage.get("turnId")
        try:
            result = updates(self, sessionId, update, _meta)
        finally:
            self._hage_replayed = False
            self._hage_filled = False
        if hage.get("live"):
            self._hage_live = True
            if not hage.get("tail") and self.__dict__.get("_hage_prune_pending"):
                self._message_target.post_message(ReplayEnd())
            if hage.get("tail") and not self.__dict__.get("_hage_tail"):
                self._hage_tail = True
                self._message_target.post_message(TailDone(lambda: tail_painted(self)))
            if self.__dict__.get("_hage_prompt"):
                tell(self, "#hage:ready")
        return result

    def post_message(self, message):
        try:
            message._hage_replay = self.__dict__.get("_hage_replayed", False)
            message._hage_fill = self.__dict__.get("_hage_filled", False)
            message._hage_turn = self.__dict__.get("_hage_turn")
        except AttributeError:
            pass
        posted = toads(self, message)
        if isinstance(message, AgentReady):
            self._hage_prompt = True
            if self.__dict__.get("_hage_live"):
                tell(self, "#hage:ready")
        elif isinstance(message, AgentFail):
            tell(self, "#hage:failed?" + urlencode({"reason": message.message}))
        return posted

    run_agent = agent._run_agent

    @functools.wraps(run_agent)
    async def _run_agent_ended(self):
        try:
            await run_agent(self)
        finally:
            if self._message_target is not None:
                self._message_target.post_message(AgentEnded())

    agent.rpc_session_update = rpc_session_update
    agent.post_message = post_message
    agent._run_agent = _run_agent_ended


def _agent(module):
    _busy(module)
    _meta_marks(module)


REPLAY_SLICE_SECONDS = 0.25
REPLAY_STUCK_SECONDS = 2.0
REPLAY_PAINT_WAIT_SECONDS = 0.5


class _ReplayHold:
    """One hold on the app's repaints, released at the latest after REPLAY_STUCK_SECONDS."""

    def __init__(self, app):
        self.app = app
        self.held = False
        self.stuck = False
        self.since = 0.0
        self._timer = None

    def hold(self):
        if self.held or self.stuck:
            return
        self.held = True
        self.since = time.monotonic()
        self.app._begin_batch()
        self._timer = self.app.set_timer(REPLAY_STUCK_SECONDS, self._unstick)

    def release(self):
        if not self.held:
            return
        self.held = False
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        self.app._end_batch()

    def spent(self):
        return time.monotonic() - self.since >= REPLAY_SLICE_SECONDS

    def _unstick(self):
        # A handler that never returns must not freeze the screen; no hold after it.
        self.stuck = True
        self.release()


async def _fill_plan(conversation, message):
    """Toad merges a plan into the widget before it when that is a plan. In a fill that widget is
    the last one the fill posted, not the tail's last child, so the merge is done here (#746)."""
    from textual.content import Content
    from toad.widgets.plan import Plan

    state = conversation.__dict__["_hage_fill"]
    entries = [
        Plan.Entry(
            Content(entry["content"]),
            entry.get("priority", "medium"),
            entry.get("status", "pending"),
        )
        for entry in message.entries
    ]
    if isinstance(state.get("last"), Plan):
        state["last"].entries = entries
    else:
        await conversation.post(Plan(entries))


async def _painted(widget):
    painted = asyncio.Event()
    widget.screen.call_after_refresh(painted.set)
    try:
        await asyncio.wait_for(painted.wait(), REPLAY_PAINT_WAIT_SECONDS)
    except TimeoutError:
        pass


async def _begin_fill(conversation):
    """The older history goes above the first widget of the tail, in order (#746)."""
    from textual.widgets import Static

    tail = [w for w in conversation.contents.children if getattr(w, "_hage_tail", False)]
    anchor = tail[0] if tail else None
    # Above the older history, which is drawn below it: the line is the top of the fill.
    line = Static("Loading older history…", classes="hage-loading-older")
    await conversation.contents.mount(line, before=anchor)
    conversation._hage_fill = {
        "anchor": anchor,
        "line": line,
        "response": conversation._agent_response,
        "thought": conversation._agent_thought,
    }
    # The cut is a user message, so Toad's message state starts fresh; _end_fill restores the tail's.
    conversation._agent_response = None
    conversation._agent_thought = None


async def _fill_failed(conversation, error):
    """A fill step that raised shows a line where its widget would be, in order (#746)."""
    from textual.widgets import Static

    state = conversation.__dict__.get("_hage_fill")
    if state is None or not conversation.contents.is_attached:
        return
    line = Static(f"hage could not show this step: {type(error).__name__}", classes="hage-error")
    await conversation.contents.mount(line, before=state["anchor"])


PRUNE_SETTLE_REFRESHES = 40


def _prune_after_replay(conversation):
    """A replay's widgets are pruned once, when it is all in, as a latest-first one is (#746)."""
    if conversation.__dict__.pop("_hage_prune_pending", False):
        _prune_when_settled(conversation, None, 0)


def _prune_when_settled(conversation, last, refreshes):
    """A prune reads the children's heights, which can still change after their layout. It runs
    once two refreshes in a row agree and no widget waits for its layout (#746)."""
    contents = conversation.contents
    stale = sum(1 for w in contents.walk_children() if getattr(w, "_layout_required", False))
    state = (contents.virtual_size.height, stale)
    if (state == last and not stale) or refreshes >= PRUNE_SETTLE_REFRESHES:
        conversation._require_check_prune = True
        conversation.call_after_refresh(conversation.check_prune)
        return
    conversation.call_after_refresh(_prune_when_settled, conversation, state, refreshes + 1)


def _end_fill(conversation):
    state = conversation.__dict__.pop("_hage_fill", None)
    if state is None:
        return
    _TRACE.mark("fillDone")
    state["line"].remove()
    # A block started while the fill ran (a prompt sent in it) is the current one, not the tail's.
    if not state.get("superseded"):
        conversation._agent_response = state["response"]
        conversation._agent_thought = state["thought"]
    _prune_after_replay(conversation)


def _posting(module):
    """Toad's post mounts at the end. A tail widget is marked, and a fill widget goes above the
    tail, unpruned until the fill ends (#746)."""
    conversation = getattr(module, "Conversation", None)
    post = getattr(conversation, "post", None)
    if post is None:
        return

    async def posted(self, widget, *, loading=False, new_block=True):
        mode = self.__dict__.get("_hage_dispatch")
        if mode == "tail":
            widget._hage_tail = True
        if mode is None:
            return await post(self, widget, loading=loading, new_block=new_block)
        # A replay's widgets are pruned when it is all in, not after each (#746).
        if self._loading is not None:
            await self._loading.remove()
        if new_block and not loading:
            self.new_block()
        if not self.contents.is_attached:
            return widget
        if mode == "fill":
            state = self.__dict__["_hage_fill"]
            await self.contents.mount(widget, before=state["anchor"])
            state["last"] = widget
            self.window.anchor()
        else:
            await self.contents.mount(widget)
        self._hage_prune_pending = True
        widget.loading = loading
        return widget

    conversation.post = posted
    original_new_block = conversation.new_block

    def new_block(self):
        # Only a live block (a prompt sent in the fill, or a live message) supersedes the fill.
        state = self.__dict__.get("_hage_fill")
        if state is not None and self.__dict__.get("_hage_dispatch") is None:
            state["superseded"] = True
        original_new_block(self)

    conversation.new_block = new_block


def _replay_batch(module):
    conversation = getattr(module, "Conversation", None)
    toads = getattr(conversation, "_dispatch_message", None)
    from textual.app import App

    if toads is None or not all(hasattr(App, n) for n in ("_begin_batch", "_end_batch")):
        return
    _posting(module)

    async def dispatch(self, message):
        if self.__dict__.get("_hage_dispatch") == "fill" and type(message).__name__ == "Plan":
            return await _fill_plan(self, message)
        turn = getattr(message, "_hage_turn", None)
        if turn and type(message).__name__ == "Update":
            parts = self.__dict__.get("_hage_marks", {}).get(turn, [])
            result = await toads(self, message)
            response = self._agent_response
            if response is not None:
                if getattr(response, "_hage_turn", None) != turn:
                    response._hage_turn = turn
                    self.__dict__.setdefault("_hage_responses", {}).setdefault(
                        turn, weakref.WeakSet()
                    ).add(response)
                    _refresh_response(response, parts)
            return result
        return await toads(self, message)

    async def _dispatch_message(self, message):
        name = type(message).__name__
        if name == "AgentEnded":
            _end_fill(self)
            _prune_after_replay(self)
            return None
        if name == "ReplayEnd":
            _prune_after_replay(self)
            return None
        if name in ("FillEnd", "TailDone"):
            hold = self.__dict__.get("_hage_hold")
            if hold is not None:
                hold.release()
            if name == "FillEnd":
                _end_fill(self)
                return None
            await _painted(self)
            message.then()
            return None
        fill = getattr(message, "_hage_fill", None)
        if fill is None:
            # Textual's own messages, such as a callback, do not end or join a fill.
            return await dispatch_replay(self, message)
        if not fill and not getattr(message, "_hage_replay", False):
            # No FillEnd came: the first live message ends the fill.
            _end_fill(self)
            _prune_after_replay(self)
        if fill and self.__dict__.get("_hage_fill") is None:
            await _begin_fill(self)
        self._hage_dispatch = (
            "fill" if fill else "tail" if getattr(message, "_hage_replay", False) else None
        )
        try:
            return await dispatch_replay(self, message)
        except asyncio.CancelledError:
            _end_fill(self)
            raise
        except Exception as error:
            if not fill:
                raise
            # A failed step leaves a line in its place; the rest of the fill still goes in.
            self.log.error(f"latest-first fill: failed an update: {traceback.format_exc()}")
            await _fill_failed(self, error)
            return None
        finally:
            self._hage_dispatch = None

    async def dispatch_replay(self, message):
        if hasattr(message, "marks") and type(message).__name__ == "Marks":
            _refresh_marks(self, message.marks)
            return None
        replay = getattr(message, "_hage_replay", None)
        hold = self.__dict__.get("_hage_hold")
        if hold is None and not replay:
            return await dispatch(self, message)
        if hold is None:
            hold = self._hage_hold = _ReplayHold(self.app)
        if replay is False:
            hold.release()
            return await dispatch(self, message)
        if replay:
            hold.hold()
            # Armed only from unset: a later replayed message must not hold the ready signal again.
            if "_hage_first_paint" not in self.__dict__:
                self._hage_first_paint = _ARMED
                self.call_after_refresh(_first_painted, self)
        try:
            result = await dispatch(self, message)
        except BaseException:
            hold.stuck = True
            hold.release()
            raise
        if hold.held and self._message_queue.empty():
            hold.release()
        elif hold.held and hold.spent():
            hold.release()
            await _painted(self)
        return result

    conversation._dispatch_message = _dispatch_message


# The app's own environment is copied to the agent it starts: its proxy then replays latest first
# (#746). A plain Toad, with no hage patch, never sets it.
os.environ.setdefault("HAGE_TOAD_LATEST", "1")


MARK_KEYS = {
    "decision": ("glowDecision", "sky"),
    "approval": ("glowDecision", "sky"),
    "error": ("glowError", "ember"),
    "interrupted": ("glowError", "ember"),
    "action": ("glowAction", "lavender"),
    "offer": ("glowOffer", "gold"),
    "result": ("glowResult", "silver"),
}
_mark_cache = (None, {})


def _mark_styles():
    global _mark_cache
    from textual.style import Style

    path = os.environ.get("HAGE_TOAD_MARK_SETTINGS")
    try:
        stamp = (path, os.stat(path).st_mtime_ns) if path else (None, None)
    except OSError:
        stamp = (path, None)
    if stamp == _mark_cache[0]:
        return _mark_cache[1]
    try:
        settings = json.loads(Path(path).read_text()) if path else {}
    except OSError, ValueError:
        settings = {}
    if not isinstance(settings, dict):
        settings = {}
    css = (Path(__file__).parent.parent / "static/style.css").read_text()
    light, dark = css.split(':root[data-theme="dark"]', 1)
    theme = dark if settings.get("theme") == "dark" else light
    palette = dict(re.findall(r"--swatch-([a-z]+):#([0-9A-Fa-f]{6})", theme))
    ink, sink = (re.search(rf"--{name}:#([0-9A-Fa-f]{{6}})", theme)[1] for name in ("ink", "sink"))
    styles = {}
    for kind, (key, fallback) in MARK_KEYS.items():
        swatch = settings.get(key, fallback)
        color = palette.get(swatch if swatch != "off" else fallback, palette[fallback])
        # The Assistant's quote mark: 20% of the swatch over --sink, in --ink.
        background = "".join(
            f"{round(int(color[i : i + 2], 16) * 0.2 + int(sink[i : i + 2], 16) * 0.8):02x}"
            for i in (0, 2, 4)
        )
        styles[kind] = Style.parse(f"bold #{ink} on #{background}") + Style.from_meta(
            {"hage-assistant-mark": True}
        )
    _mark_cache = (stamp, styles)
    return styles


def _rendered_quote(quote):
    quote = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", quote)
    quote = re.sub(r"(\*\*|__|~~|`|\*|_)(.+?)\1", r"\2", quote)
    return quote


ELISION = re.compile(r"\s*(?:\.\.\.|…)\s*")
MIN_PREFIX_WORDS = 3


def _find_words(plain, words):
    found = re.search(r"\s+".join(map(re.escape, words)), plain)
    return found.span() if found else None


def _quote_spans(plain, quote):
    """Where a quote's text stands in a block. The detector's words are not always verbatim:
    a "..." cuts out the middle, and a heading joined to its list items runs past its block,
    so each piece marks its longest leading run of words that the block holds."""
    spans = []
    for piece in ELISION.split(quote):
        forms = [piece.split(), _rendered_quote(piece).split()]
        prefixes = [
            words[:size]
            for words in forms
            for size in range(len(words) - 1, MIN_PREFIX_WORDS - 1, -1)
        ]
        span = next(
            (s for words in [*forms, *prefixes] if words and (s := _find_words(plain, words))),
            None,
        )
        if span:
            spans.append(span)
    return spans


def _refresh_response(response, parts):
    response._hage_parts = parts
    for block in response.query("MarkdownBlock"):
        content = getattr(block, "_hage_original", None)
        if content is not None:
            block.set_content(content)


def _refresh_marks(conversation, marks):
    previous = conversation.__dict__.get("_hage_marks", {})
    current = {m["turnId"]: m["parts"] for m in marks}
    conversation._hage_marks = current
    if not conversation.__dict__.get("_hage_mark_timer"):
        _mark_styles()
        conversation._hage_mark_stamp = _mark_cache[0]
        conversation._hage_mark_timer = conversation.set_interval(
            1, lambda: _refresh_mark_colors(conversation)
        )
    responses = conversation.__dict__.get("_hage_responses", {})
    for turn in previous.keys() | current.keys():
        if previous.get(turn) == current.get(turn):
            continue
        for response in tuple(responses.get(turn, ())):
            if response.is_attached:
                _refresh_response(response, current.get(turn, []))
            else:
                responses[turn].discard(response)


def _refresh_mark_colors(conversation):
    _mark_styles()
    if conversation._hage_mark_stamp != _mark_cache[0]:
        conversation._hage_mark_stamp = _mark_cache[0]
        for turn, parts in conversation.__dict__.get("_hage_marks", {}).items():
            for response in tuple(conversation.__dict__.get("_hage_responses", {}).get(turn, ())):
                if response.is_attached:
                    _refresh_response(response, parts)


def _mark_blocks(module):
    block = getattr(module, "MarkdownBlock", None)
    original = getattr(block, "set_content", None)
    if original is None:
        return

    def set_content(self, content):
        from toad.widgets.agent_response import AgentResponse

        if isinstance(self._markdown, AgentResponse):
            parts = getattr(self._markdown, "_hage_parts", [])

            def marked(span):
                return not isinstance(span.style, str) and span.style.meta.get(
                    "hage-assistant-mark"
                )

            if any(marked(span) for span in content.spans):
                content = type(content)(
                    content.plain,
                    spans=[span for span in content.spans if not marked(span)],
                    strip_control_codes=False,
                )
            if not parts:
                self._hage_original = content
                return original(self, content)
            self._hage_original = content
            styles = _mark_styles()
            for part in parts:
                style = styles.get(part.get("kind"))
                if style:
                    for start, end in _quote_spans(content.plain, part.get("quote", "")):
                        content = content.stylize(style, start, end)
        original(self, content)

    block.set_content = set_content


def _quiet_connect(module):
    conversation = getattr(module, "Conversation", None)
    toads_flash = getattr(conversation, "flash", None)
    if toads_flash is None:
        return

    def flash(self, content, **kwargs):
        # Toad's on_agent_ready flashes "<agent> connected" before it sets agent_ready.
        connecting = self.agent is not None and not self.agent_ready
        connected = connecting and str(getattr(content, "plain", content)).endswith(" connected")
        if connected and self.app.is_web:
            return None
        return toads_flash(self, content, **kwargs)

    conversation.flash = flash


def _first_paint(module):
    conversation = getattr(module, "Conversation", None)
    toads = getattr(conversation, "on_mount", None)
    if toads is None:
        return

    @functools.wraps(toads)
    async def on_mount(self):
        result = await toads(self)
        if _TRACE.on:
            self.call_after_refresh(_TRACE.mark, "appPaint")
        return result

    conversation.on_mount = on_mount


def _batch_replay_and_quiet_connect(module):
    _replay_batch(module)
    _quiet_connect(module)
    _first_paint(module)


def _wrap(module):
    _mark_blocks(module)
    fence = getattr(module, "MarkdownFence", None)
    if fence is not None:
        fence.DEFAULT_CSS += """
        MarkdownFence { overflow: hidden hidden; }
        MarkdownFence > Label { width: 1fr; text-wrap: wrap; text-overflow: fold; }
        """
    table = getattr(module, "MarkdownTableContent", None)
    if table is not None:
        table.DEFAULT_CSS += """
        MarkdownTableContent > .cell, MarkdownTableContent > .header { text-overflow: fold; }
        """


def _flex_widest_autos_for_a_fair_share(kinds, widths, available):
    kinds = list(kinds)
    share = available // len(kinds)
    while True:
        autos = [i for i, kind in enumerate(kinds) if kind == "auto"]
        left = available - sum(widths[i] for i in autos)
        if not autos or left >= kinds.count("flex") * share:
            return tuple(kinds)
        kinds[max(autos, key=widths.__getitem__)] = "flex"


def _columns(module):
    table = getattr(module, "Columns", None)
    toads_render = getattr(table, "_render", None)
    if toads_render is None:
        return

    def _render(self, render_width, style):
        kinds = self.columns
        cached = self._render_cache.get((render_width, style))
        if cached is not None:
            return cached
        if "flex" not in kinds:
            return toads_render(self, render_width, style)
        gutters = (len(kinds) - 1) * self.gutter
        available = render_width - gutters
        if available < len(kinds):
            # Toad's Columns raises when a column gets 0 cells.
            rendered = self._render(gutters + len(kinds), style)
            cropped = [[strip.crop(0, render_width) for strip in strips] for strips in rendered]
            self._render_cache[render_width, style] = cropped
            return cropped
        widths = [
            max(row[i].cell_length for row in self.rows) if kind == "auto" else None
            for i, kind in enumerate(kinds)
        ]
        fair = copy.copy(self)
        fair.columns = _flex_widest_autos_for_a_fair_share(kinds, widths, available)
        return toads_render(fair, render_width, style)

    table._render = _render


def _stream_margins(module):
    layout = getattr(module, "StreamLayout", None)
    toads = getattr(layout, "arrange", None)
    if toads is None:
        return

    def measured_inside(widget, sides):
        own = type(widget).get_content_height
        return lambda container, viewport, width: own(widget, container, viewport, width - sides)

    def arrange(self, parent, children, size, greedy=True):
        # Textual 8.2 measures a child at the full width, but draws it inside its side margins.
        shadowed = []
        for widget in children:
            margin = widget.styles._base_styles.margin
            if sides := margin.left + margin.right:
                widget.get_content_height = measured_inside(widget, sides)
                shadowed.append(widget)
        try:
            return toads(self, parent, children, size, greedy)
        finally:
            for widget in shadowed:
                del widget.get_content_height

    layout.arrange = arrange


def _first_line(markdown):
    for line in markdown.splitlines():
        if line := line.strip().strip("#*_` ").strip():
            return line
    return ""


def _thoughts(module):
    thought = getattr(module, "AgentThought", None)
    toads = getattr(thought, "append_fragment", None)
    if toads is None:
        return

    def _title(self):
        shut = self.has_class("-hage-shut")
        # Before Markdown loads it, the first chunk is only in _initial_markdown.
        line = _first_line(self.source or getattr(self, "_initial_markdown", None) or "")
        self.border_title = ("▶ Thought" if shut else "▼ Thought") + (f": {line}" if line else "")

    def _set_open(self, opened):
        self.set_class(not opened, "-hage-shut")
        _title(self)
        from toad.widgets.conversation import Conversation

        for conversation in self.ancestors:
            if isinstance(conversation, Conversation):
                self.call_after_refresh(conversation.cursor.update_follow)
                break

    toads_mount = getattr(thought, "on_mount", None)

    def on_mount(self):
        self.add_class("-hage-shut")
        _title(self)
        if toads_mount is not None:
            toads_mount(self)

    async def append_fragment(self, fragment):
        await toads(self, fragment)
        _title(self)

    def on_click(self, event):
        if event.screen_y == self.region.y:
            event.stop()
            _set_open(self, self.has_class("-hage-shut"))

    thought.on_mount = on_mount
    thought.append_fragment = append_fragment
    thought.on_click = on_click
    thought.can_expand = lambda self: True
    thought.expand_block = lambda self: _set_open(self, True)
    thought.collapse_block = lambda self: _set_open(self, False)
    thought.is_block_expanded = lambda self: not self.has_class("-hage-shut")


def _thought_css(module):
    screen = getattr(module, "MainScreen", None)
    if screen is None:
        return
    # Not DEFAULT_CSS: it loses to Toad's main.tcss even with !important. The stream layout
    # sizes a block by its content, so a closed thought hides its Markdown blocks.
    screen.CSS = (
        (screen.CSS or "")
        + """
    AgentThought { border-title-align: left; border-title-color: $text-muted; }
    AgentThought.-hage-shut {
        margin: 0 1 0 0; padding: 0; background: transparent;
        border: none; border-top: blank transparent;
        &:focus { border: none; border-top: blank transparent; border-title-color: $text-primary; }
        & > * { display: none; }
        &.-maximized > * { display: block; }
    }
    """
    )


def _tool_titles(module):
    card = getattr(module, "ToolCall", None)
    toads = getattr(card, "tool_call_header_content", None)
    if not isinstance(toads, property):
        return
    from types import SimpleNamespace

    def header(self):
        call = self.tool_call or {}
        title = call.get("title")
        if self.expanded or not isinstance(title, str) or "\n" not in title.strip():
            return toads.fget(self)
        short = {**call, "title": title.strip().split("\n", 1)[0].rstrip() + " …"}
        return toads.fget(
            SimpleNamespace(tool_call=short, has_content=self.has_content, expanded=self.expanded)
        )

    card.tool_call_header_content = property(header)


def _has_details(content):
    """Toad's `_compose_content` sets `has_content` for exactly these items."""
    for item in content:
        match item:
            case {"type": "content", "content": _}:
                return True
            case {"type": "diff", "path": _, "oldText": _, "newText": _}:
                return True
    return False


def _failed(shown):
    return any("-hage-detail-error" in widget.classes for widget in shown)


def _lazy_details(module):
    card = getattr(module, "ToolCall", None)
    header_type = getattr(module, "ToolCallHeader", None)
    needs = ("compose", "_compose_content", "check_expand", "watch_expanded")
    if header_type is None or not all(hasattr(card, name) for name in needs):
        return
    from textual import containers
    from textual.widgets import Static

    toads_watch = card.watch_expanded

    def details(self):
        try:
            return list(self._compose_content(self.tool_call.get("content") or []))
        except Exception as error:  # noqa: BLE001 - any failure must show in the card
            return [
                Static(
                    f"Could not show this tool's details ({type(error).__name__}: {error}). "
                    "Close the card and open it again to retry.",
                    markup=False,
                    classes="-hage-detail-error",
                )
            ]

    def compose(self):
        call = self.tool_call
        self._hage_generation = getattr(self, "_hage_generation", 0) + 1
        self.set_class(call.get("status") == "failed", "-failed")
        self.has_content = _has_details(call.get("content") or [])
        self._hage_composing = True
        try:
            self.check_expand()
        finally:
            self._hage_composing = False
        shown = details(self) if self.expanded else []
        self._hage_built = self.expanded and not _failed(shown)
        yield header_type(self.tool_call_header_content, markup=False).with_tooltip(
            "Expand to see full title"
        )
        with containers.VerticalGroup(id="tool-content"):
            yield from shown

    def watch_expanded(self):
        toads_watch(self)
        if not self.expanded or getattr(self, "_hage_built", False) or not self.is_mounted:
            return
        if getattr(self, "_hage_composing", False):
            return
        box = next(iter(self.query("#tool-content")), None)
        if box is None:
            return
        box.remove_children()
        box.mount(Static("Loading details…", markup=False, classes="-hage-loading"))
        self._hage_generation += 1
        self.call_after_refresh(build, self, self._hage_generation)

    async def build(self, generation):
        def superseded():
            return self._hage_generation != generation or not self.is_attached

        def current():
            return self.expanded and not superseded()

        if not current() or self._hage_built:
            return
        shown = details(self)
        box = next(iter(self.query("#tool-content")), None)
        if box is None or not current():
            return
        # Mount first, so the card is never empty between "Loading details…" and its content.
        placeholder = list(box.children)
        await box.mount_all(shown)
        if superseded():
            return
        self._hage_built = not _failed(shown)
        await box.remove_children(placeholder)

    card.compose = compose
    card.watch_expanded = watch_expanded


def _tool_card(module):
    _tool_titles(module)
    _lazy_details(module)


CHECK_BOXES = ("☐ ", "☑ ")


def _check_boxes(module):
    option = getattr(module, "Option", None)
    question = getattr(module, "Question", None)
    toads = getattr(option, "on_click", None)
    if toads is None or question is None:
        return

    def is_check_box(asked, index):
        options = asked.options
        return 0 <= index < len(options) and options[index].text.startswith(CHECK_BOXES)

    def on_click(self, event):
        asked = next((q for q in self.ancestors if isinstance(q, question)), None)
        if asked is None or asked.selected or not is_check_box(asked, self.index):
            return toads(self, event)
        event.stop()
        asked.selection = self.index
        asked.action_select()

    def action_hage_check(self):
        if not self.selected and is_check_box(self, self.selection):
            self.action_select()

    toads_update = question.update

    def update(self, ask):
        kept = self.selection if is_check_box(self, self.selection) else 0
        toads_update(self, ask)
        if kept and is_check_box(self, kept):
            self.selection = kept

    from textual.binding import Binding

    option.on_click = on_click
    question.action_hage_check = action_hage_check
    question.update = update
    question.BINDINGS = [*question.BINDINGS, Binding("space", "hage_check", "Check")]
    question._merged_bindings = question._merge_bindings()


def _room(module):
    question = getattr(module, "Question", None)
    toads = getattr(question, "on_mount", None)
    if toads is None:
        return
    from textual.binding import Binding
    from textual.css.scalar import Scalar

    def fit(self):
        from toad.widgets.prompt import Prompt

        contents = next(iter(self.query("#contents")), None)
        prompt = next((a for a in self.ancestors if isinstance(a, Prompt)), None)
        if contents is None or prompt is None or not contents.region:
            return
        # The prompt is docked at the bottom, so the text can grow up to the top of the screen.
        room = Scalar.from_number(contents.outer_size.height + prompt.region.y)
        if room.value > 0 and contents.styles.max_height != room:
            contents.styles.max_height = room

    def on_mount(self):
        toads(self)
        self.screen.screen_layout_refresh_signal.subscribe(self, lambda _: fit(self))

    def action_hage_scroll(self, down):
        contents = self.query_one("#contents")
        (contents.scroll_page_down if down else contents.scroll_page_up)(animate=False)

    question.on_mount = on_mount
    question.action_hage_scroll = action_hage_scroll
    question.BINDINGS = [
        *question.BINDINGS,
        Binding("pageup", "hage_scroll(False)", "Scroll question"),
        Binding("pagedown", "hage_scroll(True)", "Scroll question", show=False),
    ]
    question._merged_bindings = question._merge_bindings()


def _question(module):
    _check_boxes(module)
    _room(module)


FILE_EVENTS_QUIET_SECONDS = 0.5
FILE_EVENTS_MAX_WAIT_SECONDS = 5


def _file_events(module):
    watcher = getattr(module, "DirectoryWatcher", None)
    toads = getattr(watcher, "on_any_event", None)
    if toads is None:
        return
    lock = threading.Lock()

    def send_when_quiet(self, event):
        deadline = time.monotonic() + FILE_EVENTS_MAX_WAIT_SECONDS
        while True:
            with lock:
                quiet = self._hage_last_event + FILE_EVENTS_QUIET_SECONDS
                left = min(quiet, deadline) - time.monotonic()
                if left <= 0:
                    self._hage_waiting = False
                    break
            time.sleep(left)
        toads(self, event)

    def on_any_event(self, event):
        with lock:
            self._hage_last_event = time.monotonic()
            if self.__dict__.get("_hage_waiting"):
                return
            self._hage_waiting = True
        threading.Thread(target=send_when_quiet, args=(self, event), daemon=True).start()

    watcher.on_any_event = on_any_event


def _tool_call_ids(module):
    def encode_tool_call_id(tool_call_id):
        return "tool-call-" + "".join(f"{ord(character):02X}" for character in tool_call_id)

    module.encode_tool_call_id = encode_tool_call_id


def _no_heartbeat(module):
    web = module.web

    class WebSocketResponse(web.WebSocketResponse):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **{**kwargs, "heartbeat": None})

    module.web = types.SimpleNamespace(**{**vars(web), "WebSocketResponse": WebSocketResponse})


PATCHES = {
    "toad.widgets.prompt": _prompt,
    "toad.widgets.path_search": _hidden_search,
    "toad.widgets.user_input": _lines,
    "toad.acp.agent": _agent,
    "textual.widgets._markdown": _wrap,
    "textual.layouts.stream": _stream_margins,
    "toad.visuals.columns": _columns,
    "toad.widgets.agent_thought": _thoughts,
    "toad.screens.main": _thought_css,
    "toad.widgets.tool_call": _tool_card,
    "toad.widgets.question": _question,
    "toad.directory_watcher": _file_events,
    "toad.widgets.conversation": _batch_replay_and_quiet_connect,
    "toad.app": _spare,
    "toad.acp.encode_tool_call_id": _tool_call_ids,
    "textual_serve.server": _no_heartbeat,
}


class _AfterLoad(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self):
        self._loaders = {}

    def find_spec(self, name, path=None, target=None):
        if name not in PATCHES or name in self._loaders:
            return None
        self._loaders[name] = None
        spec = importlib.util.find_spec(name)
        if spec is None or spec.loader is None:
            return spec
        self._loaders[name] = spec.loader
        spec.loader = self
        return spec

    def create_module(self, spec):
        return self._loaders[spec.name].create_module(spec)

    def exec_module(self, module):
        _TRACE.begin()
        self._loaders[module.__name__].exec_module(module)
        PATCHES[module.__name__](module)
        if module.__name__ == "toad.widgets.conversation":
            _TRACE.mark("appImports")


sys.meta_path.insert(0, _AfterLoad())
