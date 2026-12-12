# Why the same transcript gives a different Subject

> Published to `main` 2026-09-30 from branch `research/48-subject-instability`
> (`4448c31`), which also holds the throwaway driver
> `subject_instability.py` (not in the public tree). Its raw output is deliberately untracked: it
> holds real session paths and verbatim agent text. This is the research report behind
> ticket [#48](https://github.com/maxxhuang/hage/issues/48). Headline numbers were
> re-computed from the raw output before publishing; one small difference: the `grounded`
> shape's exact-match rate is 16/84 = 19% by a direct count, not 21%.

Measured 2026-09-30 for hage ticket [#48](https://github.com/maxxhuang/hage/issues/48).
Driver: `subject_instability.py`, a throwaway script (not in the public tree). It imports `summary.py` (#44),
`title_cost.py` (#45) and `subject_recompute.py` (#47) and does not copy them. Raw data is in an
untracked output folder.

Tags: **(measured)** on this corpus; **(verified)** by reading shipped code or bytes;
**(vendor)** from Anthropic's documentation as bundled with Claude Code 2.1.285 (the
`claude-api` skill, cached 2026-09-25).

---

**433 model calls, all at `claude-sonnet-5` (pinned by full id). $3.71 driver
`total_cost_usd`.** That is $3.65 on the 428 calls whose cost the driver recorded, plus
about $0.055 for 5 judge retries whose cost it did not record. The list price from token
classes reproduces the driver's figure exactly (§2).

| step | calls | $ |
|---|---:|---:|
| probe (model fingerprint, alias) | 5 | 0.017 |
| pairwise judge on #47's titles, 3 repeats | 51 (+2 retries) | 0.547 |
| shape grid: 14 sessions × 4 shapes × 4 runs | 224 | 1.857 |
| pairwise judge on the shape grid, 2 repeats | 40 (+3 retries) | 0.420 |
| reader: 6 sessions × 44 ratio-rule points × 2 runs | 88 | 0.600 |
| pairwise judge on the reader grid, 2 repeats | 20 | 0.211 |

---

## 1. The answer

**The same transcript gives a different *subject* about 10–15% of the time, not 43%.
Most of #47's 43% came from the instrument.** #47's judge was asked to cluster 15 titles
at once. That task splits titles that name one subject, and it is unstable (4, 1 and 6
groups over the same input). A pairwise judge with blind controls, run on #47's *own*
titles, calls two identical-bytes Subjects the same subject **91%** of the time (CI 81–99%).
On a fresh sample of 14 sessions it gives **82%** (CI 73–90%). Its controls sit where they
must: identical strings 100%, different repos 0–7%. §3, §4.

**The *wording* is what is unstable.** Two free-text titles over identical bytes are the
exact same string only **6%** of the time. At a recompute, the displayed string changes
**82%** of the time, and the subject changes about **8–13%** of the time. §4, §5.

- **Temperature (Q1): not reachable, by any path.** Sonnet 5 rejects `temperature` with a
  400. `claude -p` has no flag and sends no temperature for this model. An API key would not
  change that. It would only allow temperature on a *different* model. §2.
- **Output shape (Q2): no measurable effect on subject agreement.** Against free text, the
  paired differences are +4, −0 and +1 points, with 95% CIs about ±10–18 points. But a
  **noun-phrase shape cuts wording churn six-fold** (exact-match pairs 6% → 36%). It also
  **sharpens resolution** between sessions in the same repo (false "same" 21% → 8%). It
  costs nothing. §4.
- **At the row (Q3): a reader sees the name re-worded at most recomputes, and sees it
  change subject about 0–1 times in a session's life.** Consecutive recompute points agree
  87%, against 91% for the same point run twice, so the gap is inside the noise. A session
  gets **~5–12 recomputes, not ~4**. The subject changes that do accumulate over a whole
  life (an earlier point against the final one: 67%) are mostly real drift, not noise. §5.
- **The instrument (Q4): settled first, and it changes the conclusion.** #47's "model
  instability is four times the cost of a stale prefix" does not survive it. On #47's own
  titles, a 75% prefix scores 88% against 91% for identical bytes. That 3-point gap is
  inside the instrument's repeat-to-repeat spread. §3.

### Recommended

1. **Keep #47's 75% ratio rule.** Its "do not tighten it" still holds, but for a different
   reason. The noise is small and the drift at 75% is small; tightening buys nothing either
   way.
2. **Change the Subject prompt to the noun-phrase shape** (`NOUN_SYSTEM` in the driver). It
   gives less wording churn and better same-repo resolution, at the same cost and with no
   second model. It does not reduce *subject* flips measurably, and nothing here says it
   does.
3. **Do not build a "keep the old name unless the subject changed" rule on Jaccard.** No
   threshold separates the judge's verdicts well enough (AUC 0.84–0.93; §5). A sticky rule
   needs a judge call per recompute, and the flip rate it would remove (~8%) does not
   justify one.
4. **Pin model ids in every driver, and fix #47's price table** (§2, §6).

---

## 2. Temperature, and which model is actually running

### No temperature flag, and no path to one

- `claude --help` (2.1.285) lists no temperature, top-p, top-k or seed option (verified).
  The nearest flags are `--effort`, `--json-schema` and `--betas` ("API key users only").
- In the shipped bundle, the main query sets the request's temperature like this (verified,
  `strings` on `bin/claude.exe`):

      let Is=!Bb&&Qe.acceptsTemperature?D.temperatureOverride??1:void 0;
      ...
      ...Is!==void 0&&{temperature:Is}

  `acceptsTemperature` comes from `f4n(model)`. That returns true only for `claude-3-*` and
  for models listed before `claude-opus-4-7` in the CLI's model table. `claude-sonnet-5` is
  not in that table, so **the CLI sends no `temperature` field for Sonnet 5**, and the API
  default applies. For Haiku 4.5, the CLI sends `temperatureOverride ?? 1`. Nothing a user
  can reach sets `temperatureOverride`. The only other temperature knob in the bundle is
  `CLAUDE_CODE_AUTO_MODE_TEMPERATURE`, and it applies only to the auto-mode permission
  classifier.
- The `*_SUPPORTED_CAPABILITIES` environment variables could mark a model as accepting
  temperature. They are ignored on first-party auth (`zD` returns early when `Kl()` is
  true), and they would still send only `?? 1` (verified).
- **Vendor:** on Sonnet 5, sampling parameters are "Removed — 400". The same is true on
  Opus 4.7 and later, Opus 5 / 5.5 and Fable 5 / 5.1. On Sonnet 5.5, non-default values
  400. Sampling parameters are allowed on Haiku 4.5, Sonnet 4.6 and Opus 4.6. The migration
  guide adds: *"If you were using `temperature = 0` for determinism, note that it never
  guaranteed identical outputs on prior models."*

**So temperature 0 on Sonnet 5 cannot be tested. The reason is the API, not a missing
credential.** An API key or `ant auth login` would give temperature 0 only on a *different*
model (Haiku 4.5, Sonnet 4.6), and that is a model change, not the variable the ticket
names. No proxy was substituted.

Where the variance lives, then: the input bytes are identical across runs. The second and
later runs read the whole prompt from cache (#47 §8), so what differs is sampling at the
server's default temperature. There is no client-side source to remove.

### The `sonnet` alias no longer means Sonnet 5

`summary.py`'s `ClaudeCliDriver` maps `claude-sonnet-5` to the alias `sonnet`. With CLI
2.1.285 (installed 2026-09-30 19:18, after #47's grid ran at 02:04), the probe gives
(measured, `modelUsage` from `--output-format json`):

| asked | served | input tokens, #47's 10% cell of `s_afb469f504e7` |
|---|---|---:|
| `claude-sonnet-5` | `claude-sonnet-5` | 1,286 |
| `claude-sonnet-5-5` | `claude-sonnet-5-5` | 902 |
| `sonnet` | **`claude-sonnet-5-5`** | 902 |
| #47's recorded value | — | **1,284** |

#47's count matches Sonnet 5 to within 2 tokens and is far from 5.5. **So #47 ran on Sonnet
5 as it said. But re-running #47's driver today would run Sonnet 5.5 without warning.**
The new driver passes the full model id (`PinnedDriver`). All 312 title calls record
`served: claude-sonnet-5` (measured). The 116 judge calls pass the same pinned id, but their
per-call record does not keep `served`.

### The price #47 used was wrong

The vendor list price for Sonnet 5 is **$2 / $10 per MTok**, with 1-hour cache writes at
2× input ($4) and cache reads at $0.20. #47 used $3 / $15. That was Sonnet 4.6's price.
The $2 schedule reproduces the CLI's own `total_cost_usd` exactly. It does so for #47's
§8 probe (3,840 write + 25 out = $0.015614; 3,840 read + 2 in + 25 out = $0.001022), and it
does so on every recorded call here (measured). **Every list-price figure in #47 is therefore
1.5× too high:** $5.8977 → $3.93; fleet $0.0939/day → **$0.0626/day**, $2.82/month →
$1.88. The ratios between rules do not change.

---

## 3. The instrument (Q4) — settled first

#47's judge was given all 15 titles of a session at once and asked to group them. Three
runs over the same 15 titles gave 4, 1 and 6 groups. The replacement:

- **Pairwise.** Each item is two titles; the verdict is SAME or DIFFERENT. There are 25
  pairs to a call. Pairs are shuffled across calls and sides are swapped at random on each
  repeat, so a verdict cannot lean on its neighbours or on position.
- **Controls in the same batches, blind:** identical strings (must be SAME); titles from
  sessions in *different* repos (should be DIFFERENT); titles from *different* sessions in
  the *same* repo (the hard negative — not ground truth, reported as resolution).
- **Uncertainty from a session-level bootstrap**, because pairs inside one session share
  titles and are not independent.

### Run on #47's own 135 titles

407 pairs × 3 repeats (measured):

| pairs | P(same) | 95% CI (sessions) |
|---|---:|---|
| identical strings (control) | **100%** | 100–100% |
| different repos (control) | **5%** | 1–7% |
| different session, same repo | 12% | 0–24% |
| **100% vs 100% — identical bytes** | **91%** | **81–99%** |
| 75% vs 100% | 88% | 84–93% |
| 50% vs 100% | 80% | 66–91% |
| 25% vs 100% | 73% | 62–83% |
| 10% vs 100% | 62% | 44–79% |

For comparison, #47's grouping judge co-grouped the same 81 identical-bytes pair-repeats
**57%** of the time.

**Headline stability across the three repeats** (measured):

| repeat | pairwise: same bytes | pairwise: 75 v 100 | grouping: same bytes | grouping: 75 v 100 |
|---|---:|---:|---:|---:|
| 0 | 93% | 86% | 52% | 44% |
| 1 | 93% | 86% | 67% | 51% |
| 2 | 89% | 93% | 52% | 47% |

The pairwise headline moves 4 points between repeats. The grouping headline moves 15.

**Face validity.** In the session where the two instruments disagree most
(`s_2ac377ff7f79`: grouping 0%, pairwise 89%), the three whole-file titles were *"Cart
Snapshot Serialization Benchmark and Skill Update"*, *"Cart Snapshot Benchmark and
Skill/Process Update"* and *"Cart Snapshot Per-Server Benchmark and Skill Update"*. A
reader calls these one subject. The grouping judge split them in all three runs.

**Per-pair reliability is not better — the aggregate is.** Fleiss' κ over all pairs is 0.43
pairwise against 0.50 for grouping, and unanimity over three repeats is 66% against 68%.
Both instruments are noisy on individual borderline pairs. The difference is in what the
noise does. The grouping task splits titles *within* a subject whenever it forms more
groups, so its noise pulls the same-bytes rate down: it has a bias, not only variance. The
pairwise judge's noise is centred: its controls sit at 100% and 5%, and its headline holds
to ±2 points across repeats.

**Reading, with its limits.** Measured with this instrument, **the model's own instability
on identical bytes is about 9%, not 43%.** A 75% prefix scores 88% against 91%. The gap is
3 points, inside the repeat-to-repeat spread, so #47's "four times the cost of a stale
prefix" does not survive a better instrument. The prefix gradient does survive: it falls
monotonically to 62% at 10%. Limits: one judge model (Sonnet 5), the same one that wrote
the titles; 9 sessions; the SAME/DIFFERENT line is the judge's, not a human's; no human
labels were collected.

---

## 4. Output shape (Q2)

14 sessions from the 61 eligible, 2.1–33 KB rendered. They are clustered by repo (5 hage,
4 OPS-235530, 3 OPS-231946, 2 build-health) so that hard negatives exist. Four shapes, 4 runs
each, whole file, identical bytes (224 calls, 222 parsed):

- **free**: #45's `TITLE_SYSTEM`, unchanged (under 8 words).
- **noun**: a noun phrase of 2–5 words, no verb, led by the most specific named thing.
- **grounded**: first a verbatim quote of at most 12 words, then a title of at most 6
  words built from that quote's words.
- **slots**: `{"object", "topic"}`, displayed as `object: topic`. `object` alone is scored
  as the **positive control**: a deliberately narrow target, expected to be stable and to
  lose resolution.

### Wording, deterministic (no judge)

| shape | parsed | exact-match pairs | Jaccard distance | distinct strings / session (of 4) | words |
|---|---:|---:|---:|---:|---:|
| free | 56/56 | 6% | 0.492 | 3.64 | 5.9 |
| noun | 56/56 | **36%** | 0.336 | **2.64** | 4.1 |
| grounded | 54/56 | 21% | 0.334 | 2.93 | 4.9 |
| slots | 56/56 | 25% | 0.327 | 2.86 | 5.6 |
| slots.object (control) | 56/56 | 80% | 0.111 | 1.43 | 1.5 |

### Subject, pairwise judge (2 repeats, 494 pairs)

The instrument's test-retest on this grid is 87% unanimous, Fleiss' κ 0.71 (measured).

| shape | P(same), identical bytes | different repos (control) | same repo, other session |
|---|---:|---:|---:|
| free | 82% [73–90] | 0% | 21% [7–33] |
| noun | 87% [78–95] | 0% | **8%** [0–13] |
| grounded | 82% [71–92] | 0% | 8% [0–22] |
| slots | 83% [75–91] | 7% [0–17] | 8% [2–14] |

Paired against free text, session by session (measured):

| shape | mean Δ P(same, identical bytes) | 95% CI | sessions better / worse / tied |
|---|---:|---|---|
| noun | +4 pts | −7 to +17 | 7 / 5 / 2 |
| grounded | −0 pts | −18 to +17 | 6 / 6 / 2 |
| slots | +1 pt | −10 to +11 | 8 / 6 / 0 |

### Reading

- **The grid can see a shape effect: the positive control shows one.** A narrow target is
  visibly more stable (80% exact match, 1.43 distinct strings out of 4). So the null result
  for subject agreement is not a blind method.
- **No constrained shape measurably changes *subject* agreement.** Every CI straddles zero,
  by ±10–18 points. With free text already at 82–91%, the most a shape could win is about
  10–18 points, and this sample can resolve only a very large effect. **This is a
  publishable negative, not "shape does not matter":** an effect of a few points could
  hide here.
- **Every constrained shape cuts *wording* churn. `noun` cuts it most:** exact-match pairs
  go from 6% to 36%, distinct strings per 4 runs from 3.64 to 2.64, and Jaccard distance
  drops by a third.
- **The narrow shapes did not lose resolution. If anything they gained.** Titles of two
  *different* sessions in the same repo were called "same subject" 21% of the time under
  free text, against 8% under each constrained shape. The CIs overlap, so this is a
  direction, not a finding. The likely cause: leading with the most specific named thing
  puts the ticket or file first, and that is what tells two sessions in one repo apart.
- **Grounding in a quote is not a working constraint:** 9 of 54 "verbatim" quotes were not
  in the transcript. A grounding check would have to verify the quote, and 17% would fail.

---

## 5. What a reader sees (Q3)

A cached Subject does not change within one prefix. A reader sees change only at a
recompute. The six sessions below (3.5–16 KB; the budget did not allow the 20–33 KB ones)
were cut at **exactly the points #47's 75% ratio rule would recompute at**: the first
prefix ≥ 1 KB, then each time the prefix falls below 75% of the current size. Each point
was computed twice, free shape (88 calls, 0 failures).

**Recomputes per session: 5, 5, 6, 8, 10, 10** (median 7), from 14 sessions' ratio points
counted without calls: 3 to 12. #47's own table gives 681 calls over 61 sessions, **about
11 per session**. The ticket's "about four" is #47's *input cost* (about four whole-file
passes of tokens), not the number of times the name can change. The count grows as
log(S / 1 KB) / log(4/3): ~8 at 10 KB, ~12 at 30 KB, ~16 at 100 KB. Most recomputes fall
early, while the session is small.

| pairs | P(same subject) | 95% CI (6 sessions) |
|---|---:|---|
| same point, two runs (noise) | 91% | 82–96% |
| **consecutive points (what a reader sees)** | **87%** | 76–92% |
| any earlier point vs the final one | 67% | 37–92% |

- **The displayed string changes at 82% of recomputes** (31 of 38, run 0 → run 0).
- **The subject changes at about 8% of recomputes on the path a reader actually sees**
  (run 0 → run 0, 76 pair-repeats). Over all run combinations the figure is 13.5%.
- **Subject flips per session life, on that path:** 0, 0, 0.5, 0.5, 1 and 1 (mean over
  the two judge repeats). Most sessions show their reader **zero or one subject change**
  and several re-wordings.
- Consecutive (87%) against noise (91%): a 4-point gap, inside both CIs. **At the row, what
  a reader sees at a recompute is mostly re-wording noise and a little real drift. Neither
  is large.**
- **Across a whole life, drift is real and it is the larger term.** An earlier point
  against the final one scores 67%, against 91% for noise. One session scores 25% (its
  subject genuinely moved), and two score 100%. That is the change a recompute exists to
  show.

### Can a deterministic rule hide the re-wording?

A "keep the old string unless the subject changed" rule would remove most of the visible
churn. Without a judge, the only signal is title-to-title distance. The measured
separation of the judge's unanimous verdicts by Jaccard distance:

| pairs | unanimous SAME / DIFFERENT | AUC | SAME pairs with distance ≥ 0.5 | DIFFERENT pairs with distance < 0.5 |
|---|---:|---:|---:|---:|
| reader, consecutive points | 117 / 6 | 0.84 | 29% | 16% |
| shape grid, same bytes + same repo | 255 / 94 | 0.93 | 34% | 6% |

No threshold is proposed. Any cut that keeps most real changes also freezes about a third
of re-wordings, or the reverse. And the reader grid has only 6 unanimous DIFFERENT pairs,
too few to calibrate one. A sticky rule would need a judge call per recompute to remove a
flip rate of about 8%.

---

## 6. Findings that contradict `GLOSSARY.md`, #47 or the ticket

1. **#47's 57% self-agreement floor is an instrument artefact.** On the same titles, a
   pairwise judge with controls gives 91%. #47's "the model's own instability is four
   times the cost of a stale prefix" does not hold: it is 9 points against 3, and the gap
   is inside the noise. #47's §12 item 7 ("the dominant error term in this whole design")
   is wrong in size.
2. **#47's cost figures are 1.5× too high.** It priced Sonnet 5 at $3 / $15. The vendor
   price is $2 / $10, and that reproduces `total_cost_usd` exactly. $0.0939/day becomes
   **$0.0626/day**, and $2.82/month becomes **$1.88/month**.
3. **#47's driver no longer runs the model it names.** `summary.py`'s `ClaudeCliDriver`
   maps `claude-sonnet-5` to the alias `sonnet`, and with CLI 2.1.285 that reaches
   `claude-sonnet-5-5`. #47 itself did run on Sonnet 5 (token fingerprint, §2). A re-run
   today would silently change model.
4. **The ticket's "about four recomputes per session life" is about 11** (681 / 61). The
   "four" is whole-file input passes.
5. **"A `temperature: 0` run is the first thing to try"** cannot be done on this model. The
   API rejects the parameter (§2).
6. `GLOSSARY.md`'s line for Activity, *"the same bytes do not give the same sentence
   twice"*, is confirmed for Subject strings (6% exact match). But it must not be read as
   "the same bytes do not give the same subject": they do, 82–91% of the time.

---

## 7. What I could not settle

- **Temperature 0 on Sonnet 5.** Not possible on this model through any path (§2). The
  nearest honest test, temperature 0 on Haiku 4.5 or Sonnet 4.6 through the SDK, needs
  `ANTHROPIC_API_KEY` or `ant auth login`, and it is a model change, not the variable asked
  about.
- **A human-labelled ground truth.** Every "same subject" here is the judge's (Sonnet 5,
  the same model that wrote the titles). The controls bound its behaviour; they do not
  calibrate it against a person. A 50-pair human label set would be the next instrument
  step.
- **A small shape effect.** ±10–18 point CIs on 14 sessions. Resolving a 5-point effect
  would take about 4× the sessions and a judge at 3 repeats, roughly $6–8 at these prices.
- **Whether `noun` also cuts re-wording at a *recompute*,** not only on identical bytes.
  The reader grid ran on free text only.
- **The 20–100 KB sessions in the reader grid** were left out for budget. They have more
  recomputes (10–16) and the most drift.
- **Different judge sample sizes across grids.** #47's titles were judged at 3 repeats, the
  new grids at 2. Test-retest was 66% unanimous on #47's grid (many borderline prefix
  pairs) and 81–87% on the new ones.
