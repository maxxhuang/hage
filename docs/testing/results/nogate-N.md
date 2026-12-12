# Ask lifecycle results: surface N (no gate)

Date: 2026-10-03. Tester: black-box agent. Code: worktree `~/Data/hage-asktest`
at `515f964`. Agents: `pi` 0.80.3, `omp` 17.4.0 (model GPT-5.6-Sol via openai-codex).
Scenarios: `docs/testing/ask-lifecycle-scenarios.md`.

## Set-up

- Daemon: `HAGE_HOME=/tmp/hgN .venv/bin/python -m hage daemon` from the worktree venv (PID
  18827). `/tmp/hgN` was a symlink to `$SCRATCH/N/hage-home-N`. The scratch path itself is
  125 bytes to the socket, over the 100-byte limit, so a short link was necessary.
- Agents ran in detached tmux sessions `hage-test-N-pi`, `hage-test-N-omp`,
  `hage-test-N-ompask`, in throw-away dirs `$SCRATCH/N/proj-*`.
- Observation: a probe on the daemon socket. `session.list` (`attention`, `liveness`, `live`,
  `pid`, `activity`) and `ask.pending` (`asks`, `recentlyResolved`), every 0.5–4 s. Some
  polls forced a sweep (`session.discover`); the passive polls show the real 60 s sweep delay.
- The agents write their transcripts to the real `~/.omp/agent/sessions` and
  `~/.pi/agent/sessions`. hage reads those paths from `~`. A separate `HOME` would need a copy
  of the OAuth stores, and a copy can rotate the refresh token. Side effect: the live daemon
  can adopt these scratch sessions as read-only foreign rows. No live config was edited.
- Live daemon: PID 67917 was **not running** when the test started. The daemon on `~/.hage`
  was PID 99329. It ran before and after the test, and the test did not touch it.

## Summary

| Test | Agent / origin | Verdict | Short reason |
|---|---|---|---|
| S22 | omp, foreign (default `yolo`) | **PASS** | `write` + `bash` ran; 0 asks; `attention: none` in all 15 polls |
| S22 | pi, foreign | **PASS (partial)** | Model call failed: pi's openai-codex token is invalid. A human `!` shell command ran; 0 asks; `attention: none` |
| S22 | pi, app-created (`hage new`) | **PASS for asks / FAIL for the record** | `hage new --agent pi` is refused (correct). It leaves a ghost `created` row with `liveness: exited-crashed` |
| T2 | omp, foreign, at its own dialog (`--approval-mode always-ask`) | **GAP (expected on today's code)** | hage shows `attention: none`, liveness `alive`, activity "running echo …". The web view says "Nothing is waiting on you." Nothing changes when the human approves, denies or presses Esc |
| S15 | omp, foreign | **PASS, delay over T** | `live` → false and liveness → `unknown`, 25.4 s after `/exit` and 29.6 s after a kill while the dialog was open. The 60 s sweep sets the bound, not T = 5 s |
| S15 | pi, foreign | **FAIL** | Liveness is `unknown` and `live: false` while pi runs. hage cannot see a live pi session at all |
| S20 | all three | **PASS (vacuous) for asks; see T2** | `attention` never left `none`, so the web never showed **waiting on you**. For omp at its dialog the web said "running" and "Nothing is waiting on you" |

## Per-test detail

### S22, foreign omp

- Start: `omp` in `proj-omp`, no flags (default approval mode `yolo`).
- Prompt 16:34:51: "Use your write tool to create hello.txt … then run the bash command
  `ls -la && rm -f nothing.tmp && echo done`".
- Agent record: `hello.txt` created, bash ran (`done` in the output). omp also wrote
  `KNOWLEDGE.md` because of the global user instructions.
- hage: adopted as `s_6c81fe7dce76` at 16:34:58 (forced sweep). From 16:34:51 to 16:35:39:
  `pending: []`, `recentlyResolved: 0`, `attention: none`, `liveness: alive`,
  `pid: 30027`, `gate.coverage: unobserved`.
- Shims: none. No hook is in play for omp.
- **Verdict: PASS.**

### S22, foreign pi

- Start: `pi` in `proj-pi`.
- Prompt 16:33:02 (the same write + shell request). pi answered:
  `Error: Your authentication token has been invalidated. Please try signing in again.`
  The model did not run, so no agent tool call was possible. pi's only configured provider is
  `openai-codex`; the credentials were not examined further.
- Replacement action: the human ran `!echo hi > hello.txt && ls` in pi's TUI (16:34:25). The
  transcript has a `bashExecution` record; `hello.txt` exists.
- hage: adopted as `s_65628487c647` at 16:33:09. In every poll: `pending: []`,
  `attention: none`, `liveness: unknown`, `live: false`, `pid: null`.
- **Verdict: PASS for "no ask, never waiting on you".** The agent-tool path was not run.
  Repeat it when pi has a valid login.

### S22, app-created pi (`hage new --agent pi`)

- `hage new --agent pi --cwd …/proj-pinew --mode default` →
  `hage: unsupported operation: pi has no control surface; sessions can only be read`,
  exit 1. Without `--mode`, the result is the same. This is correct: pi has no ACP, so an
  app-created pi session cannot exist (KNOWLEDGE.md, ticket 05).
- **But each refused call leaves a row:** `s_22cd2497a1a9` and `s_2d67a2257e8c`, origin
  `created`, `liveness: exited-crashed`, and mode `default` on the first one. `hage ls`
  and the web show them as sessions that crashed. No pi process ever ran. See bug B1.
- No ask, `attention: none`. **Verdict: PASS for asks, FAIL for the record (false claim of
  a crash).**

### Test 2: foreign omp at its own approval prompt

- Start: `omp --approval-mode always-ask` in `proj-ompask` (a runtime override; omp does not
  persist it). Adopted as `s_3f0cf2a11d5f`, `pid 37307`, `liveness: alive`.

| Step | Agent time | Agent record | hage (`session.list`, `ask.pending`) | Delay |
|---|---|---|---|---|
| Dialog 1 open ("Allow tool: bash / echo approved-one > one.txt") | 16:36:18.3 | transcript: `tool_execution_start` + assistant `toolCall`, no `toolResult`. Terminal title `π ! Run bash command and reply` | `attention: none`, `pending: []`, `hage pending`: "nothing waiting on you", `activity: "running echo approved-one > one.txt"` | never shows waiting |
| Human **Approve** in omp | 16:37:24.6 | `toolResult` 16:37:24.66; `one.txt` created; title back to `π >` | `attention: none` (no change). `activity` still "running echo …" 31 s later. At 16:38:12 it became "running echo approved-one into one.txt", which still says running | activity ≈ 48 s; attention n/a |
| Dialog 2 open (`echo rejected-two > two.txt`) | ≈16:39:30 | same pattern; title `π !` | `attention: none`, `pending: []`, activity "running echo rejected-two > two.txt in bash" | never shows waiting |
| Human **Deny** in omp | 16:39:48.4 | `toolResult` `isError: true`, text `Tool call denied by user: bash` (16:39:48.77). `two.txt` not created | `attention: none`. Activity at 16:40:58: "running echo two.txt command, which failed, then replying Rejected" | activity 70 s; it says "failed", not "denied" |
| Dialog 3, human **Esc** | 16:42:19 | `toolResult` `Tool call denied by user: bash`, the same as Deny. The turn continued and ended ("Denied.") | `attention: none` | — |
| Dialog 4 open, then the tmux session is killed (SIGHUP) | 16:43:15.2 | no record; the process is gone ≈2–5 s later | liveness `unknown`, `live: false` at 16:43:44.8. Activity stayed "running echo four > four.txt" until 16:44:24 ("… before session ended via sighup") | 29.6 s |

- **What hage says while omp waits on a human:** nothing about the wait. The row says
  `alive` and the web says "running". The inferred activity line says the command is
  **running**, and the web banner says **"Nothing is waiting on you."** Both are false while
  the dialog is open. It does not clear on approve or deny, because it was never set.
- Signals that exist today and that hage does not use:
  1. omp's terminal title: `π !` while blocked, `π >` idle, `π ⠧` working. (Ticket 10:
     "Agent blocked on the user".)
  2. The transcript: an open `tool_execution_start` with no `toolResult`. This is
     ambiguous: a long bash call looks the same. The close is clear: `toolResult` with
     `Tool call denied by user: <tool>` means denied (also on Esc), and a normal result means
     allowed.
  3. `tool_approval_requested` / `tool_approval_resolved`. These fire only if an extension
     registers a handler. hage ships no omp extension (no `tool_approval` string in
     `app/src/hage`).
  4. argv: the process table shows `--approval-mode always-ask`, so the sweep can know
     that this foreign omp can block on a human.
- **Verdict: GAP.** It is not a FAIL of any current scenario (N only says "never show an
  ask"). It is a false negative of the claim "hage says a session is waiting on you".

### S15 / S20

- **omp, foreign, idle, `/exit`** at 16:40:17.5 → `live: false`, `liveness: unknown` at
  16:40:42.9 (25.4 s). No ask existed. Delay = time to the next 60 s sweep.
- **omp, foreign, killed with the dialog open** → 29.6 s (see the table above). No ask was
  left behind, because none was ever created.
- **pi, foreign:** the row is `unknown` / `live: false` while pi runs and after it exits.
  The only trace of the live process is the `hage ls` footer `(1 live pi process(es) not
  matched to any session)`, and that footer goes away after exit. Cause: `PiAdapter.
  recognize_process` needs the transcript in the process's open files. pi does not hold
  its `.jsonl` open (`lsof` shows none). The `lsof -c bun -c node -c claude` filter in
  `discovery.py` also does not select a process named `pi`. **FAIL** for "liveness follows
  the agent".
- **S20:** the web polls `session.list` every 2 s (`fleet.js` `POLL_MS`) and renders
  `attention === "blocked-on-you"` as **waiting on you**. `attention` stayed `none`, so the
  web never showed waiting. That is correct for omp `yolo` and pi, but wrong while omp is at
  its own dialog: the row says "running" and the banner says "Nothing is waiting on you."

## Missing from the scenarios

1. **A new surface: O, "observe-only".** For a foreign omp in a gating mode (`always-ask` or
   `write`), hage cannot answer the ask, but it can know about it. Proposed rows:
   - O1: while the agent's dialog is open, the session shows **waiting on you (answer in the
     agent)** within T, with no `hage allow` / `deny` affordance. `hage pending` lists it as
     not answerable here.
   - O2: Approve in the agent clears the mark within T and records allowed by the agent's
     dialog. O3: Deny or Esc clears it within T and records denied. (omp records both as
     `Tool call denied by user`.)
   - O4: process death with the dialog open clears the mark (no `resolved` event comes, so
     only the pid check catches it).
   - O5: `hage allow` / `deny` on an observe-only ask is refused with "answer it in omp".
   - Sources, best first: `tool_approval_requested` / `tool_approval_resolved` through an
     omp extension (the Herdr module is the template), then the terminal title `π !`, then
     the transcript (open `tool_execution_start` + argv `--approval-mode`).
2. Surface N rows say "no ask", but they do not test the **banner text**. "Nothing is
   waiting on you" is a claim too. Add: with a no-gate or observe-only agent, the empty state
   must not claim that nothing waits when hage cannot know (for example "Nothing is waiting
   on you through hage").
3. **S15 for surface N**, with a stated bound. Today the bound is the 60 s sweep, not T. The
   file lists S15 for H and A only.
4. **Foreign pi liveness** (a no-gate agent that hage cannot attribute to a pid). Add a row:
   "a live foreign session reads `alive`", or the row must say *unattributed* and not
   `unknown`.
5. **`hage new` on an agent with no control surface** (pi): refused, and no row is left. The
   surface table lists "pi" under N without saying that app-created pi is impossible.
6. The inferred **activity line** during an open dialog: it must not say "running" a command
   that waits for approval, and it must not lag a close by 60 s or more.
7. omp in `always-ask` treats **Esc as Deny** (`denied by user`). The research doc lists
   this as unknown (`wrapper.ts:332`); this run answers it for the TUI.

## Other bugs found

- **B1: a refused `session.new` leaves a ghost row marked `exited-crashed`.**
  `daemon.py` `_rpc_session_new` writes the `created` row before it calls
  `adapter.create_session`. On any exception it sets `exited-crashed`. For pi the refusal is
  `UnsupportedOperation`, so nothing ran and nothing crashed. Each try adds one more crashed
  session to `hage ls` and the web. Fix direction: check `static_capabilities.create` (or
  catch `UnsupportedOperation`) before the row is written, or delete the row on refusal.
- **B2: foreign pi is never `alive`.** See S15. `discovery._lsof` filters on
  `bun`/`node`/`claude`, and pi holds no transcript open anyway. A cwd + start-time match, or
  pi's `--session` argv, is necessary.
- **B3: the inferred activity says "running" for a tool that waits for approval**, and it
  lags by up to `min_interval` = 60 s (measured 48 s and 70 s). After a deny it said
  "failed". After the process died it said "running …" for 40 s more.
- **B4 (minor): the hook status ignores `HAGE_HOME`.** With a scratch `HAGE_HOME`, `hage ls`
  prints `claude: installed but the shim is missing — reinstall`, because it reads the
  global `~/.claude/settings.json` (which points at `~/.hage`) and looks for the shim in the
  scratch home. The message is wrong for a scratch daemon, and "reinstall" would edit the
  live settings.
- **Note:** a scratch `HAGE_HOME` under the session scratchpad is over the socket-path
  limit. The scenarios file suggests `$SCRATCH/hage-home-<agent>`. That path fails unless
  `$SCRATCH` is short.

## Clean-up

Stopped: the test daemon 18827, omp 30027 (`/exit`), omp 37307 (tmux kill), pi 22744
(`/quit`). The tmux server ended with its last session. `/tmp/hgN` removed. The scratch
store stays at `$SCRATCH/N/hage-home-N`. No repo code changed, and nothing was committed.
