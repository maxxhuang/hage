# Two writers on one session: a live TUI and an ACP client

Question (user): "For foreign agent sessions, try ACP resume and see if the 'terminal' and the
'ACP client' can see the changes from both ends."

Measured 2026-10-11 on this machine. Builds on `research/acp-foreign-sessions`
(`docs/research/acp-foreign-sessions.md` on that branch), which found that no TUI serves ACP and
that nothing stops a second writer. This note measures what a second writer *does*.

Tags: **[O]** observed in a run below · **[R]** read in a primary source (path given) ·
**[I]** inferred.

Versions [O]: claude TUI 2.1.285; claude-agent-acp 0.89.1 (Agent SDK 0.3.293, bundled CLI
2.1.293); omp 17.4.0 (`omp acp`); agy 1.3.3 (stream-json `-p --conversation <id>`, no ACP).
pi: not measured (no ACP wrapper installed; `pi-acp` is third-party and would need a download).

Models: claude `haiku`, omp `openai-codex/gpt-5.6-luna`, agy `gemini-3.6-flash-low`.

---

## Answer

**Both ends never see each other's turns live. After a reload, they still do not reliably see
them.** Each process keeps its own in-memory history. The second writer does not merge; it
branches (claude), clobbers (omp), or overwrites by step index (agy). A TUI restart does not
heal it: it continues one branch, and the other side's turns drop out of the model's context.

| | claude (TUI + claude-agent-acp) | omp (TUI + `omp acp`) | agy (TUI + stream-json resume) |
|---|---|---|---|
| Load/resume while TUI alive | succeeds, no warning | succeeds, no warning | succeeds, no warning |
| Replay has T1 | yes | yes | n/a (no replay; headless knew ALPHA) |
| Second writer knows ALPHA (T2) | yes | yes | yes |
| Live TUI shows T2 | **no** (screen unchanged, `(T2)` absent from the pty stream) | **no** | **no** |
| Live TUI knows BRAVO (T3) | **no**: "ALPHA" | **no**: "ALPHA" | **no**: "ALPHA" |
| Second writer sees T3 (T4) | **no**: "ALPHA and BRAVO" | **no**: "ALPHA and BRAVO" | **no**, and lost BRAVO: "only ALPHA" |
| On disk | one file, two `parentUuid` branches | one file; each **full-file rewrite drops the other's turns** | SQLite rows keyed by step index; TUI **overwrote** T2's user step |
| TUI notices the change | no reload, no warning | no | no |
| TUI restart (`--resume`) | sees **its own** branch only (T1, T3); not T2/T4 | sees whatever the last rewrite kept (T1, T2, T4; T3 gone) | shows T3, T4, T2's reply, not T2's prompt; model knows only ALPHA |
| Verdict | **never** (branch split) | **never** (last rewrite wins, data lost) | **never** (rows overwritten, data lost) |

---

## Method

A python harness (`pexpect` + `pyte`) started each TUI in a pty it owned, in a fresh scratch cwd,
with `CLAUDE*`/`HERDR*`/`HAGE*` env stripped. The ACP side used the `acp` SDK 1.0.0rc1 (same
version as hage) and the same calls as `app/src/hage/adapters/claude.py:resume_session`:
`initialize`, `session/load` (cwd = the session's cwd), `set_config_option model`, `prompt`.
For agy the second writer was `agy -p <text> --conversation <id> --output-format stream-json`,
one process per turn.

Turns: T1 (TUI) "Remember the codeword ALPHA. Reply OK." → T2 (ACP, TUI alive and idle)
"Remember the codeword BRAVO. What codewords do you know?" → T3 (TUI) → T4 (ACP) → stop both →
fresh `session/load` + T6 (ACP) → TUI `--resume` + T5. From run 2 on, each prompt also said
"Do not use any tools or files", because the global instructions made the models write
codewords into `KNOWLEDGE.md`, a side channel that leaked BRAVO to the omp TUI in omp run 1.

Runs (scratch outputs `out-<agent>-<run>/`): claude r1, r2, r3 (r3 mid-turn); omp r1
(contaminated by the file side channel, but it shows the clobber), r2; agy r3. Every pid
started was stopped by exact pid; none left running.

---

## claude

### What each side saw [O]

- `session/load` while the TUI was alive: ok in 4.4 s, replay = T1 + "OK".
- ACP T2 → "I know two codewords in this session: **ALPHA** and **BRAVO**."
- TUI screen before and after T2: identical. `(T2)` and `BRAVO` never appear in the TUI pty
  stream (`tui.raw`). No reload, no notice.
- TUI T3 → "I know the codeword: **ALPHA**".
- ACP T4 → "I know two codewords: **ALPHA** and **BRAVO**." (ACP did not see T3.)

### On disk: one file, two branches [O]

Both processes append to `~/.claude/projects/<cwd>/<id>.jsonl`. TUI records carry
`entrypoint=cli version=2.1.285`; ACP records `entrypoint=sdk-ts version=2.1.293`. Run r1
(`out-claude-r1/transcript-final.jsonl`):

```
42 abce22a4 <- c6aad247 system turn_duration                 (TUI, end of T1)
45 0b307fe1 <- abce22a4 attachment          sdk-ts            ACP branch starts here
57 eeb5904f <- 0cae3bb0 user  "Remember the codeword BRAVO…"  sdk-ts
83 9c0f8161 <- abce22a4 user  "What codewords do you know? (T3)"  cli   TUI branch, same parent
94 abf6f5cb <- 8355f01f user  "…now? (T4)"                    sdk-ts  continues ACP branch
FORKS: abce22a4 -> [0b307fe1 (ACP), 9c0f8161 (TUI)]
```

The ACP side also writes its model switch into the shared file as `/model` local-command
records ("Set model to `opus`", then "`haiku`"), because claude-agent-acp states the model on
load. A human who resumes later sees these lines.

### Which branch a later resume follows: two different rules [O][R]

- **The CLI** (TUI `--resume`, and the CLI process that claude-agent-acp drives) resumes from
  the `leafUuid` of the **last `last-prompt` record** in the file. Binary strings:
  `last-prompt"){if(vr.leafUuid)fr=vr.leafUuid…` [R `claude.exe` 2.1.285]. Every process
  writes a `last-prompt` record after each turn **and again when it exits**.
- **The ACP replay** comes from the Agent SDK's `getSessionMessages`, which picks the leaf that
  is **latest in file order**, then walks `parentUuid` [R
  `claude-agent-acp/node_modules/@anthropic-ai/claude-agent-sdk/sdk.mjs`, the
  `…sort((S,b)=>(o.get(b.uuid)??-1)-(o.get(S.uuid)??-1))…` leaf pick; `dist/acp-agent.js:5901-5904`
  `replaySessionHistory` → `getSessionMessages`].

So after both writers stop, **the ACP client can be shown one branch while the model runs on the
other.** Run r2, after the TUI exited last (its exit wrote `last-prompt` → T3 leaf `51160e4d`):

- Fresh `session/load` **replayed** T1, T2 (BRAVO), T4 — the ACP branch.
- ACP T6 "What codewords do you know?" → **"ALPHA"**. Its record `e587658c` chains
  T1 → T3 → T6: the model ran on the TUI branch, not the branch the client displayed.
- TUI `--resume` then showed T1, T3, T6 (pty stream has `(T3)` and `(T6)`, no `(T2)`/`(T4)`),
  and T5 → "ALPHA".

The BRAVO branch is still in the file but is now orphaned: no later resume reads it.

### Mid-turn (r3) [O]

The TUI was counting 1..80 while ACP ran T2. Records of the two turns interleave line by line in
the file (lines 44-83). The ACP branch forks from the leaf before the counting turn
(`2a4ee6e2 -> [647566b2 TUI, c96d7e9a ACP]`). No error, no corruption, same split. Fresh load
+ T6 again answered "ALPHA is the only codeword", on the TUI branch.

---

## omp

### What each side saw [O] (run r2)

- `session/load` while the TUI was alive: ok in 3.9 s, replay = T1 + "OK".
- ACP T2 → "ALPHA and BRAVO." TUI screen unchanged; `(T2)` absent from the live pty stream.
- TUI T3 → "ALPHA". ACP T4 → "ALPHA and BRAVO."

### On disk: appends interleave, then a rewrite deletes the other writer's turns [O]

`~/.omp/agent/sessions/<cwd>/<ts>_<id>.jsonl`, line counts per step: 7 → 15 → 17 → **22**.

```
after T3 (17 lines): … 8 3be97bab user T2 (ACP) … 14 assistant "ALPHA and BRAVO."
                     15 c4fcd1c7 <- a5926092 user T3 (TUI, parent = TUI's own leaf)
                     16 1cebd6d5 assistant "ALPHA"
after T4 (22 lines): T3 lines are GONE; 15 0b1c1e32 <- 8c2bb46d user T4 (ACP)
                     13 toolResult now "[Superseded by a newer read of this file]"
```

Run r1 shows the same in the other direction: the TUI's rewrite after T3 removed the ACP's T2
(39 lines → 24), then the ACP's rewrite after T4 removed T3 (24 → 55 lines without T3).

Cause [R]: omp appends one line per entry, but several maintenance paths rewrite the **whole
file from the process's in-memory entries** (temp file + rename):
`SessionManager.rewriteEntries` → `#rewriteAtomically`
(`pi-coding-agent/src/session/session-manager.ts:881-893, 2291-2293`). Superseded-read pruning
calls it after a turn that re-read a file (`session-maintenance.ts:447-469`,
`pruneSupersededToolResults`, placeholder `"[Superseded by a newer read of this file]"` in
`pi-agent-core/src/compaction/pruning.ts:67`); compaction paths do too
(`session-maintenance.ts:425, 520`). A process cannot know the other writer's entries, so its
rewrite deletes them. Here the ACP side re-read `knowledge/kb.index` (the global llm-kb
extension loads in `omp acp`, which takes no flags), which triggered it.

On load, omp's leaf is simply the **last entry in the file** (`SessionEntryIndex.insert` sets
`#leaf = entry.id` for each entry in order, `session-manager.ts:248-255`). Without a rewrite,
the next load follows whichever process appended last.

### Restart [O]

TUI `--resume` after both stopped: pty stream has `(T2)`, `(T4)`, `(T6)`, no `(T3)`. T5 →
"ALPHA and BRAVO." The TUI's own T3 is lost from disk.

---

## agy (non-ACP analogue)

### What each side saw [O] (run r3)

- Headless T2 with `--conversation <id>` while the TUI was alive: rc 0, same conversation id,
  "I know the codewords **ALPHA** and **BRAVO**." TUI screen unchanged.
- TUI T3 → "The codeword is ALPHA."
- Headless T4 → "Based on this conversation, the only codeword mentioned so far is **ALPHA**."
  The second writer **lost its own T2** as well.

### On disk: step rows overwritten [O]

The model's history is `~/.gemini/antigravity-cli/conversations/<id>.db`, table `steps` with
`idx` as `PRIMARY KEY`. The TUI numbered T3 from its in-memory count (step 2) and wrote over
the headless process's rows:

```
final steps:  0 user ALPHA | 1 reply | 2 user (T3)  <- was T2's prompt | 3 reply "ALPHA" <- was T2's step 3
              4 reply "ALPHA and BRAVO" (orphan from T2) | 5 user (T4) | … | 8 user (T5) | 10 reply "ALPHA"
```

`transcript_full.jsonl` keeps both: it holds two records with `step_index 2` (T2 at 04:25:29,
T3 at 04:25:42). So the transcript and the DB disagree. TUI `--conversation <id>` restart showed
T3, T4 and T2's reply, but not T2's prompt; T5 → "only codeword … is ALPHA."

---

## What this means for hage driving a live foreign session

1. **No live sharing exists.** None of the three TUIs reloads or warns when another process
   writes its session. The human at the terminal never sees what hage sent, and the model in the
   terminal never knows it. hage never sees the terminal's turns either.
2. **The damage outlasts the overlap.** claude orphans one branch, and its ACP replay can show
   a branch the model does not run on. omp and agy delete the other writer's turns from the
   model's history. A later restart does not merge.
3. **Second-writer risk is real for every agent.** It is not only a display problem. It loses
   conversation content (omp, agy) or splits it (claude).

### A safe protocol

There is **no safe way to write while the TUI process lives**, even if the TUI is idle: the idle
TUI holds a stale in-memory history, and its next turn (or exit, for claude's `last-prompt`)
wins over hage's writes.

- **Hand over, do not share.** Before `session/load` / `resume` (or agy `--conversation`) of a
  foreign id, check liveness (claude: `claude agents --json` or `~/.claude/sessions/*.json`;
  omp/pi: the extension socket; agy: a held `presence/<id>.lock`). If the TUI lives, refuse,
  or `session/fork` (claude, omp) to a new id and say so.
- **The human must end the TUI first**, and resume it only after hage's ACP process ends. Then
  it sees hage's turns, because one writer ran at a time [I, consistent with every
  single-writer resume in [[session-restore-by-id]]].
- "ACP drives only while the TUI is idle, and the TUI is restarted after" is **not** safe:
  for claude the restarted TUI follows the last `last-prompt` record, which an idle TUI rewrites
  when it exits after hage's turn (r1, r2); for omp and agy the idle TUI's next turn overwrites
  hage's entries.
- For claude, after any accidental overlap, do not trust the ACP replay as "what the model
  knows": the replay rule (last leaf in file order) and the CLI rule (last `last-prompt`) differ.

---

## Reproduce

Harness: `tw.py` (claude, omp) and `tw_agy.py` (agy) in `/private/tmp/claude-1648278483/-Users-<user>-Data-hage/a92f01e1-20dc-49a9-adbc-c4ba98c5cd3e/scratchpad/` (temporary); `chain.py`
prints a transcript's parent chain and forks, `path.py` walks one record to the root. Outputs
per run in `out-<agent>-<run>/`: `log.txt`, `screen-*.txt` (pyte screen per step), `tui*.raw`
(pty stream), `transcript-<step>.jsonl` copies, `acp-load-resp-*.json`, agy `conv-*.db`.
