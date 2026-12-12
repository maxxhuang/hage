#!/usr/bin/env python3
"""Reconstruct, for each sampled turn, whether work was left uncommitted or unpushed at the turn end.

Method T (transcript): replay the session's own tool calls (main transcript and, for claude, its
subagent transcripts) up to the turn end: file edits, and git commit / push / merge / status runs.
Method R (reflog): for the session's cwd repo and branch at the turn end, compare the local branch
tip with the remote-tracking tip at that time, from the git reflogs that still exist. Read only.

    python3 -I gitstate.py SAMPLER.py TURNS.jsonl OUT.jsonl
"""
import datetime as dt
import glob
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys

NOTES = re.compile(r"(^|/)(KNOWLEDGE\.md|CLAUDE\.md|AGENTS\.md|CONTEXT\.md|CONTEXT-MAP\.md|NOTES\.md)$|/knowledge/|/\.scratch/")
EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
AGY_EDIT = {"write_file": ("Path", "TargetFile", "AbsolutePath"), "edit_file": ("Path", "TargetFile"),
            "write_to_file": ("TargetFile", "Path"), "replace_file_content": ("TargetFile", "Path")}
SPLIT = re.compile(r"&&|\|\||;|\n|\|")


def run(*cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def ts(s):
    if not s:
        return None
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


_top = {}


def toplevel(path):
    """The existing git work tree that holds path, or None."""
    d = os.path.normpath(path)
    d = d if os.path.isdir(d) else os.path.dirname(d)
    walked = []
    while d and d != "/" and os.path.isabs(d):
        if d in _top:
            found = _top[d]
            break
        walked.append(d)
        if os.path.exists(os.path.join(d, ".git")):
            found = d
            break
        parent = os.path.dirname(d)
        if parent == d:
            found = None
            break
        d = parent
    else:
        found = None
    for w in walked:
        _top[w] = found
    return found


class State:
    def __init__(self):
        self.roots = set()
        self.dirty = {}   # repo -> set of files edited since the last commit
        self.ahead = {}   # repo -> True after a commit or merge, False after a push
        self.seen = {}    # repo -> how the state was last known: 'edit', 'commit', 'push', 'status'

    def repo_of(self, path):
        path = os.path.normpath(path)
        best = max((r for r in self.roots if path == r or path.startswith(r + "/")), key=len, default=None)
        top = toplevel(path)
        if top and (best is None or len(top) >= len(best)):
            return top
        return best

    def add_root(self, d):
        if "$" in d or "`" in d:
            return None  # a shell variable the replay cannot resolve
        d = os.path.normpath(d)
        top = toplevel(d) if os.path.exists(d) else None
        self.roots.add(top or d)
        return top or d

    def edit(self, path):
        if NOTES.search(path):
            return
        repo = self.repo_of(path)
        if repo:
            self.dirty.setdefault(repo, set()).add(path)
            self.seen[repo] = "edit"

    def git(self, repo, sub, args, result, ok):
        out = (result or "")[:20000]
        if not ok or re.search(r"^fatal:|^error:", out, re.M):
            return
        if sub == "commit" and "--dry-run" not in args:
            if re.search(r"nothing to commit|no changes added to commit", out):
                return
            self.dirty[repo] = set()
            self.ahead[repo] = True
            self.seen[repo] = "commit"
        elif sub in ("merge", "cherry-pick", "revert", "am") and "--abort" not in args:
            if "Already up to date" in out:
                return
            self.ahead[repo] = True
            self.seen[repo] = "commit"
        elif sub == "push" and "--dry-run" not in args and "--delete" not in args:
            if re.search(r"\[rejected\]|failed to push", out):
                return
            self.ahead[repo] = False
            self.seen[repo] = "push"
        elif sub in ("stash",) and not re.search(r"\b(list|show|pop|apply)\b", args):
            self.dirty[repo] = set()
        elif sub == "reset" and "--hard" in args:
            self.dirty[repo] = set()
        elif sub == "status":
            self.status(repo, out)
        elif sub == "worktree" and re.search(r"\badd\b", args):
            m = re.search(r"\badd\s+(?:-[-\w]+\s+(?:\S+\s+)?)*([^\s-]\S*)", args)
            if m:
                self.add_root(m.group(1))

    def status(self, repo, out):
        porcelain = [l for l in out.splitlines() if re.match(r"^[ MADRCU?!]{2} \S", l)]
        tracked = [l for l in porcelain if not l.startswith("??") and not l.startswith("!!")]
        tracked = [l for l in tracked if not NOTES.search("/" + l[3:].split(" -> ")[-1])]
        long_form = [m.group(2).strip() for m in re.finditer(
            r"^\t(modified|new file|deleted|renamed|both modified|typechange):\s+(.+)$", out, re.M)]
        long_form = [f for f in long_form if not NOTES.search("/" + f.split(" -> ")[-1])]
        if "nothing to commit" in out:
            self.dirty[repo] = set()
        elif re.search(r"Changes not staged|Changes to be committed", out):
            self.dirty[repo] = {"<status>"} if long_form else set()
        elif porcelain:
            self.dirty[repo] = {"<status>"} if tracked else set()
        if re.search(r"Your branch is ahead|\[ahead \d+", out):
            self.ahead[repo] = True
        elif re.search(r"Your branch is up to date", out):
            self.ahead[repo] = False
        self.seen[repo] = "status"


def git_segments(command, cwd):
    """Yield (dir, sub, args) for each git call in a shell command, following `cd`."""
    d = cwd
    for seg in SPLIT.split(command):
        seg = seg.strip()
        m = re.match(r"cd\s+(\"[^\"]+\"|'[^']+'|\S+)", seg)
        if m:
            target = os.path.expanduser(m.group(1).strip("'\""))
            d = target if os.path.isabs(target) else os.path.normpath(os.path.join(d or "/", target))
            continue
        m = re.match(r"(?:\w+=\S+\s+)*git\s+(.*)", seg)
        if not m:
            continue
        rest = m.group(1)
        gd = d
        while True:
            mc = re.match(r"-C\s+(\"[^\"]+\"|'[^']+'|\S+)\s*(.*)", rest)
            if mc:
                target = os.path.expanduser(mc.group(1).strip("'\""))
                gd = target if os.path.isabs(target) else os.path.normpath(os.path.join(gd or "/", target))
                rest = mc.group(2)
                continue
            mc = re.match(r"(-c\s+\S+|--no-pager|--git-dir=\S+|--work-tree=\S+)\s*(.*)", rest)
            if mc:
                rest = mc.group(2)
                continue
            break
        parts = rest.split(None, 1)
        if parts:
            yield gd, parts[0], parts[1] if len(parts) > 1 else ""


def write_targets(command, cwd):
    for m in re.finditer(r"(?<![0-9&])>>?\s*([^\s;&|>]+)", command):
        p = m.group(1).strip("'\"")
        if p.startswith("/dev/") or p.startswith("&"):
            continue
        yield p if os.path.isabs(p) else os.path.join(cwd or "/", p)
    for m in re.finditer(r"\bsed\s+-i\S*\s+(?:''\s+)?(?:-e\s+)?('[^']*'|\"[^\"]*\"|\S+)\s+(\S+)", command):
        p = m.group(2).strip("'\"")
        yield p if os.path.isabs(p) else os.path.join(cwd or "/", p)


def text_of(content):
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if isinstance(b, dict):
            if b.get("type") == "text":
                out.append(b.get("text", ""))
            elif b.get("type") == "tool_result":
                out.append(text_of(b.get("content")))
    return "\n".join(out)


_recs = {}


def claude_records(path, end_ts):
    if path not in _recs:
        sid = os.path.basename(path)[:-6]
        files = [path] + sorted(glob.glob(os.path.join(os.path.dirname(path), sid, "subagents", "*.jsonl")))
        recs = []
        for f in files:
            for n, line in enumerate(open(f, errors="replace")):
                if '"tool_use"' not in line and '"tool_result"' not in line and '"cwd"' not in line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                t = ts(r.get("timestamp"))
                if t is None:
                    continue
                recs.append((t, f != path, n, r))
        recs.sort(key=lambda x: (x[0], x[1], x[2]))
        _recs.clear()
        _recs[path] = recs
    return [r for t, _, _, r in _recs[path] if t <= end_ts + 1]


def replay_claude(path, end_ts):
    st = State()
    recs = claude_records(path, end_ts)
    uses, last_cwd, branch = {}, None, None
    for r in recs:
        if r.get("cwd") and not r.get("isSidechain") and "subagents" not in str(r.get("agentId", "")):
            pass
        cwd = r.get("cwd") or last_cwd
        if r.get("type") == "assistant":
            if not r.get("isSidechain"):
                last_cwd, branch = r.get("cwd") or last_cwd, r.get("gitBranch") or branch
            for b in (r.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    uses[b["id"]] = (b.get("name"), b.get("input") or {}, cwd)
        elif r.get("type") == "user":
            c = (r.get("message") or {}).get("content")
            for b in c if isinstance(c, list) else []:
                if not (isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in uses):
                    continue
                name, inp, ucwd = uses.pop(b["tool_use_id"])
                ok = not b.get("is_error")
                result = text_of(b.get("content")) if not isinstance(b.get("content"), str) else b["content"]
                if name in EDIT_TOOLS and ok:
                    st.edit(inp.get(EDIT_TOOLS[name], ""))
                elif name == "Bash":
                    cmd = inp.get("command", "")
                    for d, sub, args in git_segments(cmd, ucwd):
                        repo = st.add_root(d) if d else None
                        if repo:
                            st.git(repo, sub, args, result, ok)
    if last_cwd:
        st.add_root(last_cwd)
    return st, last_cwd, branch


def replay_agy(path, end_ts):
    st = State()
    last_cwd = None
    pending = []
    for line in open(path, errors="replace"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        t = ts(r.get("created_at"))
        if t and t > end_ts + 1:
            break
        if r.get("type") == "PLANNER_RESPONSE":
            pending = list(r.get("tool_calls") or [])
            for c in pending:
                a = c.get("args") or {}
                if c.get("name") in AGY_EDIT:
                    p = next((a[k] for k in AGY_EDIT[c["name"]] if a.get(k)), None)
                    if p:
                        st.edit(p.replace("file://", ""))
        elif pending and r.get("source") != "USER_EXPLICIT":
            c = pending.pop(0)
            a = c.get("args") or {}
            if c.get("name") == "run_command":
                last_cwd = a.get("Cwd") or last_cwd
                ok = r.get("status") != "ERROR"
                for d, sub, args in git_segments(a.get("CommandLine", ""), a.get("Cwd")):
                    repo = st.add_root(d) if d else None
                    if repo:
                        st.git(repo, sub, args, str(r.get("content") or ""), ok)
    if last_cwd:
        st.add_root(last_cwd)
    return st, last_cwd, None


def notes_file(repo, path):
    """True when a file is not tracked by git now (a notes or scratch file, or new work never committed)."""
    if not os.path.isdir(repo) or path == "<status>":
        return False
    rel = os.path.relpath(path, repo)
    code, _ = run("git", "-C", repo, "ls-files", "--error-unmatch", "--", rel)
    return code != 0


def reflog_tip(repo, ref, t):
    code, out = run("git", "-C", repo, "reflog", "show", "--date=unix", "--format=%H %gd", ref, "--")
    if code != 0:
        return None, False
    for line in out.splitlines():
        m = re.match(r"(\w+) \S+@\{(\d+)\}", line)
        if m and int(m.group(2)) <= t:
            return m.group(1), True
    return None, True


def reflog_state(repo, branch, t):
    if not repo or not branch or not os.path.isdir(repo) or branch == "HEAD":
        return "unknown"
    local, has = reflog_tip(repo, f"refs/heads/{branch}", t)
    if not has:
        return "unknown"  # branch gone or no reflog
    if local is None:
        return "unknown"
    remote, rhas = reflog_tip(repo, f"refs/remotes/origin/{branch}", t)
    if remote is None:
        return "no-remote"
    code, _ = run("git", "-C", repo, "merge-base", "--is-ancestor", local, remote)
    return "pushed" if code == 0 else "ahead"


def main():
    spec = importlib.util.spec_from_file_location("tes", sys.argv[1])
    tes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tes)
    turns = [json.loads(l) for l in open(sys.argv[2])]
    out = open(sys.argv[3], "w")
    for i, t in enumerate(turns):
        end = ts(t.get("end"))
        if t["agent"] == "agy" and end is None:
            rows = [json.loads(l) for l in open(t["path"], errors="replace") if l.strip()]
            starts = [k for k, r in enumerate(rows) if r.get("type") == "USER_INPUT" and r.get("source") == "USER_EXPLICIT"]
            n = t["turn"]
            stop = starts[n + 1] if n + 1 < len(starts) else len(rows)
            stamps = [ts(r.get("created_at")) for r in rows[:stop] if r.get("created_at")]
            end = max(s for s in stamps if s) if stamps else None
        if end is None:
            out.write(json.dumps(dict(idx=i, error="no end time")) + "\n")
            continue
        st, cwd, branch = (replay_claude if t["agent"] == "claude" else replay_agy)(t["path"], end)
        untracked = {r: sorted(p for p in fs if notes_file(r, p)) for r, fs in st.dirty.items()}
        dirty = {r: sorted(set(fs) - set(untracked[r])) for r, fs in st.dirty.items()}
        dirty = {r: fs for r, fs in dirty.items() if fs}
        untracked = {r: fs for r, fs in untracked.items() if fs}
        ahead = sorted(r for r, a in st.ahead.items() if a)
        cwd_repo = st.repo_of(cwd) if cwd else None
        out.write(json.dumps(dict(
            idx=i, agent=t["agent"], end=end, cwd=cwd, cwd_repo=cwd_repo, branch=branch,
            cwd_dirty=bool(cwd_repo and cwd_repo in dirty), cwd_ahead=bool(cwd_repo and cwd_repo in ahead),
            any_dirty=sorted(dirty), any_ahead=ahead,
            dirty_files={r: fs[:5] for r, fs in dirty.items()},
            untracked_only=sorted(set(untracked) - set(dirty)),
            cwd_untracked=bool(cwd_repo and cwd_repo in untracked),
            seen={r: st.seen.get(r) for r in set(dirty) | set(ahead)},
            reflog=reflog_state(cwd_repo, branch, end) if t["agent"] == "claude" else "n/a",
        )) + "\n")
        out.flush()
        print(i, flush=True, file=sys.stderr)
    out.close()


if __name__ == "__main__":
    main()
