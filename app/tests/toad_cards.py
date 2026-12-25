"""Drive a real Toad at its ACP boundary and report its tool cards as JSON.

Run by the Python of an installed `toad`, never by hage's own:

    <toad python> toad_cards.py agent FIXTURE LOG     # the fake ACP agent Toad starts
    <toad python> toad_cards.py cards FIXTURE WORK    # Toad on that agent; JSON on stdout

    <toad python> toad_cards.py replay FIXTURE WORK   # how Toad paints a marked replay (#561)

The fixture is `{"replay": [update, ...], "onPrompt": [update, ...]}`: the agent sends the replay
after `session/new`, and the prompt updates when a prompt comes. LOG gets each prompt request.
`HAGE_CARDS_FAIL_ONCE=<toolCallId>` makes the first content build of that card raise.

With `"marked": true` the agent marks each replayed update as hage acp-proxy does, then sends the
live mark. `HAGE_REPLAY_FAULT` breaks that replay: `no-end` sends no live mark, `disconnect` ends
the agent halfway, `submit` holds the fill's end until a prompt arrives, and `raise`, `hang` or
`cancel` act at the update whose text is `FAULT`.
"""

import asyncio
import hashlib
import json
import os
import sys
import time
from pathlib import Path

WAIT = float(os.environ.get("TOAD_CARDS_WAIT", "30"))
EVERY_TICK = 0
LOADING_SEEN = []


def agent(fixture: Path, log: Path) -> None:
    data = json.loads(fixture.read_text())

    def send(message):
        print(json.dumps(message), flush=True)

    def update(body, meta=None):
        params = {"sessionId": "s", "update": body}
        if meta:
            params["_meta"] = meta
        send({"jsonrpc": "2.0", "method": "session/update", "params": params})

    held = []

    def replay():
        if "wire" in data:
            # The updates in the order and with the `_meta` that hage acp-proxy sends them (#746).
            fault = os.environ.get("HAGE_REPLAY_FAULT", "")
            wire = data["wire"]
            for index, (body, meta) in enumerate(wire):
                if fault == "disconnect" and index == len(wire) // 2:
                    os._exit(0)
                if fault == "no-end" and (meta.get("hage") or {}).get("fillEnd"):
                    continue
                if fault == "submit" and (meta.get("hage") or {}).get("fillEnd"):
                    # The fill stays open until the prompt typed during it arrives (#746).
                    held.append((body, meta))
                    continue
                update(body, meta)
            if fault == "submit":
                held.extend((body, None) for body in data.get("live", []))
                return
            for body in data.get("live", []):
                update(body)
            return
        fault = os.environ.get("HAGE_REPLAY_FAULT", "")
        marked = data.get("marked")
        for index, body in enumerate(data["replay"]):
            if fault == "disconnect" and index == len(data["replay"]) // 2:
                os._exit(0)
            update(body, {"hage": {"replay": True}} if marked else None)
        if marked and fault != "no-end":
            note = {"type": "text", "text": "\n_[hage] history above; live from here_\n"}
            update(
                {"sessionUpdate": "agent_message_chunk", "content": note}, {"hage": {"live": True}}
            )
        for body in data.get("live", []):
            update(body)

    for line in sys.stdin:
        message = json.loads(line)
        method = message.get("method")
        if method == "initialize":
            result = {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": []}
        elif method == "session/new":
            if data.get("replayFirst"):
                # hage acp-proxy writes the replay before the session's reply (#746).
                replay()
                send({"jsonrpc": "2.0", "id": message["id"], "result": {"sessionId": "s"}})
                continue
            send({"jsonrpc": "2.0", "id": message["id"], "result": {"sessionId": "s"}})
            replay()
            continue
        elif method == "session/prompt":
            with log.open("a") as out:
                out.write(json.dumps(message) + "\n")
            for body, meta in held:
                update(body, meta)
            held.clear()
            for body in data.get("onPrompt", []):
                update(body)
            result = {"stopReason": "end_turn"}
        else:
            continue
        send({"jsonrpc": "2.0", "id": message["id"], "result": result})


def signature(card) -> list:
    """What an open card shows: each content widget's type and full text."""
    from textual.widgets import Markdown, Static

    shown = []
    for widget in card.query_one("#tool-content").children:
        if isinstance(widget, Markdown):
            text = widget.source
        elif isinstance(widget, Static):
            text = str(widget.content)
        elif hasattr(widget, "code_original"):
            text = f"{widget.path_original}|{widget.code_original}|{widget.code_modified}"
        else:
            text = ""
        shown.append([type(widget).__name__, text])
    return shown


def closed(card) -> dict:
    return {
        "header": str(card.tool_call_header_content),
        "classes": sorted(c for c in card.classes if c.startswith("-")),
        "built": len(list(card.query_one("#tool-content").walk_children())),
    }


async def until(pilot, ready, what, step=0.02):
    deadline = time.monotonic() + WAIT
    while not ready():
        if time.monotonic() > deadline:
            raise TimeoutError(what)
        await pilot.pause(step)


async def opened(pilot, card) -> list:
    card.expanded = True
    LOADING_SEEN.append(loading(card))
    await until(pilot, lambda: not loading(card), f"{card.id} stays loading", step=EVERY_TICK)
    return signature(card)


async def collapse(pilot, card) -> None:
    card.expanded = False
    await until(
        pilot,
        lambda: not card.expanded and "-expanded" not in card.classes,
        f"{card.id} stays open",
    )


def loading(card) -> bool:
    return any("-hage-loading" in w.classes for w in card.query_one("#tool-content").children)


def fail_once(card_id):
    from toad.widgets.tool_call import ToolCall

    toads = ToolCall._compose_content
    failed = set()

    def compose_content(self, content):
        if self.tool_call.get("toolCallId") == card_id and card_id not in failed:
            failed.add(card_id)
            raise RuntimeError("injected render failure")
        return toads(self, content)

    ToolCall._compose_content = compose_content


async def cards(fixture: Path, work: Path) -> None:
    from textual.keys import _character_to_key
    from toad.acp.encode_tool_call_id import encode_tool_call_id
    from toad.app import ToadApp
    from toad.widgets.conversation import Conversation, Window
    from toad.widgets.tool_call import ToolCall

    if os.environ.get("HAGE_CARDS_FAIL_ONCE"):
        fail_once(os.environ["HAGE_CARDS_FAIL_ONCE"])
    data = json.loads(fixture.read_text())
    ids = list(dict.fromkeys(u["toolCallId"] for u in data["replay"] if "toolCallId" in u))
    log = work / "prompts.jsonl"
    command = f"{sys.executable} {Path(__file__).resolve()} agent {fixture} {log}"
    agent_data = {
        "identity": "fake.custom.batrachian.ai",
        "name": "fake",
        "short_name": "agent",
        "url": "",
        "protocol": "acp",
        "type": "coding",
        "author_name": "",
        "author_url": "",
        "publisher_name": "",
        "publisher_url": "",
        "description": "",
        "tags": [],
        "help": "",
        "actions": {},
        "run_command": {"*": command},
    }
    report = {"cards": {}}
    app = ToadApp(agent_data=agent_data, project_dir=str(work))
    async with app.run_test(size=(100, 40)) as pilot:
        conversation = app.screen.query_one(Conversation)

        def card(tool_id):
            return conversation.query_one(f"#{encode_tool_call_id(tool_id)}", ToolCall)

        def text():
            return "\n".join(str(getattr(w, "source", "")) for w in conversation.query("Markdown"))

        await until(pilot, lambda: "REPLAY_DONE" in text(), "replay did not end")
        await pilot.pause(0.2)
        for tool_id in ids:
            report["cards"][tool_id] = {"replayed": closed(card(tool_id))}
        LOADING_SEEN.clear()
        report["raw"] = {i: conversation.agent.tool_calls[i] for i in ids}
        for tool_id in ids:
            shown = report["cards"][tool_id]
            if card(tool_id).expanded:
                await collapse(pilot, card(tool_id))
            shown["open"] = await opened(pilot, card(tool_id))
            await collapse(pilot, card(tool_id))
            shown["reopen"] = await opened(pilot, card(tool_id))

        report["loadingSeen"] = list(LOADING_SEEN)
        plain = card("t-plain")
        window = plain.query_ancestor(Window)
        plain.scroll_visible(animate=False, top=True, immediate=True)

        def drawn_at_top():
            return plain.region.y == window.content_region.y

        def anchored_at_end():
            return window.scroll_y == window.max_scroll_y

        await until(
            pilot, lambda: drawn_at_top() or anchored_at_end(), "the scroll to t-plain is not drawn"
        )
        strips = "\n".join(s.text for s in app.screen._compositor.render_strips())
        report["plainOnScreen"] = "PLAIN_OUTPUT_END" in strips

        running = card("t-running")
        await opened(pilot, running)
        area = conversation.prompt.prompt_text_area
        area.focus()
        await until(pilot, lambda: app.focused is area, "prompt not focused")
        await pilot.pause(0.3)
        await pilot.press(*[_character_to_key(c) for c in "Show the log"])
        await until(pilot, lambda: area.text == "Show the log", f"the prompt reads {area.text!r}")
        await pilot.press("enter")
        try:
            await until(pilot, lambda: "PROMPT_DONE" in text(), "prompt reply did not come")
        except TimeoutError:
            strips = "\n".join(s.text for s in app.screen._compositor.render_strips())
            print(
                repr(area.text),
                conversation.agent_ready,
                type(app.focused).__name__,
                log.exists(),
                strips[-1500:],
                file=sys.stderr,
            )
            raise
        await until(pilot, lambda: not loading(card("t-running")), "running card stays loading")
        report["runningAfterUpdate"] = {
            **closed(card("t-running")),
            "open": signature(card("t-running")),
        }
        report["prompts"] = [json.loads(line) for line in log.read_text().splitlines()]

        race = card("t-replace")
        race.expanded = False
        await pilot.pause(0.05)
        race.expanded = True
        merged = {
            **race.tool_call,
            "content": [
                {"type": "content", "content": {"type": "text", "text": "RACE_UPDATE_END"}}
            ],
        }
        await race.update_tool_call(merged)
        await pilot.pause(0.3)
        report["raceAfterUpdate"] = signature(card("t-replace"))
    print(json.dumps(report))


def node(widget) -> dict:
    """What a widget of the conversation shows: its type, its text, and a tool card's call."""
    from textual.widgets import Static
    from toad.widgets.tool_call import ToolCall

    texts = [str(getattr(w, "source", "")) for w in [widget, *widget.query("Markdown")]]
    if isinstance(widget, Static):
        texts = [str(widget.content)]
    if isinstance(widget, ToolCall):
        call = json.dumps(widget.tool_call, sort_keys=True, default=str)
        return {
            "type": "ToolCall",
            "id": widget.id,
            "tool": widget.tool_call.get("toolCallId"),
            "header": str(widget.tool_call_header_content),
            "call": call,
            "texts": texts,
        }
    return {"type": type(widget).__name__, "id": widget.id, "texts": texts}


def probe_prunes(conversation_class, report: dict) -> None:
    """Record each replay prune's content height and stale widgets, as the prune reads them."""
    import sitecustomize

    report["pruneProbe"] = []
    armed = []
    arm = sitecustomize._prune_after_replay

    def armed_prune(conversation):
        if conversation.__dict__.get("_hage_prune_pending"):
            armed.append(conversation)
        return arm(conversation)

    sitecustomize._prune_after_replay = armed_prune
    check = conversation_class.check_prune

    async def checked(self):
        if self in armed:
            armed.remove(self)
            stale = sum(
                1 for w in self.contents.walk_children() if getattr(w, "_layout_required", False)
            )
            report["pruneProbe"].append([self.contents.virtual_size.height, stale])
        return await check(self)

    conversation_class.check_prune = checked


async def tree(fixture: Path, work: Path) -> None:
    """The conversation's widgets once the replay and the live update after it are in (#746)."""
    from toad.app import ToadApp
    from toad.widgets.conversation import Conversation

    log = work / "prompts.jsonl"
    probing = {}
    if os.environ.get("HAGE_PRUNE_PROBE"):
        probe_prunes(Conversation, probing)
    app = ToadApp(agent_data=agent_data(fixture, log), project_dir=str(work))
    async with app.run_test(size=(100, 40)) as pilot:
        conversation = app.screen.query_one(Conversation)

        def done():
            text = "\n".join(str(getattr(w, "source", "")) for w in conversation.query("Markdown"))
            return "LIVE_DONE" in text and conversation.__dict__.get("_hage_fill") is None

        await until(pilot, done, "the replay and the live update did not end")
        await pilot.pause(0.3)
        window = conversation.window
        report = {
            **probing,
            "tree": [node(w) for w in conversation.contents.children],
            "atBottom": window.scroll_y >= window.max_scroll_y - 1,
            "height": conversation.contents.virtual_size.height,
        }
    print(json.dumps(report))


async def faulted(fixture: Path, work: Path) -> None:
    """A latest-first replay with one fault (`HAGE_REPLAY_FAULT`), and the state after it (#746).

    `raise`, `hang` and `cancel` act in the handler of the update whose text is `FAULT`.
    `disconnect` and `no-end` act in the agent. The prompt is typed and sent when the agent lives.
    """
    from textual.keys import _character_to_key
    from toad.app import ToadApp
    from toad.widgets.conversation import Conversation

    fault = os.environ.get("HAGE_REPLAY_FAULT", "")
    report: dict = {"fault": fault}
    at_fault = asyncio.Event()
    drawing = Conversation.post_agent_response

    async def post_agent_response(self, fragment=""):
        if fragment == "FAULT" and fault in ("raise", "hang", "cancel"):
            report["heldAtFault"] = self.app._batch_count
            at_fault.set()
            if fault == "raise":
                raise RuntimeError("injected fill fault")
            if fault == "hang":
                await asyncio.sleep(3.0)
            if fault == "cancel":
                self._task.cancel()
                await asyncio.sleep(3600)
        return await drawing(self, fragment)

    Conversation.post_agent_response = post_agent_response
    log = work / "prompts.jsonl"
    app = ToadApp(agent_data=agent_data(fixture, log), project_dir=str(work))
    try:
        async with app.run_test(size=(100, 40)) as pilot:
            conversation = app.screen.query_one(Conversation)

            def text():
                return "\n".join(
                    str(getattr(w, "source", "")) for w in conversation.query("Markdown")
                )

            def filling():
                return conversation.__dict__.get("_hage_fill") is not None

            if fault in ("raise", "hang", "cancel"):
                await asyncio.wait_for(at_fault.wait(), WAIT)
            if fault == "hang":
                await pilot.pause(2.5)
                report["heldDuringHang"] = app._batch_count
            if fault == "cancel":
                await asyncio.sleep(0.5)
            elif fault == "disconnect":
                await until(pilot, lambda: conversation.agent._process is None, "no agent end")
                await until(pilot, lambda: conversation._message_queue.empty(), "messages left")
                await pilot.pause(0.5)
            else:
                await until(pilot, lambda: "LIVE_DONE" in text() and not filling(), "no end")
            if fault != "cancel":
                await pilot.pause(0.3)
            report["fillActive"] = filling()
            report["lines"] = len(conversation.query(".hage-loading-older"))
            report["held"] = app._batch_count
            if fault != "cancel":
                report["tree"] = [node(w) for w in conversation.contents.children]
                area = conversation.prompt.prompt_text_area
                area.focus()
                await until(pilot, lambda: app.focused is area, "prompt not focused")
                typed = "Typed after the fault, 746"
                await pilot.press(*[_character_to_key(c) for c in typed])
                await until(pilot, lambda: area.text == typed, f"the prompt reads {area.text!r}")
                report["typedLands"] = True
                if fault in ("", "no-end", "hang", "raise"):
                    await pilot.press("enter")
                    await pilot.pause(1.5)
                    sent = log.read_text().splitlines() if log.exists() else []
                    report["typedSent"] = sum(typed in line for line in sent)
    except Exception as error:  # noqa: BLE001 - the state after an injected fault is the point
        report["error"] = f"{type(error).__name__}: {error}"
    print(json.dumps(report))


async def submitted(fixture: Path, work: Path) -> None:
    """A prompt typed and sent while a latest-first fill is open, and the tree after its reply
    (#746). The agent holds the fill's end until that prompt arrives (`HAGE_REPLAY_FAULT=submit`)."""
    from textual.keys import _character_to_key
    from toad.app import ToadApp
    from toad.widgets.conversation import Conversation

    report: dict = {}
    log = work / "prompts.jsonl"
    app = ToadApp(agent_data=agent_data(fixture, log), project_dir=str(work))
    try:
        async with app.run_test(size=(100, 40)) as pilot:
            conversation = app.screen.query_one(Conversation)

            def text():
                return "\n".join(
                    str(getattr(w, "source", "")) for w in conversation.query("Markdown")
                )

            def filling():
                return conversation.__dict__.get("_hage_fill") is not None

            await until(pilot, filling, "the fill did not start")
            area = conversation.prompt.prompt_text_area
            area.focus()
            await until(pilot, lambda: app.focused is area, "prompt not focused")
            typed = "Typed during the fill, 746"
            await pilot.press(*[_character_to_key(c) for c in typed])
            await until(pilot, lambda: area.text == typed, f"the prompt reads {area.text!r}")
            report["fillActiveAtSubmit"] = filling()
            await pilot.press("enter")
            await until(pilot, lambda: "LIVE_DONE" in text() and not filling(), "no reply")
            await pilot.pause(0.3)
            report["fillActive"] = filling()
            report["tree"] = [node(w) for w in conversation.contents.children]
            sent = log.read_text().splitlines() if log.exists() else []
            report["typedSent"] = sum(typed in line for line in sent)
    except Exception as error:  # noqa: BLE001 - the state after a failure is the point
        report["error"] = f"{type(error).__name__}: {error}"
    print(json.dumps(report))


async def typed(fixture: Path, work: Path) -> None:
    """A prompt submitted while a latest-first fill is open, with the Enter's action run at once.
    The agent writes its replay before its session reply, as hage acp-proxy does (#746). The
    report lists whether Toad's prompt takes input at each time hage tells the page it does."""
    import sitecustomize
    from toad.app import ToadApp
    from toad.widgets.conversation import Conversation
    from toad.widgets.prompt import Prompt

    report: dict = {"told": []}
    log = work / "prompts.jsonl"
    app = ToadApp(agent_data=agent_data(fixture, log), project_dir=str(work))
    try:
        async with app.run_test(size=(100, 40)) as pilot:
            conversation = app.screen.query_one(Conversation)
            area = conversation.query_one(Prompt).prompt_text_area
            original = sitecustomize._tell_page

            def recording(target, url, now=False):
                if url == "#hage:ready":
                    report["told"].append({"promptReady": area.agent_ready})
                return original(target, url, now)

            sitecustomize._tell_page = recording

            def text():
                return "\n".join(
                    str(getattr(w, "source", "")) for w in conversation.query("Markdown")
                )

            def filling():
                return conversation.__dict__.get("_hage_fill") is not None

            deadline = time.monotonic() + WAIT
            while not filling():
                if time.monotonic() > deadline:
                    raise TimeoutError("the fill did not start")
                await asyncio.sleep(0)
            typed_text = "Typed during the fill, 746"
            area.insert(typed_text)
            report["fillActiveAtSubmit"] = filling()
            report["promptReadyAtSubmit"] = area.agent_ready
            area.action_submit()
            await until(pilot, lambda: "LIVE_DONE" in text() and not filling(), "no reply")
            await pilot.pause(0.3)
            report["fillActive"] = filling()
            report["tree"] = [node(w) for w in conversation.contents.children]
            sent = log.read_text().splitlines() if log.exists() else []
            report["typedSent"] = sum(typed_text in line for line in sent)
            report["textLeft"] = area.text
    except Exception as error:  # noqa: BLE001 - the state after a failure is the point
        report["error"] = f"{type(error).__name__}: {error}"
    print(json.dumps(report))


async def spare(fixture: Path, work: Path) -> None:
    """A spare Toad waits for its bind file (`HAGE_TOAD_SPARE`) without one for a second. Each read
    of that file reports whether it ran on the loop's thread (#745)."""
    import threading

    from toad.app import ToadApp

    bind = os.environ["HAGE_TOAD_SPARE"]
    loop_thread = threading.get_ident()
    reads: list[bool] = []
    original = Path.read_text

    def recording(self, *args, **kwargs):
        if str(self) == bind:
            reads.append(threading.get_ident() == loop_thread)
        return original(self, *args, **kwargs)

    Path.read_text = recording
    app = ToadApp(agent_data=agent_data(fixture, work / "prompts.jsonl"), project_dir=str(work))
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause(1.0)
    print(json.dumps({"reads": len(reads), "onLoop": sum(reads)}))


async def bench(fixture: Path, work: Path) -> None:
    """Time one replay until its last line shows; report Toad's memory and tool state."""
    import resource

    from toad.app import ToadApp
    from toad.widgets.conversation import Conversation
    from toad.widgets.tool_call import ToolCall

    slice_from_env()
    started = time.monotonic()
    log = work / "prompts.jsonl"
    command = f"{sys.executable} {Path(__file__).resolve()} agent {fixture} {log}"
    agent_data = {
        "identity": "fake.custom.batrachian.ai",
        "name": "fake",
        "short_name": "agent",
        "url": "",
        "protocol": "acp",
        "type": "coding",
        "author_name": "",
        "author_url": "",
        "publisher_name": "",
        "publisher_url": "",
        "description": "",
        "tags": [],
        "help": "",
        "actions": {},
        "run_command": {"*": command},
    }
    app = ToadApp(agent_data=agent_data, project_dir=str(work))
    async with app.run_test(size=(100, 35)) as pilot:
        conversation = app.screen.query_one(Conversation)

        def on_screen():
            conversation.window.scroll_end(animate=False)
            return "REPLAY_DONE" in "\n".join(
                s.text for s in app.screen._compositor.render_strips()
            )

        deadline = started + 120
        while not on_screen():
            if time.monotonic() > deadline:
                raise TimeoutError("the replay's last line did not show")
            await pilot.pause(0.02)
        shown = time.monotonic() - started
        usage = resource.getrusage(resource.RUSAGE_SELF)
        report = {
            "shownSeconds": shown,
            # Toad's own work until then: a loaded machine stretches wall time far more.
            "cpuSeconds": usage.ru_utime + usage.ru_stime,
            "maxRssBytes": usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
            "toolCalls": conversation.agent.tool_calls,
            "cards": len(conversation.query(ToolCall)),
            "widgets": len(list(conversation.walk_children())),
            "closedCards": [
                [card.tool_call.get("toolCallId"), card.has_content, closed(card)["header"]]
                + closed(card)["classes"]
                for card in conversation.query(ToolCall)
            ],
            "textDigest": hashlib.sha256(
                "\n".join(
                    str(getattr(w, "source", "")) for w in conversation.query("Markdown")
                ).encode()
            ).hexdigest(),
        }
    print(json.dumps(report))


def agent_data(fixture: Path, log: Path) -> dict:
    command = f"{sys.executable} {Path(__file__).resolve()} agent {fixture} {log}"
    return {
        "identity": "fake.custom.batrachian.ai",
        "name": "fake",
        "short_name": "agent",
        "url": "",
        "protocol": "acp",
        "type": "coding",
        "author_name": "",
        "author_url": "",
        "publisher_name": "",
        "publisher_url": "",
        "description": "",
        "tags": [],
        "help": "",
        "actions": {},
        "run_command": {"*": command},
    }


def slice_from_env() -> None:
    """`HAGE_REPLAY_SLICE=<seconds>` overrides hage's slice, for measurements only."""
    if os.environ.get("HAGE_REPLAY_SLICE"):
        import sitecustomize

        sitecustomize.REPLAY_SLICE_SECONDS = float(os.environ["HAGE_REPLAY_SLICE"])


async def replayed(fixture: Path, work: Path) -> None:
    """Paint times and repaint holds around a marked replay, with an optional fault in it."""
    from textual.app import App
    from textual.keys import _character_to_key
    from textual.screen import Screen
    from toad.app import ToadApp
    from toad.widgets.conversation import Conversation

    slice_from_env()
    fault = os.environ.get("HAGE_REPLAY_FAULT", "")
    started = time.monotonic()
    paints: list[float] = []
    report: dict = {"fault": fault}
    at_fault = asyncio.Event()

    painting = Screen._compositor_refresh

    def compositor_refresh(self):
        paints.append(time.monotonic() - started)
        return painting(self)

    Screen._compositor_refresh = compositor_refresh

    import sitecustomize

    first_painting = sitecustomize._first_painted
    first_paints: list[int] = []

    def first_painted(target):
        first_paints.append(1)
        return first_painting(target)

    signalling = sitecustomize._signal

    def signal(app, url):
        if url == "#hage:ready":
            report.setdefault("readyFirstPaints", len(first_paints))
        return signalling(app, url)

    sitecustomize._first_painted = first_painted
    sitecustomize._signal = signal

    invoking = Screen._invoke_later
    invoke_delay = float(os.environ.get("TOAD_INVOKE_DELAY", "0"))

    def invoke_later(self, callback, sender):
        self.set_timer(invoke_delay, lambda: invoking(self, callback, sender))

    if invoke_delay:
        Screen._invoke_later = invoke_later

    handling = App._handle_exception

    def handle_exception(self, error):
        report.setdefault("heldAtError", self._batch_count)
        report.setdefault("error", f"{type(error).__name__}: {error}")
        return handling(self, error)

    App._handle_exception = handle_exception

    drawing = Conversation.post_agent_response

    async def post_agent_response(self, fragment=""):
        if fragment == "FAULT" and fault in ("raise", "hang", "cancel"):
            report["heldAtFault"] = self.app._batch_count
            report["faultAt"] = time.monotonic() - started
            at_fault.set()
            if fault == "raise":
                raise RuntimeError("injected replay fault")
            await asyncio.sleep(3.0 if fault == "hang" else 3600)
        return await drawing(self, fragment)

    Conversation.post_agent_response = post_agent_response

    log = work / "prompts.jsonl"
    app = ToadApp(agent_data=agent_data(fixture, log), project_dir=str(work))
    try:
        async with app.run_test(size=(100, 35)) as pilot:
            conversation = app.screen.query_one(Conversation)

            def text():
                return "\n".join(
                    str(getattr(w, "source", "")) for w in conversation.query("Markdown")
                )

            def on_screen(needle):
                conversation.window.scroll_end(animate=False)
                return needle in "\n".join(s.text for s in app.screen._compositor.render_strips())

            if fault in ("raise", "hang", "cancel"):
                await asyncio.wait_for(at_fault.wait(), WAIT)
            if fault == "raise":
                await pilot.pause(1.0)
                report["heldAfter"] = app._batch_count
                raise SystemExit
            if fault == "cancel":
                conversation._task.cancel()
                await asyncio.sleep(0.2)
                report["heldAfter"] = app._batch_count
                raise SystemExit
            if fault == "hang":
                before = len(paints)
                await pilot.pause(2.5)
                report["heldDuringHang"] = app._batch_count
                report["paintsDuringHang"] = len(paints) - before
            if fault == "disconnect":
                last = None
                while last != text():
                    last = text()
                    await pilot.pause(0.5)
                report["heldAfter"] = app._batch_count
                report["tailOnScreen"] = on_screen(last.strip().splitlines()[-1])
                raise SystemExit
            await until(pilot, lambda: "REPLAY_DONE" in text(), "replay did not end")
            report["drawnSeconds"] = time.monotonic() - started
            await until(pilot, lambda: on_screen("REPLAY_DONE"), "the last line did not show")
            report["shownSeconds"] = time.monotonic() - started
            report["heldAfter"] = app._batch_count
            report["paints"] = list(paints)
            area = conversation.prompt.prompt_text_area
            area.focus()
            await until(pilot, lambda: app.focused is area, "prompt not focused")
            await pilot.pause(0.3)
            typed = "Exact replay input, 561"
            await pilot.press(*[_character_to_key(c) for c in typed])
            await until(pilot, lambda: area.text == typed, f"the prompt reads {area.text!r}")
            await pilot.press("enter")
            await until(pilot, lambda: "PROMPT_DONE" in text(), "prompt reply did not come")
            report["paintsAfterPrompt"] = len(paints)
            report["heldLive"] = app._batch_count
            report["prompts"] = [json.loads(line) for line in log.read_text().splitlines()]
            report["toolCalls"] = conversation.agent.tool_calls
    except SystemExit:
        pass
    except Exception as error:  # noqa: BLE001 - the crash after an injected fault is the point
        if not fault:
            raise
        report.setdefault("error", f"{type(error).__name__}: {error}")
    print(json.dumps(report))


if __name__ == "__main__":
    if sys.argv[1] == "agent":
        agent(Path(sys.argv[2]), Path(sys.argv[3]))
    elif sys.argv[1] == "bench":
        asyncio.run(bench(Path(sys.argv[2]), Path(sys.argv[3])))
    elif sys.argv[1] == "replay":
        asyncio.run(replayed(Path(sys.argv[2]), Path(sys.argv[3])))
    elif sys.argv[1] == "tree":
        asyncio.run(tree(Path(sys.argv[2]), Path(sys.argv[3])))
    elif sys.argv[1] == "faulted":
        asyncio.run(faulted(Path(sys.argv[2]), Path(sys.argv[3])))
    elif sys.argv[1] == "submitted":
        asyncio.run(submitted(Path(sys.argv[2]), Path(sys.argv[3])))
    elif sys.argv[1] == "typed":
        asyncio.run(typed(Path(sys.argv[2]), Path(sys.argv[3])))
    elif sys.argv[1] == "spare":
        asyncio.run(spare(Path(sys.argv[2]), Path(sys.argv[3])))
    else:
        asyncio.run(cards(Path(sys.argv[2]), Path(sys.argv[3])))
