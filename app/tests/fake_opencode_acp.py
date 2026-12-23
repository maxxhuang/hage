#!/usr/bin/env python3
"""A stand-in for `opencode acp` 2.6.6 (#1013): ACP over stdio, one JSON-RPC message per line.

It has the facts hage's driven path depends on, as measured in `docs/research/opencode-acp.md`:
`ses_` ids, a refused second prompt (`-32603`), `_session/steering` (`injected` in a turn,
`promptRequired` when idle), a cancel that ends the held prompt `cancelled` and withdraws an open
ask with `$/cancel_request`, form elicitation, and the `fork`, `load` and `resume` calls. A
session lives in `--state` (a folder of JSON files), so a second process can load it.

Prompts, by their text:
  `hold`           runs until a cancel (`cancelled`) or a steer (`steered <text>`, then `end_turn`)
  `ask`            asks permission for a shell call; `once` runs it, `reject` ends the turn
  `question`       asks one form question; an accept answers it, a decline ends the turn
  `fail`           a `-32603` error with `data.errorName` `provider.free-limit`
  `tree`           starts a child and a grandchild (see `--tree`) and ends the turn
  anything else    echoed back as `echo <text>`

Options:
  --log=PATH         append each message it reads to PATH, one JSON line each, and a `fake` line
                     for each fact only it can see (`env`, `eof`)
  --state=DIR        where sessions are kept (default: a folder under the temp dir of this pid)
  --tree=PATH        write `acp|child|grandchild <pid>` lines to PATH when the process starts a
                     child that starts a grandchild; they outlive this process
  --no-steering      do not offer `_session/steering`
  --cancel-delay=S   answer a cancel after S seconds
  --ignore-cancel    never answer a cancel
  --hold-eof=S       after stdin ends, stay S seconds (a process that does not leave)
  --no-fork          answer `session/fork` with -32601
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import uuid

out = sys.stdout
options = dict(a.removeprefix("--").partition("=")[::2] for a in sys.argv[1:] if a.startswith("--"))
LOG = options.get("log")
STATE = options.get("state") or os.path.join(tempfile.gettempdir(), f"fake-opencode-{os.getpid()}")
MODELS = {"fake/scripted": ("Fake / Scripted", ("low", "high")), "fake/other": ("Fake / Other", ())}
ACTIVE = "Session already has an active ACP prompt"

current: dict[str, str] = {"model": "fake/scripted", "effort": "low", "mode": "build"}
replies: dict[int, asyncio.Future] = {}
turns: dict[str, asyncio.Future] = {}
open_asks: dict[str, int] = {}
steered: dict[str, list[str]] = {}
next_id = [9000]


def send(message: dict) -> None:
    out.write(json.dumps(message) + "\n")
    out.flush()


def log(entry: dict) -> None:
    if LOG:
        with open(LOG, "a") as fh:
            fh.write(json.dumps(entry) + "\n")


def update(session_id: str, body: dict) -> None:
    send({"method": "session/update", "params": {"sessionId": session_id, "update": body}})


def say(session_id: str, words: str) -> None:
    update(
        session_id,
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": words}},
    )


def config_options() -> list[dict]:
    efforts = MODELS[current["model"]][1]
    made = [
        {
            "id": "model",
            "name": "Model",
            "category": "model",
            "type": "select",
            "currentValue": current["model"],
            "options": [{"value": k, "name": name} for k, (name, _) in MODELS.items()],
        }
    ]
    if efforts:
        made.append(
            {
                "id": "effort",
                "name": "Effort",
                "category": "thought_level",
                "type": "select",
                "currentValue": current["effort"],
                "options": [{"value": e, "name": e} for e in efforts],
            }
        )
    made.append(
        {
            "id": "mode",
            "name": "Mode",
            "category": "mode",
            "type": "select",
            "currentValue": current["mode"],
            "options": [{"value": "build", "name": "build"}, {"value": "plan", "name": "plan"}],
        }
    )
    return made


def keep(session_id: str, data: dict) -> None:
    os.makedirs(STATE, exist_ok=True)
    with open(os.path.join(STATE, f"{session_id}.json"), "w") as fh:
        json.dump(data, fh)


def recall(session_id: str) -> dict | None:
    try:
        with open(os.path.join(STATE, f"{session_id}.json")) as fh:
            return json.load(fh)
    except OSError:
        return None


def started_session(cwd: str, history: list[str], fork_of: str | None = None) -> str:
    session_id = "ses_" + uuid.uuid4().hex[:24]
    keep(session_id, {"cwd": cwd, "history": history, "fork": fork_of})
    return session_id


def no_session(session_id: str) -> dict:
    return {"code": -32602, "message": f"Invalid params: session not found: {session_id}"}


def start_tree() -> None:
    path = options.get("tree")
    if not path:
        return
    child = subprocess.Popen([sys.executable, __file__, "--role=child", f"--tree={path}"])
    with open(path, "a") as fh:
        fh.write(f"acp {os.getpid()}\nchild {child.pid}\n")


def run_child() -> None:
    grandchild = subprocess.Popen(["sleep", "300"])
    with open(options["tree"], "a") as fh:
        fh.write(f"grandchild {grandchild.pid}\n")
    grandchild.wait()


async def ask_permission(session_id: str) -> str:
    next_id[0] += 1
    request = next_id[0]
    reply = asyncio.get_running_loop().create_future()
    replies[request] = reply
    open_asks[session_id] = request
    send(
        {
            "id": request,
            "method": "session/request_permission",
            "params": {
                "sessionId": session_id,
                "toolCall": {
                    "toolCallId": "call-shell",
                    "name": "shell",
                    "title": "touch ran.txt",
                    "kind": "execute",
                    "status": "pending",
                    "rawInput": {"command": "touch ran.txt"},
                },
                "options": [
                    {"optionId": "once", "kind": "allow_once", "name": "Allow once"},
                    {"optionId": "always", "kind": "allow_always", "name": "Always allow"},
                    {"optionId": "reject", "kind": "reject_once", "name": "Reject"},
                ],
            },
        }
    )
    try:
        chosen = ((await reply) or {}).get("outcome") or {}
    finally:
        open_asks.pop(session_id, None)
    return chosen.get("optionId") if chosen.get("outcome") == "selected" else "cancelled"


async def ask_question(session_id: str) -> str:
    next_id[0] += 1
    request = next_id[0]
    reply = asyncio.get_running_loop().create_future()
    replies[request] = reply
    send(
        {
            "id": request,
            "method": "elicitation/create",
            "params": {
                "sessionId": session_id,
                "toolCallId": "call-question",
                "mode": "form",
                "message": "Which colour?",
                "requestedSchema": {
                    "type": "object",
                    "properties": {
                        "q0": {
                            "type": "string",
                            "title": "Colour",
                            "description": "Which colour?",
                            "oneOf": [
                                {"const": "red", "title": "red"},
                                {"const": "blue", "title": "blue"},
                            ],
                        },
                        "q0_custom": {"type": "string", "title": "Or write your own"},
                    },
                },
            },
        }
    )
    answered = (await reply) or {}
    if answered.get("action") != "accept":
        return "cancelled"
    return json.dumps(answered.get("content"), sort_keys=True)


async def prompt(session_id: str, text: str) -> dict:
    if text == "hold":
        say(session_id, "working")
        how = await turns[session_id]
        if how == "cancelled":
            return {"stopReason": "cancelled"}
        for words in steered.pop(session_id, []):
            say(session_id, f"steered {words}")
        return {"stopReason": "end_turn"}
    if text == "ask":
        outcome = await ask_permission(session_id)
        if outcome == "once":
            say(session_id, "ran")
            return {"stopReason": "end_turn"}
        return {"stopReason": "cancelled"}
    if text == "question":
        answers = await ask_question(session_id)
        if answers == "cancelled":
            return {"stopReason": "cancelled"}
        say(session_id, f"answered {answers}")
        return {"stopReason": "end_turn"}
    if text == "tree":
        start_tree()
    say(session_id, f"echo {text}")
    return {"stopReason": "end_turn"}


async def run_prompt(request: dict) -> None:
    params = request["params"]
    session_id = params["sessionId"]
    text = "".join(b.get("text", "") for b in params.get("prompt") or [])
    if session_id in turns:
        send(
            {
                "id": request["id"],
                "error": {
                    "code": -32603,
                    "message": f"Internal error: {ACTIVE}: {session_id}",
                    "data": {"service": "session"},
                },
            }
        )
        return
    if text == "fail":
        send(
            {
                "id": request["id"],
                "error": {
                    "code": -32603,
                    "message": "Free usage limit reached. Connect a provider to keep going.",
                    "data": {"errorName": "provider.free-limit", "status": 429},
                },
            }
        )
        return
    turns[session_id] = asyncio.get_running_loop().create_future()
    standing = None
    try:
        files = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT") or "{}").get("instructions")
        standing = open(files[0]).read() if files else None
    except OSError, ValueError, IndexError:
        standing = "unreadable"
    log({"fake": "standing", "text": standing})
    try:
        result = await prompt(session_id, text)
    finally:
        turns.pop(session_id, None)
    if (found := recall(session_id)) is not None:
        keep(session_id, {**found, "history": [*found["history"], text]})
    send({"id": request["id"], "result": result})


async def cancel(session_id: str) -> None:
    if "ignore-cancel" in options:
        return
    await asyncio.sleep(float(options.get("cancel-delay") or 0))
    if session_id in open_asks:
        send({"method": "$/cancel_request", "params": {"requestId": open_asks[session_id]}})
    gate = turns.get(session_id)
    if gate is not None and not gate.done():
        gate.set_result("cancelled")
    for reply in list(replies.values()):
        if not reply.done():
            reply.set_result({"outcome": {"outcome": "cancelled"}, "action": "cancel"})


def steer(request: dict) -> dict:
    session_id = request["params"]["sessionId"]
    gate = turns.get(session_id)
    if gate is None or gate.done():
        return {"outcome": "promptRequired", "reason": "noRunningTurn"}
    said = "".join(b.get("text", "") for b in request["params"]["prompt"])
    steered.setdefault(session_id, []).append(said)
    gate.set_result("steered")
    return {"outcome": "injected"}


def handle(request: dict) -> dict | None:
    method, params = request.get("method"), request.get("params") or {}
    if method == "initialize":
        reply: dict = {
            "protocolVersion": 1,
            "agentCapabilities": {
                "loadSession": True,
                "sessionCapabilities": {"close": {}, "delete": {}, "fork": {}, "resume": {}},
            },
            "agentInfo": {"name": "OpenCode", "version": "2.6.6"},
        }
        if "no-steering" not in options:
            reply["_meta"] = {"steering": {"supported": True}}
        return reply
    if method == "session/new":
        return {
            "sessionId": started_session(params.get("cwd", ""), []),
            "configOptions": config_options(),
        }
    if method in ("session/load", "session/resume"):
        found = recall(params["sessionId"])
        if found is None:
            return {"error": no_session(params["sessionId"])}
        if method == "session/load":
            for words in found["history"]:
                update(
                    params["sessionId"],
                    {
                        "sessionUpdate": "user_message_chunk",
                        "content": {"type": "text", "text": words},
                    },
                )
        return {"configOptions": config_options()}
    if method == "session/fork":
        if "no-fork" in options:
            return {"error": {"code": -32601, "message": "not found"}}
        found = recall(params["sessionId"])
        if found is None:
            return {"error": no_session(params["sessionId"])}
        return {
            "sessionId": started_session(found["cwd"], found["history"], params["sessionId"]),
            "configOptions": config_options(),
        }
    if method == "session/set_mode":
        if params["modeId"] not in ("build", "plan"):
            return {"error": {"code": -32602, "message": "mode not found"}}
        current["mode"] = params["modeId"]
        return {}
    if method == "session/set_config_option":
        config_id, value = params["configId"], params["value"]
        if config_id == "model" and value not in MODELS:
            return {"error": {"code": -32602, "message": f"model not found: {value}"}}
        if config_id == "effort" and value not in MODELS[current["model"]][1]:
            return {"error": {"code": -32602, "message": f"effort not found: {value}"}}
        current[config_id] = value
        return {"configOptions": config_options()}
    if method == "session/close":
        return {}
    return None


async def answer(request: dict) -> None:
    result = handle(request)
    if result is None:
        send({"id": request["id"], "error": {"code": -32601, "message": "not found"}})
    elif "error" in result and len(result) == 1:
        send({"id": request["id"], "error": result["error"]})
    else:
        send({"id": request["id"], "result": result})


async def main() -> None:
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=1 << 24)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    log(
        {
            "fake": "env",
            "XDG_DATA_HOME": os.environ.get("XDG_DATA_HOME"),
            "XDG_CONFIG_HOME": os.environ.get("XDG_CONFIG_HOME"),
            "XDG_STATE_HOME": os.environ.get("XDG_STATE_HOME"),
            "XDG_CACHE_HOME": os.environ.get("XDG_CACHE_HOME"),
            "OPENCODE_CONFIG_CONTENT": os.environ.get("OPENCODE_CONFIG_CONTENT"),
            "opencode_variables": sorted(k for k in os.environ if k.startswith("OPENCODE_")),
            "HAGE_SESSION_ID": os.environ.get("HAGE_SESSION_ID"),
            "cwd": os.getcwd(),
        }
    )
    running: set[asyncio.Task] = set()

    def spawn(coro) -> None:
        task = loop.create_task(coro)
        running.add(task)
        task.add_done_callback(running.discard)

    while line := await reader.readline():
        message = json.loads(line)
        log(message)
        method = message.get("method")
        if method is None:
            reply = replies.pop(message.get("id"), None)
            if reply is not None and not reply.done():
                reply.set_result(message.get("result"))
        elif method == "session/cancel":
            spawn(cancel(message["params"]["sessionId"]))
        elif method == "session/prompt":
            spawn(run_prompt(message))
        elif method == "_session/steering" and "no-steering" not in options:
            send({"id": message["id"], "result": steer(message)})
        elif "id" in message:
            spawn(answer(message))
    log({"fake": "eof", "in_turn": bool(turns)})
    if "hold-eof" in options:
        await asyncio.sleep(float(options["hold-eof"]))


if options.get("role") == "child":
    run_child()
else:
    asyncio.run(main())
