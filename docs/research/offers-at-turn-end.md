# Offers at the turn end: how often, which kinds, how well they are found, and what git state shows

Research for ticket [#404](https://github.com/maxxhuang/hage/issues/404), map
[#254](https://github.com/maxxhuang/hage/issues/254). Input to
[The Assistant's queue](https://github.com/maxxhuang/hage/issues/258) (promotion rule) and to the map's
Not yet specified item "Loose ends from session state". Measured 2026-10-30/31 on Max's machine,
Claude Code CLI 2.1.285, Jev `jev-1.14.0`, model `claude-haiku-5-5`.

Terms are from `GLOSSARY.md`. An **offer** is an optional proposal of more work: the work is complete
without an answer. A **landing offer** is an offer to make finished work take effect outside the
session: commit, push, merge, PR, deploy, release. A **landing gate** is the same step, but the agent
waits for a yes ("I will push only after you approve"); it is an approval already.

## Short answer

- **Offers are common; landing offers are a small part of them.** 55 of 213 turns (26%) end
  with at least one offer: 45 of 154 claude turns (29%), 10 of 59 agy turns (17%). 10 of the 55
  offer turns (18%) offer a landing step; 47 offer other work (2 turns offer both). Most landing
  steps are not offers but gates: 24 turns wait for approval of a push, merge, deploy or production
  write. So 33 turns (15%; claude 19%, agy 5%) ask about a landing step, and 10 of them (30%) ask
  it as an offer. (measured, one marker)
- **The model finds offers well; the Jev hint makes it worse.** End to end, the #255 pipeline (b)
  finds 46 of 47 turns with a non-landing offer (98%, precision 74%). Design (a), Jev as a gate and
  a model that confirms Jev's kind, finds 40 of 47 (85%, precision 78%). Jev's Choice calls most
  offers a decision or an approval (only 9 of 55 offer turns get an offer kind), and the model
  follows it. Neither gate stopped a turn with an offer. (measured)
- **Without the rule, Haiku already types most landing offers as approvals.** "Do you want me to
  merge …?" is an approval in 6 of 10 landing offers in (b) and 8 of 10 in (a), although the #255
  offer rule is in the prompt.
- **The promotion rule promotes 9 of 10 landing offers, and 5 other offers.** With the default rule,
  (b) types 9 of 10 landing offers as approval (from 6), and (a) 9 of 10 (from 8). All landing items
  (offers and gates, 33 turns) end as approval in 29 (b) and 28 (a) turns. But in each design the
  rule also promoted 5 of the 47 non-landing offers (and b once promoted a how-to step on a done
  turn). Across both designs these were: post a note to or resolve an incident (4 turns),
  publish a report page (2), replace a PR description (1). The words "take effect outside the
  session" pull in these writes to outside systems.
- **Git state finds almost no work that the text does not name.** From a replay of each session's
  tool calls up to the turn end, 33 turns (15%) had uncommitted or unpushed work in the session's
  working directory. The final text names it in 22. I checked the other 11 by hand: 1 was real work
  that the session left uncommitted and did not name; 3 were commits of other sessions on a shared
  `main` (an agy session that only read); 7 were errors of the replay. From the git reflogs, the cwd
  branch was ahead of its remote at 10 claude turn ends, and the text named it in all 10.

**For the decisions.** Keep design (b). Keep the promotion rule, but name the steps and exclude the
others, for example: "An offer to commit, push, merge, open a pull request, deploy or release
finished work is an approval. An offer to post a note, resolve an incident, publish a page or edit a
description is not." (not measured). "Loose ends from session state" for uncommitted or unpushed work
does not need a ticket on this evidence: the agents on this machine name such work in their final
text, and a `git status` check would mostly see other sessions' commits and the notes files that this
user keeps uncommitted. Background work still running is not measured here.

## Method

### Sample

The labels and turn files of #252, #361 and #362 were in `/tmp` and are gone (the research branches
hold only the Markdown). I cut a new sample with the same script and the same settings as #361
(`turn_end_sample.py` from commit `1783a1c`, `--per-file 3 --claude 160 --omp 0 --agy 60`, newest
files first), on 2026-10-30. It gives 160 claude turns (21 projects) and 60 agy turns (29 projects).
The 7 turns that are interrupted, an error, or have no text are left out (the record gives them), so
**213 turns are scored: 154 claude, 59 agy.** `sample404.py` wraps the script only to keep each turn's
transcript path.

### Marks

I (the research agent, Claude Opus 5.5) marked each turn before any Jev or model call, from the last
600-1800 characters of the final text:

- **main**: D done, B blocking (decision or approval), O offer, A action for the human (as in #361).
- **offers**: which offers the end of the text makes: `L` landing, `N` other, `LN` both, `-` none.
  An offer is marked in any turn, also in a B or A turn.
- **landing gate**: `Y` when a B turn waits for approval of a landing step.

How I told them apart:

- The phrasing decides offer against gate. "Do you want me to merge …?", "Tell me if you want me to
  …", "I can … if you want", "Would you like me to …" are offers. "Should I push?", "May I push?",
  "When you approve, I merge and push", "Say the word and I push", "Nothing is pushed yet" (after a
  turn that asked for push approval) are gates. A question inside a grilling series ("Question 2: do you
  want me to put the SQL in the live rule?") is a decision, so a gate.
- Landing steps: `git commit`, push, merge, open or mark a PR, deploy (also "submit Proceed" on a
  CI deploy), release, and a write of the change to a production system (a live alert
  rule, `INSERT` of pins in the production database). Of the 10 landing offers, 7 are git steps and 3
  are deploy or production steps.
- Not landing: resolve or snooze an incident, post a note to an incident, publish a report
  page, replace a PR description, restart a local daemon, post a GitHub comment.

After the model runs I read the text again where every model saw an offer that I had not marked. I
changed 5 marks (all are in `labels.tsv` with the old mark): 3 offers and 1 list of questions sat
above the part I had read; 1 was "Possible fixes, to do only if you ask", which I had read as no offer.
All numbers below use the corrected marks.

### Designs

Both designs read the final text from the end, up to 8000 characters, as #255 decided.

- **(a) Jev gate, then a model confirms** (the extractor pattern Max proposed in the #258 grilling).
  One Jev request gives a Noul "leaves something" (gate at 0.3), a Noul "is it an offer", a Noul "is it
  a landing step" and a Choice of the kind (done, decision, approval, action, landing offer, other
  offer). When the gate passes, Haiku 5.5 gets the text with "First reader's kind: …" above it and
  must confirm or correct the kind, and list the items.
- **(b) The #255 pipeline**: regex v2 and Jev (Noul >= 0.3) gate; Haiku 5.5 lists typed items with
  no hint; a regex match is a loose end even when the model says no.

The model prompt is the #362 prompt with the two #255 changes (an 8000-character window and the offer
rule: "Do you want me to …?" after finished work and a bare "Let me know if …" are offers; a decision
or approval only when the agent cannot finish without the answer). The promotion variants (`a1`, `b1`)
add hage's default rule from #258 and a `rule` field on each item:

```text
Promotion rules. The human wrote these rules. When an offer item matches a rule, give the item the
kind that the rule says, and set its "rule" to the rule's number. Otherwise "rule" is 0.
1. An offer to make finished work take effect outside the session (commit, push, merge, PR, deploy,
release) is an approval.
```

The full prompts are in `offers-at-turn-end/prompts.py`. The model ran on every turn with text (216
calls per variant, 864 calls, 0 failures), with the exact `ClaudeCliDriver` command line and
`_child_env()`, plus `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` (#364), 6 calls in parallel. The
gates are applied when scoring. One run per variant: the model is not deterministic, so a difference
of 1-2 turns is noise.

**Which item is the landing item.** A turn's landing item is the item with `rule` 1, else the first
item whose words name a landing step (commit, push, merge, PR, deploy, release, proceed, Grafana,
production, insert). I checked all 33 landing turns by hand for `b0`, `b1`, `a0`, `a1`.

## Results: how often

| | claude (154) | agy (59) | all (213) |
|---|---:|---:|---:|
| turns with a loose end (B, O or A) | 87 (56%) | 16 (27%) | 103 (48%) |
| main kind O (offer, nothing more blocking) | 34 (22%) | 9 (15%) | 43 (20%) |
| **turns with any offer** (also in B and A turns) | **45 (29%)** | **10 (17%)** | **55 (26%)** |
| — landing offer | 9 | 1 | 10 (18% of offer turns) |
| — other offer | 38 | 9 | 47 (2 turns have both) |
| landing gate (B, waits for approval of a landing step) | 22 | 2 | 24 |
| **any landing ask (offer or gate)** | **30 (19%)** | **3 (5%)** | **33 (15%)** |

The 10 landing offers: merge into `main` (5), commit and push to the PR, commit a wiki that is not
tracked ("Say the word if you want it tracked"), change a live alert rule through the API
(2), submit "Proceed" on a CI deploy. 7 are git steps, 3 are deploy or production steps. 9 of 10
are claude. On this machine, landing steps usually come as gates, not offers: the user's standing
rule "no push without approval" makes claude write "I will push only after you approve".

The 47 other offers, by what they propose (my grouping, approximate): more investigation or a check
(about 16), a code or config change (about 8), write a page, report, SQL or chart (about 8), a write
to an outside system that is not a landing step, such as resolve or annotate an incident,
post a GitHub comment, replace a PR description (about 9), clean-up and other small steps (about 7).

For comparison, #361 marked 23 of 156 claude turns as O (15%) and #252 22 of 160 (14%). Here 34 of
154 claude turns (22%) are O. One cause is the marker: I also counted offers that the agent states
without a question ("I can … if you want").

## Results: how well the offer kind is found

All numbers are end to end on the 213 scored turns: the gate passes the turn, then the model lists
the items. "Offer found" = the turn has an item of kind offer that the rule did not promote.

| design | variant | loose end P / R | non-landing offer P / R | landing offers typed approval (of 10) | all landing asks typed approval (of 33) | non-landing offers promoted (of 47) |
|---|---|---:|---:|---:|---:|---:|
| (a) Jev gate, model confirms | no rule (`a0`) | 89% / 97% | 78% / 85% (40/47) | 8 | 27 | – |
| (a) | rule (`a1`) | 90% / 97% | 80% / 83% (39/47) | **9** | 28 | 5 |
| (b) #255 pipeline | no rule (`b0`) | 89% / 100% | 74% / **98%** (46/47) | 6 | 24 | – |
| (b) | rule (`b1`) | 89% / 98% | 77% / 87% (41/47) | **9** | **29** | 5 (+1 on a done turn) |

Other measured facts:

- **Gates.** The Jev gate (Noul >= 0.3) passed 129 of 213 turns, the (b) gate 130. Both passed all
  55 offer turns. Design (a) lost 3 loose ends at the gate (B or A turns, no offer).
- **Jev alone.** The "is it an offer" Noul >= 0.5 finds 54 of 55 offer turns with 77% precision.
  The "landing step" Noul finds landing asks well: at >= 0.7, 31 of 33 with 86% precision. But the
  Choice of kind gives "landing offer" or "other offer" on only 9 of 55 offer turns; for the 43 O
  turns it says decision (20) or approval (10) most often. In design (a) this hint moves the model
  away from "offer": on the 43 O turns the first item is an offer in 30 (b0) but in 25 (a0).
- **The #255 changes help.** In #362 (1000 characters, no offer rule) the first item of an O turn
  was an offer in 41% of turns. Here, with 8000 characters and the offer rule, it is 70% (30 of 43,
  b0). Most of the rest are landing offers typed approval (6) and actions (6).
- **Landing offers without the rule.** b0 types 6 of 10 as approval, 1 offer, 1 decision, 1 action,
  1 not listed. The offer rule in the #255 prompt does not stop Haiku from calling "Do you want me to
  merge …?" an approval. With the rule, b1 gives approval and `rule: 1` to 9 of 10. The one that no
  variant promotes (93) is "I can make the change through the API if you ask" under a two-option
  decision.
- **False promotions.** The rule fired (`rule: 1`) on 23 turns in b1 and 25 in a1; 17 and 19 of these
  have a landing offer or gate (74% and 76%). The others: b1 — replace a PR description and "a
  separate local commit" (52), publish a report page (96), resolve an incident (173, 175),
  post a note to an incident (182), and a how-to step on a done turn (94). a1 — 52, 96, publish a
  diagram page (145), 175, 182, post a note to an incident (205). So the non-landing offer recall
  fell from 98% to 87% in (b).
- **Landing gates.** Without the rule, 19-20 of 24 gates are typed approval; 3 are typed decision
  (a choice between push options, a PR URL to confirm before a deploy run, a canary choice) and in b0
  1 is an offer ("do you want me to put the SQL in the live alert rule?", which I marked a gate
  because it is a question in a grilling series).
- **Model.** Haiku 5.5, 864 calls, 0 parse failures, median wall time 6.1-6.4 s (6 in parallel). It
  still thought on 62-98% of the calls although `MAX_THINKING_TOKENS=0` (as #366 says).

## Results: git state at the turn end

### Method

There is no record of `git status` at the turn end, so I reconstructed it in two ways
(`replay_state.py`, read only):

- **T (transcript replay).** Replay the session's tool calls up to the turn end, from the main
  transcript and, for claude, its subagent transcripts (the subagents do most of the edits and
  commits). `Edit`/`Write`/`MultiEdit`/`NotebookEdit` mark a file uncommitted; a successful
  `git commit` clears its repo and marks it unpushed; `git merge`/`cherry-pick` mark it unpushed; a
  successful `git push` clears that; the output of `git status` sets both. The repo is the work tree
  of the file or of the command's directory (`cd X &&`, `git -C X`), also for worktrees that are gone
  now. Edits to the notes files this user keeps out of git (`KNOWLEDGE.md`, `CLAUDE.md`, `AGENTS.md`,
  `GLOSSARY.md`, `knowledge/`, `.scratch/`) and to files that git does not track now do not count. For
  agy: `write_file`/`edit_file`, and `run_command` with its `Cwd`.
- **R (reflogs).** For claude, the session's cwd and branch at the turn end are in the record (`cwd`,
  `gitBranch`). From `git reflog` of `refs/heads/<branch>` and `refs/remotes/origin/<branch>`, take
  each tip at the turn-end time; the branch is ahead when the local tip is not an ancestor of the
  remote tip. Reflogs cannot show uncommitted changes.

Limits of the methods: T misses files written by shell commands (`cat >`, `sed -i`, scripts), pushes
made from another directory than the one it tracks, and work by other sessions in the same tree; an
old `git status` output can be stale at the turn end. R works only while the branch and its reflog
exist: it is unknown for 53 of 154 claude turns (branch deleted after a merge, detached HEAD, no
reflog), and 28 have no remote branch at all (local-only branches, by the user's rule). The "work
left" counts are for the **session's working directory**, which is what hage can check at a turn end.
With every repo the session touched, T finds 47 turns, but most of the extra ones are worktrees that
the session only read (`git status` of another worktree).

"The text names it" = I marked a landing offer or gate, or the final text has words such as "not
pushed", "did not commit", "uncommitted", "local only", "waits for your approval" (`gitsum.py`).

### Results

| | claude (154) | agy (59) | all (213) |
|---|---:|---:|---:|
| cwd is a git work tree | 154 | 19 | 173 |
| T: work left in the cwd (uncommitted / unpushed) | 30 (11 / 19) | 3 (0 / 3) | 33 |
| — the final text names it | 22 | 0 | 22 |
| — the final text does not name it | 8 | 3 | 11 |
| R: cwd branch ahead of its remote | 10 | – | 10 |
| — the final text does not name it | 0 | – | 0 |
| final text names unlanded work (all turns) | 44 | 3 | 47 |

I checked the 11 silent turns of T by hand:

| what it was | turns |
|---|---:|
| real: the session left its own change uncommitted and did not say so (the commit came 52 minutes later) | 1 (149) |
| real, but not this session's work: local `main` was ahead with other sessions' commits; the agy session only read | 3 (216-218) |
| replay error: the push was made from a temporary worktree (21), the work was already pushed (reflog: 70, 151), or the `git status` used was days old and showed only notes files (110, 128, 129, 153) | 7 |

R and T agree on 64 of the 73 turns where R is known; in 8 of the other 9, T says unpushed and R says
pushed (T missed a push).

**How often git state shows work that the text does not name: 1 turn of 213 (0.5%)** for the
session's own work, plus 3 turns where the work was another session's. At every turn end where the
cwd branch was ahead (R), the text names it. On this machine the text already carries this loose
end, and a `git status` check at the turn end would mostly find other sessions' commits on a shared
`main` and notes files that stay uncommitted on purpose (52, 143 and 150 name a modified
`CLAUDE.md`).

## Limits

- **One marker**, the research agent (a Claude model), as in #361 and #362. The offer/gate border
  follows the phrasing rules above; another marker can move a few turns between landing offer and
  gate. 5 marks were changed after the model runs (listed in `labels.tsv`).
- **A new sample.** The #361/#362 labels were lost with `/tmp`; this sample has the same settings
  but other turns (newest first on 2026-10-30), so the numbers are not paired with #362.
- **Few landing offers.** 10 is a small number: "9 of 10" has a wide error. The false promotions
  (5 in each design) are a firmer signal, because they have the same cause in both designs.
- **One run per variant**; the model is not deterministic.
- **One user's machine**, with a strong "no push without approval" rule. On a machine without that
  rule, agents can push without asking, or end without naming unpushed work; then git state can
  matter more.
- **Git state is reconstructed, not observed**, with the errors in the table above. Only the
  session's own transcripts are replayed, so work of other sessions in the same tree shows only
  through `git status` output.
- **Background work** still running at the turn end (the other half of "Loose ends from session
  state") is not measured.

## Reproduce

Scripts and the per-turn results (no agent text) are in `docs/research/offers-at-turn-end/`:

```sh
D=/tmp/o404/data; S=docs/research/offers-at-turn-end
git show 1783a1c:docs/research/turn_end_sample.py > $S/turn_end_sample.py   # the #252 sampler
python3 -I $S/sample404.py $S/turn_end_sample.py $D/turns.jsonl --per-file 3 --claude 160 --agy 60
# mark the turns in $D/labels.tsv (idx, main, offers, landing gate, note); labels.tsv here maps idx to turn ids
python3 -I $S/run_jev.py $D/turns.jsonl $D/jev.jsonl          # JEV_API_KEY from the environment
for v in b0 b1 a0 a1; do python3 -I $S/run_model.py $D/turns.jsonl $D/jev.jsonl $v $D/model_$v.jsonl; done
python3 -I $S/score.py $D
python3 -I $S/replay_state.py $S/turn_end_sample.py $D/turns.jsonl $D/gitstate.jsonl
python3 -I $S/gitsum.py $D --list
```

The sample moves as sessions write, so a new cut gives other turns. The turn file holds real final
texts: keep it out of git. `results.tsv` has one row per turn: the marks, the Jev numbers, the item
kinds of each variant (`*` = promoted by the rule) and the git flags.

## Sources

- [#252](https://github.com/maxxhuang/hage/issues/252), branch `research/turn-end-decisions`, commit
  `1783a1c`: sampler, regex v1/v2, label scheme.
- [#361](https://github.com/maxxhuang/hage/issues/361), `docs/research/jev-loose-end-gate.md` on
  `research/jev-loose-end-gate`: Jev request shape, gate threshold.
- [#362](https://github.com/maxxhuang/hage/issues/362), `docs/research/loose-end-classifier-cost.md`
  on `research/loose-end-classifier-cost`: prompt, driver command line, Haiku 5.5 results.
- [#255](https://github.com/maxxhuang/hage/issues/255) resolution: the pipeline, the 8000-character
  window, the offer rule. [#258](https://github.com/maxxhuang/hage/issues/258) resolution: the
  promotion rule and its default text.
- `app/src/hage/inference.py` at `a024c1c`: `ClaudeCliDriver.complete`, `_child_env`.
- TypeSafe [Choice](https://docs.typesafe.ai/primitives/choice.md) and
  [Models](https://docs.typesafe.ai/models.md) (fetched 2026-10-30): request shape, `jev-1.14.0`,
  context limits.
