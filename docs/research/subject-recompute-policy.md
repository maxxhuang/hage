# When a Subject must be recomputed

> **Corrected by [#48](https://github.com/maxxhuang/hage/issues/48)
> (`docs/research/subject-instability.md`), 2026-09-30.** (1) The 57% identical-bytes floor
> and the claim that model noise is "four times" a stale prefix (§5, §12.7) come from the
> grouping judge, which is biased as well as unstable; a pairwise judge with blind controls
> gives **91%** on the same titles, and noise vs. drift at 75% is 9 points against 3. (2)
> Sonnet 5's list price is **$2 / $10**, not $3 / $15: every list-price figure here is 1.5×
> too high — $0.0939/day is **$0.0626/day**. (3) The 75% rule has ~11 recomputes per session
> life, not ~4; the "four" is whole-file input passes. The 75% rule itself stands.

> Published to `main` 2026-09-30 from branch `research/47-subject-recompute`
> (`5cb04ac`), which also holds the throwaway driver
> `subject_recompute.py` (not in the public tree). Its raw output is deliberately untracked: it
> holds real session paths and verbatim agent text. This is the research report behind
> ticket [#47](https://github.com/maxxhuang/hage/issues/47). Wiki cross-links are written
> `[[page-name]]` and have no target here.


Measured 2026-09-30 for hage ticket [#47](https://github.com/maxxhuang/hage/issues/47),
the question [#45](https://github.com/maxxhuang/hage/issues/45) could not settle and
[#46](https://github.com/maxxhuang/hage/issues/46) named. Driver:
`subject_recompute.py` (a throwaway script, not in the public tree), which imports `summary.py` (#44) and
`title_cost.py` (#45) rather than copying them. Raw data in an untracked output folder.

**218 model calls at `claude-sonnet-5`. Driver `total_cost_usd` $2.9971. List price from
token counts $5.8977** (1,932,155 input, 6,746 output, at $3.00 / $15.00 per MTok). The
two figures differ because `claude -p` bills through a 1-hour ephemeral cache; §8 has the
verbatim.

Every claim below is tagged **(measured)** on this corpus, **(verified)** by reading code
or bytes, or **(vendor)** from Anthropic's published prices.

---

## 1. The answer

**Drift is separable from noise. #45's cheap reading was wrong, and it was wrong in the
direction that flattered the design.**

At the 25% prefix the title sits measurably further from the whole-file title than two
whole-file titles sit from each other — in **9 of 9 sessions**, combined
**p = 2.7 × 10⁻¹²** (measured). #45's "already right at 25% in 5 of 7" was a single draw
per cell read by eye, and a single draw cannot see past a model that gives three different
answers to the same bytes.

**But the recompute rule that follows is loose, not tight, and the reason is the noise, not
the drift.** Two runs over *identical* bytes are judged to name the same subject only
**57% of the time** (measured, blinded judge). A Subject computed when the file was 75% of
its present size is judged the same subject **47%** of the time. So being a quarter of a
file behind costs ten points of agreement, while re-rolling the model costs forty-three.
**Recomputing more often makes the row's name change more, not less.**

### Recommended

> **Advance `N` when the rendered prefix falls below 75% of the session's current rendered
> size** — equivalently, when the transcript has grown by a third since `N` was set. `N`
> starts at the ~1 KB gate #46 set. Do not recompute on a record count.

- **681 calls over the 61 eligible sessions' whole observed lives; $0.0939 a day, $2.82 a
  month** at Sonnet 5 list (measured growth, vendor price). §7.
- A fixed **"every 50 records"** rule costs **3× more** ($0.2813/day) for no better
  fidelity, and §6 shows the record count is the weaker predictor on exactly the long
  sessions the rule exists for.
- The geometric series is the point: whatever a session's final size, the whole-life input
  is about `final / (3.39 × (1 − 0.75))` — **four whole-file passes, spread over the life**,
  not one per append.

### Two things the rule as written cannot do today

- **"Discard on compaction" is not implementable.** Compaction *is* on disk and *is*
  unambiguous — but **neither normalizer surfaces it**, and one of the two records enters
  the payload disguised as the human speaking. §9.
- **`GLOSSARY.md` is wrong about what compaction does.** It says compaction "rewrites
  history outright". **Both agents append** (measured, 17 boundaries across 6 transcripts).
  The cached prefix survives a compaction intact, so discarding is a *policy* choice —
  the agent's summary is better — not something the integrity rule forces. §9.

---

## 2. The sample

A Subject is not computed under ~1 KB rendered (#46), which excludes **61 of 122**
sessions. The nine below are drawn from the 61 that remain, spanning them in log-size,
with both `omp` and `claude` represented and one session carrying a real compaction
boundary (measured).

| session | agent | rendered | records | rank in the 61 |
|---|---|---:|---:|---|
| `s_afb469f504e7` | claude | 1,185 B | 13 | 2 |
| `s_6eca897714da` | claude | 3,486 B | 60 | 8 |
| `s_c24d88da85d2` | claude | 6,613 B | 124 | 15 |
| `s_13248732b659` | omp | 16,616 B | 277 | 28 |
| `s_18f782858c3d` | claude | 20,273 B | 372 | 31 |
| `s_2ac377ff7f79` | claude | 33,103 B | 571 | 40 |
| `s_9380a44aa33f` | claude | 45,589 B | 592 | 48 |
| `s_e3c3c60880cc` | omp | 84,097 B | 1,281 | 53 |
| `s_92a51f1cc48e` | claude | 104,924 B | 883 | 55 — **one auto compaction** |

Six prefix rungs — **10 / 25 / 50 / 75 / 85 / 95 / 100 %** of each session's normalized
record count — × **3 runs** × 9 sessions = **189 title calls**. The 85% and 95% rungs were
added after the first four, because the first four could not say where between 75% and
100% the drift ran out. All 189 returned a parsed title; **0 refusals**, median wall
**4.3 s**, max 7.6 s (measured).

Prompt, model and driver are #45's, unchanged: `TITLE_SYSTEM` imported from
`title_cost.py`, `ClaudeCliDriver` imported from `summary.py`, trimmed with
`--tools "" --system-prompt <ours> --setting-sources "" --strict-mcp-config
--disable-slash-commands --no-session-persistence`, `MAX_THINKING_TOKENS=0`, and every
`CLAUDE_CODE_*` stripped from the child environment (verified — it is the same code
object).

---

## 3. The method, and what it cannot show

The question is *"is the difference between two prefixes bigger than the difference between
two runs?"* over objects that have a distance but no coordinates. That is what a
**distance-matrix permutation test** is for, so:

1. **A distance between two titles.** Jaccard distance over content words, lowercased,
   stopped, crudely de-pluralised. Deliberately stupid: a smarter normaliser would be a
   second inference step inside the measurement, with opinions of its own to be wrong
   about.
2. **PERMANOVA** (Anderson 2001) per session: pseudo-F from sums of squared distances,
   groups = the prefix rungs, null built by shuffling the rung labels 9,999 times. It
   compares between-rung spread against **pooled within-rung** spread — the model's own
   re-run noise, measured at every rung rather than assumed.
3. **A Mantel test** for direction: does title distance grow with the *gap* between rungs?
   PERMANOVA would fire on any rung being odd; Mantel only fires if the titles march.
4. **A positive control**, which is what makes a null result readable. The same test, at
   the same n = 3, on titles that are *known* to name different things: five different
   sessions' whole-file titles, relabelled as five "rungs". If the method cannot separate
   those, a null on prefixes means the method is blind, not that drift is absent.
5. **A blinded judge** as the semantic check, because Jaccard cannot tell *"names a
   different subject"* from *"says the same thing in more words"*. Per session the 15
   titles are shuffled, stripped of every label, and the model is asked only to group the
   ones that name the same subject. Three independent judge runs per session.

### What it cannot show

- **It cannot tell drift from sharpening.** Jaccard rises both when a session changes
  subject and when a longer prefix produces a more specific noun phrase. The judge exists
  to split those, and the judge is itself unstable (§5), so the split is directional, not
  quantitative.
- **n = 3 per cell is thin.** Only a large effect can show. The positive control bounds how
  thin: it detected a between-session difference in **40 of 40** relabellings at the same
  n, so the method has power — but a *small* real drift could still hide inside this null,
  and no claim here should be read as "there is no drift below X".
- **Nine sessions, one machine, one operator's work.** The corpus is a single developer's
  fleet over three weeks. Sessions here are long-running research and benchmark work; a
  fleet of short, single-purpose sessions would drift differently.
- **The prefix ladder is proportional, not absolute.** Rungs are fractions of a session's
  record count, so small sessions contribute only small absolute gaps and large sessions
  only large ones. §6 restricts to the six sessions over 200 records to check that the
  record-count finding is not just this confound — and the finding changes when it does,
  which is reported rather than hidden.
- **It says nothing about a Subject's *correctness*.** Every distance here is title-to-
  title. Nothing was scored against what the session was actually about.

---

## 4. Drift against noise

Jaccard distance, mean over runs. **`noise`** is the within-rung distance pooled over all
rungs — the model re-run on identical bytes. The rightmost column, `d(100%,100%)`, is that
same quantity measured at the whole file only.

| session | noise | d(10%,100%) | d(25%,100%) | d(50%,100%) | d(75%,100%) | d(100%,100%) |
|---|---:|---:|---:|---:|---:|---:|
| `s_afb469f504e7` | 0.167 | 0.083 | 0.233 | 0.233 | 0.083 | 0.167 |
| `s_6eca897714da` | 0.593 | 0.743 | 0.672 | 0.622 | 0.528 | 0.286 |
| `s_c24d88da85d2` | 0.654 | 0.731 | 0.674 | 0.716 | 0.753 | 0.641 |
| `s_13248732b659` | 0.363 | 0.787 | 0.725 | 0.746 | 0.555 | 0.286 |
| `s_18f782858c3d` | 0.373 | 0.896 | 0.722 | 0.631 | 0.436 | 0.222 |
| `s_2ac377ff7f79` | 0.387 | 0.611 | 0.823 | 0.333 | 0.354 | 0.381 |
| `s_9380a44aa33f` | 0.403 | 1.000 | 0.721 | 0.600 | 0.659 | 0.484 |
| `s_e3c3c60880cc` | 0.421 | 0.585 | 0.583 | 0.420 | 0.394 | 0.333 |
| `s_92a51f1cc48e` | 0.281 | 0.571 | 0.516 | 0.312 | 0.259 | 0.333 |
| **MEAN** | **0.405** | **0.668** | **0.630** | **0.513** | **0.447** | **0.348** |

Monotone in the prefix, ending just above the noise floor (measured).

### The tests

| session | n | pseudo-F | PERMANOVA p | Mantel r | Mantel p |
|---|---:|---:|---:|---:|---:|
| `s_afb469f504e7` | 15 | 0.931 | 0.7342 | −0.084 | 0.7579 |
| `s_6eca897714da` | 15 | 1.704 | 0.0680 | +0.287 | 0.0108 |
| `s_c24d88da85d2` | 15 | 1.814 | **0.0278** | +0.168 | 0.0569 |
| `s_13248732b659` | 15 | 6.420 | **0.0001** | +0.610 | 0.0001 |
| `s_18f782858c3d` | 15 | 6.055 | **0.0001** | +0.541 | 0.0001 |
| `s_2ac377ff7f79` | 15 | 3.837 | **0.0024** | +0.251 | 0.0225 |
| `s_9380a44aa33f` | 15 | 5.007 | **0.0001** | +0.515 | 0.0001 |
| `s_e3c3c60880cc` | 15 | 1.459 | 0.1203 | +0.240 | 0.0154 |
| `s_92a51f1cc48e` | 15 | 3.348 | **0.0093** | +0.479 | 0.0006 |

**6 of 9 sessions individually significant; Fisher combined χ² = 94.08, df = 18,
p = 2.7 × 10⁻¹²** (measured). Mantel r is positive in **8 of 9** and significant in
**7 of 9**: the titles do not merely differ by rung, they march away from the whole-file
title as the prefix shrinks.

### The positive control, which is what licenses reading the nulls

Five different sessions' whole-file titles relabelled as five "rungs", 40 combinations:

    control pseudo-F: median 17.47   min 12.68
    control p:        median 0.0001  max 0.0001
    control p < 0.05 in 40 of 40 combinations

Against observed pseudo-F of **0.93 – 6.42**. So the method plainly has power at n = 3
**(measured)** — and the size comparison is the honest headline: **prefix drift is real,
and it is roughly a third to a half of the effect of looking at a different session
altogether.** A Subject over a 25% prefix is a blurrier version of the right answer far
more often than it is the wrong answer.

### The three sessions that did not reject

- `s_afb469f504e7` (13 records) is degenerate: the whole session is one exchange about
  memorising a word, and every rung returns *"Remembering the word MERIDIAN"*. There is
  nothing to recompute. This is the bottom of the eligible band and it argues the ~1 KB
  gate should perhaps be higher, not that drift is absent.
- `s_6eca897714da` (p = 0.068) and `s_e3c3c60880cc` (p = 0.120) both have **significant
  Mantel** (p = 0.011 and 0.015). The titles march; the rungs just do not separate into
  clean groups at n = 3.

---

## 5. The blinded judge

For each session, all 15 titles shuffled and unlabelled; the model groups the ones naming
the same subject; three judge runs. The figure is **P(a title from rung p is put in the
same group as a whole-file title)**. The 100% column is the judge's own floor — pairs it
*should* always merge, because they come from identical bytes.

| session | 10% | 25% | 50% | 75% | **100% (floor)** |
|---|---:|---:|---:|---:|---:|
| `s_afb469f504e7` | 89% | 81% | 81% | 89% | 78% |
| `s_6eca897714da` | 4% | 0% | 11% | 37% | 33% |
| `s_c24d88da85d2` | 41% | 44% | 52% | 63% | 56% |
| `s_13248732b659` | 0% | 0% | 0% | 0% | 33% |
| `s_18f782858c3d` | 0% | 56% | 67% | 78% | 100% |
| `s_2ac377ff7f79` | 0% | 4% | 19% | 26% | 0% |
| `s_9380a44aa33f` | 0% | 0% | 33% | 78% | 100% |
| `s_e3c3c60880cc` | 0% | 11% | 26% | 11% | 78% |
| `s_92a51f1cc48e` | 0% | 4% | 19% | 44% | 33% |
| **MEAN** | **15%** | **22%** | **34%** | **47%** | **57%** |

Monotone, and it agrees with §4 (measured).

**The floor is the finding.** Two Subjects over *identical bytes* are called the same
subject **57%** of the time. Against that, a Subject a quarter of the file behind scores
47%. **The model's own instability is four times the cost of a stale prefix** — which is
the whole argument for a loose rule, and it is the same conclusion #45 reached from the
other side (*"caching stays correctness, not optimization"*) and `GLOSSARY.md` already
states for an Activity (*"the same bytes do not give the same sentence twice"*).

### The judge's own failure, shown

The judge is not a ruler. On `s_c24d88da85d2` the three runs over the same 15 titles
returned **4, 1 and 6** groups:

    rep0  4 groups  {25,50,100,10,10,25} | {50,100,100,75,75} | {25,50} | {10,75}
    rep1  1 group   everything
    rep2  6 groups  {75,100,100,50,75} | {25,50} | {50,25} | {25,100} | {10,10} | {10,75}

A first scoring pass asked *"was every group prefix-pure?"* and got **0 of 27**, which said
only that the criterion was too strict — the judge splits *within* a rung as readily as
across one. The table above is the corrected scoring, and it is reported because the first
one is exactly the kind of number that would have been quoted as a null.

---

## 6. The rule, in records and in bytes

For each rung below 100%, **excess** = `d(p, 100%) −` the **pooled** within-rung spread of
the two groups being compared. Pooled, not the whole file's alone: a short prefix gives
vaguer and more varied titles, and scoring it against the whole file's own tightness would
credit that extra variance to drift. Under exchangeability `E[cross] = E[pooled within]`,
so excess ≤ 0 means *indistinguishable from a re-run*.

### By rung

| rung | n | mean excess | median | positive | sign p | 95% bootstrap CI |
|---|---:|---:|---:|---:|---:|---|
| 10% | 9 | +0.277 | +0.316 | 8/9 | 0.0195 | [+0.184, +0.364] |
| 25% | 9 | +0.222 | +0.254 | 8/9 | 0.0195 | [+0.113, +0.335] |
| 50% | 9 | +0.166 | +0.066 | 8/9 | 0.0195 | [+0.056, +0.297] |
| 75% | 9 | +0.058 | +0.021 | 6/9 | 0.2539 | [+0.002, +0.125] |
| 85% | 9 | +0.068 | +0.006 | 5/9 | 0.5000 | [−0.000, +0.169] |
| 95% | 9 | +0.081 | +0.055 | 8/9 | 0.0195 | [+0.039, +0.133] |

**The excess never reaches zero.** Even at 95% of the file it is +0.081 and positive in 8
of 9 sessions. There is no prefix at which a cached Subject becomes indistinguishable from
a fresh one — only a region where the difference is small (≈ +0.06, a seventh of the 0.405
noise floor) and a region where it is large (≈ +0.25, comparable to the noise itself).

### Which gap predicts it

Spearman ρ of excess against the gap, with the p-value from permuting rung labels **within
each session** — a plain permutation would let one session's overall drift masquerade as a
gap effect.

| gap measure | all 9 sessions | | sessions ≥ 200 records (n = 6) | |
|---|---:|---:|---:|---:|
| | ρ | p | ρ | p |
| records behind | **+0.508** | 0.0007 | +0.347 | 0.0011 |
| bytes behind | +0.460 | 0.0008 | +0.265 | 0.0013 |
| **fraction behind** | +0.426 | 0.0002 | **+0.559** | **0.0001** |

**This is why the rule is a ratio and not a count.** Over the whole sample the record count
looks like the better predictor — but the whole sample includes a 13-record session whose
every gap is tiny by construction. Restrict to the six sessions with ≥ 200 records, the
ones a recompute rule actually exists for, and it inverts: **the fraction of the file not
yet in the prefix becomes the strongest predictor and the record count the weakest**
(measured).

### Where the threshold sits, on the sessions ≥ 200 records

| records behind | n | mean excess | median | positive | sign p |
|---|---:|---:|---:|---:|---:|
| [0, 50) | 6 | +0.046 | +0.040 | 5/5 | 0.0312 |
| [50, 100) | 6 | +0.168 | +0.141 | 5/5 | 0.0312 |
| [100, 200) | 6 | +0.175 | +0.090 | 4/6 | 0.3438 |
| [200, 400) | 8 | +0.263 | +0.348 | 5/6 | 0.1094 |
| [400, ∞) | 10 | +0.217 | +0.215 | 4/4 | 0.0625 |

| fraction behind | n | mean excess | median | positive | sign p |
|---|---:|---:|---:|---:|---:|
| [0, 7.5%) | 6 | +0.088 | +0.064 | 6/6 | 0.0156 |
| [7.5%, 17.5%) | 6 | +0.079 | +0.019 | 4/6 | 0.3438 |
| [17.5%, 30%) | 6 | +0.074 | +0.053 | 4/6 | 0.3438 |
| [45%, 70%) | 6 | +0.232 | +0.213 | 6/6 | 0.0156 |
| [70%, 100%) | 12 | +0.314 | +0.346 | 6/6 | 0.0156 |

**Flat below 30% behind (+0.07 to +0.09), then triples above 45% behind.** The break is
between a quarter and a half of the file. **75% is the tightest rung the data distinguishes
from 85% and 95%: it does not.** So the rule is set at the loose end of the flat region,
which is also the cheap end.

If a count is wanted anyway — because a ratio over a growing file is awkward to implement —
the same data puts the break at **50 normalized records behind**: `[0, 50)` is +0.046 and
`[50, 100)` is +0.168, both 5/5 positive. It is an honest second choice. It costs three
times as much (§7) and the ρ table says it is the weaker predictor on long sessions.

### One session that does not fit the story

`s_2ac377ff7f79`: excess **+0.442 at 25%** but **−0.048 at 50%** and **−0.026 at 75%**. The
25% rung landed on *"New SnapshotPerCartServerBenchmark implementation"* — the class
being written at that moment — while every later rung and the whole file agree on
*"Cart Snapshot Benchmark and Skill Update"*. Drift is not monotone per session. It is
monotone **on average**, which is all a fleet-wide rule can be built on.

---

## 7. What the rule costs, at the fleet's real growth rate

Growth is read from the timestamps **inside** the transcripts (`timestamp`, ISO 8601, on
both agents; median coverage **80.7%** of raw records — the uncovered fifth are `claude`'s
`mode` / `permission-mode` / `queue-operation` records, which normalize to nothing anyway).
121 of 122 transcripts carry ≥ 2 timestamps (measured).

### The 61 eligible sessions

| | median | p90 | max |
|---|---:|---:|---:|
| naive span (first → last record) | 15.4 h | 124.6 h | 159.6 h |
| active span (gaps ≤ 30 min only) | 1.3 h | 5.9 h | 23.3 h |
| calendar days touched | 2 | 3 | 6 |
| normalized updates | 307 | 944 | 3,659 |
| **updates per calendar day** | **156.3** | **517.3** | **1,223** |
| rendered bytes per calendar day | 10,439 | 37,326 | 147,204 |

- **35 of 61 (57.4%) span more than one calendar day** (measured).
- **18 of 61 (29.5%) are resumed after a gap longer than 24 h** — picked up again after
  they looked finished (measured).
- **39.5% of all updates (12,116 of 30,678) arrive after the session's first calendar day**
  (measured).
- Fleet rate: **253.5 updates per session-day** over 121 observed session-days.

Those last three kill "a Subject is effectively one-time per session" as a blanket claim.
Two fifths of the material arrives after day one, and nearly a third of sessions come back
from the dead.

**The active span is reported and not used.** For a short session it produces nonsense —
20 records in six minutes extrapolates to 4,800 a day — because a bursty session's
inter-record gaps measure typing speed, not a sustained rate. Costs below use calendar days.

### Cost of each rule shape

61 eligible sessions, 2,292 rendered KB, 121 observed session-days, 3.39 rendered
bytes/token (#45, measured), Sonnet 5 input at $3.00/MTok (vendor).

| rule | calls | input tokens | $ total | **$/day** |
|---|---:|---:|---:|---:|
| once per session, never again | 61 | 751,779 | 2.2553 | 0.0186 |
| ratio: prefix never below 90% | 1,700 | 8,701,447 | 26.1043 | 0.2157 |
| **ratio: prefix never below 75%** | **681** | **3,786,557** | **11.3597** | **0.0939** |
| ratio: prefix never below 60% | 425 | 2,427,947 | 7.2838 | 0.0602 |
| ratio: prefix never below 50% | 339 | 1,987,140 | 5.9614 | 0.0493 |
| count: advance N every 50 records | 591 | 11,344,224 | 34.0327 | 0.2813 |
| count: advance N every 100 records | 290 | 5,561,586 | 16.6848 | 0.1379 |
| count: advance N every 200 records | 149 | 2,747,593 | 8.2428 | 0.0681 |
| ceiling: recompute on every record | 30,678 | 576,066,259 | 1,728.20 | 14.2826 |

**$0.0939 a day. $2.82 a month.** Five times the cost of never recomputing, and 1/152 of
the cost of recomputing on every append.

The count rules are the expensive ones because their cost is *quadratic* in session length
— firings grow with the record count and each firing re-reads the whole prefix. The ratio
rule's prefix sizes form a geometric series, so whole-life input is
`final / (3.39 × (1 − r))` — bounded at about four whole-file passes no matter how long the
session runs. **That is the structural argument, and it survives whatever the exact
threshold turns out to be.**

---

## 8. `claude -p` billing, restated with a Sonnet 5 measurement

#45 measured the 2× trap on Haiku. At Sonnet 5, and with a repeat, the shape is different
and it matters for how this experiment's cost should be read. Verbatim from the probe,
same payload twice, five minutes apart:

    run 0  usage: {"input_tokens": 2, "cache_creation_input_tokens": 3840,
                   "cache_read_input_tokens": 0, "output_tokens": 25,
                   "cache_creation": {"ephemeral_1h_input_tokens": 3840,
                                      "ephemeral_5m_input_tokens": 0}}
           total_cost_usd: 0.015614000000000001
           result: '{"title": "Researching JEV/System One Fit for Hage"}'

    run 1  usage: {"input_tokens": 2, "cache_creation_input_tokens": 0,
                   "cache_read_input_tokens": 3840, "output_tokens": 25,
                   "cache_creation": {"ephemeral_1h_input_tokens": 0,
                                      "ephemeral_5m_input_tokens": 0}}
           total_cost_usd: 0.001022
           result: '{"title": "JEV/System One Fit for Ticket #43"}'

- **A repeat inside the hour is a cache read at about 1/15 of the write** (measured:
  $0.015614 → $0.001022). The experiment's three runs per cell therefore cost roughly one
  write plus two reads, which is why $5.90 of list-price tokens cost $3.00 of driver spend.
- **Caching did not suppress the noise.** The two runs above read the same cached KV and
  returned different titles. That is expected — a prompt cache is a prefill optimisation and
  does not touch sampling — and it is stated because a reader is entitled to ask whether
  the repeats were independent draws. They were.
- **Every fleet cost in §7 is single-call, no repeats**, so the cache discount does not
  flatter it. Those figures are list price from token counts, as #47 required.

---

## 9. Compaction: unambiguous on disk, invisible through the adapters

### It is there, and it appends

**6 of 122 transcripts carry a compaction; 17 boundaries in total** (measured).

| agent | files | boundaries | marker |
|---|---:|---:|---|
| `claude` | 4 of 85 | 11 | `{"type":"system","subtype":"compact_boundary","compactMetadata":{…}}` + `{"type":"user","isCompactSummary":true,…}` |
| `omp` | 2 of 35 | 6 | `{"type":"compaction","summary":…,"tokensBefore":…,"tokensAfter":…,"method":"remote"}` |

`claude`'s boundary record, verbatim and clipped:

    {"parentUuid": null, "logicalParentUuid": "7c6ce0c1-…", "isSidechain": false,
     "type": "system", "subtype": "compact_boundary", "content": "Conversation compacted",
     "level": "info",
     "compactMetadata": {"trigger": "manual", "preTokens": 596583, "postTokens": 16851,
                         "cumulativeDroppedTokens": 579732, "durationMs": 144619,
                         "preservedSegment": {"headUuid": "9d594066-…", …}}}

`omp`'s:

    {"type": "compaction", "id": "00dae326", "parentId": "f6562f92",
     "timestamp": "2026-09-15T15:37:39.891Z",
     "summary": "Remote compaction preserved provider-native history for this session.
                 Retained 228228 tokens in the provider replay payload. …",
     "shortSummary": "Remote compaction", "firstKeptEntryId": "46ad691e",
     "tokensBefore": 246689, "tokensAfter": 72334, "method": "remote"}

It is rich: trigger (`manual` / `auto` / `remote`), tokens before and after, and the id of
the first surviving entry. `s_b40d6577fc39` compacted **8 times**, every one `auto` at
~1.00 M pre-tokens, and kept appending 445 lines after the last.

**Not one boundary is at line 0. Every one is an append** (measured, 17 of 17). So:

> **`GLOSSARY.md` is wrong.** *"compaction rewrites history outright"* is false for both
> agents on disk. Compaction rewrites the **model's context**; the **transcript keeps both
> halves**. The bytes before the boundary are untouched, the cached prefix stays valid, and
> the prefix-integrity check will never fire on a compaction.

That does not make the "discard on compaction" policy wrong — the agent's own summary
genuinely is the better line at that moment. It makes it a **policy** rather than a
consequence of the immutability rule, and it should say so, because a reader who believes
the integrity check catches compaction will not write the detector.

### The adapters do not surface it

**(verified, by running the real normalizers on the real records.)**

| record | normalizer | returns |
|---|---|---|
| `claude` `compact_boundary` | `claude_updates` | **nothing** — `type == "system"` falls through to `return out` with `out == []` |
| `claude` `isCompactSummary` user record | `claude_updates` | **`user_message_chunk`** |
| `omp` `type: "compaction"` | `omp_updates` | **nothing** — `kind != "message"` and `kind != "custom"`, `return out` with `out == []` |

Two consequences, and the second is worse than the first:

1. **The rule as written cannot be implemented.** Nothing downstream of the adapters can
   see a compaction. The fix is small and belongs in `transcripts.py`, beside the seam that
   already owns "how a record becomes an update" — one branch in each normalizer emitting
   a `compaction_boundary` update, or a `compaction_boundaries(path)` helper alongside
   `head_records`. It is not the caller's job to re-sniff the raw JSONL; that is how the
   fourth transcript parser gets written.

2. **`claude`'s compaction summary enters the payload disguised as the human.** A 21,157-
   character model-written summary beginning *"This session is being continued from a
   previous conversation that ran out of context"* is normalized to a plain
   `user_message_chunk` — indistinguishable, downstream, from something a person typed. For
   a Subject that is a fidelity problem (the whole-file payload contains a restatement of
   itself, weighted as user instruction). For `Description`, whose rule is *"stored
   verbatim, never invented"*, and for the `first user message` fallback in #46's name
   chain, it is a **provenance** problem. Worth its own ticket.

---

## 10. The prefix-integrity check

**(verified by reading `app/src/hage/adapters/transcripts.py` and the bytes on disk.)**

### What it guards, and how much of the prefix that is

`head_window(offset) = min(TITLE_SLOT + HEAD_SAMPLE, max(offset, TITLE_SLOT))` with
`TITLE_SLOT = 256` and `HEAD_SAMPLE = 4096`, so the hash never covers past byte **4,352**:

| cached prefix `N` | bytes hashed | share of the prefix |
|---:|---:|---:|
| 1,000 | 744 | 74.4% |
| 4,352 | 4,096 | 94.1% |
| 10,000 | 4,096 | 41.0% |
| 104,924 | 4,096 | **3.9%** |
| 441,613 | 4,096 | **0.93%** |

That is correct sizing for what it was written for — a **cursor** guard, asking cheaply
whether the bytes already streamed are still the bytes streamed, where a file rotation or
a truncation shows up at the front. Reused unchanged as a **Subject's key**, the same code
is asked to promise something much larger: that a 100 KB derivation's whole input is
unchanged, on the evidence of its first 4 KB.

### Empirically it is sufficient here — and that is not the same as being sufficient

Nothing in this corpus mutates past byte 256 (measured):

- `omp`'s title slot is real: **line 0 is exactly 256 bytes in 35 of 35 files**, `type:
  "title"`, padded with a `pad` field. Retitles after the first are appended as separate
  `title_change` records (lines 4–457 observed), not written into the slot.
- `claude` **appends** its `ai-title` records — up to **292 in one file**, 2,062 across 85
  — and rewrites nothing.
- Compaction appends (§9).
- **No file rotation was observed.** No two transcripts in any session directory share a
  uuid; the docstring's *"files rotate"* is unverified on this corpus.

### Three gaps worth closing

1. **`TITLE_SLOT = 256` is an `omp` constant applied to every agent.** `claude`'s line 0 is
   **105–124 bytes** and `pi`'s is **229–230 bytes** (`type: "session"`, no `pad` field) —
   so for those two agents the check skips the first two or three records for no reason and
   guards nothing there. `pi` has **no 256-byte slot at all** yet is routed through
   `omp_updates`. Harmless today; it is a constant carrying an assumption that is only true
   of one of three agents.
2. **A Subject's key must be the whole `Cursor`, not the path and `N`.** Rotation is
   unobserved but the inode and size checks are what would catch it, and a key of
   `(path, N)` alone would silently serve a Subject computed over a different file.
3. **Add a tail-of-prefix hash.** A second 4 KB hash of the bytes immediately *before* `N`
   costs one extra seek and closes the hole the head window leaves: it distinguishes "the
   file grew" from "the file was rewritten at length and happens to be the same size".
   Cheaper than a rolling hash of the whole prefix, and enough for the failure the rule
   actually names.

**And `mtime` is not evidence.** Of 122 transcripts, **2 changed size during this run**
(both pure appends). But `s_2ac377ff7f79` carries an `mtime` **125.5 h after its last
internal timestamp with no byte change at all** — touched by something that was not the
agent (measured). A cache keyed or invalidated on `mtime` would recompute that session for
nothing, and would still miss a same-size rewrite.

---

## 11. What I could not settle

- **Whether the drift that remains at 95% is real drift or an artefact of the metric.**
  The excess never reaches zero (§6). Two readings fit: the model genuinely weights the most
  recent records, so any truncation shifts the title; or Jaccard systematically penalises
  the extra specificity a longer payload produces. n = 3 per cell cannot separate them,
  and the judge is too unstable to arbitrate.
- **Whether 75% is better than 60% or 85%.** The three are statistically indistinguishable
  here (§6). 75% was chosen at the loose end of the flat region on cost grounds, not
  because the data picked it out. A tighter rung would need more repeats per cell, not more
  sessions.
- **The count rule's threshold, for anyone who takes the second choice.** "50 records" rests
  on two buckets of six observations each. Directionally sound, not a calibrated constant.
- **Whether the fleet's growth rate generalises.** One developer, 122 sessions, three
  weeks, heavy on long research and benchmark sessions. §7's $0.0939/day scales with
  session count and size and should be re-derived on a real fleet.
- **A Subject's correctness.** Every number here is title-against-title. Nothing was scored
  against what a session was actually about, and a rule that keeps a stable *wrong* Subject
  would look identical in this data.
- **`messages.count_tokens` was still unavailable** — no `ANTHROPIC_API_KEY` and no `ant`
  CLI, both re-verified. Every token count is `claude -p --output-format json` usage,
  counting the CLI's request rather than an SDK client's.
- **Whether a compaction ever truncates rather than appends.** 17 boundaries is a small
  sample, all from two agents on one machine. The finding is "it appends in every case
  observed", not "it can never rewrite" — which is one more reason the integrity check
  should stay, and should be strengthened rather than trusted as it stands.

---

## 12. Recommendation

1. **Adopt the ratio rule: advance `N` when the rendered prefix falls below 75% of the
   session's current rendered size.** $0.0939/day over the 61 eligible sessions, bounded at
   about four whole-file passes per session lifetime however long it runs. State it in
   `GLOSSARY.md` as a ratio, not as a record count, and say why: the fraction of the file
   not yet in the prefix is what predicts the drift on long sessions.
2. **Do not tighten it.** The model's own run-to-run instability is four times the cost of
   being a quarter of a file behind. A tighter rule buys fidelity to the whole file and
   pays in a row whose name keeps changing.
3. **Correct `GLOSSARY.md` on compaction.** *"compaction rewrites history outright"* is
   measured false for both agents. Both append; the cached prefix survives. Keep the
   discard, restate it as a preference for the agent's own summary rather than a
   consequence of immutability.
4. **Surface the compaction boundary in `transcripts.py`**, in both normalizers, before
   anything downstream is asked to honour "discard on compaction". Roughly six lines each.
5. **Fix the compaction summary's provenance.** `claude`'s `isCompactSummary` record is
   currently a `user_message_chunk` — 21 KB of model prose wearing the human's label.
6. **Key the cached Subject on the whole `Cursor` plus `N`, and add a tail-of-prefix
   hash.** The existing head hash covers 3.9% of a 100 KB prefix; it was sized for a
   streaming cursor, not for a derivation's key.
7. **Open a ticket on the Subject's instability.** 57% self-agreement on identical bytes is
   the dominant error term in this whole design, larger than anything the recompute policy
   controls. It is the next thing worth an afternoon.
