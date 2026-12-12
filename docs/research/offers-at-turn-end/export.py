#!/usr/bin/env python3
"""Write the per-turn results without any agent text (safe to commit).

    python3 -I export.py DATA_DIR OUT.tsv
"""
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from common import jsonl, load_labels, load_turns  # noqa: E402

D, OUT = sys.argv[1], sys.argv[2]
turns = load_turns(f"{D}/turns.jsonl")
lab = load_labels(f"{D}/labels.tsv")
jev = {r["idx"]: r for r in jsonl(f"{D}/jev.jsonl")}
model = {v: {r["idx"]: r for r in jsonl(f"{D}/model_{v}.jsonl")} for v in ("b0", "b1", "a0", "a1")}
gs = {r["idx"]: r for r in jsonl(f"{D}/gitstate.jsonl")}


def kinds(v, i):
    r = model[v].get(i) or {}
    its = (r.get("out") or {}).get("items") or []
    return ",".join(x.get("kind", "?") + ("*" if x.get("rule") == 1 else "") for x in its) or "-"


cols = ["idx", "turn_id", "agent", "main", "offers", "landing_gate", "mark_note", "regex_v2", "jev_leaves",
        "jev_offer", "jev_landing", "jev_kind", "b0", "b1", "a0", "a1", "cwd_dirty", "cwd_unpushed",
        "any_dirty", "any_unpushed", "reflog_cwd_branch"]
with open(OUT, "w") as fh:
    fh.write("\t".join(cols) + "\n")
    for i, t in enumerate(turns):
        g, j, s = lab[i], jev.get(i, {}), gs.get(i, {})
        row = [i, t["id"], t["agent"], g["main"], g["offers"], "Y" if g["lgate"] else "-", g["note"],
               t["rule_v2"], j.get("leaves", ""), j.get("offer", ""), j.get("landing", ""), j.get("kind", ""),
               kinds("b0", i), kinds("b1", i), kinds("a0", i), kinds("a1", i),
               int(bool(s.get("cwd_dirty"))), int(bool(s.get("cwd_ahead"))), len(s.get("any_dirty") or []),
               len(s.get("any_ahead") or []), s.get("reflog", "")]
        fh.write("\t".join(str(x) for x in row) + "\n")
