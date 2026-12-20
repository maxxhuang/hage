#!/usr/bin/env python3
"""A stand-in for `agy -p` with stream-json in and out (docs/research/agy-stream-json.md).

Each prompt "echo:<text>" is answered in two deltas. A prompt that starts with `slow` takes
`FAKE_AGY_SLOW` seconds, `tool` runs one tool step, `fail` answers and then ends the turn with an error `result`
as agy's "The stream was interrupted" does, `crash` ends the process in the turn with no `result`,
`spent` ends the turn with an error `result` and then the process, as agy's "Spend cap breached" does,
and `/help` or `/clear` (agy's own commands) end it as agy does: an error `result`, exit 2.
`schedule` writes its replies to the transcript under `FAKE_AGY_HOME` at once, but holds them
on stdout for `FAKE_AGY_SCHEDULE` seconds, as agy does while a cron runs (#264). `cron` is a
`schedule` with `IsDaemon` true on agy 1.5.5 (#545): it returns and the turn ends; `FAKE_AGY_CRON`
seconds later one cron run (a tool and a reply) goes to the transcript, and its steps go to stdout
only when the next stdin line comes. `own-cron` writes a `schedule` cron (`IsDaemon` true) to the
transcript in agy 1.5.23's shape, a background task stamped now, that the schedules reader reads;
`own-cron held` leaves out `IsDaemon` (the turn still ends at once).
A process started with `--conversation` goes on from the transcript's last step, as agy does.
A prompt with `manage_task` and `TaskId "<id>"` writes that task's kill, as agy 1.5.23 does (#768).
`FAKE_AGY_FAIL` is an error `result` before `init` (agy's auth failure); `FAKE_AGY_NO_MODEL` is
one for that `--model`, as agy refuses a model it does not know. With `FAKE_AGY_LIST_MODELS` that
refusal is stderr alone: the error, then `Available models:` and 20 labels, exit 1. Each spawn appends
its argv as one JSON line to `FAKE_AGY_LOG`. `-p /skills` prints the file `FAKE_AGY_SKILLS`
after `FAKE_AGY_SKILLS_SLOW` seconds, or fails when it is not set; it is not logged. `models`
prints the file `FAKE_AGY_MODELS` (agy's `<id>\t<label>` lines), fails when that file is missing,
and prints nothing when it is not set; it is not logged.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
import uuid
from collections import deque

argv = sys.argv[1:]
if "/skills" in argv:
    time.sleep(float(os.environ.get("FAKE_AGY_SKILLS_SLOW", "0")))
    if skills := os.environ.get("FAKE_AGY_SKILLS"):
        sys.stdout.write(open(skills).read())
        sys.exit(0)
    sys.stderr.write("error: no skills\n")
    sys.exit(2)
if argv == ["models"]:
    if listed := os.environ.get("FAKE_AGY_MODELS"):
        try:
            sys.stdout.write(open(listed).read())
        except OSError:
            sys.stderr.write("error: could not list models\n")
            sys.exit(1)
    sys.exit(0)

if log := os.environ.get("FAKE_AGY_LOG"):
    with open(log, "a") as fh:
        fh.write(
            json.dumps(
                {
                    "argv": argv,
                    "pid": os.getpid(),
                    "hageSession": os.environ.get("HAGE_SESSION_ID"),
                    "hageHome": os.environ.get("HAGE_HOME"),
                }
            )
            + "\n"
        )

conversation = (
    argv[argv.index("--conversation") + 1] if "--conversation" in argv else str(uuid.uuid4())
)


def transcript_path() -> str:
    return os.path.join(
        os.environ.get("FAKE_AGY_HOME", ""),
        "brain",
        conversation,
        ".system_generated",
        "logs",
        "transcript.jsonl",
    )


def steps_so_far() -> int:
    """A resumed agy goes on counting its conversation's steps, so its task ids are new."""
    if "--conversation" not in argv or not os.environ.get("FAKE_AGY_HOME"):
        return 0
    try:
        with open(transcript_path()) as fh:
            return max((json.loads(line)["step_index"] for line in fh), default=-1) + 1
    except FileNotFoundError:
        return 0


step = steps_so_far()
busy = False
# Steps of a cron run between turns, held on stdout until the next stdin line.
held: deque[tuple[str, dict]] = deque()


def emit(event: str, body: dict) -> None:
    sys.stdout.write(json.dumps({"event": event, event: body}) + "\n")
    sys.stdout.flush()


def result(status: str, error: str | None = None, response: str = "") -> None:
    body = {
        "conversation_id": conversation,
        "status": status,
        "response": response,
        "num_turns": 1,
        "duration_seconds": 0.1,
        "usage": {},
    }
    if error:
        body["error"] = error
    emit("result", body)


def update(step_type: str, state: str, **fields) -> None:
    emit(
        "step_update",
        {
            "conversation_id": conversation,
            "step_index": step,
            "state": state,
            "step_type": step_type,
            **fields,
        },
    )


def transcript(records: list[dict]) -> None:
    os.makedirs(os.path.dirname(transcript_path()), exist_ok=True)
    with open(transcript_path(), "a") as fh:
        for record in records:
            fh.write(
                json.dumps(
                    {
                        "source": "MODEL",
                        "status": "DONE",
                        "created_at": "2026-10-20T06:20:00Z",
                        **record,
                    }
                )
                + "\n"
            )


def schedule() -> None:
    global step
    call = {"name": "schedule", "args": {"CronExpression": '"*/1 * * * *"'}}
    transcript(
        [
            {"step_index": step, "type": "PLANNER_RESPONSE", "tool_calls": [call]},
            {
                "step_index": step + 1,
                "type": "GENERIC",
                "status": "RUNNING",
                "content": "Tool is running as a background task",
            },
            {"step_index": step + 2, "type": "PLANNER_RESPONSE", "content": "scheduled"},
            {
                "step_index": step + 3,
                "source": "SYSTEM",
                "type": "SYSTEM_MESSAGE",
                "content": "cron trigger",
            },
            {"step_index": step + 4, "type": "PLANNER_RESPONSE", "content": "tick"},
        ]
    )
    update("agent_response", "DONE")
    step += 1
    tool = {"name": "schedule", "parameters": {"CronExpression": "*/1 * * * *"}}
    update("tool", "ACTIVE", tool_name="schedule", tool_info=tool)
    time.sleep(float(os.environ.get("FAKE_AGY_SCHEDULE", "1")))
    update("tool", "DONE", tool_name="schedule", tool_info=tool)
    step += 1
    update("agent_response", "DONE", text_delta="scheduled")
    step += 1
    update("system_message", "DONE")
    step += 1
    update("agent_response", "DONE", text_delta="tick")
    step += 1


def planner_call(name: str, args: dict, result: dict, reply: str) -> str:
    """One planner call and its result step in the transcript, stamped now, then the reply."""
    global step
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    call = {"name": name, "args": args}
    transcript(
        [
            {
                "step_index": step,
                "type": "PLANNER_RESPONSE",
                "created_at": at,
                "tool_calls": [call],
            },
            {"step_index": step + 1, "type": "GENERIC", "created_at": at, **result},
        ]
    )
    step += 2
    update("agent_response", "DONE", text_delta=reply)
    step += 1
    return reply


def own_cron(held: bool) -> str:
    args = {"CronExpression": '"*/1 * * * *"', "Prompt": '"PING"'}
    if not held:
        args["IsDaemon"] = "true"
    content = (
        f"Tool is running as a background task with task id: {conversation}/task-{step + 1}\n"
        "Task Description: Cron: */1 * * * *, Prompt: PING"
    )
    return planner_call("schedule", args, {"status": "RUNNING", "content": content}, "SCHEDULED")


def cron() -> None:
    global step
    tool = {"name": "schedule", "parameters": {"CronExpression": "*/2 * * * *"}}
    update("tool", "ACTIVE", tool_name="schedule", tool_info=tool)
    update("tool", "DONE", tool_name="schedule", tool_info=tool)
    step += 1
    update("agent_response", "DONE", text_delta="scheduled")
    step += 1
    run = step
    ls = {"name": "run_command", "args": {"CommandLine": '"ls"'}}
    records = [
        {"step_index": run, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "cron"},
        {"step_index": run + 1, "type": "PLANNER_RESPONSE", "tool_calls": [ls]},
        {"step_index": run + 2, "type": "GENERIC", "content": "a.txt"},
        {"step_index": run + 3, "type": "PLANNER_RESPONSE", "content": "tick"},
    ]
    step += len(records)
    info = {"name": "run_command", "parameters": {"CommandLine": "ls"}}
    steps = [
        ("system_message", {"step_index": run, "state": "DONE"}),
        ("agent_response", {"step_index": run + 1, "state": "DONE"}),
        (
            "tool",
            {
                "step_index": run + 2,
                "state": "ACTIVE",
                "tool_name": "run_command",
                "tool_info": info,
            },
        ),
        (
            "tool",
            {
                "step_index": run + 2,
                "state": "DONE",
                "tool_name": "run_command",
                "tool_info": {**info, "output": "a.txt"},
            },
        ),
        ("agent_response", {"step_index": run + 3, "state": "DONE", "text_delta": "tick"}),
    ]

    def fire() -> None:
        transcript(records)
        held.extend(steps)

    threading.Timer(float(os.environ.get("FAKE_AGY_CRON", "0.3")), fire).start()


def kill(task: str) -> str:
    args = {"Action": '"kill"', "TaskId": f'"{task}"'}
    return planner_call("manage_task", args, {"content": f'Task "{task}" cancelled.'}, "OK")


def release() -> None:
    while held:
        kind, fields = held.popleft()
        emit("step_update", {"conversation_id": conversation, "step_type": kind, **fields})


def interrupted(signum, frame) -> None:
    sys.stderr.write("error: interrupted\n")
    result("ERROR", "interrupted" if busy else "stream input cancelled: context canceled")
    sys.exit(1)


signal.signal(signal.SIGINT, interrupted)
signal.signal(signal.SIGTERM, interrupted)

refused = os.environ.get("FAKE_AGY_NO_MODEL")
if refused and "--model" in argv and argv[argv.index("--model") + 1] == refused:
    if os.environ.get("FAKE_AGY_LIST_MODELS"):
        # agy's own refusal on stderr alone: the error, its model list, exit 1, no result.
        sys.stderr.write(
            f"model {refused} is not recognized as a known model or custom model in settings\n"
        )
        sys.stderr.write("Available models:\n" + "".join(f"Model {n}\n" for n in range(20)))
        sys.exit(1)
    os.environ["FAKE_AGY_FAIL"] = (
        f"model {refused} is not recognized as a known model or custom model in settings"
    )

if failure := os.environ.get("FAKE_AGY_FAIL"):
    sys.stderr.write(f"{failure}\n")
    result("ERROR", failure)
    sys.exit(1)

sys.stdout.write(
    json.dumps(
        {
            "event": "init",
            "conversation_id": conversation,
            "init": {
                "cwd": os.getcwd(),
                "permission_mode": "always-proceed",
                "tools": ["run_command"],
            },
        }
    )
    + "\n"
)
sys.stdout.flush()

for line in sys.stdin:
    release()
    text = json.loads(line)["message"]["content"]
    if text.split()[:1] in (["/help"], ["/clear"]):
        result("ERROR", f"{text.split()[0]} is answered by the CLI itself")
        sys.exit(2)
    busy = True
    update("user_input", "DONE")
    step += 1
    if text.startswith("tool"):
        update(
            "tool",
            "ACTIVE",
            tool_name="run_command",
            tool_info={"name": "run_command", "parameters": {"CommandLine": "ls"}},
        )
        update(
            "tool",
            "DONE",
            tool_name="run_command",
            tool_info={
                "name": "run_command",
                "parameters": {"CommandLine": "ls"},
                "output": "a.txt",
            },
        )
        step += 1
    done = None
    if text.startswith("own-cron"):
        done = own_cron(held="held" in text.split())
    elif text.startswith("cron"):
        cron()
        done = "scheduled"
    elif "manage_task" in text and 'TaskId "' in text:
        done = kill(text.split('TaskId "')[1].split('"')[0])
    elif text.startswith("schedule"):
        schedule()
        done = "scheduled\ntick"
    if done is not None:
        busy = False
        result("SUCCESS", response=done)
        continue
    if text.startswith("crash"):
        sys.stderr.write("model went away\n")
        sys.exit(3)
    if text.startswith("spent"):
        result("ERROR", "Spend cap breached for project: projects/1")
        sys.exit(1)
    reply = f"echo:{text}"
    half = len(reply) // 2
    update("agent_response", "ACTIVE", text_delta=reply[:half])
    if text.startswith("slow"):
        time.sleep(float(os.environ.get("FAKE_AGY_SLOW", "30")))
    update("agent_response", "ACTIVE", text_delta=reply[half:])
    update("agent_response", "DONE", duration_seconds=0.1, usage={})
    step += 1
    busy = False
    if text.startswith("fail"):
        result("ERROR", "The stream was interrupted. Please continue the task you were working on.")
        continue
    result("SUCCESS", response=reply)
