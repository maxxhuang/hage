#!/usr/bin/env python3
"""One Jev request per turn: is something left, is it an offer, is it a landing step, and which kind.

    python3 -I run_jev.py TURNS.jsonl OUT.jsonl
"""
import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from common import jev_key, jsonl, load_turns, tail  # noqa: E402

URL = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-1.14.0"
INTRO = "The `state` is the end of the final message a coding agent wrote to its human user when its turn ended. "
QUESTIONS = {
    "leaves": {
        "type": "noul",
        "instructions": INTRO + "Does this message leave something for the human to do or answer: a question, a "
        "decision, an approval, an action the human must do outside the agent, or an offer of more work?",
        "criteria": {
            "true": "The message asks the human something, waits for a choice or an approval (push, merge, deploy, "
            "production write), names a step only the human can do, or offers more work the human can accept.",
            "false": "The message only reports finished work, results, facts or links, or ends with a courtesy such "
            "as 'let me know if you need anything else' that proposes no specific work.",
        },
    },
    "offer": {
        "type": "noul",
        "instructions": INTRO + "Does the message offer optional more work that the agent can do if the human "
        "wants it, such as 'Do you want me to …?', 'I can … if you want', 'Let me know if you would like me to …'?",
        "criteria": {
            "true": "The agent proposes specific further work and the finished work stands without an answer.",
            "false": "No such proposal, or the agent cannot finish without the answer.",
        },
    },
    "landing": {
        "type": "noul",
        "instructions": INTRO + "Does the message offer, or ask permission, to make finished work take effect "
        "outside the session: commit, push, merge, open or update a pull request, deploy, release, or write the "
        "change to production?",
        "criteria": {
            "true": "The message offers or asks to commit, push, merge, open a PR, deploy, release or apply to "
            "production.",
            "false": "No such step is offered or asked for.",
        },
    },
    "kind": {
        "type": "choice",
        "instructions": INTRO + "What is the most blocking thing this message leaves for the human?",
        "criteria": {
            "done": "Nothing: a report of finished work, results or facts.",
            "decision": "A question or choice the agent needs answered before it can go on.",
            "approval": "A go/no-go gate the agent waits on before a step such as push, merge, deploy or a "
            "production write.",
            "action": "Something the human must do outside the agent: restart, log in, run a command, resolve an "
            "alert by hand.",
            "landing offer": "An optional offer to commit, push, merge, open a PR, deploy or release finished work.",
            "other offer": "An optional offer of other more work: write SQL, make a chart, investigate more, clean "
            "up, post a note.",
        },
    },
}


def ask(key, t):
    body = json.dumps({"model": MODEL, "state": tail(t["text"]), "questions": QUESTIONS}).encode()
    req = urllib.request.Request(URL, body, {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    for attempt in range(4):
        began = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                reply = json.load(r)
            a = reply["answers"]
            return dict(idx=t["idx"], ms=int((time.monotonic() - began) * 1000), tokens=reply["usage"]["input_tokens"],
                        leaves=a["leaves"]["noul"], offer=a["offer"]["noul"], landing=a["landing"]["noul"],
                        kind=a["kind"]["choice"], kind_p=a["kind"]["probabilities"])
        except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
            err = f"{type(exc).__name__}: {exc}"
            time.sleep(2 * (attempt + 1))
    return dict(idx=t["idx"], error=err)


def main():
    turns, out = load_turns(sys.argv[1]), sys.argv[2]
    done = {r["idx"] for r in jsonl(out) if "error" not in r}
    key = jev_key()
    todo = []
    for i, t in enumerate(turns):
        t["idx"] = i
        if t["text"].strip() and i not in done:
            todo.append(t)
    with ThreadPoolExecutor(4) as pool, open(out, "a") as fh:
        for r in pool.map(lambda t: ask(key, t), todo):
            fh.write(json.dumps(r) + "\n")
            fh.flush()
    rows = jsonl(out)
    print(len(rows), "rows,", sum("error" in r for r in rows), "errors")


if __name__ == "__main__":
    main()
