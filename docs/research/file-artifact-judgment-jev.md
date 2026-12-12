# Jev as the judge of which named files are artifacts

> Research for ticket [#357](https://github.com/maxxhuang/hage/issues/357) (map #344), on branch
> `fix/file-extractor-agent-text`. Measured 2026-10-27. Wiki cross-links are written
> `[[page-name]]` and have no target here.

Can Jev (TypeSafe's System One model) tell which files the agent names in its text are results
for the human, so that the `file` extractor keeps those and drops the files the agent only read
or cited? And what do Jev and the model fallback cost per session?

Every claim is tagged: **[O]** observed by running it here · **[I]** inferred.

## Headline

- **Built** on this branch with design B: threshold setting `fileJudge` (percent, default
  50), each file judged once by full path and again while it has not passed (3 tries at most),
  bare extensions and folders dropped before Jev, every file kept without a key and a header
  caution in hage web. A live call with made-up text kept the written summary and dropped a
  read file in 368 ms **[O]**.
- **Design B works.** Give each question the text around the name and one fact from code
  ("the session's tool calls wrote it", up to this turn), and ask about the human, not about this
  turn. AUC **0.91** (design A: 0.75). At 0.5: precision **0.94**, recall **0.87** per mention;
  per file, precision 0.94, recall 0.89 **[O]**.
- **Cost and speed are not a problem.** Design B: 77 requests for four sessions, **$0.0084** in
  total, $0.0005–0.0032 per session. Median latency **250 ms**, p90 368 ms, max 615 ms, model
  `jev-1.14.0` **[O]**.
- **The model fallback is rare.** With design B at 0.5, names that no plain rule placed but Jev
  kept need a model call in 0, 2, 6 and 2 turns per session. Most of those names are noise
  (`.html`, `explainers/files`, `log.md`), so a stricter candidate filter in code cuts them more
  **[O]**.
- **The report that started #357 is kept**, at 0.97 **[O]**.
- Design A (turn-only state) failed because Jev saw only the current turn: files made in an
  earlier turn and only listed later read as "not made here" **[I]**.

## Data set

Four real claude sessions, replayed through the branch's extractor: `s_51351d9c9e88` (16
turns), `s_29fd794d9b3f` (40), `s_fd530ed8009f` (90), `s_97e5f92fa01e` (70; its first 46
mentions repeat those of `s_29fd794d9b3f` **[O]**, so it is probably a fork of it **[I]**). One batch per turn, and each name judged
once per session (the first time it appears). 77 batches, 310 names: 129 name an existing file
by the plain rules, 181 do not **[O]**.

Labels, by hand, for the 129 existing files: **1** if the agent made or changed the file for
the human in this work (a report, page, doc, data file, SQL, or project code), **0** if it only
read, cited or ran it, or it is a backup copy, a page asset or an environment file. 94 are 1.
Each mention is labelled by what its sentence says, so a later "I updated X" can be 1 while an
earlier "I read X" is 0.

## Request

One request per batch. `state`: `{request, agent_text}` (the turn's user prompt, up to 800
characters, and the turn's agent text, the last 4,000 characters). One Noul per name. Sent with
`urllib`, no SDK, model `jev-latest` **[O]**.

**Design A** (first run): instructions "In `agent_text`, the coding agent names the file
`<name>`. Did the agent make or change this file in this work, as a result for the human: a
report, document, page, data file, or code the human asked for?"; criteria true = it says it
wrote, created, saved, updated or changed the file, or hands it to the human; false = it only
read, cited, ran or compared it, or it is a backup, an asset, a config file, or a file it only
plans to write.

**Design B** (second run): instructions as a JSON object:

- `question`: "Is `file` a result of the agent's work that the human would want to find and open
  again later? Use `text_around_it` and `the_session_tool_calls_wrote_it`."
- `file`: the name; `text_around_it`: 300 characters on each side of the name, so a name in a
  table or code block keeps its context;
- `the_session_tool_calls_wrote_it`: true if a write tool, or a shell `>`, `>>` or `tee` in a
  command, wrote that file **up to this turn** (a later write must not leak in).
- criteria true: "A report, document, page, data or results file, SQL, or project code that the
  agent made or changed for the human's task, in this turn or earlier in the session. A file the
  session's tool calls wrote is usually one, also when this text only lists it."; false as in A.

## Results

Per mention (129 mentions, 94 deliverables) **[O]**:

| Threshold | A: kept | A: precision | A: recall | B: kept | B: precision | B: recall |
|---|---|---|---|---|---|---|
| 0.3 | 73 | 0.82 | 0.64 | 97 | 0.86 | 0.88 |
| 0.5 | 67 | 0.85 | 0.61 | 87 | 0.94 | 0.87 |
| 0.7 | 50 | 0.92 | 0.49 | 76 | 0.96 | 0.78 |
| 0.8 | 40 | 0.93 | 0.39 | 69 | 0.96 | 0.70 |

AUC: A 0.75, B **0.91**. Per file (105 files, 74 deliverables; a file is kept if any mention
passes), design B: precision 0.94 and recall 0.89 at 0.5; 0.97 and 0.85 at 0.7 **[O]**.

Cost per session, design B **[O]**:

| Session | Requests | Input tokens | Jev cost |
|---|---|---|---|
| s_51351d9c9e88 | 4 | 12,228 | $0.00051 |
| s_29fd794d9b3f | 19 | 62,015 | $0.00260 |
| s_fd530ed8009f | 27 | 49,280 | $0.00207 |
| s_97e5f92fa01e | 27 | 76,957 | $0.00323 |

Design A cost $0.0055 for the four (median 205 ms); design B $0.0084 (median 250 ms), as each
question holds its own text window. Model calls after Jev, design B at 0.5: 0 / 2 / 6 / 2 per
session (about $0.02–0.05 per session at $0.007–0.009 per Sonnet 5 call) **[O]** for the count,
**[I]** for the price.

## Kinds of error (design B, at 0.5)

- **Files from an earlier session** (8 of 12 misses): "The steps are in …" 0.06–0.08, a page URL
  in a code block 0.22–0.28, parity CSVs 0.09. The session's own tool calls did not write them up
  to that turn, so the fact is false. Some of these labels are open to question: for this
  session they may be only references **[I]**.
- **A file still being written** ("is being written in the background" 0.28) **[O]**.
- **False keeps** (5): `KNOWLEDGE.md` after "I read" (0.83; the session writes it later, but not
  yet), `run-sql.py` in a list of tools (0.55–0.60), a source file cited by line (0.91) **[O]**.

## What is left to decide

1. **Threshold**: 0.5 keeps precision 0.94 at recall 0.87; 0.7 trades 9 recall points for 2
   precision points. Start at 0.5 **[I]**.
2. **Judge per full path**, and judge again on a later mention while no mention has passed: one
   file is often named by several strings, and a first "I read X" can come before "I updated X".
3. **Filter noise in code** before Jev: bare extensions (`.html`), folders, names of 2–3
   characters. This also cuts the model fallback.
4. **Without a key**, the extractor keeps every placed name (no judgment), as the branch does now.

## Risks

- **Data leaves the machine**: each request holds the turn's prompt and agent text. TypeSafe is
  hosted only; zero data retention is an enterprise item. In auto mode, Claude Code's classifier
  blocks a run that sends session text to TypeSafe ("Data Exfiltration"); design B was run with
  auto mode off. See [[jev-and-system-one-models]].
- **A key is needed** (`JEV_API_KEY` or `TYPESAFE_API_KEY`). Without one, the extractor must
  work without the judgment, and `hage doctor` must say so.

## Scratch files in the cleanup list (2026-10-28)

Jev kept `/tmp/jev361_turn_end_sample.py` in s_900a3230bd10. The file was a measure script that
the agent named only in a cleanup table ("Keep for now … Delete them when #364 is done") **[O]**.
The score was 0.57 and, in a second run, 0.64, just over the limit. So one call can vary by about
0.07 **[O]**. The cause is the criteria, not the context: no "false" item named a helper kept
for a later step, and "keep for now" matches "open again" **[I]**. A temp folder is not a signal:
Claude Code also puts HTML explainers for the human in `/private/tmp`.

Replay of the same four sessions and s_900a3230bd10, one batch per turn: 162 questions in 46
requests, labelled by a subagent from a label rule. The subagent did not see the criteria. 44 are
1 **[O]**. Questions 91–139 repeat 13–61, because `s_97e5f92fa01e` is a fork **[O]**.

| Criteria | AUC | at 0.5: kept | precision | recall |
|---|---|---|---|---|
| current (#357) | 0.97 | 53 | 0.79 | 0.95 |
| "hands to the human" question, new true and false, "an item in a list" | 0.96 | 43 | 0.84 | 0.82 |
| **C**: current question and true; false adds helper, sample or scratch for its own work, and "named only to keep, remove or clean it up" | **0.97** | 52 | **0.81** | **0.95** |

- The second row dropped four `rule*.sql` files that the session wrote and listed in a table, at
  0.29–0.42. "An item in a list" matched the table **[O]**.
- C drops the scratch script (0.65 → 0.22) and loses no result **[O]**. It is on branch
  `fix/file-judge-criteria`.
- Kept by all three: the llm-kb files (`kb.index`, `log.md`, `KNOWLEDGE.md`, 0.62–0.95) and a
  helper `fetch.py` in a list of the session's files (0.92–0.95). These need a rule in code, for
  example a per-repo ignore list, not criteria text **[I]**.
- Missed by all three: `RULES-md.html`, given only as an example URL pattern (0.33–0.38) **[O]**.

## Links (#358, 2026-10-30)

The `url` extractor asks Jev `LINK_QUESTION` / `LINK_CRITERIA` about each link the human did not
give, with one fact from code: a shell command of the session printed the link, up to this turn.
Run by hand with auto mode off, through the daemon's own `jev_judge` **[O]**.

**Data set.** 28 recent claude sessions, replayed one batch per turn: 68 requests, 157 judged
links. 104 are links the agent names (64 results, 40 references; 10 labels open to question:
cited CI logs, incidents the human asked it to find, pages of other sessions). 53 are only in skill
text or a subagent's message (2 results). 16 links the human gave are kept without Jev and not
scored. 4 sessions are forks **[O]**. Labelled by a subagent that also built the data set, so the
labels are not blind to the criteria **[I]**.

| Links | n | AUC | 0.3: P / R | 0.5: P / R | 0.7: P / R |
|---|---|---|---|---|---|
| all judged | 157 | 1.00 | 0.97 / 0.97 | 1.00 / 0.91 | 1.00 / 0.83 |
| agent names | 104 | 1.00 | 0.97 / 0.97 | 1.00 / 0.91 | 1.00 / 0.83 |
| agent names, no doubtful label | 94 | 1.00 | 0.98 / 1.00 | 1.00 / 0.96 | 1.00 / 0.93 |
| skill or subagent text only | 53 | 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 |
| agent names, printed by a shell | 64 | 1.00 | 0.98 / 1.00 | 1.00 / 0.98 | 1.00 / 0.86 |
| agent names, not printed | 40 | 0.99 | 0.95 / 0.90 | 1.00 / 0.76 | 1.00 / 0.76 |

- **Cost and speed**: 142,325 input tokens, **$0.006** in total, $0.0002 per session. Median
  latency **211 ms**, p90 272 ms, max 332 ms, model `jev-1.14.0` **[O]**.
- **Misses** are links not printed by a shell: incident pages the human asked the agent to
  find (0.21–0.23), a metrics query URL the agent built (0.30), a CI build page (0.34). Printed
  claude.ai artifact links score 0.54–0.69, near the limit **[O]**.
- **Keep `urlJudge` at 50**: recall 0.91 at precision 1.00, over the 0.85 the ticket asks. 30
  gains 6 recall points for 3 precision points; the question needs no change **[I]**.
- Before this run, links in skill text and in subagent or peer messages counted as given and
  were never judged (53 of 69 "given" links). Fixed on `spec/344-artifacts-next` **[O]**.
