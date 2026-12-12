# How often a turn ends with decisions left for the human

Research for ticket [#252](https://github.com/maxxhuang/hage/issues/252). Measured 2026-10-19 on
Max's machine, against the real transcripts on disk. Read only: no agent file was changed, no
process was stopped, and no model was called. Code citations are at `16e767c`, paths under
`app/src/hage/`. The script is [`turn_end_sample.py`](turn_end_sample.py) (read only).

Terms are from `GLOSSARY.md`: a **Turn** starts at a message the human wrote; an **Ask** is
structured (a Permission or a Question). Turn boundaries per agent are from
[turn-boundaries-per-agent](turn-boundaries-per-agent.md).

## Short answer

- **claude: 46% of human turns end with the agent waiting on the human in prose** (73 of 160:
  51 blocking, 22 optional offers). Another 10% end with an action the human must do outside the
  agent (restart, redeploy, resolve an incident by hand). **0 of 160 end at a structured ask.**
- **omp: 8%** (5 of 60) end in prose waiting. omp ends more turns in an error (12%) or an
  interrupt (8%) than in a prose wait.
- **agy: 10%** (8 of 80) end in prose waiting, and **18%** (14) end with an action for the human.
  Most real agy turns here are incident investigations that a script started.
- hage shows none of this. `_attention` (`daemon.py:3656-3661`) returns `blocked-on-you` only
  for a pending structured ask, else `none`. `unseen-result` from `GLOSSARY.md` is not built.
- A cheap regex on the last assistant text finds about **65-70% of prose waits with about 85-90%
  precision** on claude. It misses implicit decisions (options with no question). Blocking vs
  optional, and "human must act", need a model.

## Corpus and method

| agent | files read (newest first) | human turns sampled | projects | notes |
|---|---|---:|---:|---|
| claude | `~/.claude/projects/*/*.jsonl` (main transcripts) | 160 | 17 | max 3 turns per file, max 20 per project |
| omp | `~/.omp/agent/sessions/*/*.jsonl` | 60 | 9 | all real omp sessions with a closed human turn |
| agy | `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript_full.jsonl` | 80 | 38 | 46 of 80 are script-started incident investigations |

Held out: 31 more claude turns from older files, labelled after the rule was tuned.

Excluded: hage's own test and probe runs (paths under `/tmp`, `hgat-`, agy probe prompts and bare
slash-command probes), `claude -p` runs (`entrypoint: sdk-cli`), turns in files written in the
last 10 minutes (they can still be running), and turns copied into a new file by a fork or a
resume (same last text).

A turn is cut as in [turn-boundaries-per-agent](turn-boundaries-per-agent.md): claude
`origin.kind: "human"` (plus the slash-command and ACP rules), omp `attribution: "user"` without
`steering` (plus an idle `skill-prompt`), agy `USER_INPUT` / `USER_EXPLICIT`. Prompts that a human
did not write (task notifications, `/loop` wakeups, agy `SYSTEM_MESSAGE`) join the turn before
them, so the **last** assistant text is what the human sees when they come back.

**Labels.** I read the last assistant text of every turn (about the last 400 characters, more when
needed) and gave one label. One person labelled; treat the B/O/A border as soft.

| label | meaning |
|---|---|
| D | done: nothing for the human |
| B | prose, **blocking**: the agent needs a decision or approval to go on (options, "should I…?", "tell me when I can push", grilling questions with a recommendation) |
| O | prose, **optional offer**: work is done; the agent offers a next step ("I can also … if you want") |
| A | **action for the human** outside the agent: restart a process, redeploy, resolve an incident by hand, run SQL |
| S | ended at a structured ask (permission, `AskUserQuestion`, omp `ask`, agy `ask_question`) |
| E / I | error / interrupted |
| X | other: no final text (turn stopped after a tool result, or a synthetic message) |

## Counts

| label | claude (160) | omp (60) | agy (80) |
|---|---:|---:|---:|
| D done | 63 (39%) | 40 (67%) | 57 (71%) |
| **B prose, blocking** | **51 (32%)** | 5 (8%) | 4 (5%) |
| **O prose, optional offer** | **22 (14%)** | 0 | 4 (5%) |
| A action for the human | 16 (10%) | 3 (5%) | 14 (18%) |
| S structured ask at the end | 0 | 0 | 0 |
| E error | 0 | 7 (12%) | 0 |
| I interrupted | 3 (2%) | 5 (8%) | 0 (agy writes no marker) |
| X other | 5 (3%) | 0 | 1 |

Structured asks happen **inside** turns, not at the end: claude 5 turns, omp 3, agy 4 had one,
and each was answered or denied before the turn ended. A turn that waits on an open ask stays open,
and this sample skips open turns, so "S = 0" says that closed turns never end on an ask. It does
not say how often an ask is open now.

Held-out claude (31 turns): D 18, B 7, O 3, A 3. That is 32% prose waits, in the same range.

**What the blocking claude turns wait for** (51): push, merge or commit approval 26; a design or
grilling question 10; a production write or deploy approval 9; other 6. The push gate comes
from Max's own rule ("do not push until the user approves"), so it is common on this machine and
may be rarer elsewhere.

## Examples (paraphrased)

**B, explicit question.** "I have not changed the SQL yet. Do you want me to add the new rule to
both and test again? Also, should the new rule give BLOCK or FLAG?"

**B, numbered options.** "Which option do you want? 1. Push both. 2. Push only my commit from a
temporary worktree. 3. Wait for the other session to push first."

**B, approval gate with no question mark.** "The commit is local. To push it, give me your
approval." / "Say the word and I push." / "Review the commit; I did not push it. Tell me when I
can push."

**B, implicit decision (no question at all).** "To make the rule follow your steps, replace the
SQL with file X. The other option is to keep this SQL and rename the rule. I did not change
the live rule." The human must choose, but the text has no question and no request.

**B, grilling format.** A question, then a line "➡️ Recommended: (b). …" and nothing after it.
The agent waits for an answer, but the last line is a statement.

**O, offer after done work.** "Full results are in the report. Do you want me to insert the EU and
US pins?" (this one is also a production-write gate) / "If you need a shareable link, I can
publish the files as a private page."

**A, human action.** "Restart `hage web` and the daemon to load the fix." / "eu-west still runs the old
image. Rebuild and redeploy the PR image there." / "The incident is safe to resolve by hand in
the incident tracker." / "`app_reader` can only read, so someone must run the SQL on the production database."

**E (omp).** The last assistant record has `stopReason: "error"` and `errorMessage` "usage limit
has been reached". 7 of 60 omp turns; the turn shows no text.

**X (claude).** The last assistant record has `stop_reason: "tool_use"`, its tool result is
there, and no final text follows (5 turns). One turn ends with the synthetic text "No response
requested." and `stop_reason: "stop_sequence"` with a Bash call that has no result.

## What in the record can detect each kind

| kind | claude | omp | agy |
|---|---|---|---|
| done vs prose wait | **only the last assistant text**; `stop_reason` is `end_turn` for both | only the text; `stopReason` is `stop` for both | only the text (`PLANNER_RESPONSE.content` with no `tool_calls`) |
| structured ask open | last assistant `stop_reason: "tool_use"` with an `AskUserQuestion` / `ExitPlanMode` (or a gated tool) and no `tool_result` yet; hage also sees its own ask | `ask` tool call, `tool_execution_start`, no `toolResult` | `ask_question` tool call; permission waits leave no trace |
| ask denied by the human | `tool_result` text "doesn't want to proceed" (4 turns) | — | — |
| interrupted | a `type: user` record "[Request interrupted by user…]" after the last assistant text | `stopReason: "aborted"` | none |
| error | `isApiErrorMessage` / `error` on the last assistant record (0 here) | final `stopReason: "error"` with no `retryRecovery.status: "recovered"`; `errorMessage` | `ERROR_MESSAGE` record or `status: "ERROR"` on a step (a turn can recover after them) |
| background work still out | tool result "Async agent launched" or "running in background with ID" without a later `origin.kind: "task-notification"` | `async-result` custom message | `schedule` tool call vs `SYSTEM_MESSAGE` wakes |
| no final text | last assistant `stop_reason: "tool_use"` and every tool has a result | — | — |

hage already turns some of these into a `turn_end` update: claude `end_turn` → `completed`, an
interrupt → `interrupted` (`adapters/transcripts.py:312`, `:331-332`); omp `stop` / `aborted` /
`error` → `completed` / `interrupted` / `error`, a recovered error skipped (`:446`, `:530-533`).
So E and I are visible to hage's stream. Nothing in the record separates D, B, O and A: that
signal is in the text only.

## What a cheap rule catches, and what it misses

The rule reads only the last ~700 characters of the last assistant text, after earlier checks
for interrupt, error and an open ask (`structural()` in the script).

- **v1** (written before labelling): the last non-empty line ends in `?`, or a phrase such as
  "should I", "do you want", "would you like", "want me to", "let me know", "tell me which/if",
  "approve", "go ahead", "options:", or a numbered option list with "or".
- **v2** (tuned on the labelled sample): v1 plus approval-gate phrases ("give me your approval",
  "say the word", "tell me when", "not pushed", "waiting on", "after your answer"), a last
  "➡️ Recommended" line, code blocks removed, and a separate `human-action` match ("restart the
  daemon", "reload the tab", "redeploy", "resolve … in PagerDuty", "someone must").

| | prose wait (B+O) recall | precision | blocking (B) recall |
|---|---:|---:|---:|
| claude v1 | 48/73 (66%) | 48/54 (89%) | 32/51 (63%) |
| claude v2 (same data it was tuned on) | 64/73 (88%) | 64/69 (93%) | 46/51 (90%) |
| **claude held-out, v1 and v2** | **7/10 (70%)** | 7/9 and 7/10 | 6/7 |
| omp v1 / v2 | 2/5 | 2/9 / 2/6 | 2/5 |
| agy v1 / v2 | 8/8 / 7/8 | 8/20 / 7/10 | 4/4 / 3/4 |

v2 did not beat v1 on held-out turns: most of its gain was overfitting. Plan on **about 65-70%
recall and 80-90% precision** for a regex on claude.

**The regex catches:** a final question, "do you want me to…", numbered options with "which", most
"tell me if/when" approval gates.

**The regex misses:**
- implicit decisions: options or a proposal with no request ("The other option is …", "I did not
  delete anything", after a cleanup proposal);
- grilling turns that end on a recommendation, not a question;
- gates in odd words ("Then tell me both sessions are ready", "If your follow-up is a different
  item, please give it", "Waiting on Q1");
- human actions (v1 finds none; v2 finds 11 of 33).

**False alarms:** a `?` or "choose" inside explanation ("the filter cannot choose between the
groups"), language lessons and examples, a greeting ("What do you want to work on?"), boilerplate
("tell me if a loaded atom is stale", "Let me know whenever you need anything else"). agy writes
"Let me know if…" at the end of done reports often: 12 of 20 agy v1 hits were not prose waits.

**What needs a model:**
- **blocking vs optional.** "Do you want me to push?" (a gate) and "Do you want me to publish a
  page?" (an offer) have the same form. Only meaning tells them apart.
- **implicit decisions and proposals** that end without a request.
- **"the human must act"**: an instruction to the human reads like a report.
- **the item list.** To show "waiting on: push approval for commit X; choose BLOCK or FLAG",
  something must pull the open items out of the prose. A model call on the last assistant message
  (one short input per turn end) can return `{kind: done|blocking|offer|human-action, items: […]}`.

A sensible split: the record decides E, I, open ask and background work; the regex marks a turn
"maybe waiting" at once; a model on the last message confirms it and names the items.

## Other things a person must notice after a turn ends

hage today has `blocked-on-you` for open asks only, the Interrupted-session mark for a daemon
stop, liveness, and the last-activity time. These came up in the sample and are not shown:

| thing | how often here | where it is in the record |
|---|---|---|
| **a decision or approval left in prose** | claude 51, omp 5, agy 4 blocking | last assistant text only |
| **unpushed or uncommitted work** ("I did not push", "local only") | 21 of 160 claude turn ends say so | text; also `git` state of the cwd |
| **an action the human must do outside** (restart the daemon or web, reload a tab, redeploy, resolve or acknowledge an incident by hand, run SQL) | claude 16, omp 3, agy 14 | text only |
| **the turn ended in an error** (omp usage limit) | omp 7 of 60 | `stopReason: "error"`, `errorMessage`; hage already emits `turn_end` `error` but does not raise attention |
| **the turn was interrupted** | claude 3, omp 5 | interrupt record / `aborted` |
| **background work still out at the turn end** (a subagent or background command started, no notification before the next human message) | up to 14 of 160 claude turns | `Async agent launched` / `running in background` results vs `task-notification` |
| **a finished background task that woke the agent after the turn ended** | agy: 867 wakes in the older census ([turn-boundaries](turn-boundaries-per-agent.md)) | claude `task-notification`, omp `async-result`, agy `SYSTEM_MESSAGE` |
| **work that runs on elsewhere** ("the pipeline is still rolling", "agents in other workspaces continue to run", "the cron job keeps firing") | claude 4, agy 5 by phrase | text; claude `CronCreate` / `scheduled_task_fire` |
| **a denied permission** that changed the outcome ("you denied both of my tool calls, so I did not …") | claude 4 turns had a denial | `tool_result` "doesn't want to proceed" |
| **no final text** (stopped after a tool result, killed) | claude 6, omp 9 (errors and aborts) | last assistant `tool_use` with all results; EOF |
| **a failed test or command** | not measured well: a regex on tool results ("failed", "Traceback", "exit code 1") hit 40-53% of turns, mostly noise from expected failures | tool results; needs a model or a test-runner-specific parser |

## Limits

- One person labelled. B vs O vs A is a judgment; D vs "any prose wait" is firmer.
- The corpus is one user, with a strong "do not push without approval" rule. That rule makes the
  claude push gate the largest single kind.
- The omp sample (60) is the whole set of real omp human turns; the agy sample is mostly
  automated incident investigations, so its D share is high.
- Open turns (files written in the last 10 minutes) were skipped, so a turn that sits at an open
  ask now is not counted.
- The "notice" counts other than the labels are phrase matches, so they are rough.

## Reproduce

```sh
python3 -I docs/research/turn_end_sample.py /tmp/turns.jsonl --per-file 3 --claude 160 --agy 80
# label: one "id<TAB>label" line per turn, labels as in the table above
python3 -I docs/research/turn_end_sample.py --score /tmp/turns.jsonl /tmp/labels.tsv
# held out: --skip-files 150 --claude 60 --omp 0 --agy 0 --per-file 2
```

The output file holds last assistant texts; keep it out of git. Re-running picks the newest files,
so the sample moves as sessions write.
