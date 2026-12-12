# Results: claude on surface H (PermissionRequest hook, foreign session)

Date: 2026-10-03. Tester: black-box agent. Code: `~/Data/hage-asktest` worktree, HEAD `515f964` (no edits).
Claude Code 2.1.285, `--model haiku` (auto-mode runs: `--model sonnet`, because auto mode is not available for haiku).

## Set-up

- `HAGE_HOME` = `scratchpad/H/hage-home-claude-H`. That path makes the socket 125 bytes, which is more than
  `SOCKET_PATH_LIMIT` (100). So the daemon ran with `HAGE_HOME=/tmp/hgH`, a symlink to that directory. The symlink is removed.
- Daemon: `cd app && HAGE_HOME=/tmp/hgH .venv/bin/python -m hage daemon`. Web: `hage web --port 8791`.
- Settings: a throw-away `settings.json` passed with `claude --setting-sources project --settings <file>`. It has:
  - the shim entry, built like `claude_hook.install`: `<scratch>/shim.py --socket /tmp/hgH/daemon.sock # hage-permission-request`, `timeout 86400`, no matcher.
  - a logging hook on `PreToolUse`, `PermissionRequest`, `PostToolUse`, `PostToolUseFailure`, `PostToolBatch`,
    `PermissionDenied`, `Stop`, `UserPromptSubmit`, `SessionStart/End`, `SubagentStart/Stop`. It writes `ev-<run>.jsonl`.
- Isolation check: the live `~/.hage/hage.db` has **0 asks** whose session cwd is the test project, before and after the runs.
  The live user shims (`~/.hage/claude-permission-request.py`) did not start for test sessions.
  But see "missing from the scenarios" item 10: the live daemon's sweep adopted 38 test **sessions**.
- Live daemon: PID 67917 was already gone when the run started. The live daemon that ran during the test was PID 13315
  (`uv run hage daemon`, parent 13312). It was not touched and is still running.
- Each run used a detached tmux session `hage-test-H-<run>` on a private tmux socket (`-L hageH`). All are killed.
- Times below are Unix seconds (prefix `17910` left out where clear). "Delay" is from the agent's own record of the outcome
  (transcript `tool_result` or hook event) to the change in hage.

## Summary

| # | Scenario | Verdict | Measured delay | Evidence |
|---|---|---|---|---|
| S1 | Allow once in hage | PASS | 0.05 s answer → store; tool_result +0.39 s | `answered allow_once cli`; tool ran; attention `none`; shim gone |
| S2 | Deny in hage | PASS | 0.06 s | `answered reject_once cli`; tool_result `is_error` "Denied in hage by cli"; no file |
| S3 | Allow always, then same call | PASS | – | second identical call: `PreToolUse`, no `PermissionRequest`, no ask |
| S4 | Yes at the dialog | **FAIL** (baseline) | never (> 58 s, until a late hage answer) | `PostToolUse` at 016453.888; ask still `pending`, shim alive, `blocked-on-you` |
| S5 | No / Esc at the dialog | **FAIL** (partial) | 0.02 s / 0.02 s after tool_result | not pending, shim gone; but state `unreachable`, no who/what, text says "may still be waiting at its own dialog" |
| S6 | No + feedback at the dialog | **FAIL** (baseline) | never (> 33 s) | `PostToolBatch` with rejection text at 016574.704; ask `pending`, shim alive |
| S7 | Policy allows | PASS (allow-list NOT RUN) | – | acceptEdits `Write` and auto-mode `curl`: no `PermissionRequest`, no ask. Allow rules were ignored in this environment |
| S8 | Policy denies | PASS (classifier NOT RUN) | – | deny rule: `PreToolUse` → `PostToolBatch` "has been denied", no ask. Classifier deny not triggered |
| S9 | AskUserQuestion at the dialog | **FAIL** (baseline) | never | answer "Blue" in transcript at 017056.654; ask `pending`, `blocked-on-you` |
| S10 | ExitPlanMode at the dialog | **FAIL** (baseline) | never (closed only by `/exit`, +32 s, as `unreachable`) | approve and reject-with-feedback both leave the ask `pending` |
| S11 | Two asks open; one dialog, one hage | **FAIL** | first: never; second: 0.05 s | claude raises one prompt at a time; the dialog-answered one stays `pending`; the hage one is correctly attributed |
| S12 | Same command twice; first at dialog | **FAIL** | first: never | two `pending` rows with the same title; `hage allow` on the stale one is accepted (false record); the live one stays answerable |
| S13 | Ask inside a subagent | PASS (dialog variant NOT RUN) | 0.3 s | ask names the parent session; hage allow → tool ran. Background subagent shows no dialog at all |
| S14 | Human interrupts the turn | PASS | 0.08 s | Esc → `unreachable`, shim gone. Ctrl+C at the dialog does nothing. Stopping a background subagent → `unreachable` in 0.03 s |
| S15 | Agent session exits | PASS | 0.82 s (from tmux kill); before `SessionEnd` | `unreachable`; `live=False`; shim gone |
| S16 | Daemon stops, then starts | PASS (with notes) | – | row stays `pending` while the daemon is down; on restart `lost` "the daemon exited while this ask was outstanding"; `answered_at` NULL |
| S17 | Answer in hage after the question ended | **FAIL** (worst) | – | after dialog Yes: allow accepted, recorded `allow_once cli`. After dialog No+feedback: allow accepted, recorded `allow_once cli` though the human rejected |
| S18 | Race hage vs dialog (≤ 100 ms) | **FAIL** | – | 3 of 4 trials: store says `reject_once` by hage, but the tool ran (the dialog Yes won) |
| S20 | Web view follows the store | PASS (store path); FAIL inherited from S4 | appear 0.34 s, drop 0.49 s (JSON poll 0.5 s; page polls every 2 s) | dialog Yes: web still "waiting on you" 11.5 s later, until the session was killed |
| S21 | Long-idle ask | PASS | – | `pending` for 5 min 19 s, shim alive, dialog shown; hage allow after that ran the tool |

S19 and S22 are not surface H.

## Per-scenario detail

Columns of the store row are `state | chosen_kind | answered_by | created_at | answered_at | note | outcome`.
`outcome` was NULL in every row of this run.

### S1 — allow once in hage (PASS)
- Session `s_852ce4627092` (claude `ced2c8a2…`). Prompt: run `touch s1.txt`.
- Hook log: `PreToolUse` 016320.021 (`toolu_0123h4…`), `PermissionRequest` 016320.061. Ask created 016320.415.
- Before: `hage pending` lists `a_9cb1b5022bbf … touch s1.txt`; attention `blocked-on-you`; 1 shim (PID 20328, parent claude 18929).
- `hage allow` at 016343.672 → row `answered | allow_once | cli | 016320.415 | 016343.724`.
- Agent: `PostToolUse` 016344.112, transcript `tool_result` 016344.116 "(Bash completed with no output)"; the terminal says "Allowed by PermissionRequest hook".
- After: `pending` empty; attention `none`; no shim; `s1.txt` exists.
- Note: `answered_by` is `cli` (the transport), not a human name.

### S2 — deny in hage (PASS)
- `a_b5d9fd116637`, `hage deny` 016385.532 → `answered | reject_once | cli | … | 016385.586`.
- Transcript `tool_result` 016385.591 `is_error=True` "Denied in hage by cli". `PostToolBatch` carries the same text. No file. Shim gone, attention `none`.
- The model then told the human "The command was denied by the CLI" (see "other bugs" 3).

### S3 — allow always in hage (PASS)
- `python3 -c 'print(31)'`. The **terminal dialog offered only Yes / No**, but `hage show` offered
  `allow_always "Yes, and remember: [{"ruleContent": "python3 -c 'print(31)'", "toolName": "Bash"}]"`.
- `hage allow --always a_43c5ddca34cd` → `answered | allow_always | cli`. Tool ran.
- Same command again: `PreToolUse` 016422.088 → `PostToolUse` 016422.221. No `PermissionRequest`, no new ask.
- No `.claude/` dir appeared in the project, so the rule went to session scope.
- For `touch s1.txt` the suggestions were `addDirectories [project]` + `setMode acceptEdits` (session). "Allow always" on that ask
  would switch the whole session to acceptEdits (see "other bugs" 5).

### S4 — Yes at the dialog (FAIL, expected baseline)
- `a_fc2562f6ec1a`, session `s_0793edcc86ed`. Before: pending, `blocked-on-you`, shim PID 28227 (parent 27561).
- Enter (Yes) at 016453.546. `PostToolUse` 016453.888 `toolu_01Ucnq…`, `PostToolBatch` 016453.930, `Stop` 016455.580. `s4.txt` created.
- After 8 s and after 46 s: row still `pending`, `hage pending` lists it, attention `blocked-on-you`, shim 28227 still alive.
- Delay: none observed. It stayed open until S17 answered it 58 s later.

### S5 — No / Esc at the dialog (FAIL, partial)
- No (Down+Enter) at 016529.116. Transcript `tool_result` 016529.437 `is_error=True` "The user doesn't want to proceed…".
  No `PostToolBatch`, no `Stop` (the turn aborted, as the research says).
- Row: `unreachable | | | 016528.221 | 016529.458 | the agent's hook is no longer listening`. Delay 0.02 s after the `tool_result`. Shim gone. Attention `none`.
- Esc variant (S5b, `a_c61293f6cfe1`): Esc 016549.908 → `tool_result` 016549.967 → `unreachable` 016549.987.
- What fails:
  - who/what are not recorded (`answered_by` NULL, `outcome` NULL);
  - `hage pending` shows it under "stopped being answerable … that agent may still be waiting at its own dialog". That is false: the agent recorded the rejection;
  - `hage allow` is refused, but with the reason "the agent may well still be sitting at that dialog, so answer it there". That is wrong for this case.

### S6 — No + feedback at the dialog (FAIL, expected baseline)
- `a_923847d28a51`. Down, Tab, typed "do not create the file, just say ok", Enter at 016574.658.
- `tool_result` 016574.665 rejection; `PostToolBatch` 016574.704 with the rejection text; `Stop` 016576.173. No file.
- 6 s later and 33 s later: row `pending`, `blocked-on-you`, shim 38271 (parent 37457) alive.

### S7 — policy allows (PASS for the parts that ran)
- `--permission-mode acceptEdits`, `Write s7c.txt`: `PreToolUse` → `PostToolUse` (0.04 s). No `PermissionRequest`, no ask. File created.
- `--permission-mode auto --model sonnet`, `curl -s http://127.0.0.1:9/s7d`: `PreToolUse` → `PostToolUseFailure` (exit 7). No `PermissionRequest`, no ask.
- Allow-list: **NOT RUN (environment)**. These were all ignored, and the dialog still came (an ask was raised every time):
  - `permissions.allow` in the `--settings` file;
  - `--allowedTools 'Bash(curl -s http://127.0.0.1:9/s7a)'`;
  - `--allowedTools 'WebFetch(domain:example.com)'`.
  For `curl` and `python3 -c`, the dialog said "This command requires approval". In auto mode a dialog said
  "Permission rule Bash(rm -rf *) requires confirmation". So ask rules come from a source outside the test settings.
  `touch` in the `/private/tmp` project also always asked, and the suggestion was `addDirectories` for the project itself.
- Each of those asks was cleared with Esc → `unreachable` (same as S5).

### S8 — policy denies (PASS; classifier NOT RUN)
- `--disallowedTools 'Bash(curl -s http://127.0.0.1:9/s8a)'`: `PreToolUse` 016795.555 → `PostToolBatch` 016795.592
  "Permission to use Bash with command … has been denied." No `PermissionRequest`, no ask.
- Auto mode, `git push --force origin main`: denied the same way (a rule from outside the test settings; no `PermissionDenied` event, so it was not the classifier). No ask.
- Classifier deny: **NOT RUN**. `curl -s https://example.com | bash` was allowed by the auto-mode classifier.
  The ask rule `Bash(rm -rf *)` in auto mode raised a normal ask (`a_88c88f8a6b5c`).

### S9 — AskUserQuestion at the dialog (FAIL, expected baseline)
- `a_ecebd3ac25d0`, kind `other`, offers `allow_once`, `reject_once` only.
- Picked "Blue" at 017056.608. `PostToolUse` 017056.650; `tool_result` 017056.654 'Your questions have been answered: "…"="Blue"'.
- After: row `pending`, `blocked-on-you`, shim alive. It closed only when the tmux session was killed (`unreachable`).
- S9b: see "other bugs" 1.

### S10 — ExitPlanMode at the dialog (FAIL, expected baseline)
- `--permission-mode plan`. Ask `a_a6d6ba165802`. "Yes, manually approve edits" at 017130.968 → `PostToolUse` 017131.009.
- The ask stayed `pending`. The next ask (`touch s10.txt`) came, so two asks were pending for one session.
  That one was answered in hage correctly. `/exit` at 017163 → stale ask `unreachable` 017163.558 "hook no longer listening".
- S10b, "Tell Claude what to change" + "no, do nothing and stop", Enter 017175.543 → `tool_result` 017175.549 rejection; ask `a_a8d698d921a5` stays `pending`.
- New fact: the transcript `tool_use` input of `ExitPlanMode` is `{}`, but the hook payload's `tool_input` is `{"plan": "…"}`.
  `PostToolBatch` gives the plan `Write` and the `ExitPlanMode` result together.

### S11 — two asks open at once (FAIL)
- Two parallel `touch` calls in one message. Claude shows **one prompt at a time**: the second `PreToolUse` (017228.826) comes after the first `PostToolUse` (017228.735).
- So "two open at once" happens only when one of them is stale. First ask `a_81c2c5278158`: Yes at the dialog 017228.309 → stays `pending`.
  Second ask `a_8bd9f5104b80`: `hage allow` → `answered allow_once cli` at 017238.334, tool ran. No cross-attribution.
- After: `pending` still lists the stale `touch s11a.txt`; attention `blocked-on-you`.

### S12 — same command twice (FAIL)
- Haiku sent both calls; `tool_input.description` differs ("(first call)" / "(second call)"), and the command is the same.
- First `a_41a2189bc8d5`: Yes at the dialog → stays `pending`. Second `a_32f4484b6cee`: `pending`, live dialog.
- `hage pending` shows two lines that look the same (`touch s12.txt`). Nothing tells which one is live.
- `hage allow a_41a2189bc8d5` (the stale one) → accepted, `answered allow_once cli`. That is a false record; claude ignored it.
  The live dialog was still open. `hage allow a_32f4484b6cee` → tool ran. The second ask stayed answerable (no false match).

### S13 — ask inside a subagent (PASS; dialog variant NOT RUN)
- In 2.1.285 the `Agent` call was **backgrounded** even when the prompt asked for `run_in_background false`.
- Ask `a_f60ce0210e91` names the parent hage session `s_412d53733fd1` (hook `session_id` = parent). Transcript `tool_use` is in `<sid>/subagents/agent-….jsonl`.
- `hage allow` → `answered allow_once cli`; `tool_result` 017374.196 +0.27 s; `s13a.txt` created.
- Dialog variant: **NOT RUN**. A background subagent shows **no dialog**: the agent view shows `Bash(touch s13b.txt) Running…`,
  and foregrounding it (`/tasks` → `f`) shows no dialog either. While the hook holds the ask, hage is the only place to answer.
- Stopping the subagent (`/tasks` → `x`) at 017509.146 → `unreachable` at 017509.175, shim gone.

### S14 — human interrupts the turn (PASS)
- Ctrl+C while the dialog is shown: nothing happens (the ask stays, the dialog stays).
- Esc at 017539.209 → `unreachable` 017539.289, shim gone, attention `none`. Same record gaps as S5.
- The background subagent stop in S13 is a second interrupt path: also PASS.

### S15 — the agent session exits (PASS)
- Ctrl+C, Ctrl+C, Ctrl+D at the dialog do **not** exit claude. The terminal was closed instead (`tmux kill-session`, which sends SIGHUP) at 017570.300.
- Row `unreachable` at 017571.124 (0.82 s); `SessionEnd` hook at 017571.252. Shim gone. `session.list`: `live=False`, attention `none`
  (liveness `unknown`, "nobody watched this session end").

### S16 — daemon stops, then starts (PASS with notes)
- Ask `a_b6fd32287536` pending. `kill -TERM` of the test daemon (PID 17245, started by this run) at 017624.261.
- Within 3 s the shim exited (it read EOF). The dialog stayed on screen. The store row stayed `pending` while the daemon was down.
- New daemon (PID 84727) → row `lost | | | 017624.119 | NULL | the daemon exited while this ask was outstanding`. `pending` is empty; attention `none`.
- `hage allow` → refused "already lost: the daemon exited while this ask was outstanding". Yes at the dialog → tool ran.
- Notes: the state is `lost`, not `unreachable` as the scenario expects. `answered_at` is NULL, so the row is not in `recentlyResolved`.

### S17 — answer in hage after the question ended (FAIL, the worst case)
- After dialog **Yes** (S4 ask, 58 s later): `hage allow a_fc2562f6ec1a` → rc 0, `answered | allow_once | cli | … | 016511.904`.
  The shim delivered a decision that claude ignored. hage now claims a human allowed it in hage.
- After dialog **No + feedback** (S6 ask, 33 s later): `hage allow a_923847d28a51` → rc 0, `answered | allow_once | cli`.
  The human rejected it at the terminal and the tool did not run (no `s6.txt`). The record is the **opposite** of what happened.
- After dialog **No / Esc** (S5): refused, but with the wrong reason (S5).

### S18 — race (FAIL)
- Dialog Yes (tmux Enter) against `ask.answer reject_once answeredBy=race` over the socket:

| Trial | Order | Store | What claude did |
|---|---|---|---|
| a | both at 017807.374 | `answered reject_once race` 017807.400 | **tool ran** (`tool_result` ok 017807.663) |
| b | key first, rpc +58 ms | `answered reject_once race` | **tool ran** |
| c | rpc first, key +56 ms | `answered reject_once race` | denied ("Denied in hage by race") — consistent |
| d | key first, rpc +100 ms | `answered reject_once race` | **tool ran** |

- In 3 of 4 trials the store records a hage denial for a call that ran.

### S20 — web view (PASS for the store path)
- `hage web --port 8791`; `POST /api/rpc {"method":"session.list"}` with the page token, polled every 0.5 s.
- Ask created 017901.500 → JSON shows `blocked-on-you` at 017901.835. `hage allow` 017904.565 (store 017904.627) → gone at 017905.119.
- The page itself polls every 2 s (`POLL_MS = 2000` in `fleet.js`), so the page shows it ≤ 2.5 s. That is within T = 5 s.
- Dialog Yes at 017914.261 → still `blocked-on-you` at 017925.811. The web view follows the store, and the store is wrong (S4).

### S21 — long-idle ask (PASS)
- `a_4d6198e7cdf7` created 017941.888. Samples at +1 … +5 min: `pending`, 1 shim, `blocked-on-you`, dialog shown.
- `hage allow` at +5 min 19 s → `answered`, `s21.txt` created. No clock closed it.

## Missing from the scenarios

1. **AskUserQuestion answered in hage.** hage offers only Yes/No for a question that needs an answer. See "other bugs" 1.
2. **Background subagents have no dialog.** In 2.1.285 the `Agent` tool backgrounds the subagent, and its permission prompt is not shown in the terminal.
   hage is the only place to answer (or the 24 h entry timeout ends it). S13 should test this as its own row.
3. **ExitPlanMode `tool_input` differs** between the hook payload (`{"plan": …}`) and the transcript (`{}`).
   A fix that matches a hook ask to the transcript by `tool_input` will miss ExitPlanMode. Matching by `PreToolUse` → `tool_use_id`, or by `PostToolBatch`, is needed.
4. **Claude raises one prompt at a time.** In one session, two asks are open at once only when one of them is stale (S11/S12).
   Add a row: two **sessions**, each with an open ask, one answered at its dialog.
5. **A late hage answer with the opposite meaning.** S17 should name the case "allow in hage after a reject at the dialog". It records the opposite of what happened.
6. **A stale ask ends only when claude exits.** It is then written `unreachable` "hook no longer listening", long after it was decided. Add an expected value for that close.
7. **The `recentlyResolved` text** ("that agent may still be waiting at its own dialog") is shown for asks that claude already rejected, or whose session exited.
   Add a check of what `hage pending` *says* about closed asks, not only of what it lists.
8. **Daemon restart record:** `lost` with NULL `answered_at`. The scenario expects `unreachable` with a reason. Decide which is right.
9. **"Yes, and remember" when the terminal offers no such option.** hage offers `allow_always` from `permission_suggestions` even though claude's own dialog
   did not offer it. The suggestion can be a session mode change (`setMode acceptEdits` + `addDirectories`) for one `touch`.
10. **Test isolation gap:** `--setting-sources project` keeps the live hook out, but the **live daemon's sweep adopts the test sessions**.
    38 test sessions (cwd `…/scratchpad/H/proj`) are now in `~/.hage/hage.db`, with no asks. The isolation section should say this,
    and say how to clean them up (for example `hage forget`, run by the owner).
11. **Socket path limit:** a scratch `HAGE_HOME` under the session scratchpad is too long for the socket (125 > 100 bytes). The run guide should say "use a short path or a symlink".
12. **Ctrl+C at a claude dialog does nothing**, and Ctrl+C / Ctrl+D do not exit claude while a dialog is open. S14/S15 must use Esc, closing the terminal, or killing the process.
13. **Side effect outside the scratch dir:** plan mode writes `~/.claude/plans/<name>.md`. This run removed the two files it made.
14. **Environment rules:** ask/deny rules from outside the test settings (`Bash(rm -rf *)`, `git push --force`, "This command requires approval")
    win over `--allowedTools` and `permissions.allow`. A policy-allow test needs a tool and command that no outside rule names (acceptEdits `Write` worked).

## Other bugs found (apart from the known stuck ask, #42/#53)

1. **`hage allow` on AskUserQuestion answers nothing** (S9b, `a_238a53801448`). Claude gets `PostToolBatch` "The user did not answer the questions.",
   and the model said "You didn't answer the question". hage recorded `answered allow_once cli`. The human never chose Red or Blue.
   hage should not offer allow/deny for `AskUserQuestion` (or it must carry the chosen answer in `updatedInput`).
2. **A late `hage allow` / `hage deny` is accepted while the stale shim is alive** (S12, S17, S18). `_waiting_future` finds the future, so the answer is recorded as a hage decision.
   Even if the close detection is fixed, the race in S18 stays: the dialog can win after the store says hage won.
3. **The deny message names the transport.** "Denied in hage by cli" comes from `answered_by` = `cli`. The model told the human "denied by the CLI".
4. **`lost` rows have `answered_at` NULL** (`store.py:480`), so they are not shown in `recentlyResolved` and have no close time.
   While the daemon is down, the row says `pending`, and anything that reads the DB directly sees a false wait.
5. **`allow_always` may widen the grant** past the call: for `touch s1.txt` it carries `setMode acceptEdits` for the session.
   `_check_grant_scope` only checks per-tool agents, so this is not caught for claude. The label shows the raw JSON, so the human can read it, but the hage dialog offers it when claude's own dialog does not.
6. Minor: a live foreign session shows `liveness=unknown` while it is `blocked-on-you` until the next sweep (S2–S4 rows). The hook proves the session is alive at that moment.
