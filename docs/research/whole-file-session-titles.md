# A session title over the whole transcript — what it costs and whether it is better

> Published to `main` 2026-09-30 from branch `research/45-whole-file-title`
> (`1086fc7`), which also holds the throwaway driver `title_cost.py` (not in the public
> tree) that produced every measurement here. This is the research report behind ticket
> [#45](https://github.com/maxxhuang/hage/issues/45). Wiki cross-links are written
> `[[page-name]]` and have no target here.


Research report for ticket
[#45](https://github.com/maxxhuang/hage/issues/45), raised out of
[#33](https://github.com/maxxhuang/hage/issues/33) and built on the measurements in
[#44](https://github.com/maxxhuang/hage/issues/44). Wiki cross-links are written
`[[page-name]]` and have no target in this directory.

**Question.** Can a useful session title be inferred from the *entire* transcript
rather than its tail, and is the cost defensible?

---

## Verdict — yes, and the price is $0.70 a fleet pass, not $45

**The ticket's cost estimate is wrong by a factor of ~94, in hage's favour.** It priced
the raw JSONL bytes. Nobody would send the raw JSONL bytes. Running the *whole* file
through `claude_updates` / `omp_updates` and the renderer that `summary.py` already uses
for the tail turns **185.5 MB into 2.37 MB** — a 98.7% reduction, measured over all 122
transcripts — because the adapters drop the record types and tool payloads that make a
transcript large, and keep the prose that makes it meaningful.

| | ticket's estimate | **measured** |
|---|---|---|
| Fleet input, whole file | ~45.0 M tokens | **0.698 M tokens** |
| One pass, `claude-haiku-4-5` | ~$45 | **$0.70** |
| One pass, `claude-sonnet-5` | ~$90 | **$1.40** |
| On the Batch API (Haiku / Sonnet) | ~$22 | **$0.35 / $0.70** |
| Sessions over a 200K window | 46 of 121 | **0 of 122** |
| Sessions over a 1M window | 11 | **0** |

**There is no context-window wall, so there is no map-reduce problem.** The largest
session on this machine — 31.3 MB raw, 15,351 records — renders to 441,613 bytes,
**130,269 tokens**, which fits Haiku 4.5's 200K window with 35% to spare.

**And the output is better where it matters.** On the five sampled sessions above ~8 KB
rendered, the whole-file title names the session's subject and the tail summary names
its last digression. They are not confusable:

| session | whole-file title | tail summary (same model, same run) |
|---|---|---|
| `s_a21470e08692` | **AutoScale percent spike for Acme upstream EU** | *Documenting load-balancer drain procedures to mark nodes unhealthy for testing.* |
| `s_891ded6210c4` | **Cart serialization codec benchmarking matrix** | *Removed deprecated protobuf codec configs, reduced matrix from seven to five.* |
| `s_a932f2866169` | **Avro and Thrift codec fixes for Cart serialization** | *Aggregating JMH results from `real-serialization-test-in-real-cart/` directories.* |
| `s_9380a44aa33f` | **Agent session manager application design** | *unclear from the tail* |

That is the ticket's own test — *"if a human cannot tell them apart, the answer is no"* —
and a human can tell them apart at a glance.

**Three things temper it, and they are the recommendation in §9:**

1. Below ~1 KB of rendered transcript the whole file **is** the tail, and the two calls
   return the same sentence. **61 of 122 sessions (50%) render to under 1 KB**; only
   **43 of 122 (35%) render to over 8 KB**, which is the band where the whole file pays.
2. The title is not a stable function of its input — 3 runs gave 3 distinct titles in 3
   of 10 sessions — so it must be cached, and a derivation over a *growing* file is the
   exact shape `GLOSSARY.md` forbids caching. §7 states the only rule that survives.
3. The free in-code signals are **not** a substitute — but they are not nothing either,
   and they fail in the *opposite* places from the model (§8).

---

## Evidence levels

- **(measured)** — I ran it on this machine, 2026-09-29, and the numbers are from the
  run's own JSON.
- **(verified)** — I confirmed it against a first-party document or the live tool.
- **(vendor)** — Anthropic's published price or limit. I did not verify it.

**Spent on this research: $2.2351 over 146 model calls**, all through
`claude -p --model haiku|sonnet` on existing Claude Code auth. Every dollar figure in
this page that is labelled *measured* is the driver's own `total_cost_usd`; every
figure labelled *list* is Anthropic's price list applied to measured token counts, and
§2 explains why those two differ by 2×.

### The thing I could not do, stated plainly

**`messages.count_tokens` was unavailable.** There is no `ANTHROPIC_API_KEY` on this
machine **(verified)**, and the `ant` CLI is not installed — `which ant` → not found,
`ant auth status` → command not found **(verified)** — so the OAuth-profile path the
SDKs fall back to does not exist either. #44 asked for `count_tokens` explicitly and it
could not be honoured.

**The substitute, and its caveat.** Every token count here is
`usage.input_tokens + cache_creation_input_tokens + cache_read_input_tokens` read back
out of `claude -p --output-format json`, with the empty-prompt preamble subtracted.
`modelUsage` reports `"canonicalModel": "claude-haiku-4-5"`, `"provider": "firstParty"`,
`"costBasis": "list"` **(measured)**, and the arithmetic below reconciles to list price
to the cent, so these are the model's own token counts and not an estimator. What they
are **not** is a count of the request an SDK client would send — the CLI wraps the
payload in its own harness, and the 757-token residual in §2 is that wrapper.

---

## 1. The measurement that changes the answer: raw bytes are not the payload

The ticket priced 184.4 MB of transcript. The fleet as measured today **(measured)**:

| | bytes | median | p90 | max |
|---|---|---|---|---|
| **raw JSONL** | 185,543,202 | 319,610 | 3,716,550 | 31,260,742 |
| **normalized, unclipped** | 33,105,618 (17.8%) | 1,452 | 440,007 | 16,145,906 |
| **normalized + clipped** (what `render()` already does) | **2,366,419 (1.3%)** | **1,035** | 45,589 | 441,613 |

122 transcripts with a file on disk, out of 145 daemon rows. Normalizing and rendering
all 185 MB takes **0.8 s for the whole fleet, 1.6 ms/session median (measured)** — the
whole-file read is not a latency problem either.

The 98.7% reduction comes from three places, and only the third is a choice:

1. **Record types the adapters do not model.** The 31.3 MB session is 15,351 records:
   5,340 `attachment`, 2,092 `system`, 1,384 `queue-operation`, 726 `mode`, 726
   `permission-mode`, 727 `last-prompt`, 695 `file-history-snapshot` — **11,692 of
   15,351 lines (76%) are not conversation at all** and `claude_updates` returns nothing
   for them **(measured)**.
2. **Tool results.** `claude_updates` turns a `tool_result` block into
   `{sessionUpdate: "tool_call_update", status}` and discards the payload. That is where
   the megabytes live.
3. **`render()`'s clipping** — 400 chars of a user message, 500 of an agent message, 200
   of thinking, 90 of a tool-argument gist. This is the only lossy choice hage makes,
   and it costs a further 14× (33.1 MB → 2.37 MB).

**This is not a new parser.** `title_cost.py` imports `normalize` (which is
`claude_updates` / `omp_updates`), `render`, `select_turns`, `tail_records`, the driver
and the tail's own system prompt from `summary.py`. The whole-file path and the tail path
differ only in which byte range they hand to the same renderer — which is what makes the
comparison in §5 a fair one, and it is the reason `summary.py` is fetched rather than
copied (§10).

---

## 2. Bytes per token, measured — and a second `claude -p` cost trap

#43 used 4.1 bytes/token. That number is **wrong for every material in this pipeline**,
and wrong in the expensive direction for raw bytes.

Calibration: 18 calls, five payloads at 0 / 32 KB / 128 KB over the two largest
transcripts, three byte-forms each, `claude-haiku-4-5` **(measured)**.

| material | bytes/token (median) | min | max |
|---|---|---|---|
| **raw JSONL** | **2.81** | 2.58 | 2.92 |
| rendered, unclipped | 3.33 | 2.97 | 3.37 |
| **rendered, clipped** | **3.39** | 3.35 | 3.43 |

Raw JSONL is dense in punctuation and tokenizes ~46% worse than the ratio #43 assumed.
So **the ticket's own framing is under-costed, not over-costed**: 185.5 MB of raw JSONL
is **66.0 M tokens, $66 a pass on Haiku and $132 on Sonnet** at list, not $45/$90. The
only reason the answer is cheap is that the raw bytes are never the payload.

The empty-payload preamble is **757 tokens (measured)**, six identical observations —
close to the 770 #44 recorded, and the residual of the trimmed invocation
(`--tools "" --system-prompt <ours> --setting-sources "" --strict-mcp-config
--mcp-config '{"mcpServers":{}}' --disable-slash-commands --no-session-persistence`,
`MAX_THINKING_TOKENS=0`, `CLAUDE_CODE_*` stripped from the child environment).

### The new trap: `claude -p` bills large payloads at 2× list

#44 recorded that an untrimmed `claude -p` overstates cost 21×. There is a second,
smaller, *independent* inflation that survives the trimming. One 64 KB payload, full
usage **(measured)**:

```json
"usage": {
  "input_tokens": 3,
  "cache_creation_input_tokens": 21965,
  "cache_read_input_tokens": 0,
  "output_tokens": 4,
  "cache_creation": { "ephemeral_1h_input_tokens": 21965, "ephemeral_5m_input_tokens": 0 }
},
"total_cost_usd": 0.043953,
"modelUsage": { "claude-haiku-4-5-20251001": { "costBasis": "list", ... } }
```

The CLI wrote the whole payload into a **one-hour** ephemeral prompt cache. A 1h cache
write is billed at **2× the base input rate (vendor)**, so 21,965 tokens cost
`21965 × $2.00/MTok + 4 × $5.00/MTok = $0.043953` — which is the reported figure to the
cent. A small payload behaves differently: 2,985 input tokens, `cache_creation: 0`,
`$0.003005` = exactly `2985 × $1.00/MTok + 4 × $5.00/MTok` **(measured)**.

So: **the measured dollar figures in §5–§7 are 2× what an SDK client sending the same
tokens once would pay**, and every "list" figure in this page is the correct one for a
product decision. It also means the CLI is an actively misleading instrument for
benchmarking a *one-shot* pass, in a way that the 21× trap does not cover — and the
inflation only shows up above the minimum cacheable prefix, so it is invisible on the
small payloads #44 measured.

**Prices used (vendor**, Anthropic list, confirmed 2026-09-29**)**: Haiku 4.5
$1.00/$5.00 per MTok, 200K context; Sonnet 5 $2.00/$10.00 per MTok, 1M context; Batch
API 50%.

---

## 3. Real token counts and real price, per session and per fleet pass

Fleet totals, from the census × the measured ratio for each material **(measured
tokens, list prices)**:

| payload | tokens | Haiku | Sonnet 5 | Haiku/Batch | Sonnet/Batch |
|---|---|---|---|---|---|
| raw JSONL (the ticket's framing) | 66,029,609 | $66.03 | $132.06 | $33.01 | $66.03 |
| rendered, unclipped | 9,941,627 | $9.94 | $19.88 | $4.97 | $9.94 |
| **rendered, clipped — the implementable one** | **698,059** | **$0.70** | **$1.40** | **$0.35** | **$0.70** |
| *tail, N=12, for comparison (#44)* | *~0.13 M* | *$0.13* | *$0.26* | *$0.06* | *$0.13* |

Output is negligible: ~40 tokens × 122 sessions ≈ 4,880 tokens, under $0.03 either way.

Per session, rendered-clipped **(measured)**:

| | tokens |
|---|---|
| median | **305** |
| p90 | 13,448 |
| max | **130,269** |

**The median session's whole transcript is smaller than a 12-record tail.** #44 measured
the tail at a 1,036-token median *including* the 757-token preamble — ~280 tokens of
payload. For half the fleet, "whole file" and "tail" are the same bytes and the choice
is free. The distribution is what costs money: the whole-file pass is ~5× the tail pass
in total, and all of that 5× lives in the top decile.

**Latency is unchanged (measured)**, over the 10-session sample: whole-file median
**3.88 s/call** wall, tail **3.95 s**; Sonnet 4.33 s vs 4.08 s. #44's finding holds —
~2.3 s of that is node startup, and payload size is lost in the noise up to 130K tokens.
Whole-file titling does not cost latency. It costs input tokens, and not many.

---

## 4. Above the context window — the problem does not arise, and chunking makes things worse

**Measured, clipped: 0 of 122 sessions exceed 200K tokens; the maximum is 130,269.**
Unclipped, 6 of 122 exceed 200K and 2 exceed 1M (max 4.85 M). Raw, 52 exceed 200K and 18
exceed 1M — correcting the ticket's 46 and 11 upward, for a framing that is moot.

So map-reduce is **not required** for any session on this machine, at either model tier,
as long as the transcript goes through the adapters first. I tested it anyway, because
the ticket asked whether chunking multiplies invention.

`s_a932f2866169` (11.7 MB raw, 175 KB rendered), 6 chunks of 32 KB, 3 repeats
**(measured)**. The chunk prompt says *"Do not describe progress or completion."*

**7 of 18 chunk notes (39%) contain a completion claim anyway.** Verbatim:

```
Thrift serialization codec blocker fixes validated in full sweep; re-sweep confirms
  8→0 blockers fixed, skill enhanced for grouped host runs
Avro codec issues analyzed, identified, and fixed: 3 blockers resolved via
  workarounds, 1 unfixable (database-coupled); fixes validated in full snapshot sweep.
Trimmed verbose comments from 33 Java benchmark files; verified code unchanged;
  compiled successfully; committed to PR #18342.
Avro codec issues identified, analyzed, fixed and verified in sweep test
```

That is **[[llm-summaries-of-agent-transcripts]]**'s completion-claim failure at 6× the
rate of exposure: one call produces one statement to check, six calls produce six, and
the reducer sees only the six. It is the same failure #44 found in the `cart-serde`
roll-up — *"the danger is not the roll-up line, it is the 33 lines under it"* — arrived
at from the opposite direction.

**Two honest qualifications.** First, none of the three reduced titles carried a
completion word, and none contained an invention: *"Avro"* appears 658 times in that
transcript, *"ThreadSafeAvro"* 138 **(measured)**, so the notes named real things.
Second, the single-call titles for the same session were no more stable — 3 distinct in
3 runs either way:

```
map-reduce  ->  Debug and fix serialization codec blockers across frameworks
                Serialize and benchmark Avro codec snapshot sweep
                Serialization codec fixes and snapshot sweep verification
single call ->  Avro and Thrift codec fixes for Cart serialization
                Cart serialization codec benchmark analysis and fixes
                Avro and Thrift codec serialization blockers
```

So the measured objection to map-reduce is not that its title is worse. It is that it
manufactures 18 unverifiable intermediate claims to produce one title that a single call
produces from the evidence directly — **for a session that never needed chunking**.

---

## 5. Is the output better than the tail summary?

Ten sessions spanning the rendered-size distribution, 3 repeats each of both the
whole-file title and the tail summary, Haiku 4.5; four of them repeated on Sonnet 5.
60 + 24 calls, $0.6023 + $0.2583 **(measured)**.

### It depends entirely on size, and the crossover is visible

**Under ~1 KB rendered — identical, because it is the same input.** `s_fe6094ac1b55`
(399 bytes, 7 records) gave *"Marker file creation in temporary directory"* against the
tail's *"Marker file creation"*, three times each, with no variation. The whole-file call
is not wrong here; it is pointless.

**Over ~8 KB rendered — different, and the whole-file one is the title.** The four rows
in the verdict table are the evidence. The clearest is `s_a21470e08692`
(OPS-231946, 24.8 KB rendered, 349 records):

```
WHOLE   AutoScale percent spike for Acme upstream EU
        AutoScale Acme auto scale percent diagnosis
        AutoScale Acme load test QPS selection
TAIL    Documenting load-balancer drain procedures to mark nodes unhealthy for testing.
        Documenting load-balancer drain methods to exclude unhealthy nodes from experiments.
        Documenting load-balancer drain procedures for removing unhealthy nodes from load.
```

The tail is *correct* — that is what the agent was doing last. It is also a support
detail of a session about an Acme AutoScale spike. **This is exactly Max's addendum on #33
— "what a session is doing now, not what it has been for" — reproduced as a measurement.**

### Stability: better than the tail, still not a function

| | identical across 3 runs |
|---|---|
| whole-file title (Haiku) | **4 of 10** |
| tail title (Haiku) | 2 of 10 |
| tail line (Haiku) | 2 of 10 |
| whole-file title (Sonnet) | 0 of 4 |
| tail title / line (Sonnet) | 0 of 4 |

A longer input constrains the answer more, so the whole-file title wobbles less — but it
still gave 3 distinct titles in 3 of 10 sessions. **#44's "identical bytes do not give
identical sentences" holds for the whole file too, and caching is still correctness
rather than optimization.**

### The whole-file prompt did not leak itself; the tail prompt did, worse than #44 measured

`summary.py`'s system prompt contains *"for a fleet dashboard"*. In this run it reached
**12 of 30 Haiku tail titles (40%)** — above #44's 33% — including on a session whose
whole rendered transcript is the two records `user: Say OK` / `agent: OK`:

```
s_197c55feca05   title: "Fleet Dashboard Session"   line: unclear from the tail
s_51e1d7de146b   title: "Fleet Dashboard Summary"   line: unclear from the tail
s_9380a44aa33f   title: "Fleet dashboard session"   line: unclear from the tail
s_4a8236c809f4   title: "Fleet dashboard analysis"  line: Documenting upstream SchemaResolver bug fix status in avro#4022.
```

The whole-file prompt's own distinctive phrases (*"coding-agent"*, *"subject"*) appear in
**0 of 30 Haiku titles and 0 of 12 Sonnet titles (measured)**.

**Do not read that as the whole-file prompt being safer.** Two confounds, both real:
the whole-file prompt asks for **one** field, and #44's finding is that the leak is a
property of *the second slot*, not of the model; and **at Sonnet 5 the tail leaked 0 of
12 too**. The 33–40% number is a Haiku-plus-two-fields artifact, and #33 has already
dropped the second field and chosen Sonnet. **The leak is not an argument for the whole
file.** The subject-vs-last-action difference is.

### Where Haiku refuses and Sonnet answers

The escape hatch fired correctly on the two thinnest sessions — Haiku wrote *"no subject
in the transcript"* 3 of 3 times on both, where the tail path fabricated *"Fleet
Dashboard Summary"*. But on `s_51e1d7de146b` **Sonnet 5 found the subject Haiku said was
not there**:

```
haiku  (whole)  no subject in the transcript     x3
sonnet (whole)  Remembering the number 41
                Remembering and recalling the number 41
                Remembering the number 41
```

The transcript is `user: Remember the number 41. Reply: ok.` — Sonnet is right and Haiku
is over-refusing. Consistent with #44: **`--model` is the flag where the quality lives**,
and #33's default of `claude-sonnet-5` is the right one for this job too.

---

## 6. What it does *not* fix

The whole-file title inherits the failures that are not about the window:

- **It has no notion of liveness.** `s_b40d6577fc39`'s title is *"Build queue health
  check loop"* while the tail correctly reports *"Stopped cron job 514de578; cancelled
  recurring build queue health monitoring."* A subject line is timeless, which is an
  advantage — but only if the UI never lets it imply the work is ongoing.
- **It is still inference and it still needs the `inferred` mark.** Nothing here reduces
  the evidence-to-confidence gap `GLOSSARY.md` names; it only moves the input.
- **It says nothing about what is happening now.** It is a *second* field beside the
  summary, not a replacement for it — and #33's measured lesson is that two fields from
  **one call** is how the leak happened. If both are wanted, they are **two calls over
  two different byte ranges**, which is what `title_cost.py` does.

---

## 7. One-time or recurring? The honest answer is "I could not separate drift from noise"

`GLOSSARY.md`:

> You may cache a derivation over **immutable input**. You may not cache a derivation
> over **mutable state**.

A title over the whole transcript is a derivation over a file that grows. The permitted
form is therefore **a derivation over an immutable prefix**: a title computed from bytes
`[0, N)`, cached against `N` plus the prefix-integrity check the rule already mandates
(inode, size, head hash past `omp`'s 256-byte title slot), and **discarded whenever the
agent compacts**, because compaction rewrites history and the agent's own summary is
better at that moment.

That is legal. The question the ticket actually asks is: **when must `N` advance?**

I tried to measure it. Same prompt, same model, over the first 25%, 50% and 100% of each
session's normalized records, 21 calls, $0.5002 **(measured)**:

```
s_4a8236c809f4   25%  Apache Avro SchemaResolver union registration failure
                 50%  Apache Avro SchemaResolver union registration failure
                100%  Apache Avro SchemaResolver union bug research
s_b40d6577fc39   25%  Build queue nightly health check loop
                 50%  Build queue health check loop
                100%  Build queue health check loop
s_a21470e08692   25%  Acme auto scale percent spike root cause
                 50%  Acme auto scale percentage spike root cause
                100%  AutoScale load test QPS selection for acme shard
s_9380a44aa33f   25%  Agent session transcript summarization system
                 50%  Managed agent overseer: state to summary and omp codebase
                100%  Agent session manager application design
```

Read naively: **the subject is already right at 25% in 5 of 7 sessions**, and changes
materially in 2 — which would say a title needs recomputing rarely, and the running cost
is roughly the one-time cost.

**I do not believe that reading, and neither should the ticket.** §5 measured 3 distinct
titles from 3 runs on *identical* bytes in 3 of 10 sessions. This experiment is one run
per prefix. **The between-prefix variation is not distinguishable from the
between-run variation at n=1**, and separating them needs ~3 repeats per prefix per
session — roughly 3× the $0.50 this cost, which was outside the budget for this pass.
**This is the one question in the ticket I could not settle**, and the honest statement
is: *the recompute policy is unvalidated.*

What can be said without the experiment **(measured, from §3)**: a full fleet recompute
is **$0.70 on Haiku / $1.40 on Sonnet, $0.35 / $0.70 on Batch**. Recomputing *every
live session on every poll* is the only regime where this could matter, and 9 of 145
rows are live. Even a per-poll recompute of all 9 live sessions is **under a cent**. The
cost argument for a clever invalidation policy does not exist; the *stability* argument
does, and it is the same one #33 already made — a row that rewrites its own title while
nothing happened reads as activity.

One measured curiosity that cuts the other way: the three map-reduce repeats cost
**$0.1193, $0.0084 and $0.0542** for identical work, because the CLI's 1-hour cache made
runs 2 and 3 mostly cache reads. Prompt caching over an immutable prefix is real and
large — but it only helps when the prefix is *unchanged*, which is the case where you
should have served the cached title instead of calling at all.

---

## 8. The free in-code alternative — real coverage, and it fails where the model wins

Never compared before. Measured over all 122 sessions **(measured)**:

| signal | coverage | what it actually is |
|---|---|---|
| **first user message** | **102/122 (83.6%)** | the human's opening ask |
| repo root (`git rev-parse --show-toplevel`) | 65/122 (53.3%) | **8 distinct values** |
| branch (`git rev-parse --abbrev-ref HEAD`) | 65/122 (53.3%) | **7 distinct values** |
| the agent's own title | 63/122 (51.6%) | 54 `claude` `ai-title`, 9 `omp` `title/auto` |
| **own title OR first ask** | **102/122 (83.6%)** | |
| none of the four | 5/122 | |

**The repo and the branch are task labels, not titles.** 65 sessions map onto 7 branch
names, 29 of them onto one (`OPS-235530-…`) and 20 onto another
(`prototype/44-summary`). A field that gives 29 rows the same text does not distinguish
rows; hage already has a place for that and it is called `task`.

**The agent's own title is free and genuinely good — where it exists.** `claude` writes
an `ai-title` record (median at line 21, up to line 880); `omp` keeps a padded `title`
slot at line 1 and rewrites it on every replan. On `s_51e1d7de146b` the free title
*"Remember number 41"* **beat a Haiku whole-file call that cost money and answered "no
subject in the transcript."** That is a genuine negative result for the model on the
thin end of the distribution.

**And then it collapses exactly where the whole file pays.** For the four largest
sampled sessions:

| session | free `own_title` | free `first_ask` | whole-file title |
|---|---|---|---|
| `s_a21470e08692` | *Learn context from knowledge base* | *read the knowledge to learn the context* | **AutoScale percent spike for Acme upstream EU** |
| `s_891ded6210c4` | *Learn context from knowledge* | *read the knowledge to learn the context* | **Cart serialization codec benchmarking matrix** |
| `s_a932f2866169` | *Review knowledge base for context* | *read the knowledge to learn the context* | **Avro and Thrift codec fixes for Cart serialization** |
| `s_9380a44aa33f` | *(none)* | *Base directory for this skill: ~/.claude/skills/wayfinder A loose idea has arrived…* | **Agent session manager application design** |

Both free signals are anchored at the **start** of the session, so a session that begins
`read the knowledge to learn the context` — a common opening in this fleet — is titled
by its preamble forever. **The free signals are anchored at the beginning, the tail
summary at the end, and only the whole-file title sees the middle.** They fail in
complementary places, which is the argument for using the free one as the *cheap path*
and the model as the *escalation*, not for choosing between them.

---

## 9. Recommendation

**Build it, gated on size, at Sonnet 5, as a second call — and do not let the $45 number
survive in any ticket.**

1. **The estimate that blocked this was wrong by ~94×.** $0.70 a fleet pass on Haiku,
   $1.40 on Sonnet, half that on Batch. Cost is not a design input here, exactly as #44
   concluded for the tail.
2. **Render before you price.** The whole finding is that the adapters' own renderer
   turns 185.5 MB into 2.37 MB. Any future estimate that starts from `du -sh` will be
   wrong by two orders of magnitude.
3. **Do not call a model under ~1 KB of rendered transcript** — 61 of 122 sessions —
   because the whole file is the tail and you have already paid for that answer. Use the
   agent's own `ai-title` / `title` record where it exists (63/122, free), then the first
   user message, then nothing.
4. **Do not build map-reduce.** No session on this machine needs it, and the one test
   produced 18 intermediate claims, 7 of them completion claims against an explicit
   instruction, to reach a title a single call reaches directly.
5. **The title is `inferred` and carries the mark**, like the summary. It is a *subject*
   and must never be allowed to imply liveness or completion — enforced after the model,
   in code, per #33.
6. **It is a second call over a different byte range, never a second field in the same
   call.** That distinction is the entire lesson of #33's dropped title field.
7. **Cache it against an immutable prefix with the prefix-integrity check, and discard on
   compaction.** The recompute policy is unvalidated (§7) — the experiment that would
   validate it is ~$1.50 and one afternoon, and it should be run before the cache is
   relied on for anything but stability.

**What would change this answer:** a fleet with many sessions between 100 KB and 500 KB
rendered. Today the distribution is barbell-shaped — 50% under 1 KB, 35% over 8 KB, a handful
over 100 KB — and the whole-file pass is cheap precisely because the median session is tiny. A
fleet whose median session rendered to 50 KB would cost ~$6 a pass, which is still not
$45, but is no longer free.

---

## 10. Reproducing

`title_cost.py`, a throwaway driver (not in the public tree), on branch
`research/45-whole-file-title`.
It imports the tail path, the driver and the renderer from `summary.py`
(`prototype/44-summary`) rather than re-implementing any of them.

`summary.py` is **not** copied onto this branch — fetch it from `prototype/44-summary`
first and put it beside the driver, so there is one copy of the tail path and not two.
Then, in the driver's folder:

```bash
python3 title_cost.py census        # §1  raw vs rendered, whole fleet — free
python3 title_cost.py calibrate     # §2  bytes/token, 18 calls, $0.65
python3 title_cost.py incode        # §8  the free signals — free
python3 title_cost.py sample        # picks the 10 sessions — free
python3 title_cost.py run --repeats 3                       # §5  $0.60
python3 title_cost.py run --repeats 3 --model claude-sonnet-5 --only <ids>   # §5  $0.26
python3 title_cost.py mapreduce s_a932f2866169 --repeats 3  # §4  $0.18
python3 title_cost.py prefix                                # §7  $0.50
```

Raw results land in an untracked `_out/` folder as JSON, one file per command.

See [[llm-summaries-of-agent-transcripts]], [[jev-and-system-one-models]],
[[hage-app]], [[agent-session-file-formats]].
