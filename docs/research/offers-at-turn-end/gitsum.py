#!/usr/bin/env python3
"""Summarise the reconstructed git state at turn end against the final text (#404).

    python3 -I gitsum.py DATA_DIR [--list]
"""
import json
import re
import sys
from collections import Counter

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from common import jsonl, load_labels, load_turns  # noqa: E402

D = sys.argv[1]
turns = load_turns(f"{D}/turns.jsonl")
lab = load_labels(f"{D}/labels.tsv")
gs = {r["idx"]: r for r in jsonl(f"{D}/gitstate.jsonl")}
SCORED = [i for i in range(len(turns)) if lab[i]["main"] not in ("I", "E", "X") and i in gs and "error" not in gs[i]]
MENTION = re.compile(
    r"not (yet )?(been )?(pushed|committed|merged)|(did not|didn't|have not|haven't|do not|will not) (yet )?"
    r"(push|commit|merge)|uncommitted|not committed|local only|only local|local commit|locally|"
    r"nothing is (committed|pushed|merged)|not on `?(main|origin)|push only|waits? for your approval|ahead of|"
    r"is not pushed|are not pushed|not in the commit|left .{0,30}(dirty|uncommitted)|still dirty|working tree", re.I)


def left(g, scope):
    if scope == "cwd":
        return g["cwd_dirty"] or g["cwd_ahead"], g["cwd_dirty"], g["cwd_ahead"]
    return bool(g["any_dirty"] or g["any_ahead"]), bool(g["any_dirty"]), bool(g["any_ahead"])


def mentions(i):
    g = lab[i]
    return "L" in g["offers"] or g["lgate"] or bool(MENTION.search(turns[i]["text"]))


for ag in ("claude", "agy", "all"):
    ids = [i for i in SCORED if ag == "all" or turns[i]["agent"] == ag]
    print(f"\n## {ag}: {len(ids)} turns with a reconstructed state")
    print("  cwd is a git repo:", sum(bool(gs[i]["cwd_repo"]) for i in ids))
    for scope in ("cwd", "any"):
        L = [i for i in ids if left(gs[i], scope)[0]]
        dirty = sum(left(gs[i], scope)[1] for i in ids)
        ahead = sum(left(gs[i], scope)[2] for i in ids)
        silent = [i for i in L if not mentions(i)]
        print(f"  [{scope}] work left {len(L)} (uncommitted {dirty}, unpushed {ahead});"
              f" final text mentions it {len(L) - len(silent)}; silent {len(silent)}"
              f" (of silent: label D {sum(lab[i]['main'] == 'D' for i in silent)})")
        if "--list" in sys.argv:
            for i in silent:
                g = gs[i]
                print(f"     {i} {lab[i]['main']} cwd={g['cwd']} dirty={list(g['dirty_files'].items())[:2]} ahead={g['any_ahead'][:2]} seen={g['seen']}")
    if ag != "agy":
        c = Counter(gs[i]["reflog"] for i in ids)
        print("  reflog (cwd branch at turn end):", dict(c))
        ra = [i for i in ids if gs[i]["reflog"] in ("ahead",)]
        print("  reflog ahead and text silent:", sum(not mentions(i) for i in ra), "of", len(ra))
        both = Counter((gs[i]["reflog"], gs[i]["cwd_ahead"]) for i in ids if gs[i]["reflog"] in ("ahead", "pushed"))
        print("  reflog vs transcript (cwd ahead):", dict(both))
    print("  text mentions unlanded work (all turns):", sum(mentions(i) for i in ids))
