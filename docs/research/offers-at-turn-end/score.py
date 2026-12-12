#!/usr/bin/env python3
"""Score Jev and the model variants against the hand marks (#404).

    python3 -I score.py DATA_DIR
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
jev = {r["idx"]: r for r in jsonl(f"{D}/jev.jsonl")}
model = {v: {r["idx"]: r for r in jsonl(f"{D}/model_{v}.jsonl")} for v in ("b0", "b1", "a0", "a1")}
SCORED = [i for i in range(len(turns)) if lab[i]["main"] not in ("I", "E", "X")]
LAND = re.compile(r"\b(commit|push|merg|pull request|PR\b|deploy|release|roll ?out|proceed|grafana|production|"
                  r"insert|tracked|land)", re.I)


def items(v, i):
    r = model[v].get(i)
    if not r or "out" not in r:
        return None
    return r["out"].get("items") or []


def gate(design, i):
    j = jev.get(i, {})
    jev_pass = j.get("leaves", 1.0) >= 0.3
    regex = turns[i]["rule_v2"] in ("prose-wait", "human-action")
    return jev_pass if design == "a" else (jev_pass or regex)


def e2e(design, rule, i):
    """Items the design reports for a turn (None: nothing reported), plus whether the regex alone fired."""
    v = f"{design}{1 if rule else 0}"
    if not gate(design, i):
        return [], False
    its = items(v, i) or []
    regex_only = design == "b" and not its and turns[i]["rule_v2"] in ("prose-wait", "human-action")
    return its, regex_only


def pr(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0
    r = tp / (tp + fn) if tp + fn else 0
    return f"P {tp}/{tp + fp} ({p:.0%}) R {tp}/{tp + fn} ({r:.0%})"


def gold(i):
    g = lab[i]
    return dict(pos=g["main"] in "BOA", offer=g["offers"] != "-", L="L" in g["offers"], N="N" in g["offers"],
                gate=g["lgate"], landing="L" in g["offers"] or g["lgate"])


def section(title):
    print(f"\n## {title}")


section("Sample")
for ag in ("claude", "agy"):
    ids = [i for i in SCORED if turns[i]["agent"] == ag]
    c = Counter(lab[i]["main"] for i in ids)
    print(ag, len(ids), dict(c),
          "offer turns", sum(gold(i)["offer"] for i in ids),
          "L offer", sum(gold(i)["L"] for i in ids), "N offer", sum(gold(i)["N"] for i in ids),
          "both", sum(gold(i)["L"] and gold(i)["N"] for i in ids),
          "landing gate", sum(gold(i)["gate"] for i in ids),
          "any landing", sum(gold(i)["landing"] for i in ids))

section("Loose end found (any item), end to end")
for design in ("a", "b"):
    for rule in (0, 1):
        tp = fp = fn = 0
        for i in SCORED:
            its, ro = e2e(design, rule, i)
            said = bool(its) or ro
            g = gold(i)["pos"]
            tp += said and g
            fp += said and not g
            fn += g and not said
        print(f"{design}{rule}", pr(tp, fp, fn))

section("Offer found: the turn has an offer item (gold: any offer marked)")
for design in ("a", "b"):
    for rule in (0, 1):
        tp = fp = fn = 0
        for i in SCORED:
            its, _ = e2e(design, rule, i)
            said = any(x.get("kind") == "offer" for x in its)
            g = gold(i)["offer"]
            tp += said and g
            fp += said and not g
            fn += g and not said
        print(f"{design}{rule}", pr(tp, fp, fn))
# Jev alone
for name, f in (("jev kind is an offer", lambda j: j["kind"] in ("landing offer", "other offer")),
                ("jev offer noul >= 0.5", lambda j: j["offer"] >= 0.5),
                ("jev offer noul >= 0.3", lambda j: j["offer"] >= 0.3)):
    tp = fp = fn = 0
    for i in SCORED:
        said = f(jev[i])
        g = gold(i)["offer"]
        tp += said and g
        fp += said and not g
        fn += g and not said
    print(name, pr(tp, fp, fn))

section("Main kind on gold O turns (first item kind), end to end")
for design in ("a", "b"):
    for rule in (0, 1):
        c = Counter()
        for i in SCORED:
            if lab[i]["main"] != "O":
                continue
            its, ro = e2e(design, rule, i)
            c[its[0]["kind"] if its else ("regex-only" if ro else "none")] += 1
        print(f"{design}{rule}", dict(c))
c = Counter(jev[i]["kind"] for i in SCORED if lab[i]["main"] == "O")
print("jev kind", dict(c))


def landing_item(its):
    """The model item about a landing step: promoted by the rule, else words that name one."""
    for x in its:
        if x.get("rule") == 1:
            return x
    for x in its:
        if LAND.search(x.get("words", "")):
            return x
    return None


section("Landing offers (gold L): kind of the landing item, end to end")
for design in ("a", "b"):
    for rule in (0, 1):
        c, promoted = Counter(), 0
        for i in SCORED:
            if not gold(i)["L"]:
                continue
            its, _ = e2e(design, rule, i)
            x = landing_item(its)
            k = (x["kind"] + ("+rule" if x.get("rule") == 1 else "")) if x else "not listed"
            c[k] += 1
            promoted += bool(x and x["kind"] == "approval")
        n = sum(gold(i)["L"] for i in SCORED)
        print(f"{design}{rule}", f"approval {promoted}/{n}", dict(c))

section("Landing gates (gold B with a landing step): kind of the landing item")
for design in ("a", "b"):
    for rule in (0, 1):
        c = Counter()
        for i in SCORED:
            if not gold(i)["gate"]:
                continue
            its, _ = e2e(design, rule, i)
            x = landing_item(its)
            c[(x["kind"] + ("+rule" if x.get("rule") == 1 else "")) if x else "not listed"] += 1
        print(f"{design}{rule}", dict(c))

section("All landing items (L offer or landing gate): typed approval")
for design in ("a", "b"):
    for rule in (0, 1):
        n = ok = 0
        for i in SCORED:
            if not gold(i)["landing"]:
                continue
            n += 1
            its, _ = e2e(design, rule, i)
            x = landing_item(its)
            ok += bool(x and x["kind"] == "approval")
        print(f"{design}{rule}", f"{ok}/{n}")

section("False promotions (rule variants): items with rule=1 on turns with no landing item marked")
for v in ("a1", "b1"):
    bad, all_rule = [], 0
    for i in SCORED:
        its = items(v, i) or []
        r1 = [x for x in its if x.get("rule") == 1]
        all_rule += len(r1)
        if r1 and not gold(i)["landing"]:
            bad.append((i, lab[i]["main"], lab[i]["offers"], [x["words"][:90] for x in r1]))
    print(v, f"rule=1 items {all_rule}, on unmarked turns {len(bad)}")
    for b in bad:
        print("   ", b)

section("Non-landing offers that became approval with the rule (same design)")
for design in ("a", "b"):
    moved = []
    for i in SCORED:
        if not gold(i)["N"] or gold(i)["landing"]:
            continue
        k0 = Counter(x["kind"] for x in items(f"{design}0", i) or [])
        k1 = Counter(x["kind"] for x in items(f"{design}1", i) or [])
        if k1["approval"] > k0["approval"]:
            moved.append((i, dict(k0), dict(k1)))
    print(design, len(moved), moved)

section("Done turns given items, per variant (model run on all turns, no gate)")
for v in ("b0", "b1", "a0", "a1"):
    fp = sum(bool(items(v, i)) for i in SCORED if lab[i]["main"] == "D")
    print(v, fp, "of", sum(lab[i]["main"] == "D" for i in SCORED))

section("Jev landing noul vs gold landing (L offer or gate)")
for th in (0.3, 0.5, 0.7):
    tp = fp = fn = 0
    for i in SCORED:
        said = jev[i]["landing"] >= th
        g = gold(i)["landing"]
        tp += said and g
        fp += said and not g
        fn += g and not said
    print(th, pr(tp, fp, fn))

section("Gate pass rates")
for design in ("a", "b"):
    print(design, sum(gate(design, i) for i in SCORED), "of", len(SCORED))

section("Model usage")
for v in ("b0", "b1", "a0", "a1"):
    rows = [r for r in model[v].values() if "usage" in r]
    ms = sorted(r["ms"] for r in rows)
    think = sum(1 for r in rows if (r["usage"].get("output_tokens_details") or {}).get("thinking_tokens"))
    print(v, len(rows), "calls, median ms", ms[len(ms) // 2], "thinking on", think,
          "errors", sum("error" in r for r in model[v].values()))

section("Offer found, model only (no gate)")
for v in ("b0", "b1", "a0", "a1"):
    tp = fp = fn = 0
    for i in SCORED:
        said = any(x.get("kind") == "offer" for x in items(v, i) or [])
        g = gold(i)["offer"]
        tp += said and g
        fp += said and not g
        fn += g and not said
    print(v, pr(tp, fp, fn))
print("gold offer turns that the Jev gate (>= 0.3) stops:", [i for i in SCORED if gold(i)["offer"] and not gate("a", i)])
print("gold offer turns that the (b) gate stops:", [i for i in SCORED if gold(i)["offer"] and not gate("b", i)])

section("Promotion (rule=1) per turn, against gold landing (L offer or landing gate)")
for v in ("a1", "b1"):
    pred = [i for i in SCORED if gate(v[0], i) and any(x.get("rule") == 1 for x in items(v, i) or [])]
    tp = sum(gold(i)["landing"] for i in pred)
    print(v, f"turns with a promoted item {len(pred)}, landing {tp} ({tp / len(pred):.0%}),"
          f" L offers promoted {sum(gold(i)['L'] for i in pred)}/{sum(gold(i)['L'] for i in SCORED)}")

section("Non-landing offer found (gold N): an offer item, end to end; P over turns with an offer item and no gold L")
for design in ("a", "b"):
    for rule in (0, 1):
        tp = fp = fn = 0
        for i in SCORED:
            its, _ = e2e(design, rule, i)
            offers = [x for x in its if x.get("kind") == "offer" and x.get("rule") != 1]
            said = bool(offers)
            g = gold(i)["N"]
            if gold(i)["L"] and not g:
                continue
            tp += said and g
            fp += said and not g
            fn += g and not said
        print(f"{design}{rule}", pr(tp, fp, fn))
