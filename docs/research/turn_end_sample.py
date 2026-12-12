#!/usr/bin/env python3
"""Read-only sample of how agent turns end (ticket #252).

Reads claude, omp and agy transcripts, cuts them into human-started turns, and writes one JSON
line per turn: structural end signals, the last assistant text and a cheap-rule verdict.
It never writes to an agent directory.

    python3 -I turn_end_sample.py OUT.jsonl [--claude N] [--omp N] [--agy N]
    python3 -I turn_end_sample.py --score OUT.jsonl LABELS.tsv
"""
import argparse
import glob
import json
import os
import re
import sys
import time
from collections import Counter

HOME = os.path.expanduser("~")
TEST_DIR = re.compile(r"private-tmp|var-folders|hgat-|/private/tmp/|/var/folders/|/-tmp-")
# hage's own harness and probe prompts to agy.
AGY_PROBE = re.compile(r"run exactly|single word|Do exactly|Remember the (word|codeword)|Run the shell command|"
                       r"Count (slowly )?from|hage-prob|Use your (shell|file)|tool ONCE|tool exactly once|Reply with|"
                       r"codeword|^<USER_REQUEST>\s*/[\w:-]+\s*</USER_REQUEST>")
STILL_RUNNING_S = 600

# Cheap rule on the last assistant text.
TAIL = 700
ASK_PHRASES = re.compile(
    r"\b(should i|shall i|do you want|would you like|want me to|let me know|"
    r"which (one|option|do you)|pick (one|a)|choose|your call|your decision|"
    r"please (confirm|approve|review|decide)|confirm (that|before|whether)|"
    r"waiting (for|on) (you|your)|need(s)? your|before i (proceed|continue|push)|"
    r"ok(ay)? to (proceed|push|merge)|go ahead|approve|open questions?|options?:|"
    r"tell me (which|if|whether)|reply with)\b",
    re.I,
)
OPTION_LIST = re.compile(r"^\s*(\*\*)?(option\s+)?[A-D1-4][.)](\*\*)?\s", re.I | re.M)


def rule(text):
    """Return 'prose-wait' or 'done' from the last assistant text alone."""
    if not text:
        return "done"
    tail = text[-TAIL:]
    lines = [l.strip(" *_`>#") for l in tail.strip().splitlines() if l.strip()]
    last = lines[-1] if lines else ""
    if last.endswith("?") or ASK_PHRASES.search(tail):
        return "prose-wait"
    if OPTION_LIST.search(tail) and re.search(r"\?|\bor\b", tail):
        return "prose-wait"
    return "done"


# v2: tuned on the labelled sample after v1 was scored; check it on held-out turns.
GATE_PHRASES = re.compile(
    r"\b(tell me (when|if|which|whether)|give (me )?(your )?(answers?|approval|go-ahead)|"
    r"after your answer|waiting on|wait(s|ing)? for your (approval|answer|review)|say the word|"
    r"(when|once|if) you approve|your approval|i will push only|not pushed|did not push|"
    r"nothing is (committed or )?pushed|decide on|you can also answer|answer (q\d|now)|"
    r"which (one|option|way)|say which)\b",
    re.I,
)
RECOMMEND = re.compile(r"^\s*(➡|\*\*Recommend(ed|ation)\b|Recommend(ed|ation):)", re.M)
HUMAN_ACTION = re.compile(
    r"\b(restart (your |the )?(hage|daemon|web|session)|reload the (browser|tab)|you (must|need to|still need to)|"
    r"manually (resolve|acknowledge|approve)|must be (resolved|run) manually|someone must|"
    r"(re-?deploy|re-?trigger|rebuild) (the|it)|file (a|an) .{0,20}ticket|open an? .{0,30}ticket|"
    r"run the sql|resolve .{0,40}in pagerduty)\b",
    re.I,
)


def rule_v2(text):
    """'prose-wait', 'human-action' or 'done' from the last assistant text alone."""
    if not text:
        return "done"
    tail = re.sub(r"```.*?```", "", text[-TAIL:], flags=re.S)
    lines = [l.strip(" *_`>#") for l in tail.strip().splitlines() if l.strip()]
    last = lines[-1] if lines else ""
    if last.endswith("?") and len(text) > 80:
        return "prose-wait"
    if ASK_PHRASES.search(tail) or GATE_PHRASES.search(tail) or RECOMMEND.search(tail[-400:]):
        return "prose-wait"
    if HUMAN_ACTION.search(tail):
        return "human-action"
    return "done"


def recent(pattern, skip_test=True):
    files = [f for f in glob.glob(os.path.join(HOME, pattern)) if not (skip_test and TEST_DIR.search(f))]
    return sorted(files, key=os.path.getmtime, reverse=True)


def jsonl(path):
    with open(path, errors="replace") as fh:
        for line in fh:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


FAIL = re.compile(r"\b(\d+ failed|FAILED|Traceback|AssertionError|exit code [1-9]|error:)", re.I)


# ---------- claude ----------
CLAUDE_ASKS = {"AskUserQuestion", "ExitPlanMode"}
DENIED = "doesn't want to proceed"
BG_LAUNCH = re.compile(r"Async agent launched|running in background with ID")


def claude_is_human(r, prev):
    if r.get("type") != "user" or r.get("isMeta") or r.get("isCompactSummary") or r.get("isSidechain"):
        return False
    t = text_of((r.get("message") or {}).get("content"))
    if not t or t.startswith("[Request interrupted"):
        return False
    origin = (r.get("origin") or {}).get("kind")
    if origin == "human":
        return True
    if origin is None and t.startswith("<command-message>"):
        return not (prev and prev.get("subtype") == "scheduled_task_fire")
    return origin is None and r.get("promptSource") == "sdk" and r.get("entrypoint") != "sdk-cli"


def claude_turns(path):
    recs = list(jsonl(path))
    if any(r.get("entrypoint") == "sdk-cli" for r in recs[:20]):
        return []
    starts, prev = [], None
    for i, r in enumerate(recs):
        if claude_is_human(r, prev):
            starts.append(i)
        prev = r
    out = []
    for n, s in enumerate(starts):
        e = starts[n + 1] if n + 1 < len(starts) else len(recs)
        out.append(claude_turn(recs[s:e], path, n, last=(n + 1 == len(starts))))
    return out


def claude_turn(recs, path, n, last):
    uses, results, asks, denied, bg, notes, fails = {}, set(), 0, 0, 0, 0, 0
    last_asst, last_text, interrupted, api_error = None, "", False, False
    for r in recs:
        m = r.get("message") or {}
        if r.get("type") == "assistant":
            last_asst = r
            # Only the end state counts: an earlier error or interrupt the turn recovered from does not.
            api_error = bool(r.get("isApiErrorMessage") or r.get("error"))
            t = text_of(m.get("content"))
            if t.strip():
                last_text = t
                interrupted = False
            for b in m.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    uses[b["id"]] = b.get("name")
                    asks += b.get("name") in CLAUDE_ASKS
        elif r.get("type") == "user":
            t = text_of(m.get("content"))
            if t.startswith("[Request interrupted"):
                interrupted = True
            if (r.get("origin") or {}).get("kind") == "task-notification":
                notes += 1
            for b in m.get("content") if isinstance(m.get("content"), list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    results.add(b.get("tool_use_id"))
                    body = json.dumps(b.get("content"))
                    denied += DENIED in body
                    bg += bool(BG_LAUNCH.search(body))
                    fails += bool(FAIL.search(body))
    pending = [uses[k] for k in uses if k not in results]
    end = (last_asst or {}).get("timestamp") or recs[-1].get("timestamp")
    return dict(
        agent="claude", id=f"claude:{os.path.basename(path)[:8]}:{n}",
        project=os.path.basename(os.path.dirname(path)), end=end, open=last and is_live(path),
        stop=((last_asst or {}).get("message") or {}).get("stop_reason"), pending=pending,
        asks=asks, denied=denied, interrupted=interrupted, error=api_error,
        bg_started=bg, bg_notified=notes, failing_results=fails, text=last_text,
    )


# ---------- omp ----------
def omp_turns(path):
    recs = [r for r in jsonl(path) if r.get("type") in ("message", "custom_message", "custom")]
    starts, idle = [], True
    for i, r in enumerate(recs):
        m = r.get("message") or {}
        human = r.get("type") == "message" and m.get("role") == "user" and m.get("attribution") == "user" and not m.get("steering")
        skill = r.get("type") == "custom_message" and r.get("customType") == "skill-prompt" and idle
        if human or skill:
            starts.append(i)
            idle = False
        if m.get("role") == "assistant":
            idle = m.get("stopReason") in ("stop", "aborted", "error")
    out = []
    for n, s in enumerate(starts):
        e = starts[n + 1] if n + 1 < len(starts) else len(recs)
        out.append(omp_turn(recs[s:e], path, n, last=(n + 1 == len(starts))))
    return out


def omp_turn(recs, path, n, last):
    uses, results, asks, fails, bg, notes = {}, set(), 0, 0, 0, 0
    last_asst, last_text, exit_kind = None, "", None
    for r in recs:
        m = r.get("message") or {}
        if m.get("role") == "assistant":
            last_asst = m
            t = text_of(m.get("content"))
            if t.strip():
                last_text = t
            for b in m.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "toolCall":
                    uses[b.get("id")] = b.get("name")
                    asks += b.get("name") == "ask"
                    bg += bool((b.get("arguments") or {}).get("async") or (b.get("arguments") or {}).get("background"))
        elif m.get("role") == "toolResult":
            results.add(m.get("toolCallId"))
            fails += bool(FAIL.search(text_of(m.get("content"))))
        elif r.get("customType") == "async-result":
            notes += 1
        elif r.get("customType") == "session_exit":
            exit_kind = (r.get("data") or {}).get("kind")
    stop = (last_asst or {}).get("stopReason")
    return dict(
        agent="omp", id=f"omp:{os.path.basename(path)[-14:-6]}:{n}",
        project=os.path.basename(os.path.dirname(path)), open=last and is_live(path),
        stop=stop, pending=[uses[k] for k in uses if k not in results], asks=asks, denied=0,
        interrupted=stop == "aborted", error=stop == "error",
        error_message=(last_asst or {}).get("errorMessage"), exit=exit_kind,
        bg_started=bg, bg_notified=notes, failing_results=fails, text=last_text,
    )


# ---------- agy ----------
def agy_turns(path):
    recs = list(jsonl(path))
    head = json.dumps(recs[:3])
    if len(recs) < 4 or TEST_DIR.search(head) or AGY_PROBE.search(recs[0].get("content", "")[:400]):
        return []
    starts = [i for i, r in enumerate(recs) if r.get("type") == "USER_INPUT" and r.get("source") == "USER_EXPLICIT"]
    out = []
    for n, s in enumerate(starts):
        e = starts[n + 1] if n + 1 < len(starts) else len(recs)
        out.append(agy_turn(recs[s:e], path, n, last=(n + 1 == len(starts))))
    return out


def agy_turn(recs, path, n, last):
    asks, errors, last_plan, last_text, wakes, sched, fails = 0, 0, None, "", 0, 0, 0
    for r in recs:
        t = r.get("type")
        if t == "PLANNER_RESPONSE":
            last_plan = r
            if (r.get("content") or "").strip():
                last_text = r["content"]
            for c in r.get("tool_calls") or []:
                asks += c.get("name") == "ask_question"
                sched += c.get("name") == "schedule"
        elif t == "ERROR_MESSAGE" or r.get("status") == "ERROR":
            errors += 1
        elif t == "SYSTEM_MESSAGE":
            wakes += 1
        elif t == "GENERIC":
            fails += bool(FAIL.search(str(r.get("content") or "")[:4000]))
    pending = [c.get("name") for c in (last_plan or {}).get("tool_calls") or []]
    proj = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(path))))
    return dict(
        agent="agy", id=f"agy:{proj[:8]}:{n}", project=proj, open=last and is_live(path),
        stop=None, pending=pending, asks=asks, denied=0, interrupted=False,
        error=bool(errors) and not last_text, errors=errors, bg_started=sched, bg_notified=wakes,
        failing_results=fails, text=last_text,
    )


def is_live(path):
    return time.time() - os.path.getmtime(path) < STILL_RUNNING_S


def sample(turns_of, files, want, per_file, per_project=20):
    out, seen, texts = [], Counter(), set()
    for f in files:
        # A fork or a resume copies earlier turns into a new file.
        key = lambda t: t["text"][-300:] or t["id"]
        ts = [t for t in turns_of(f) if not t["open"] and key(t) not in texts][-per_file:]
        texts.update(key(t) for t in turns_of(f))
        if not ts:
            continue
        proj = ts[0]["project"]
        ts = ts[: max(0, per_project - seen[proj])]
        seen[proj] += len(ts)
        out += ts
        if len(out) >= want:
            break
    return out[:want]


def structural(t, text_rule=rule):
    if t["interrupted"]:
        return "interrupted"
    if t["error"]:
        return "error"
    if any(p in ("AskUserQuestion", "ExitPlanMode", "ask", "ask_question") for p in t["pending"]):
        return "structured-ask"
    if t["pending"]:
        return "pending-tool"
    return text_rule(t["text"])


AGY_GLOB = ".gemini/antigravity-cli/brain/*/.system_generated/logs/transcript_full.jsonl"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("labels", nargs="?")
    ap.add_argument("--score", action="store_true")
    ap.add_argument("--claude", type=int, default=150)
    ap.add_argument("--omp", type=int, default=60)
    ap.add_argument("--agy", type=int, default=60)
    ap.add_argument("--per-file", type=int, default=4)
    ap.add_argument("--skip-files", type=int, default=0, help="skip the N newest files per agent (held-out sample)")
    a = ap.parse_args()
    if a.score:
        return score(a.out, a.labels)
    turns = (
        sample(claude_turns, recent(".claude/projects/*/*.jsonl")[a.skip_files:], a.claude, a.per_file)
        + sample(omp_turns, recent(".omp/agent/sessions/*/*.jsonl")[a.skip_files:], a.omp, a.per_file)
        + sample(agy_turns, recent(AGY_GLOB)[a.skip_files:], a.agy, a.per_file)
    )
    with open(a.out, "w") as fh:
        for t in turns:
            t["rule"] = structural(t)
            t["rule_v2"] = structural(t, rule_v2)
            fh.write(json.dumps(t) + "\n")
    for agent in ("claude", "omp", "agy"):
        ts = [t for t in turns if t["agent"] == agent]
        print(agent, len(ts), "turns,", len({t["project"] for t in ts}), "projects", dict(Counter(t["rule"] for t in ts)))


NOTICE = {
    "unpushed or uncommitted work": re.compile(r"not (been )?(pushed|committed)|did not (push|commit)|haven't pushed|"
                                               r"local only|only local|uncommitted|push only when", re.I),
    "restart or reload needed": re.compile(r"\b(restart|reload)\b", re.I),
    "work still running elsewhere": re.compile(r"still running|is running in|actively running|in progress|"
                                               r"continue to run|keeps firing|will report .* when", re.I),
    "something failed or was blocked": re.compile(r"\b(failed|failure|blocked|could not|cannot|denied|rejected)\b", re.I),
}


def notice(turns):
    for agent in ("claude", "omp", "agy"):
        ts = [t for t in turns.values() if t["agent"] == agent]
        if not ts:
            continue
        tail = [t["text"][-TAIL:] for t in ts]
        print(f"\n{agent} notice signals over {len(ts)} turns:")
        for name, rx in NOTICE.items():
            print(f"  {name:34} {sum(bool(rx.search(x)) for x in tail)}")
        print(f"  {'background started > notified':34} {sum(t['bg_started'] > t['bg_notified'] for t in ts)}")
        print(f"  {'a tool result looked failed':34} {sum(t['failing_results'] > 0 for t in ts)}")
        print(f"  {'ended with no final text':34} {sum(not t['text'].strip() for t in ts)}")


def score(out, labels):
    """LABELS.tsv: id<TAB>label. Prints label counts and rule hits per label."""
    turns = {t["id"]: t for t in map(json.loads, open(out))}
    notice(turns)
    lab = dict(l.rstrip("\n").split("\t")[:2] for l in open(labels) if "\t" in l and not l.startswith("#"))
    for agent in ("claude", "omp", "agy"):
        ids = [i for i in lab if turns.get(i, {}).get("agent") == agent]
        print(f"\n{agent}: {len(ids)} labelled")
        for label, n in Counter(lab[i] for i in ids).most_common():
            v1 = Counter(structural(turns[i]) for i in ids if lab[i] == label)
            v2 = Counter(structural(turns[i], rule_v2) for i in ids if lab[i] == label)
            print(f"  {label:3} {n:4}  v1 {dict(v1)}  v2 {dict(v2)}")
        for name, fn in (("v1", rule), ("v2", rule_v2)):
            said = [i for i in ids if structural(turns[i], fn) == "prose-wait"]
            prose = [i for i in ids if lab[i] in ("B", "O")]
            tp = len(set(said) & set(prose))
            print(f"  {name}: prose-wait (B+O) recall {tp}/{len(prose)}, precision {tp}/{len(said)}; "
                  f"B recall {sum(lab[i] == 'B' for i in said)}/{sum(lab[i] == 'B' for i in ids)}")


if __name__ == "__main__":
    sys.exit(main())
