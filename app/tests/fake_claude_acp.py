#!/usr/bin/env python3
"""A stand-in for `claude-agent-acp` 0.89.1 to 0.106.0 at a resume (#547): ACP over stdio,
one JSON-RPC message per line.

As the real one, it reads claude's stream only from the first `session/prompt`: a `/loop` run
that fires after `session/load` or `session/resume` is held back until a prompt comes. A run is
a `usage_update` with no cost, the text `PING`, and a `usage_update` with a cost and no origin.
`/context` is answered with no model turn: its `## Context Usage` text twice, then the reply (as
measured with claude-agent-acp 0.89.1 and no held run). Prompts are queued and answered in order.
The prompt `background subagent` is answered, and 0.3 s after its end a subagent's `tool_call`
comes (`_meta.claudeCode.parentToolUseId`), as from a background subagent; `background tool`
sends a main-stream one, as a hand-back. The prompt `idle compaction` is answered, and 0.3 s
after its end comes the adapter's own idle `/compact`, as claude-agent-acp 0.120.1 streams it
(#1289): no `usage_update` with a cost. `failed idle compaction` sends that `/compact` with the
failed report the real one sends when the API refuses the summary (#1295): no trigger, nothing
after it. `background compaction` is answered, and 0.3 s after its end claude's own run
starts: its automatic compaction fails (the bare error, no `/compact` prefix) and a tool call
follows, with no run end. `failed own run` sends 0.3 s after its end a run of claude's own that
fails with no model reply. The prompt `helper` (only under the `verify` skill's own HOME, with `--cwd "$HV_ROOT/work"`) ends its turn
after it writes a background `Agent` call and its subagent under `~/.claude/projects/-work/`,
then sends one subagent step every 3 s until `~/helper-release` exists; then its task
notification, and a 90 s hand-back turn, or none while `~/helper-quiet` exists.

Options:
  --log=PATH      append each message it reads to PATH, one JSON line each
  --context=HOW   how the first `/context` goes: `answer` (default), `split` (its text in two
                  chunks of one message), `late` (the reply first, then 0.5 s later the text and
                  a `usage_update` whose `_claude/origin` is human, as when a held run settles the
                  request), `fail` (an error, no answer), `never` (no reply at all)
  --ask           the run asks for permission first (a callback, not the stream), and says
                  `AFTER ASK` after the answer
  --models        each session reply has `configOptions` as claude-agent-acp's: a `model`
                  option, and an effort option for a model with efforts. A
                  `session/set_config_option` reply has them too, and the prompt `/model X`
                  sends a `config_option_update`
  --effort-id=ID  the effort option's id (default `effort`; omp `thinking`, pi `thought_level`)
  --env-log=PATH  write its `HAGE_SESSION_ID` and `HAGE_HOME`, as JSON, to PATH at start
  --steer-refused  answer a steer into a running turn `refused`, not `injected`
  --steering      offer `_session/steering`. The prompt `hold` sends its run's end (the
                  `usage_update` with a cost) and is never answered, as claude-agent-acp 0.89.1
                  holds a prompt while a background subagent runs (#923). A steer into it is
                  answered first; then come the cost of the cycle the steer cut off and the
                  steered cycle: `steered <text>`, then a `usage_update` with a cost.
                  `hold quiet` sends no steered cycle, `hold subagent` sends a subagent's
                  `tool_call` after the run's end (`_meta.claudeCode.parentToolUseId`),
                  `hold tool` a main-stream one. `hold compaction` sends a failed compaction
                  and no run end, as a run that goes on after its automatic compaction failed
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import sys

out = sys.stdout
reading = False
held: list[dict] = []
options = dict(a.removeprefix("--").partition("=")[::2] for a in sys.argv[1:])
first_context = options.get("context") or "answer"
if options.get("env-log"):
    with open(options["env-log"], "w") as fh:
        json.dump({k: os.environ.get(k) for k in ("HAGE_SESSION_ID", "HAGE_HOME")}, fh)
replies: dict[int, asyncio.Future] = {}
holding: dict[str, str] = {}
# Model id -> (name, efforts); the first is current at `session/new`.
MODELS = {
    "default": ("Default (Opus)", ("low", "medium", "high")),
    "opus": ("Opus", ("low", "medium", "high", "max")),
    "haiku": ("Haiku", ()),
}
chosen = {"model": "default", "effort": "medium"}
effort_id = options.get("effort-id") or "effort"


def send(message: dict) -> None:
    out.write(json.dumps(message) + "\n")
    out.flush()


def update(session_id: str, body: dict) -> None:
    message = {"method": "session/update", "params": {"sessionId": session_id, "update": body}}
    if reading:
        send(message)
    else:
        held.append(message)


def text(session_id: str, words: str, message_id: str | None = None) -> None:
    body = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": words}}
    if message_id:
        body["messageId"] = message_id
    update(session_id, body)


def usage(session_id: str, cost: float | None, origin: str | None = None) -> None:
    body: dict = {"sessionUpdate": "usage_update", "used": 100, "size": 1000}
    if cost is not None:
        body["cost"] = {"amount": cost, "currency": "USD"}
    if origin:
        body["_meta"] = {"_claude/origin": {"kind": origin}}
    update(session_id, body)


def tool_call(session_id: str, parent: str | None) -> None:
    claude: dict = {"toolName": "Read"}
    if parent:
        claude["parentToolUseId"] = parent
    body = {
        "sessionUpdate": "tool_call",
        "toolCallId": "t-after",
        "title": "Read a file",
        "status": "pending",
        "_meta": {"claudeCode": claude},
    }
    update(session_id, body)


TOKEN_COUNTS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
# The `emitRawSDKMessages` filters of the last session start.
raw_messages: list[dict] = []

COMPACT = {"toolCallId": "t-compact", "_meta": {"claudeCode": {"toolName": "compact"}}}
# The idle `/compact` reports its failure through the command; an automatic compaction does not.
AUTOMATIC_ERROR = "API Error: 400 fake compaction failure"
COMPACT_ERROR = f"Error during compaction: {AUTOMATIC_ERROR}"


def compaction_start(session_id: str) -> None:
    update(
        session_id,
        {
            "sessionUpdate": "tool_call",
            "title": "Compact conversation",
            "kind": "think",
            "status": "in_progress",
            **COMPACT,
        },
    )


def compaction_failed(session_id: str, error: str = COMPACT_ERROR) -> None:
    compaction_start(session_id)
    update(
        session_id,
        {
            "sessionUpdate": "tool_call_update",
            "status": "failed",
            "content": [
                {
                    "type": "content",
                    "content": {"type": "text", "text": f"Compaction failed: {error}"},
                }
            ],
            "rawOutput": {"error": error},
            **COMPACT,
        },
    )


def failed_own_run(session_id: str) -> None:
    """A run claude starts itself, whose automatic compaction fails: the run goes on (#1301)."""
    compaction_failed(session_id, AUTOMATIC_ERROR)
    tool_call(session_id, None)


def no_reply_run(session_id: str) -> None:
    """A run claude starts itself that fails before any model reply, after a prompt that failed
    the same way: no `usage_update`, only the SDK `result`, to a client that asked for it."""
    error = "API Error: 400 fake run failure"
    text(session_id, error)
    if {"type": "result"} not in raw_messages:
        return
    result = {
        "type": "result",
        "is_error": True,
        "num_turns": 1,
        "result": error,
        "usage": dict.fromkeys(TOKEN_COUNTS, 0),
    }
    send({"method": "_claude/sdkMessage", "params": {"sessionId": session_id, "message": result}})


def idle_compaction(session_id: str) -> None:
    compaction_start(session_id)
    usage(session_id, None)
    update(session_id, {"sessionUpdate": "tool_call_update", "status": "completed", **COMPACT})
    update(
        session_id,
        {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": "Conversation compacted."},
            "_meta": {"claudeCode": {"kind": "informational", "level": "notice"}},
        },
    )
    raw = {"trigger": "idle", "preTokens": 900, "postTokens": 100, "durationMs": 30}
    update(session_id, {"sessionUpdate": "tool_call_update", "rawOutput": raw, **COMPACT})
    usage(session_id, None)
    update(session_id, {"sessionUpdate": "available_commands_update", "availableCommands": []})


def config_options() -> list[dict]:
    model = chosen["model"]
    made = [
        {
            "id": "model",
            "name": "Model",
            "category": "model",
            "type": "select",
            "currentValue": model,
            "options": [{"value": k, "name": name} for k, (name, _) in MODELS.items()],
        }
    ]
    efforts = MODELS[model][1]
    if efforts:
        made.append(
            {
                "id": effort_id,
                "name": "Effort",
                "category": "thought_level",
                "type": "select",
                "currentValue": chosen["effort"],
                "options": [{"value": e, "name": e} for e in efforts],
            }
        )
    return made


def with_options(result: dict) -> dict:
    return {**result, "configOptions": config_options()} if "models" in options else result


def choose(config_id: str, value: str) -> None:
    if config_id == "model":
        chosen["model"] = value
        efforts = MODELS[value][1]
        if efforts and chosen["effort"] not in efforts:
            chosen["effort"] = efforts[0]
    else:
        chosen["effort"] = value


def start_reading() -> None:
    global reading
    reading = True
    for message in held:
        send(message)
    held.clear()


async def ask(session_id: str) -> None:
    reply = asyncio.get_running_loop().create_future()
    replies[900] = reply
    send(
        {
            "id": 900,
            "method": "session/request_permission",
            "params": {
                "sessionId": session_id,
                "toolCall": {"toolCallId": "t1", "title": "Read a file"},
                "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}],
            },
        }
    )
    await reply


async def loop_run(session_id: str) -> None:
    await asyncio.sleep(0.3)
    if "ask" in options:
        await ask(session_id)
        text(session_id, "AFTER ASK")
    usage(session_id, None)
    text(session_id, "PING")
    usage(session_id, 0.01)


CONTEXT = "## Context Usage\n\n**Tokens:** 100 / 1k (10%)\n\n"


def context_answer(session_id: str, how: str) -> None:
    if how == "split":
        text(session_id, "## Context Usage\n\n", "m-context")
        text(session_id, "**Tokens:** 100 / 1k (10%)\n\n", "m-context")
    else:
        text(session_id, CONTEXT)
        text(session_id, CONTEXT)


async def late_answer(session_id: str) -> None:
    await asyncio.sleep(0.5)
    text(session_id, CONTEXT)
    usage(session_id, 0.0, origin="human")


def steered_cycle(session_id: str, said: str) -> None:
    usage(session_id, 0.01)
    if holding[session_id] != "hold quiet":
        text(session_id, f"steered {said}")
        usage(session_id, 0.01)


HELPER_TOOL = "toolu_helper"
HELPER_ID = "a0helper"
HELPER_STEPS = [
    "Read app/src/hage/daemon.py",
    "Grep _publish_unprompted",
    "Read app/tests/test_agent_messages.py",
    "Glob app/src/hage/web/static/*.js",
    "Read GLOSSARY.md",
]


def stamp_now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z")


def append(path: str, record: dict) -> None:
    with open(path, "a") as fh:
        fh.write(json.dumps(record) + "\n")


def helper_files(session_id: str) -> tuple[str, str]:
    folder = os.path.expanduser("~/.claude/projects/-work")
    os.makedirs(os.path.join(folder, session_id, "subagents"), exist_ok=True)
    own = os.path.join(folder, session_id, "subagents", f"agent-{HELPER_ID}")
    return os.path.join(folder, f"{session_id}.jsonl"), own


async def helper(session_id: str) -> None:
    main_file, own = helper_files(session_id)
    release = os.path.expanduser("~/helper-release")
    n = 0
    while not os.path.exists(release):
        await asyncio.sleep(3)
        title = HELPER_STEPS[n % len(HELPER_STEPS)]
        call, tool = f"toolu_step{n}", title.split()[0]
        meta = {"claudeCode": {"toolName": tool, "parentToolUseId": HELPER_TOOL}}
        step = {"toolCallId": call, "title": title, "_meta": meta}
        update(session_id, {"sessionUpdate": "tool_call", "status": "pending", **step})
        use = {"type": "tool_use", "id": call, "name": tool, "input": {"description": title}}
        append(
            f"{own}.jsonl",
            {"type": "assistant", "timestamp": stamp_now(), "message": {"content": [use]}},
        )
        await asyncio.sleep(0.5)
        update(session_id, {"sessionUpdate": "tool_call_update", "status": "completed", **step})
        n += 1
    os.remove(release)
    notice = (
        f"<task-notification><task-id>{HELPER_ID}</task-id><tool-use-id>{HELPER_TOOL}"
        "</tool-use-id><status>completed</status><summary>Helper done</summary></task-notification>"
    )
    append(
        main_file,
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "timestamp": stamp_now(),
            "content": notice,
        },
    )
    if os.path.exists(os.path.expanduser("~/helper-quiet")):
        return
    usage(session_id, None)
    text(session_id, f"The helper finished after {n} steps. I read its report now.")
    await asyncio.sleep(90)
    text(session_id, " Done: the survey is complete.")
    usage(session_id, 0.02)


def start_helper(session_id: str) -> None:
    main_file, own = helper_files(session_id)
    at = stamp_now()
    call = {
        "type": "tool_use",
        "id": HELPER_TOOL,
        "name": "Agent",
        "input": {"description": "Survey the repo", "run_in_background": True},
    }
    result = {"type": "tool_result", "tool_use_id": HELPER_TOOL, "content": "Async agent launched"}
    for record in (
        {"type": "user", "message": {"role": "user", "content": "helper"}},
        {"type": "assistant", "message": {"content": [call]}},
        {"type": "user", "toolUseResult": {"isAsync": True}, "message": {"content": [result]}},
    ):
        append(main_file, {**record, "timestamp": at})
    with open(f"{own}.meta.json", "w") as fh:
        json.dump(
            {
                "toolUseId": HELPER_TOOL,
                "agentType": "general-purpose",
                "description": "Survey the repo",
                "requestShape": "background",
            },
            fh,
        )
    append(
        f"{own}.jsonl",
        {
            "type": "user",
            "timestamp": at,
            "message": {"role": "user", "content": "Survey the repo"},
        },
    )
    asyncio.get_running_loop().create_task(helper(session_id))


async def handle(request: dict) -> dict | None:
    global first_context
    method, params = request.get("method"), request.get("params") or {}
    if method == "initialize":
        reply: dict = {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}
        if "steering" in options:
            reply["_meta"] = {"steering": {"supported": True}}
        return reply
    if method == "_session/steering":
        session_id = params["sessionId"]
        if session_id not in holding:
            return {"outcome": "idle"}
        if "steer-refused" in options:
            return {"outcome": "refused"}
        said = "".join(b.get("text", "") for b in params["prompt"])
        asyncio.get_running_loop().call_soon(steered_cycle, session_id, said)
        return {"outcome": "injected"}
    if method in ("session/new", "session/load", "session/resume", "session/fork"):
        claude = (params.get("_meta") or {}).get("claudeCode") or {}
        raw_messages[:] = claude.get("emitRawSDKMessages") or []
    if method == "session/new":
        return with_options({"sessionId": f"fake-{os.getpid()}"})
    if method == "session/fork":
        return {"sessionId": "fake-fork"}
    if method in ("session/load", "session/resume"):
        asyncio.get_running_loop().create_task(loop_run(params["sessionId"]))
        return with_options({})
    if method == "session/set_mode":
        return {}
    if method == "session/set_config_option":
        if "models" not in options:
            return {"configOptions": []}
        choose(params["configId"], params["value"])
        return with_options({})
    if method == "session/prompt":
        session_id = params["sessionId"]
        start_reading()
        words = "".join(b.get("text", "") for b in params.get("prompt") or [])
        if words.startswith("/model ") and "models" in options:
            choose("model", words.removeprefix("/model "))
            update(
                session_id,
                {"sessionUpdate": "config_option_update", "configOptions": config_options()},
            )
            return {"stopReason": "end_turn"}
        if words in ("hold", "hold quiet", "hold subagent", "hold tool"):
            text(session_id, "working")
            usage(session_id, 0.01)
            if words in ("hold subagent", "hold tool"):
                tool_call(session_id, "t-agent" if words == "hold subagent" else None)
            holding[session_id] = words
            await asyncio.get_running_loop().create_future()
        if words in ("background subagent", "background tool"):
            parent = "t-agent" if words == "background subagent" else None
            asyncio.get_running_loop().call_later(0.3, tool_call, session_id, parent)
        if words == "hold compaction":
            text(session_id, "working")
            compaction_failed(session_id, AUTOMATIC_ERROR)
            holding[session_id] = words
            await asyncio.get_running_loop().create_future()
        if words == "idle compaction":
            asyncio.get_running_loop().call_later(0.3, idle_compaction, session_id)
        if words == "failed idle compaction":
            asyncio.get_running_loop().call_later(0.3, compaction_failed, session_id)
        if words == "failed own run":
            asyncio.get_running_loop().call_later(0.3, no_reply_run, session_id)
        if words == "background compaction":
            asyncio.get_running_loop().call_later(0.3, failed_own_run, session_id)
        if words == "helper":
            start_helper(session_id)
            text(session_id, "Started a background helper. My turn ends now.")
            usage(session_id, 0.01)
            return {"stopReason": "end_turn"}
        if words != "/context":
            text(session_id, f"echo {words}")
            usage(session_id, 0.0, origin="human")
            return {"stopReason": "end_turn"}
        how, first_context = first_context, "answer"
        if how == "fail":
            raise RuntimeError("Internal error")
        if how == "never":
            await asyncio.get_running_loop().create_future()
        if how == "late":
            asyncio.get_running_loop().create_task(late_answer(session_id))
        else:
            context_answer(session_id, how)
        return {"stopReason": "end_turn"}
    return None


async def answer(request: dict) -> None:
    try:
        result = await handle(request)
    except RuntimeError as exc:
        send({"id": request["id"], "error": {"code": -32603, "message": str(exc)}})
        return
    if result is None:
        send({"id": request["id"], "error": {"code": -32601, "message": "not found"}})
    else:
        send({"id": request["id"], "result": result})


async def main() -> None:
    log = options.get("log")
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    queue: asyncio.Queue[dict] = asyncio.Queue()

    async def in_order() -> None:
        while True:
            await answer(await queue.get())

    worker = loop.create_task(in_order())
    while line := await reader.readline():
        message = json.loads(line)
        if log:
            with open(log, "a") as fh:
                fh.write(json.dumps(message) + "\n")
        if "method" not in message:
            reply = replies.pop(message.get("id"), None)
            if reply is not None:
                reply.set_result(message.get("result"))
        elif message["method"] == "_session/steering":
            loop.create_task(answer(message))
        elif "id" in message:
            await queue.put(message)
    worker.cancel()


asyncio.run(main())
