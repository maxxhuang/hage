#!/usr/bin/env python3
"""A stand-in for `codex app-server`: JSON-RPC 2.0, one message per line, over stdio
(docs/research/codex-app-server.md, measured on 0.164.0).

A turn's text picks what it does: `echo:<text>` (or `say:<text>`, which Toad never reads as a
shell command) replies `<text>` in two deltas; `clamp:<effort>` sends `thread/settings/updated`
with the effort codex runs instead of the one hage stated; `slow` runs
until it is interrupted (`slow:<n>` first sends n thoughts and messages); `ask` runs a command
that waits on an approval request (`ask:<command>` names the command); `patch` does the same for
a file change; `question` asks a codex question (`questions:<n>` asks n in one request);
`output:<n>` runs a command, with no approval, whose output is n lines and
`OUTPUT_END` (`callid:<id>` runs a 3-line one whose item id is `<id>`); `steps:<n>` writes n agent messages, each followed by such a command (60 lines); `run:<shell command>` runs it as a child, as codex's shell tool does, and replies
its output; `fail` ends the turn `failed`; `crash` ends the process; `skill:human:<name>`
and `skill:model:<path>` write a skill use into the rollout (the `$name` and `<skill>` records,
or a read of a `SKILL.md`); `fail:<code>:<message>` ends the turn `failed` with that message and
`codexErrorInfo`; `plan:<step>=<status>,...` writes an `update_plan` call
into it; `job:<id>:<command>` writes an `exec_command` past its `yield_time_ms` (a background
job that runs on after the turn) and `jobend:<id>:<code>` the poll that sees its exit. A
`turn/interrupt` while idle gets no reply, as codex's does. `FAKE_CODEX_END_ON_STEER` ends the
running turn as a `turn/steer` arrives, and refuses the steer before the turn's end is sent.
`FAKE_CODEX_STEER_MISMATCH` refuses every `turn/steer` with an id mismatch while the turn runs. Each
request is appended as one JSON line to `FAKE_CODEX_LOG`. As codex does, the first turn writes
the thread's rollout, below `FAKE_CODEX_HOME`; in a folder with `.git/HEAD`, it starts
with a `session_meta` that names the branch.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid

threads: dict[str, dict] = {}
active: dict[str, str] = {}
# request id -> (thread id, future of the answer)
open_requests: dict[int, tuple[str, asyncio.Future]] = {}
interrupted: dict[str, asyncio.Event] = {}
next_request = 0
out = sys.stdout


def send(message: dict) -> None:
    out.write(json.dumps(message) + "\n")
    out.flush()


def notify(method: str, params: dict) -> None:
    send({"method": method, "params": params})


def log(method: str, params: dict) -> None:
    if path := os.environ.get("FAKE_CODEX_LOG"):
        with open(path, "a") as fh:
            line = {
                "method": method,
                "params": params,
                "pid": os.getpid(),
                "hageSession": os.environ.get("HAGE_SESSION_ID"),
                "hageHome": os.environ.get("HAGE_HOME"),
            }
            fh.write(json.dumps(line) + "\n")


def write_rollout(thread_id: str, turn_id: str, params: dict) -> None:
    """With the turn's `turn_context`, as codex writes it at a turn's start."""
    if home := os.environ.get("FAKE_CODEX_HOME"):
        day = os.path.join(home, "sessions", "2026", "10", "31")
        os.makedirs(day, exist_ok=True)
        thread = threads.setdefault(thread_id, {})
        thread["model"] = params.get("model") or thread.get("model") or DEFAULT_MODEL
        thread["effort"] = params.get("effort") or thread.get("effort") or DEFAULT_EFFORT
        context = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
            "type": "turn_context",
            "payload": {"turn_id": turn_id, "model": thread["model"], "effort": thread["effort"]},
        }
        path = os.path.join(day, f"rollout-2026-10-31T10-00-00-{thread_id}.jsonl")
        head = session_meta(thread_id) if not os.path.exists(path) else None
        with open(path, "a") as fh:
            if head:
                fh.write(json.dumps(head) + "\n")
            fh.write(json.dumps(context) + "\n")


def session_meta(thread_id: str) -> dict | None:
    """As codex, a thread in a repository starts its rollout with the branch it is on."""
    cwd = (threads.get(thread_id) or {}).get("cwd") or ""
    try:
        with open(os.path.join(cwd, ".git", "HEAD")) as fh:
            ref = fh.read().strip()
    except OSError:
        return None
    branch = ref.removeprefix("ref: refs/heads/") if ref.startswith("ref: ") else None
    git = {"commit_hash": None if branch else ref, "branch": branch}
    payload = {"id": thread_id, "cwd": cwd, "git": git}
    return {"type": "session_meta", "payload": payload}


def write_plan(thread_id: str, turn_id: str, steps: str) -> None:
    home = os.environ.get("FAKE_CODEX_HOME")
    if not home:
        return
    path = os.path.join(
        home, "sessions", "2026", "10", "31", f"rollout-2026-10-31T10-00-00-{thread_id}.jsonl"
    )
    clock = time.time()
    now = (
        time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(clock)) + f".{int(clock * 1000) % 1000:03d}Z"
    )
    plan = [
        {"step": step, "status": status}
        for step, _, status in (part.partition("=") for part in steps.split(","))
    ]
    records = [
        {
            "timestamp": now,
            "type": "event_msg",
            "payload": {"type": "task_started", "turn_id": turn_id},
        },
        {
            "timestamp": now,
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "update_plan",
                "arguments": json.dumps({"plan": plan}),
                "call_id": f"plan-{turn_id}",
            },
        },
    ]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.writelines(json.dumps(r) + "\n" for r in records)


def write_job(thread_id: str, text: str) -> None:
    home = os.environ.get("FAKE_CODEX_HOME")
    if not home:
        return
    path = os.path.join(
        home, "sessions", "2026", "10", "31", f"rollout-2026-10-31T10-00-00-{thread_id}.jsonl"
    )
    verb, job, rest = text.split(":", 2)
    now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    if verb == "job":
        name, arguments = "exec_command", {"cmd": rest, "yield_time_ms": 1000}
        status = f"Process running with session ID {job}"
    else:
        name, arguments = "write_stdin", {"session_id": int(job), "chars": ""}
        status = f"Process exited with code {rest}"
    call_id = f"{verb}-{job}"
    records = [
        {
            "timestamp": now,
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": name,
                "call_id": call_id,
                "arguments": json.dumps(arguments),
            },
        },
        {
            "timestamp": now,
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": call_id,
                "output": f"Chunk ID: 1\nWall time: 1.0 seconds\n{status}\nOutput:\n",
            },
        },
    ]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.writelines(json.dumps(r) + "\n" for r in records)


def write_skill_use(thread_id: str, turn_id: str, kind: str, target: str) -> None:
    home = os.environ.get("FAKE_CODEX_HOME")
    if not home:
        return
    path = os.path.join(
        home, "sessions", "2026", "10", "31", f"rollout-2026-10-31T10-00-00-{thread_id}.jsonl"
    )

    def at() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())

    def user(text: str) -> dict:
        return {
            "timestamp": at(),
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
                "internal_chat_message_metadata_passthrough": {"turn_id": turn_id},
            },
        }

    records = [
        {
            "timestamp": at(),
            "type": "event_msg",
            "payload": {"type": "task_started", "turn_id": turn_id},
        }
    ]
    if kind == "human":
        records += [
            user(f"${target}"),
            user(
                f"<skill>\n<name>{target}</name>\n<path>/skills/{target}/SKILL.md</path>\n---\nBody"
            ),
        ]
    else:
        records.append(
            {
                "timestamp": at(),
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "turn_id": turn_id,
                    "item": {
                        "type": "CommandExecution",
                        "command": ["cat", target],
                        "parsed_cmd": [{"type": "read", "cmd": f"cat {target}", "path": target}],
                    },
                },
            }
        )
    with open(path, "a") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in records))


DEFAULT_MODEL, DEFAULT_EFFORT = "gpt-fake", "medium"


def thread(thread_id: str, params: dict, **more) -> dict:
    model = params.get("model") or (threads.get(thread_id) or {}).get("model") or DEFAULT_MODEL
    threads[thread_id] = {"cwd": params.get("cwd"), "model": model, **more}
    return {
        "model": model,
        "reasoningEffort": DEFAULT_EFFORT,
        "thread": {
            "id": thread_id,
            "cwd": params.get("cwd"),
            "path": "",
            "originator": "",
            "source": "vscode",
            "status": {"type": "idle"},
            **more,
        },
        "approvalPolicy": params.get("approvalPolicy"),
        "approvalsReviewer": params.get("approvalsReviewer"),
        "sandbox": {"type": params.get("sandbox")},
    }


async def server_request(thread_id: str, method: str, params: dict) -> dict | None:
    """None: the request was resolved without an answer (the turn was interrupted)."""
    global next_request
    request_id = next_request
    next_request += 1
    answer = asyncio.get_running_loop().create_future()
    open_requests[request_id] = (thread_id, answer)
    send({"id": request_id, "method": method, "params": params})
    result = await answer
    notify("serverRequest/resolved", {"threadId": thread_id, "requestId": request_id})
    return result


def item(event: str, thread_id: str, turn_id: str, body: dict) -> None:
    notify(f"item/{event}", {"threadId": thread_id, "turnId": turn_id, "item": body})


async def run_turn(thread_id: str, turn_id: str, text: str) -> None:
    stop = interrupted[turn_id] = asyncio.Event()
    notify("turn/started", {"threadId": thread_id, "turn": {"id": turn_id}})
    status, error = "completed", None
    try:
        if text.startswith(("echo:", "say:")):
            said = text.split(":", 1)[1]
            for part in (said[: len(said) // 2], said[len(said) // 2 :]):
                notify(
                    "item/agentMessage/delta",
                    {"threadId": thread_id, "turnId": turn_id, "itemId": "m1", "delta": part},
                )
        elif text.startswith("clamp:"):
            applied = text.removeprefix("clamp:")
            model = (threads.get(thread_id) or {}).get("model")
            notify(
                "thread/settings/updated",
                {
                    "threadId": thread_id,
                    "threadSettings": {"model": model, "reasoningEffort": applied},
                },
            )
        elif text.startswith("plan:"):
            write_plan(thread_id, turn_id, text.removeprefix("plan:"))
        elif text.startswith("run:"):
            proc = await asyncio.create_subprocess_shell(
                text[len("run:") :],
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            said = (await asyncio.wait_for(proc.communicate(), 30))[0].decode()
            notify(
                "item/agentMessage/delta",
                {"threadId": thread_id, "turnId": turn_id, "itemId": "m1", "delta": said},
            )
        elif text.startswith(("job:", "jobend:")):
            write_job(thread_id, text)
        elif text.startswith("skill:"):
            _, kind, target = text.split(":", 2)
            write_skill_use(thread_id, turn_id, kind, target)
        elif text == "slow" or text.startswith("slow:"):
            for n in range(int(text.partition(":")[2] or 0)):
                # A thought between messages keeps each its own update in a folded replay.
                for method in ("item/reasoning/summaryTextDelta", "item/agentMessage/delta"):
                    notify(
                        method,
                        {
                            "threadId": thread_id,
                            "turnId": turn_id,
                            "itemId": f"m{n}",
                            "delta": f"m{n} ",
                        },
                    )
            await stop.wait()
            status = "interrupted"
        elif text.startswith("steps:"):
            # One turn with n agent messages, each followed by a command with 60 output lines (#746).
            for n in range(int(text.partition(":")[2])):
                notify(
                    "item/agentMessage/delta",
                    {
                        "threadId": thread_id,
                        "turnId": turn_id,
                        "itemId": f"s{n}",
                        "delta": f"Step {n}: reading export {n}.\n",
                    },
                )
                body = {
                    "type": "commandExecution",
                    "id": f"exec-{turn_id}-{n}",
                    "command": f"seq {n + 1}",
                    "cwd": "/w",
                    "status": "inProgress",
                    "commandActions": [],
                    "aggregatedOutput": None,
                }
                item("started", thread_id, turn_id, body)
                output = "".join(f"row {n}.{k}\n" for k in range(1, 61)) + "OUTPUT_END"
                item(
                    "completed",
                    thread_id,
                    turn_id,
                    {**body, "status": "completed", "aggregatedOutput": output, "exitCode": 0},
                )
        elif text in ("ask", "patch") or text.startswith("ask:"):
            status = await gated(thread_id, turn_id, text, stop)
        elif text == "question" or text.startswith("questions:"):
            count = int(text.partition(":")[2] or 1)
            asked = asyncio.ensure_future(
                server_request(
                    thread_id,
                    "item/tool/requestUserInput",
                    {
                        "threadId": thread_id,
                        "turnId": turn_id,
                        "itemId": "q1",
                        "questions": [
                            {
                                "id": "colour" if n == 0 else f"colour{n + 1}",
                                "header": "Colour",
                                "question": "Which colour?" if n == 0 else f"Which colour {n + 1}?",
                                "isOther": True,
                                "isSecret": False,
                                "options": [
                                    {"label": "blue", "description": "the sky"},
                                    {"label": "red", "description": "a rose"},
                                ],
                            }
                            for n in range(count)
                        ],
                    },
                )
            )
            stopped = asyncio.ensure_future(stop.wait())
            await asyncio.wait({asked, stopped}, return_when=asyncio.FIRST_COMPLETED)
            if asked.done() and asked.result() is not None:
                said = json.dumps(asked.result())
                notify(
                    "item/agentMessage/delta",
                    {"threadId": thread_id, "turnId": turn_id, "itemId": "m1", "delta": said},
                )
            else:
                status = "interrupted"
                resolve_open(thread_id)
        elif text.startswith(("output:", "callid:")):
            verb, _, arg = text.partition(":")
            lines = int(arg) if verb == "output" else 3
            body = {
                "type": "commandExecution",
                "id": arg if verb == "callid" else f"exec-{turn_id}",
                "command": f"seq {lines}",
                "cwd": "/w",
                "status": "inProgress",
                "commandActions": [],
                "aggregatedOutput": None,
            }
            item("started", thread_id, turn_id, body)
            output = "".join(f"line {n}\n" for n in range(1, lines + 1)) + "OUTPUT_END"
            item(
                "completed",
                thread_id,
                turn_id,
                {**body, "status": "completed", "aggregatedOutput": output, "exitCode": 0},
            )
        elif text == "fail":
            status, error = "failed", {"message": "usage limit reached"}
        elif text.startswith("fail-http:"):
            _, http, message = text.split(":", 2)
            info = {"httpConnectionFailed": {"httpStatusCode": int(http)}}
            status, error = "failed", {"message": message, "codexErrorInfo": info}
        elif text.startswith("fail:"):
            _, code, message = text.split(":", 2)
            status, error = "failed", {"message": message, "codexErrorInfo": code}
        elif text == "crash":
            os._exit(3)
    finally:
        active.pop(thread_id, None)
        notify(
            "turn/completed",
            {"threadId": thread_id, "turn": {"id": turn_id, "status": status, "error": error}},
        )


async def gated(thread_id: str, turn_id: str, kind: str, stop: asyncio.Event) -> str:
    if kind.startswith("ask"):
        command = kind.partition(":")[2] or "touch x"
        body = {
            "type": "commandExecution",
            "id": "exec-1",
            "command": command,
            "cwd": "/w",
            "status": "inProgress",
            "commandActions": [],
            "aggregatedOutput": None,
        }
        method, params = (
            "item/commandExecution/requestApproval",
            {
                "kind": "command",
                "threadId": thread_id,
                "turnId": turn_id,
                "itemId": "exec-1",
                "command": command,
                "cwd": "/w",
                "reason": "May I touch x?",
                "availableDecisions": ["accept", "cancel"],
            },
        )
    else:
        body = {
            "type": "fileChange",
            "id": "patch-1",
            "status": "inProgress",
            "changes": [{"path": "/w/a.txt", "kind": {"type": "add"}, "diff": "+hi"}],
        }
        method, params = (
            "item/fileChange/requestApproval",
            {
                "threadId": thread_id,
                "turnId": turn_id,
                "itemId": "patch-1",
                "reason": None,
                "grantRoot": None,
            },
        )
    item("started", thread_id, turn_id, body)
    asked = asyncio.ensure_future(server_request(thread_id, method, params))
    stopped = asyncio.ensure_future(stop.wait())
    await asyncio.wait({asked, stopped}, return_when=asyncio.FIRST_COMPLETED)
    if not asked.done():
        resolve_open(thread_id)
        return "interrupted"
    decision = (asked.result() or {}).get("decision")
    done = {"accept": "completed", "decline": "declined", "cancel": "declined"}[decision]
    item(
        "completed",
        thread_id,
        turn_id,
        {
            **body,
            "status": done,
            "aggregatedOutput": "ok",
            "exitCode": 0 if done == "completed" else None,
        },
    )
    return "interrupted" if decision == "cancel" else "completed"


def resolve_open(thread_id: str) -> None:
    for request_id, (owner, answer) in list(open_requests.items()):
        if owner == thread_id and not answer.done():
            answer.set_result(None)
            open_requests.pop(request_id)


async def handle(message: dict) -> None:
    method, params, call_id = message.get("method"), message.get("params") or {}, message.get("id")
    if method is None:
        entry = open_requests.pop(call_id, None)
        if entry is not None and not entry[1].done():
            entry[1].set_result(message.get("result") or {})
        return
    log(method, params)
    if call_id is None:
        return
    if method == "initialize":
        send({"id": call_id, "result": {"userAgent": "fake", "codexHome": "/h"}})
    elif method == "thread/start":
        send({"id": call_id, "result": thread(str(uuid.uuid4()), params)})
    elif method == "thread/resume":
        if os.environ.get("FAKE_CODEX_NO_THREAD"):
            send({"id": call_id, "error": {"code": -32600, "message": "no rollout found"}})
            return
        send({"id": call_id, "result": thread(params["threadId"], params)})
    elif method == "thread/fork":
        send(
            {
                "id": call_id,
                "result": thread(str(uuid.uuid4()), params, forkedFromId=params["threadId"]),
            }
        )
    elif method == "turn/start":
        thread_id = params["threadId"]
        if thread_id in active:
            send({"id": call_id, "result": {"turn": {"id": active[thread_id]}}})
            return
        turn_id = str(uuid.uuid4())
        active[thread_id] = turn_id
        write_rollout(thread_id, turn_id, params)
        if exit_after := os.environ.get("FAKE_CODEX_EXIT_AFTER_TURN_START"):
            asyncio.get_running_loop().call_later(float(exit_after), os._exit, 3)
        if not os.environ.get("FAKE_CODEX_HOLD_TURN_START"):
            send({"id": call_id, "result": {"turn": {"id": turn_id, "status": "inProgress"}}})
        text = params["input"][0]["text"]
        asyncio.ensure_future(run_turn(thread_id, turn_id, text))
    elif method == "turn/steer":
        running = active.get(params["threadId"])
        if running is None:
            send({"id": call_id, "error": {"code": -32600, "message": "no active turn to steer"}})
        elif running != params["expectedTurnId"] or os.environ.get("FAKE_CODEX_STEER_MISMATCH"):
            # The turn keeps running: codex refuses the steer, not the turn.
            message = f"expected active turn id `{params['expectedTurnId']}` but found `{running}`"
            send({"id": call_id, "error": {"code": -32600, "message": message}})
        elif os.environ.get("FAKE_CODEX_END_ON_STEER"):
            # The turn ends while the steer is in flight: the refusal comes before its end.
            del active[params["threadId"]]
            send({"id": call_id, "error": {"code": -32600, "message": "no active turn to steer"}})
            interrupted[running].set()
        else:
            send({"id": call_id, "result": {"turnId": running}})
    elif method == "turn/interrupt":
        running = active.get(params["threadId"])
        if running is None or running != params.get("turnId"):
            return
        send({"id": call_id, "result": {}})
        interrupted[running].set()
    elif method == "skills/list":
        send(
            {
                "id": call_id,
                "result": {
                    "data": [
                        {
                            "cwd": (params.get("cwds") or [""])[0],
                            "skills": [
                                {
                                    "name": "review",
                                    "description": "Review a change",
                                    "scope": "user",
                                    "path": "/u/review/SKILL.md",
                                    "enabled": True,
                                },
                                {
                                    "name": "off",
                                    "description": "Off",
                                    "scope": "user",
                                    "path": "/u/off/SKILL.md",
                                    "enabled": False,
                                },
                            ],
                        }
                    ]
                },
            }
        )
    elif method == "model/list":
        if os.environ.get("FAKE_CODEX_NO_MODELS"):
            send({"id": call_id, "error": {"code": -32600, "message": "not logged in"}})
            return
        first = params.get("cursor") is None
        send(
            {
                "id": call_id,
                "result": {
                    "data": MODELS[:1] if first else MODELS[1:],
                    "nextCursor": "page-2" if first else None,
                },
            }
        )
    else:
        send({"id": call_id, "error": {"code": -32601, "message": f"unknown method {method}"}})


def model(slug: str, name: str, efforts: list[str], default_effort: str, **more) -> dict:
    return {
        "id": slug,
        "model": slug,
        "displayName": name,
        "description": "",
        "hidden": False,
        "isDefault": False,
        "supportedReasoningEfforts": [{"reasoningEffort": e, "description": ""} for e in efforts],
        "defaultReasoningEffort": default_effort,
        **more,
    }


# `model/list` as codex 0.169.0 answers it, in two pages.
MODELS = [
    model("gpt-6.1-sol", "GPT-6.1 Sol", ["low", "medium", "high"], "low", isDefault=True),
    model("gpt-6-luna", "GPT-6 Luna", ["medium", "xhigh"], "medium"),
    model("gpt-plain", "GPT Plain", [], "medium"),
]


async def main() -> None:
    reader = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    while line := await reader.readline():
        asyncio.ensure_future(handle(json.loads(line)))
    await asyncio.sleep(0.05 + float(os.environ.get("FAKE_CODEX_EXIT_DELAY", 0)))


if __name__ == "__main__":
    asyncio.run(main())
