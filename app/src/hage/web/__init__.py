"""`hage web`: a loopback HTTP bridge to the daemon socket, and the page it serves."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import secrets
import shlex
import sys
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from html import escape
from importlib.resources import files
from pathlib import Path
from typing import Any, TextIO

import uvicorn
import websockets
from fastapi import (
    Body,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import artifact_view
from .. import toad as toad_view
from ..agents import form as agent_form
from ..agents import registry
from ..client import STOPPED_TEXT, Client, DaemonUnreachable, RemoteError
from ..herdr import agent_name
from ..jsonrpc import METHOD_NOT_FOUND, SESSION_NOT_FOUND, SESSION_RESUMING, UNAVAILABLE
from ..open_trace import FILL_WAIT
from ..paths import Paths
from . import settings
from .conversation import Conversations, fetch, rewrite_index, window_size
from .fences import fences
from .page_socket import Call, PageLink
from .recent import recent
from .terminal import (
    Herdr,
    HerdrCli,
    HerdrError,
    inferred_panes,
    pane_for,
    resume_for,
    terminal_for,
    tty_pid,
    ttys,
    use_home,
)
from .views import NoToad, View

STATIC = files("hage.web") / "static"

log = logging.getLogger(__name__)

# The agent is alive in its pane but not ready: a dialog waits there (`agent_not_ready`), or
# the first turn still runs (`timeout`: with a first prompt, Herdr waits for the turn to end).
STILL_STARTING = {"agent_not_ready", "timeout"}
# A stop waits this long for open responses, then cancels them.
STOP_GRACE = 5.0
# The recent text read for a loading Conversation tab (#562): the latest updates it looks at,
# the bytes of them it reads, and how long it waits for the daemon.
RECENT_UPDATES = 60
RECENT_BYTES = 256 * 1024
RECENT_WAIT = 5.0

# font-src: the Roboto Mono of the recent text (#562), from static/fonts.
CSP = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "connect-src 'self'",
        "img-src 'self'",
        "style-src 'self'",
        "font-src 'self'",
        "frame-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ]
)
# textual-serve's own page: inline script and style, xterm's fonts. Framed only by hage's page.
TOAD_CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline'",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data:",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'self'",
    ]
)

# The daemon dispatches any method by name, so forwarding is opt-in, per method.
# Task curation writes only the app's own grouping: it drives no agent and touches no file.
FORWARDED = frozenset(
    {
        "session.list",
        # The board's full read reports the fields no hint brought (#733).
        "hints.report",
        "task.list",
        "ask.pending",
        "task.new",
        "task.show",
        "task.rename",
        "task.set",
        "task.archive",
        "task.remove",
        "session.assign",
        "session.describe",
        "session.name",
        "session.dismissUnsentPrompt",
        "session.dismissInterrupted",
        # Which tools of an agent wait for a human: a setting of the app's own, never an answer.
        "settings.get",
        "settings.set",
        # The one switch for acting as the human, the Assistant's page reads and turns it.
        "settings.acting",
        # Answering an ask drives an agent. The daemon checks the kind against what was offered.
        "ask.show",
        "ask.answer",
        # Lets go of a held subagent ask; decides nothing, and the agent's own dialog asks.
        "ask.handBack",
        # Activity history: the inferred entries and the records behind them. A Whole-session read
        # spends model calls; the page starts one only after its estimate is agreed.
        "session.activity",
        "session.range",
        "session.activity.read",
        "session.activity.stop",
        # A session's subagents, background jobs and skill uses, read from the agent's files.
        "session.subagents",
        "session.backgroundJobs",
        "session.skills",
        # Spawn, and Close session (stop, then forget). A spawn with runsIn "pane" also gets its
        # Herdr pane from the bridge.
        "agent.list",
        # The spawn picker's model catalog of an agent (#589).
        "agent.models",
        "session.new",
        "session.stop",
        "session.forget",
        # Closed: retained records, Restore without starting a process, and explicit On disk scans.
        "session.forgotten",
        "session.unforget",
        "session.inventory",
        "session.inventoryAdopt",
        "session.archive",
        # Drive a session hage drives. A prompt returns when its turn starts, never at its end.
        "session.prompt",
        "session.cancel",
        # The live model and effort (#595): applied at once, or held to the turn's end.
        "session.setConfig",
        "session.config",
        # A new process on the same conversation, with no prompt: the Conversation tab's Resume.
        # The daemon's one-writer guard refuses it while a terminal runs the conversation.
        "session.resume",
        # Hand over a live session (#156): end its terminal's process, then resume it in hage or
        # in a Herdr pane. The plan only reads.
        "session.handOverPlan",
        "session.takeOver",
        "session.moveToHerdr",
        # hage extensions: the found list, the on/off switch, a reload, and a page half that
        # failed in the browser. An `ext.*` method goes through only if it says `web=True`.
        "extensions.list",
        "extensions.setOn",
        "extensions.reload",
        "extensions.pageFailed",
        # The artifact store: the human's keep, dismiss and delete; it drives no agent. A
        # look-back reads a transcript again for the extractors.
        "artifacts.list",
        "artifacts.status",
        "artifacts.delete",
        # The viewer pane: what it may show of a file, and its text. Bytes come from /artifact.
        "artifacts.file",
        "messages.lookBack",
        # Badges, lines and header status from daemon halves: data the page draws.
        "extensions.ui",
    }
)

# What a page half may call with `hage.core` (API level 2): a contract, not a sandbox, since a
# page half runs in this page with its token. `terminal.*` and `session.journal` are routes.
PAGE_CORE = frozenset(
    {
        # Closed (API level 56); Resume and Stop still use the daemon's process guards.
        "session.list",
        "session.forgotten",
        "session.unforget",
        "session.inventory",
        "session.inventoryAdopt",
        "session.archive",
        "session.resume",
        # The Resume sheet's model and effort chips (API level 98).
        "agent.models",
        "session.forget",
        "session.stop",
        "session.activity",
        "session.range",
        "session.activity.read",
        "session.activity.stop",
        "session.subagents",
        "session.backgroundJobs",
        "session.skills",
        "session.assign",
        "session.describe",
        "task.list",
        "terminal.focus",
        "terminal.open",
        "terminal.watch",
        "session.journal",
        "artifacts.list",
        "artifacts.status",
        "artifacts.delete",
        "artifacts.file",
        "messages.lookBack",
        # The Assistant's "Acting: on/off" switch (API level 49), only that one setting.
        "settings.acting",
    }
)

# A file the viewer pane shows: never run as a page, even when opened alone in a tab. A PDF
# gets no sandbox, as the browser's PDF viewer does not draw in one.
FILE_CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'"


class SessionRef(BaseModel):
    sessionId: str


class ConversationRef(SessionRef):
    fullHistory: bool = False
    replaces: str | None = Field(default=None, max_length=200)


class ViewSeen(BaseModel):
    sid: str = Field(max_length=200)
    view: str = Field(max_length=200)
    # With the open trace on: ms from a key to the next screen bytes, since the last report.
    latencyMs: list[float] = Field(default=[], max_length=200)


class TraceReport(BaseModel):
    openId: str = Field(max_length=40)
    reason: str | None = Field(default=None, max_length=40)
    outcome: str | None = Field(default=None, max_length=40)
    boot: str | None = Field(default=None, max_length=40)
    marks: dict[str, float] = Field(default={}, max_length=64)


def view_samples(
    body: ViewsReport, said: dict[str, Any], recycled: dict[str, dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """One line for each view of the tab that has a socket: its processes' memory, its app's
    memory, its last repaint probe, and its input-to-paint latency since the last report. A view
    recycled in this report has its `recycled` cause (#747)."""
    at = time.time()
    lines = []
    for v in body.views:
        usage = said.get("usage", {}).get(v.sid)
        if usage is None:
            continue
        own = said.get("views", {}).get(v.view, {})
        line = {
            "at": at,
            "tab": body.tab,
            "sessionId": v.sid,
            "view": v.view,
            "shown": v.view == body.shown,
            **usage,
            "appMb": own.get("appMb"),
            "probeMs": own.get("probeMs"),
            "latencyMs": v.latencyMs,
        }
        if recycled and v.view in recycled:
            line["recycled"] = recycled[v.view]
        lines.append(line)
    return lines


class ViewRef(BaseModel):
    view: str = Field(min_length=1, max_length=200)


class ScreenSize(BaseModel):
    """A tab's Toad screen, in character cells."""

    width: int = Field(ge=20, le=400)
    height: int = Field(ge=5, le=200)


class ViewsReport(BaseModel):
    tab: str = Field(min_length=1, max_length=100)
    shown: str | None = Field(default=None, max_length=200)
    views: list[ViewSeen] = Field(default=[], max_length=100)
    leaving: bool = False
    size: ScreenSize | None = None


class Refused(Exception):
    def __init__(self, response: JSONResponse) -> None:
        self.response = response


def setup_log(stream: TextIO = sys.stderr) -> logging.Handler:
    """Writes hage web's own log lines (a Toad server's end, a view's end) to `stream` at INFO."""
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log = logging.getLogger("hage.web")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return handler


def create_app(
    paths: Paths,
    *,
    token: str,
    port: int,
    herdr: Herdr | None = None,
    ttys: Callable[[list[int]], Awaitable[dict[int, str]]] = ttys,
    conversations: Conversations | None = None,
    find_toad: Callable[[], list[str] | None] = toad_view.argv,
) -> FastAPI:
    herdr = herdr or HerdrCli()
    conversations = conversations or Conversations(paths)
    trace = conversations.trace
    use_home(paths)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> Any:
        try:
            conversations.warm()
            yield
        finally:
            await conversations.stop_all()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    # Set when the server starts to stop: a page holds its streams open for good, so they end
    # here rather than wait to be cancelled.
    app.state.stopping = stopping = asyncio.Event()

    async def next_or_stop(queue: asyncio.Queue[Any]) -> Any:
        get = asyncio.ensure_future(queue.get())
        stop = asyncio.ensure_future(stopping.wait())
        await asyncio.wait({get, stop}, return_when=asyncio.FIRST_COMPLETED)
        stop.cancel()
        get.cancel()
        return None if stopping.is_set() else get.result()

    # Session -> the pane this bridge opened for it, until its agent names a session.
    spawned: dict[str, str] = {}
    app.state.pane_starts = starts = set[asyncio.Task[None]]()

    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    settings_file = paths.web_settings

    # DNS rebinding: a foreign page whose name resolves to 127.0.0.1 is same-origin to
    # the browser, so only the Host header tells it apart.
    @app.middleware("http")
    async def local_host_only(request: Request, call_next: Any) -> Any:
        if request.headers.get("host") not in hosts:
            return PlainTextResponse("unknown host", status_code=403)
        response = await call_next(request)
        # Revalidate every time: a cached fleet.js outlives the hage it came with.
        response.headers.setdefault("Cache-Control", "no-cache")
        return response

    def authorized(x_hage_token: str = Header(default="")) -> None:
        if not secrets.compare_digest(x_hage_token.encode(), token.encode()):
            raise HTTPException(403, "missing or wrong token")

    @app.get("/")
    async def page() -> HTMLResponse:
        html = (await asyncio.to_thread((STATIC / "fleet.html").read_text)).replace(
            "{{TOKEN}}", token
        )
        forms = await agent_forms()
        html = html.replace("{{agents}}", " ".join(f["agent"] for f in forms))
        html = html.replace("{{agentForms}}", escape(json.dumps(forms)))
        html = html.replace("{{pageCore}}", " ".join(sorted(PAGE_CORE)))
        # Drawn into <html>, so the first paint already has the saved theme.
        for key, value in settings.load(settings_file).items():
            html = html.replace("{{" + key + "}}", value)
        return HTMLResponse(html, headers={"Content-Security-Policy": CSP})

    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    async def agent_forms() -> list[dict[str, Any]]:
        """The daemon's agents; with no daemon, those its next start would take."""
        try:
            return [a["form"] for a in (await call_daemon("agent.list", None))["agents"]]
        except Refused:
            adapters, exts = registry(paths)
            return [agent_form(name, a, exts.get(name)) for name, a in adapters.items()]

    async def call_daemon(
        method: str,
        params: dict[str, Any] | None,
        *,
        on_notification: Callable[[str, Any], None] | None = None,
        timeout: float | None = None,
    ) -> Any:
        # Never autostart here: the daemon does not auto-restart, so a crash stays visible.
        try:
            client = await Client.connect(paths)
        except FileNotFoundError, ConnectionRefusedError:
            raise Refused(await asyncio.to_thread(_down, paths)) from None
        try:
            return await asyncio.wait_for(client.call(method, params, on_notification), timeout)
        except TimeoutError as exc:
            raise Refused(
                JSONResponse(
                    {"error": "timeout", "message": "the daemon did not answer in time"},
                    status_code=504,
                )
            ) from exc
        except DaemonUnreachable as exc:
            raise Refused(_unreachable(str(exc))) from exc
        except RemoteError as exc:
            raise Refused(
                JSONResponse(
                    {
                        "error": "daemon-error",
                        "code": exc.code,
                        "message": str(exc),
                        **({"data": exc.data} if exc.data is not None else {}),
                    },
                    status_code=502,
                )
            ) from exc
        finally:
            await client.close()

    # Whether a loaded extension declares it needs this `session.list` data (`sessionData` in its
    # manifest). The poll asks every ~2 s, so the answer is kept until the extension set changes
    # through this server (a toggle or a reload) or, for a change made elsewhere, 30 seconds pass.
    # An unreachable daemon says "no", unkept: the read that follows reports it. `gen` counts the
    # changes made here: a list read that began before one must not keep its answer.
    needed_data: dict[str, Any] = {"at": 0.0, "data": frozenset(), "gen": 0}

    async def extensions_need(data: str) -> bool:
        if time.monotonic() - needed_data["at"] < 30:
            return data in needed_data["data"]
        gen = needed_data["gen"]
        try:
            listed = await call_daemon("extensions.list", None)
        except Refused:
            return False
        needs = frozenset(
            d
            for e in listed["extensions"]
            if e["status"] == "loaded"
            for d in e.get("sessionData", ())
        )
        if gen == needed_data["gen"]:
            needed_data.update(at=time.monotonic(), data=needs)
        return data in needs

    # An extension's files (its page half, icons, assets), only while the daemon lists it as
    # loaded or still runs an agent it registered (an adapter extension switched off stays
    # until the restart), and only from the folder it found: a local copy that shadows a
    # built-in wins.
    @app.get("/ext/{ext_id}/{path:path}")
    async def extension_file(ext_id: str, path: str) -> Response:
        try:
            listed = await call_daemon("extensions.list", None)
            row = next(
                (
                    e
                    for e in listed["extensions"]
                    if e["id"] == ext_id and e["status"] != "shadowed"
                ),
                None,
            )
            if row and row["status"] != "loaded":
                forms = (await call_daemon("agent.list", None))["agents"]
                if all(a["form"]["extension"] != ext_id for a in forms):
                    row = None
        except Refused as r:
            return r.response
        if row is None or row["folder"] is None:
            return PlainTextResponse(f"no loaded extension {ext_id!r}", status_code=404)
        folder = Path(row["folder"]).resolve()
        file = (folder / path).resolve()
        if not file.is_relative_to(folder) or not file.is_file():
            return PlainTextResponse("no such file", status_code=404)
        return FileResponse(file)

    def file_key(artifact_id: int) -> str:
        return hmac.new(
            token.encode(), f"artifact {artifact_id}".encode(), hashlib.sha256
        ).hexdigest()

    # A file the viewer pane shows: an <img> or a frame sends no header, so the key in the path
    # is the credential, and only a holder of the token is given it. The path comes from the
    # daemon's store; `max` (bytes) refuses a larger file. `pick` gives the path, media type and
    # whether to sandbox it, or None (404).
    async def keyed_file(
        artifact_id: int,
        key: str,
        max: int | None,
        pick: Callable[[dict[str, Any]], tuple[str, str, bool] | None],
        **params: Any,
    ) -> Response:
        if not secrets.compare_digest(key.encode(), file_key(artifact_id).encode()):
            return PlainTextResponse("missing or wrong key", status_code=403)
        try:
            got = await call_daemon("artifacts.file", {"id": artifact_id, **params})
        except Refused as r:
            return r.response
        found = pick(got) if got["exists"] else None
        if found is None:
            return PlainTextResponse("the viewer does not show this file", status_code=404)
        path, media, sandbox = found
        if max is not None and os.path.getsize(path) > max:
            return PlainTextResponse("too large to show", status_code=413)
        return FileResponse(
            path,
            media_type=media,
            content_disposition_type="inline",
            headers={
                "Content-Security-Policy": FILE_CSP + "; sandbox" if sandbox else FILE_CSP,
                "X-Content-Type-Options": "nosniff",
            },
        )

    # The viewer pane's image or PDF (no other viewer), by artifact id. A PDF has no sandbox:
    # the browser's viewer does not draw in one.
    @app.get("/artifact/{artifact_id}/{key}")
    async def artifact_file(artifact_id: int, key: str, max: int | None = None) -> Response:
        def pick(got: dict[str, Any]) -> tuple[str, str, bool] | None:
            media = artifact_view.served_as(got["viewer"], got["mediaType"])
            return (got["path"], media, got["viewer"] != "pdf") if media else None

        return await keyed_file(artifact_id, key, max, pick)

    # An image a Markdown artifact shows (`![](img/x.png)`): keyed on the Markdown artifact, the
    # path relative to its folder; `artifact_view.image_beside` keeps it in that folder.
    @app.get("/artifact/{artifact_id}/{key}/{rel:path}")
    async def artifact_image(
        artifact_id: int, key: str, rel: str, max: int | None = None
    ) -> Response:
        def pick(got: dict[str, Any]) -> tuple[str, str, bool] | None:
            if got["viewer"] != "markdown":
                return None
            found = artifact_view.image_beside(got["path"], rel)
            return (*found, True) if found else None

        return await keyed_file(artifact_id, key, max, pick, sessionFiles=False)

    async def with_terminals(listed: dict[str, Any]) -> dict[str, Any]:
        panes = await herdr.panes()
        rows = listed["sessions"]
        named = await ttys([tty_pid(r) for r in rows if tty_pid(r) and not pane_for(r, panes)])
        inferred = inferred_panes(rows, panes)
        for r in rows:
            r["terminal"] = terminal_for(r, panes, named, spawned, inferred)
        return {**listed, "herdr": panes is not None}

    async def refill_row(session_id: str) -> dict[str, Any] | None:
        """The row of a session a refill may start: one hage drives and runs now. A refill never
        resumes a session (#744)."""
        try:
            row = await row_for(session_id)
        except Refused:
            return None
        return row if row.get("drives") and row.get("liveness") == "alive" else None

    async def row_for(session_id: str) -> dict[str, Any]:
        listed = await call_daemon("session.list", {"tempCwd": "show", "ids": [session_id]})
        if listed["sessions"]:
            return listed["sessions"][0]
        raise Refused(
            JSONResponse(
                {"error": "no-session", "message": f"no session matches {session_id!r}"},
                status_code=404,
            )
        )

    @app.post("/api/rpc", dependencies=[Depends(authorized)])
    async def rpc(body: Call) -> Any:
        return await forward(body.method, body.params)

    async def forward(method: str, given: dict[str, Any] | None) -> Any:
        """One page call: `{"result": …}`, or the JSONResponse of a refusal. POST /api/rpc and
        the page socket both answer with it, so the two give the same status and body."""
        if method.startswith("ext."):
            try:
                return {
                    "result": await call_daemon(
                        "extensions.fromWeb", {"method": method, "params": given}
                    )
                }
            except Refused as r:
                return r.response
        if method not in FORWARDED:
            return JSONResponse({"detail": f"{method} is not forwarded by hage web"}, 403)
        # The daemon finds an agent caller by these; hage web always speaks for the human.
        params = {k: v for k, v in (given or {}).items() if k not in ("env", "pid")}
        if method == "ask.answer":
            params = {**params, "answeredBy": "web"}
        if method == "session.prompt":
            params = {**params, "wait": False}
        if method in ("session.prompt", "session.new"):
            params = {**params, "from": "web"}
        if method == "session.list":
            saved = await asyncio.to_thread(settings.load, settings_file)
            # Reading them costs a read of each live session's subagents on every poll.
            if saved["subagentsTree"] != "off":
                params = {**params, "subagents": True}
            if saved["skillsTree"] != "off" or await extensions_need("skills"):
                params = {**params, "skills": True}
            params = {**params, "plan": True}
        # The move ends the process first: without Herdr nothing could take the conversation.
        if method == "session.moveToHerdr" and await herdr.panes() is None:
            return _no_terminal("Herdr is not running: nothing was ended")
        try:
            result = await call_daemon(method, params)
        except Refused as r:
            return r.response
        finally:
            if method in ("extensions.setOn", "extensions.reload"):
                needed_data.update(at=0.0, gen=needed_data["gen"] + 1)
        if method in ("session.new", "session.moveToHerdr") and result.get("runsIn") == "pane":
            return await into_pane(result)
        if method == "session.list":
            result = await with_terminals(result)
        if method == "artifacts.file":
            url = f"/artifact/{result['id']}/{file_key(result['id'])}"
            if artifact_view.served_as(result.get("viewer"), result.get("mediaType")):
                result = {**result, "url": url}
            if result.get("viewer") == "markdown":
                result = {**result, "base": url + "/"}
        return {"result": result}

    async def into_pane(made: dict[str, Any]) -> Any:
        """Open the pane and start the agent in it. The pane is the session's one writer;
        the start runs on after this reply, because it blocks until the agent is ready."""
        session_id, start = made["sessionId"], made["pane"]
        try:
            pane = await herdr.new_pane(
                start["cwd"],
                f"{made['agent']} {session_id[2:10]}",
                made.get("task") or _folder(start["cwd"]),
                env=start.get("env"),
            )
        except HerdrError as exc:
            await report(session_id, error=str(exc))
            return _no_terminal(f"Herdr did not open a pane: {exc}")
        spawned[session_id] = pane
        job = asyncio.create_task(
            start_in(
                session_id,
                pane,
                made["agent"],
                start["argv"],
                start.get("prompt"),
                start.get("promptWaitsForSession", False),
            )
        )
        starts.add(job)
        job.add_done_callback(starts.discard)
        return {"result": {**made, "paneId": pane}}

    async def start_in(
        session_id: str,
        pane: str,
        kind: str,
        argv: list[str],
        prompt: str | None,
        waits_for_session: bool = False,
    ) -> None:
        try:
            started = await herdr.start_agent(pane, agent_name(session_id), kind, argv)
        except HerdrError as exc:
            if exc.code in STILL_STARTING or str(exc) == "herdr did not answer":
                if prompt:
                    await prompt_when_ready(session_id, pane, prompt, waits_for_session)
                return
            log.warning("%s did not start in pane %s: %s", session_id, pane, exc)
            spawned.pop(session_id, None)
            with contextlib.suppress(HerdrError):
                await herdr.close_pane(pane)
            await report(session_id, error=str(exc), afterReply=True)
            return
        await report(session_id, agentSession=started.get("agent_session"))
        if prompt:
            try:
                await type_first_prompt(pane, prompt, waits_for_session)
            except HerdrError as exc:
                await not_sent(session_id, prompt, str(exc))

    async def prompt_when_ready(
        session_id: str, pane: str, prompt: str, waits_for_session: bool = False
    ) -> None:
        """A dialog, such as a trust dialog, holds the agent: the human answers it in the
        pane, then the first prompt goes in."""
        try:
            await herdr.wait_ready(pane)
            await type_first_prompt(pane, prompt, waits_for_session)
        except HerdrError as exc:
            await not_sent(session_id, prompt, f"its agent is not ready ({exc})")

    async def type_first_prompt(pane: str, prompt: str, waits_for_session: bool) -> None:
        """With `waits_for_session`, the prompt goes in once the pane's agent names its session:
        the agent may still show a dialog that Herdr calls ready."""
        if waits_for_session:
            await herdr.wait_for_session(pane)
        await herdr.prompt(pane, prompt)

    async def not_sent(session_id: str, prompt: str, reason: str) -> None:
        log.warning("the first prompt of %s was not sent: %s", session_id, reason)
        await report(session_id, unsentPrompt={"text": prompt, "reason": reason})

    async def report(session_id: str, **said: Any) -> None:
        try:
            await call_daemon("session.paneStarted", {"sessionId": session_id, **said})
        except Refused as r:
            log.warning(
                "could not tell the daemon how the pane of %s started: %s (%s)",
                session_id,
                said,
                r.response.body.decode(),
            )

    @app.post("/api/focus", dependencies=[Depends(authorized)])
    async def focus(body: SessionRef) -> Any:
        try:
            row = await row_for(body.sessionId)
            panes = await herdr.panes()
            inferred = (
                inferred_panes(
                    (await call_daemon("session.list", {"tempCwd": "show"}))["sessions"], panes
                )
                if row.get("noTerminal")
                else {}
            )
            pane = terminal_for(row, panes, {}, spawned, inferred)["pane"]
            if not pane:
                return _no_terminal("this session is in no Herdr pane")
            focused = await herdr.focus(pane)
        except Refused as r:
            return r.response
        except HerdrError as exc:
            return _no_terminal(str(exc))
        return {"result": {"pane": pane, **focused}}

    # The command is rebuilt from the daemon's row, never taken from the request: it is
    # typed into a shell.
    @app.post("/api/open", dependencies=[Depends(authorized)])
    async def open_in_herdr(body: SessionRef) -> Any:
        try:
            row = await row_for(body.sessionId)
            resume = resume_for(row)
            if resume and resume["live"]:
                # A second process on a live conversation corrupts it (#156).
                return _no_terminal(
                    "a process runs this conversation now: Take over,"
                    " Move to Herdr or Fork into hage"
                )
            if not resume:
                return _no_terminal(f"hage knows no command that reopens a {row['agent']} session")
            opened = await herdr.open(
                row["cwd"], resume["command"], f"resume {row['agent']}", env=resume.get("env")
            )
        except Refused as r:
            return r.response
        except HerdrError as exc:
            return _no_terminal(str(exc))
        return {"result": opened}

    @app.post("/api/watch", dependencies=[Depends(authorized)])
    async def watch_in_herdr(body: SessionRef) -> Any:
        try:
            row = await row_for(body.sessionId)
            if not row.get("drives"):
                return _no_terminal("hage does not drive this session: nothing to watch")
            wants_toad = settings.load(settings_file)["terminalView"] == "toad"
            toad = find_toad() if wants_toad else None
            if toad:
                command = toad_view.shell_command(paths, toad, row["sessionId"], row["cwd"])
            else:
                # The pane's shell may have neither this hage on PATH nor its HAGE_HOME.
                command = shlex.join(
                    [
                        sys.executable,
                        "-m",
                        "hage",
                        "--home",
                        str(paths.home),
                        "watch",
                        row["sessionId"],
                    ]
                )
            opened = await herdr.open(row["cwd"], command, f"watch {row['agent']}")
        except Refused as r:
            return r.response
        except HerdrError as exc:
            return _no_terminal(str(exc))
        return {
            "result": {
                **opened,
                "view": "toad" if toad else "watch",
                "toadMissing": wants_toad and not toad,
            }
        }

    def attach_refusal(response: JSONResponse) -> JSONResponse:
        refused = json.loads(response.body)
        code = refused.get("code")
        if code == METHOD_NOT_FOUND:
            return JSONResponse(
                {
                    "error": "old-daemon",
                    "message": "the daemon runs a hage older than this page, with no"
                    " session.attach: restart the daemon",
                },
                status_code=409,
            )
        if code == SESSION_NOT_FOUND:
            return JSONResponse(
                {"error": "no-session", "message": refused["message"]}, status_code=404
            )
        if code == UNAVAILABLE:
            return JSONResponse(
                {
                    "error": "not-driven",
                    "message": "hage does not drive this session: it has no conversation to show",
                },
                status_code=409,
            )
        if code == SESSION_RESUMING:
            return JSONResponse(
                {"error": "not-driven", "message": refused["message"]}, status_code=409
            )
        return response

    @app.post("/api/conversation", dependencies=[Depends(authorized)])
    async def open_conversation(body: ConversationRef) -> Any:
        traced = trace.begin(body.sessionId, body.fullHistory) if trace else None
        # Toad shows only "Failed to initialize agent" when its proxy cannot attach. Its reply
        # is the session's row: a view reads only its id, agent and cwd.
        try:
            row = await call_daemon("session.attach", {"sessionId": body.sessionId})
        except Refused as r:
            return attach_refusal(r.response)
        if traced:
            traced.mark("attach")
            traced.session_id = row["sessionId"]
            traced.kept = conversations.kept_view(row["sessionId"], body.replaces)
        try:
            view, reused = await conversations.open(
                row,
                full_history=body.fullHistory,
                replaces=body.replaces,
                trace_open=traced.open_id if traced else None,
            )
        except NoToad as exc:
            return JSONResponse({"error": "no-toad", "message": str(exc)}, status_code=409)
        served = view.served
        result: dict[str, Any] = {
            "url": f"/conversation/{view.key}/",
            "fullHistory": served.full_history,
        }
        result["refilled"] = view.refilled
        if traced:
            if served.from_spare and not reused:
                traced.server, traced.view = "spare", "spare"
            else:
                if served.spawned_at >= traced.marks["webPost"]:
                    traced.server = "new"
                    traced.mark("spawn", served.spawned_at)
                    traced.mark("listens", served.listened_at)
                traced.view = "reattached" if reused else "new"
            traced.mark("reply")
            result["trace"] = {"openId": traced.open_id, "boot": trace.boot}
        return {"result": result}

    # The page's own marks of a traced open; hage web joins them with its own, the Toad app's
    # and the proxy's into one record (#742).
    @app.post("/api/conversation/trace", dependencies=[Depends(authorized)])
    async def finish_trace(body: TraceReport) -> Any:
        if trace is None:
            return JSONResponse({"error": "no-trace", "message": "the open trace is off"}, 404)
        await asyncio.sleep(trace.settle)
        deadline = time.monotonic() + FILL_WAIT
        while time.monotonic() < deadline and not await asyncio.to_thread(
            trace.marked, body.openId, "fillDone"
        ):
            await asyncio.sleep(0.1)
        opened = trace.get(body.openId)
        cause = conversations.take_cause(opened.session_id) if opened else None
        record = await asyncio.to_thread(
            trace.finish, body.openId, body.marks, body.reason, body.outcome, body.boot, cause
        )
        if record is None:
            return JSONResponse({"error": "no-open", "message": "no open has that id"}, 404)
        return {"result": record}

    # Each browser tab says which Toad views it keeps: memory pressure weighs them all (#563).
    @app.post("/api/conversation/views", dependencies=[Depends(authorized)])
    async def report_views(body: ViewsReport) -> Any:
        if body.size:
            conversations.refill_once((body.size.width, body.size.height), refill_row)
        said = await conversations.report(
            body.tab, body.shown, [v.view for v in body.views], body.leaving
        )
        recycled = {r["view"]: r["cause"] for r in said.pop("recycled")}
        if trace:
            await asyncio.to_thread(trace.sample, view_samples(body, said, recycled))
        return {"result": said}

    @app.post("/api/conversation/end", dependencies=[Depends(authorized)])
    async def end_view(body: ViewRef) -> Any:
        return {"result": {"ended": await conversations.end(body.view)}}

    # The key in the path is the credential: an iframe sends no header, and only a holder of
    # the token is given a key.
    @app.get("/conversation/{key}/{path:path}")
    async def conversation_page(key: str, path: str, request: Request) -> Response:
        view = conversations.find(key)
        if not view:
            # conversation.js starts a new view when a frame loads this page.
            return HTMLResponse(
                '<body data-view="ended">this conversation view has ended: reopen the tab</body>',
                status_code=404,
            )
        target = "/" + path + (f"?{request.url.query}" if request.url.query else "")
        try:
            status, headers, content = await fetch(view.served.port, target)
        except OSError, ValueError, IndexError:
            return PlainTextResponse("Toad does not answer", status_code=502)
        if path == "":
            content = rewrite_index(
                content, view, request.headers["host"], toad_view.theme_colours(paths)
            )
        response = Response(content, status_code=status, headers=dict(headers))
        response.headers["Content-Security-Policy"] = TOAD_CSP
        return response

    @app.websocket("/conversation/{key}/ws")
    async def conversation_socket(key: str, socket: WebSocket) -> None:
        view = conversations.find(key)
        # The HTTP middleware does not see a WebSocket, and a page of any origin may open one.
        if (
            not view
            or socket.headers.get("host") not in hosts
            or socket.headers.get("origin") not in {f"http://{h}" for h in hosts}
        ):
            await socket.close(code=1008)
            return
        query = socket.url.query
        upstream_url = f"ws://127.0.0.1:{view.served.port}/ws" + (f"?{query}" if query else "")
        size = window_size(socket.query_params)
        traced = trace.get(socket.query_params.get("hageOpen")) if trace else None
        if traced:
            traced.mark("webSocket")
            # Before textual-serve starts this socket's Toad app, which takes it. A parked app
            # starts none, so its claim would stay for the next app of the session.
            if view.upstream is None:
                await asyncio.to_thread(trace.leave_claim, traced)
        await socket.accept()
        try:
            await conversations.attach(view, socket, upstream_url, size)
        except (OSError, websockets.WebSocketException, ValueError) as exc:
            log.info("the conversation socket of %s did not start: %s", view.served.session_id, exc)
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await socket.close()
            return
        try:
            if view.upstream is not None:
                await _up(socket, view)
        finally:
            conversations.detach(view, socket)
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await socket.close()

    # The page's rpc calls, events and journal follows on one socket (#839). A browser socket
    # cannot set X-Hage-Token, so the token comes in its first message.
    @app.websocket("/api/page/ws")
    async def page_socket(socket: WebSocket) -> None:
        origins = {f"http://{h}" for h in hosts}
        if socket.headers.get("host") not in hosts or socket.headers.get("origin") not in origins:
            await socket.close(code=1008)
            return
        await socket.accept()
        link = PageLink(
            socket,
            token=token,
            forward=forward,
            events=event_lines,
            journal=journal_lines,
            stopping=stopping,
        )
        await link.run()

    # The session panel follows the journal (#193). The page holds the cursor; each line is a
    # journal entry, and the last says how the watch ended or why the daemon refused it.
    @app.get("/api/sessions/{session_id}/journal", dependencies=[Depends(authorized)])
    async def follow_journal(
        session_id: str, since: int = 0, lastTurn: bool = False
    ) -> StreamingResponse:
        params = {"sessionId": session_id, "since": since, "lastTurn": lastTurn}
        return StreamingResponse(_lines(journal_lines(params)), media_type="application/x-ndjson")

    async def journal_lines(params: dict[str, Any]) -> AsyncGenerator[dict[str, Any]]:
        try:
            client = await Client.connect(paths)
        except FileNotFoundError, ConnectionRefusedError:
            yield {"error": "daemon-unreachable", "message": "the daemon is not running"}
            return
        updates: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        watch = asyncio.create_task(
            client.call("session.watch", params, on_notification=lambda m, p: updates.put_nowait(p))
        )
        watch.add_done_callback(lambda _: updates.put_nowait(None))
        try:
            while (update := await next_or_stop(updates)) is not None:
                yield update
            if stopping.is_set():
                return
            try:
                end = {"end": watch.result()}
            except RemoteError as exc:
                end = {"error": "daemon-error", "code": exc.code, "message": str(exc)}
            except DaemonUnreachable as exc:
                end = {"error": "daemon-unreachable", "message": str(exc)}
            yield end
        finally:
            watch.cancel()
            await client.close()

    # What a Conversation tab shows while Toad loads (#562): read once, never followed, bounded
    # in bytes read (RECENT_BYTES) and shown (recent.MAX_TEXT), and dropped when the browser
    # leaves. Nothing is stored.
    @app.get("/api/sessions/{session_id}/recent", dependencies=[Depends(authorized)])
    async def recent_text(session_id: str, request: Request) -> Any:
        updates: list[dict[str, Any]] = []
        params = {
            "sessionId": session_id,
            "follow": False,
            "fold": True,
            "fromCompaction": True,
            "limit": RECENT_UPDATES,
            "maxBytes": RECENT_BYTES,
        }
        read = call_daemon(
            "session.watch",
            params,
            on_notification=lambda m, p: updates.append(p),
            timeout=RECENT_WAIT,
        )
        try:
            if not await unless_gone(request, read):
                return Response(status_code=499)
        except Refused as r:
            return r.response
        shown = recent(updates)
        return {
            "result": {
                "recent": shown,
                # A lexer guess can take 0.1 s.
                "fences": await asyncio.to_thread(fences, shown["text"]) if shown else [],
                "toad": toad_view.theme_colours(paths),
            }
        }

    # Extension events and core hints (`extensions.changed`): hints, not state.
    @app.get("/api/events", dependencies=[Depends(authorized)])
    async def follow_events() -> StreamingResponse:
        return StreamingResponse(_lines(event_lines()), media_type="application/x-ndjson")

    async def event_lines() -> AsyncGenerator[dict[str, Any]]:
        try:
            client = await Client.connect(paths)
        except FileNotFoundError, ConnectionRefusedError:
            yield {"error": "daemon-unreachable", "message": "the daemon is not running"}
            return
        events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        follow = asyncio.create_task(
            client.call("extensions.events", {}, on_notification=lambda m, p: events.put_nowait(p))
        )
        follow.add_done_callback(lambda _: events.put_nowait(None))
        try:
            while (event := await next_or_stop(events)) is not None:
                yield event
            if stopping.is_set():
                return
            yield {"error": "daemon-unreachable", "message": "the daemon went away"}
        finally:
            follow.cancel()
            await client.close()

    @app.get("/api/settings", dependencies=[Depends(authorized)])
    async def read_settings() -> Any:
        return {"result": settings.load(settings_file)}

    @app.put("/api/settings", dependencies=[Depends(authorized)])
    async def write_settings(changes: dict[str, Any] = Body()) -> Any:
        try:
            return {"result": settings.save(settings_file, changes)}
        except settings.BadSetting as exc:
            return JSONResponse({"error": "bad-setting", "message": str(exc)}, status_code=422)

    @app.get("/api/dismissed", dependencies=[Depends(authorized)])
    async def read_dismissed() -> Any:
        return {"result": settings.load_dismissed(settings_file)}

    @app.put("/api/dismissed", dependencies=[Depends(authorized)])
    async def write_dismissed(change: Any = Body()) -> Any:
        try:
            return {"result": settings.save_dismissed(settings_file, change)}
        except settings.BadSetting as exc:
            return JSONResponse({"error": "bad-setting", "message": str(exc)}, status_code=422)

    return app


async def _up(browser: WebSocket, view: View) -> None:
    """The browser's input to its view's Toad, until the browser leaves or the Toad ends. Toad's
    output comes from the view's own task (Conversations), to whichever browser has it."""
    upstream = view.upstream
    with contextlib.suppress(OSError, websockets.WebSocketException):
        while True:
            message = await browser.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("bytes") is not None:
                await upstream.send(message["bytes"])
            elif (text := message.get("text")) is not None:
                # A probe or a redraw resizes the app to view.size; a stale one leaves old rows.
                if size := resized_to(text):
                    view.size = size
                await upstream.send(text)


def resized_to(text: str) -> tuple[int, int] | None:
    if not text.startswith('["resize"'):
        return None
    with contextlib.suppress(ValueError, TypeError, KeyError, IndexError):
        size = json.loads(text)[1]
        return int(size["width"]), int(size["height"])
    return None


class StoppingServer(uvicorn.Server):
    async def shutdown(self, sockets: Any = None) -> None:
        self.config.app.state.stopping.set()
        await super().shutdown(sockets)


def build_server(paths: Paths, *, port: int) -> tuple[uvicorn.Server, str]:
    """A fresh token per run: nothing is typed, stored, or valid after exit."""
    app = create_app(paths, token=secrets.token_urlsafe(32), port=port)
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=STOP_GRACE
    )
    return StoppingServer(config), f"http://127.0.0.1:{port}"


def _folder(cwd: str) -> str:
    return os.path.basename(os.path.normpath(cwd)) or cwd


def _line(message: dict[str, Any]) -> str:
    return json.dumps(message) + "\n"


async def _lines(messages: AsyncGenerator[dict[str, Any]]) -> AsyncIterator[str]:
    try:
        async for message in messages:
            yield _line(message)
    finally:
        await messages.aclose()


def _no_terminal(message: str) -> JSONResponse:
    return JSONResponse({"error": "no-terminal", "message": message}, status_code=409)


async def unless_gone(request: Request, work: Awaitable[Any]) -> bool:
    """Run `work` until it ends or the browser closes the request; False when it closed."""
    task = asyncio.ensure_future(work)

    async def gone() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    watch = asyncio.ensure_future(gone())
    try:
        await asyncio.wait({task, watch}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        watch.cancel()
    if task.done():
        task.result()
        return True
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    return False


def _unreachable(message: str, kind: str = "daemon-unreachable") -> JSONResponse:
    return JSONResponse({"error": kind, "message": message}, status_code=503)


def _down(paths: Paths) -> JSONResponse:
    """The daemon is not running: `hage daemon stop` said so, or nothing has started it (#909)."""
    if paths.stopped_marker.exists():
        return _unreachable(STOPPED_TEXT, "daemon-stopped")
    return _unreachable("the daemon is not running")
