# Ask lifecycle: test scenarios

First written 2026-10-03 (#42, #53); brought up to the closed decisions of map #60 on 2026-10-09
(#53 #61 #62 #63 #66 #68 #70 #73). Research: `docs/research/permission-decided-elsewhere.md`.
The harness that runs these rows is `app/tests/test_ask_lifecycle.py` (#72); how to run it is in
`app/tests/REAL_AGENTS.md`.

## The claim under test

hage says a session is **waiting on you** (`attention: blocked-on-you`, an ask in `hage pending`)
only while the agent is really stopped on that question. When the question ends — wherever it was
answered — hage must:

1. take the ask out of `pending` and drop the session's **waiting on you** mark,
2. record **who** ended it (`ended_by`: `hage`, `dialog`, `policy`, `nobody`),
3. record **what** happened to the call (`result`: `ran`, `not-run`, `unknown`), and never claim a
   human decided through hage when that did not happen,
4. refuse a later `hage allow` / `hage deny` on that ask, with a reason that names where it ended,
5. leave no process behind (no hook shim parked on the daemon socket after the question ended).

A failure of 1 is the bug Max reported (session `s_f9fffd648d67`, 2026-10-03). A failure of 3 or
4 is worse: the app makes a false claim about a managed agent.

The record (#53): an ask that ended without a hage answer is `ended-elsewhere` with `ended_by` and
`result`; one that hage answered is `answered`; one whose hook dropped is `unreachable` /
`nobody` / `unknown`; one the app cancelled is `cancelled`. An `answered` ask that the agent's own
end event contradicts becomes `ended-elsewhere`, with hage's try only in the note (#62).

## Surfaces

hage meets an agent's question on one of these surfaces. Each adapter declares its surfaces in
code (`ask_surfaces`, `adapters/base.py`); `tests/test_ask_surfaces.py` fails in the default run
when a declared surface has no driver in the harness or no row here.

| Id | Surface | Agents today | Who can answer |
|---|---|---|---|
| **H** | Hook that races the agent's own dialog, on a foreign session | claude; foreign opencode with the hage plugin (#1014) | hage, the agent's own dialog, the agent's policy |
| **A** | ACP gate on an app-created session (`hage new`) | claude, omp; opencode in `default` and `plan` (#1013) | hage, the agent's policy |
| **O** | Observe only: the agent gates, hage cannot answer | foreign omp in `always-ask` with the hage extension (#66); agy `ask_question`; agy's own dialog under a gating policy, from agy's log (#175) | the agent's own dialog. hage shows **waiting on you** and clears it, but offers no answer |
| **N** | No gate | pi; foreign omp in yolo; foreign opencode with no hage plugin; opencode that hage starts in `auto` (#1013); agy for a tool not on hage's list; foreign codex with no hage hook, under `auto_review`, `-a never` or `codex exec` | the agent alone. hage never shows an ask |
| **P** | Hook that decides first (the agent waits on the hook, no dialog races it) | agy `PreToolUse`; foreign codex `PermissionRequest` (#382) | hage; when the hook dies, the agent's own rule (agy: deny; codex: its own dialog or reviewer) |
| **G** | App-server gate (JSON-RPC), app-created | codex in mode `default` (`CodexSession`, #383); in `auto` codex's own reviewer decides and hage asks nothing | hage; a second client is not possible: hage's app-server has one client |

A new agent is mapped to a surface first. A new surface means new rows in this file.

**opencode on H (#1014).** The hage plugin answers `once` or `reject` only, so S2 has no
`--feedback`, and S3 has no allow-always: `allow_always` is not offered, because OpenCode's `always`
writes a rule for the whole project into the user's store. OpenCode's dialog stays open beside
the ask, so S4 and S5 end as `ended-elsewhere` / `dialog`, and an answer in hage withdraws the
dialog (`$/cancel_request`). The dialog's end can reach the daemon before the ask opens: the daemon keeps it (`end_may_precede_ask`) and the ask ends as it opens, so S4 and S5 hold in both orders. A question form is an observed ask (S9): hage cannot answer it. The
row is walked by `.agents/skills/verify/scripts/opencode_plugin.sh`, not by the harness.

**opencode on A, a fire (#1183).** `opencode acp` listens for its server's events only while a
`session/prompt` is open, so an automation fire's ask never reaches the ACP gate. hage writes its
plugin into the config home of the servers it drives, and the plugin sends only such asks (S61).
The row is covered by `app/tests/test_opencode_daemon.py`,
not by the harness.

## Scenarios

`T` is the detection bound: **T = 5 s** after the agent's own record of the outcome (transcript
write or hook event). It is a test limit, not a timer: no clock ever closes an ask (S21). Each run
records the measured delay.

| # | Scenario | Surfaces | Expected in hage |
|---|---|---|---|
| S1 | Allow once in hage | H, A, P | `answered`, kind `allow_once`; tool runs; mark gone |
| S2 | Deny in hage | H, A, P | `answered`, kind `reject_once`; tool does not run; claude's model reads "The user denied this tool call in hage." With `--feedback` (H only; A refuses it): the model also reads "The user said: …" |
| S3 | Allow always in hage, then the same call again | H, A | claude: only `addRules` suggestions are offered as allow-always (#64); the second call raises no ask. omp: `allow_always` refused (`StandingGrantTooWide`) |
| S4 | **Yes at the agent's dialog** | H | within T: `ended-elsewhere` / `dialog` / `ran`; shim gone |
| S5 | **No / Esc at the agent's dialog** | H | within T: `ended-elsewhere` / `dialog` / `not-run`; shim gone |
| S6 | **No + feedback at the dialog** | H | as S5 |
| S7 | Policy allows (auto mode, allow-list, `acceptEdits`) | H, A | no ask; if one is made, `ended-elsewhere` / `policy` / `ran` within T |
| S8 | Policy denies (auto-mode classifier, deny-list) | H, A | no ask; if one is made, `ended-elsewhere` / `policy` / `not-run` within T |
| S9 | `AskUserQuestion` answered at the dialog | H | as S4 |
| S10 | `ExitPlanMode` answered at the dialog | H | as S4 / S5 |
| S11 | Two asks open at once; one answered at the dialog, one in hage | H | each ask closes on its own; neither answer is attributed to the other |
| S12 | The **same** command asked twice in a row; first answered at the dialog | H | first closes; second stays `pending` and answerable (bound by `tool_use_id`, not by tool + input) |
| S13 | Ask raised inside a subagent (Task tool) | H, A | ask names the session and the subagent (its type and description; H #133, claude on A #138); closes as S1, or as S43 / S44 when handed back. omp on A: **no ask** (its subagents are never gated, #67); the tool runs and the declared gate note says so |
| S14 | Human interrupts the turn while the ask is open | H, A | H: Esc at claude's dialog is S5. A: `hage cancel` is S19 |
| S15 | The agent session exits while the ask is open | H, A, O | within T: not `pending`. H: `unreachable` / `nobody` / `unknown` (the shim dies). A: S25. O: `nobody` / `not-run` |
| S16 | The daemon stops while the ask is open, then starts | H, A | at the stop: `unreachable` / `nobody` / `unknown` (#68); the agent falls back to its dialog (H) or stops (A); after the start nothing is pending; `lost` is never written |
| S17 | Answer in hage **after** the question ended elsewhere | H, A, O | refused (-32005), naming where it ended; nothing recorded as a hage decision |
| S18 | Race: hage answer and dialog answer within ~100 ms | H | exactly one decision recorded, and it is the one the agent acted on (#62) |
| S19 | `hage cancel` / `hage stop` while the ask is open | A | `cancelled` with the reason; the agent does not run the tool |
| S20 | Web view follows the store | H, A, O | `session.list` shows `attention: blocked-on-you` within T of the ask, and drops it within T of the close |
| S21 | Long-idle ask (no answer for minutes) | H, A | stays `pending` while the agent is really waiting. No clock may close it |
| S22 | No-gate agent runs a tool that would need approval elsewhere | N | no ask, no **waiting on you**, ever |
| S23 | The agent withdraws its own request (ACP `$/cancel_request`; claude-agent-acp when its inner claude dies) | A | within T: `ended-elsewhere` / `nobody` / `unknown`; a late answer is refused |
| S24 | A new prompt is sent while an ask is open | A | omp (hage interrupts the turn to send the prompt): within T `cancelled` / `hage`, note "the turn was interrupted to send a new prompt"; the agent does not run the tool; a late answer is refused. claude (queues): the ask stays open and answerable |
| S25 | The agent process is killed while an ask is open | A | within T: `ended-elsewhere` / `nobody` / `not-run`; session `exited-crashed`; a late answer is refused |
| S26 | Observe-only agent stops at its own dialog, then the human approves / denies / presses Esc, or the agent is killed | O | **waiting on you** within T (an ask with no options); `hage allow` refused, naming the agent's terminal; then `ended-elsewhere` / `dialog` / `ran` or `not-run`; killed: `nobody` / `not-run` |
| S27 | The banner "Nothing is waiting on you" is shown | all | true at that moment: no live agent of any surface is stopped at a question |
| S28 | Allow / deny in hage on a hook that decides first | P | `answered`; the tool runs / does not run; the shim exits; no dialog opens (agy: tool `ERROR` "denied by pre-tool hook") |
| S29 | The human interrupts the turn (Esc) while the hook waits | P | within T: not `pending`, `unreachable` / `nobody` / `not-run`, note "turn interrupted"; the shim is gone (hage did not end it, so not `cancelled`, #121) |
| S30 | The agent process is killed while the hook waits | P | within T: not `pending`, `unreachable` / `not-run`, note "agy exited"; session not live; no shim left (agy's hook outlives a SIGKILL to agy alone; the shim leaves when its parent changes, #121) |
| S31 | The hook timeout fires before hage answers | P | within T: not `pending`, `unreachable` / `nobody` / `not-run`, note "agy's hook timeout (N s) blocked the call". agy: the call is **denied** (measured, 1.3.2) |
| S32 | The daemon is down; the shim cannot connect | P | the shim prints nothing at once; the agent goes on under its own policy; nothing is recorded |
| S33 | A tool not on hage's agy list | P, N | no ask, no **waiting on you** (the default list is `run_command`, `send_command_input` since #128, and `read_url_content` since #174) |
| S34 | codex: a call that its policy or rules allow | P | no `PermissionRequest`, no ask |
| S35 | Observed agy question, then the human interrupts the turn | O | no event fires at the interrupt. Within T of the next `PreInvocation` (the next prompt) or of agy's exit: `ended-elsewhere` / `nobody` / `not-run`. Bound: with no new prompt and no exit, the question stays open (#121) |
| S36 | Accept / decline / cancel in hage on an app-server request | G | `answered`; `serverRequest/resolved` arrives; `item/completed` `completed` / `declined` |
| S37 | `turn/interrupt` (hage cancel) while a request is open | G | `cancelled` "turn interrupted"; a late answer is refused (codex itself drops it silently) |
| S38 | A second client answers first | G | `ended-elsewhere`, `ended_by` = the other client; outcome from `item/completed` |
| S39 | `item/tool/requestUserInput` (codex question, Plan mode) | G | a Question: `hage answer`; closes on `serverRequest/resolved` |
| S40 | The user's `approvals_reviewer = "auto_review"` | G, P | G: hage states the reviewer per mode (`user` in `default`, `auto_review` in `auto`, #379), so the config never decides. P after a silent hook: no **waiting on you** |
| S41 | A foreign codex session with no hage hook stops at its dialog | none | hage cannot see it; S27's banner names the gap |
| S43 | A subagent's call that an `ask` rule matches (claude) | H | handed back at once: the shim gets no decision, claude shows its dialog; the ask stays `pending` (**waiting on you**) and refuses a hage answer, naming claude's terminal. Yes: `ended-elsewhere` / `dialog` / `ran`. No: `PostToolBatch` "Permission for this tool use was denied." → `ended-elsewhere` / `dialog` / `not-run` (#134) |
| S44 | A held subagent ask, then `hage handback` (or **Answer in terminal**) | H | the shim exits with no decision and claude shows its dialog; then as S43. `hage handback` on a main-agent ask, a non-pending ask, or one already handed back is refused (#134) |
| S42 | `ExitPlanMode` answered in hage | H | the ask offers claude's three plan choices; `answered`. Auto-accept edits: the session is `acceptEdits` (the next `touch` raises no ask). Manually approve edits: `default` (the next `touch` asks). Keep planning + feedback: the model reads the feedback; the session stays in plan mode (#117) |
| S43 | Nobody answers an agy ask before its **Deadline** | P | within T of the deadline: `cancelled` / `policy`, note "no answer in N s; agy's policy decided"; the shim prints nothing and agy's policy decides (`always-proceed`: the tool runs); `PostToolUse` then gives the result `ran` (#128) |
| S45 | The agent's own config turns its gate off (omp: `tools.approvalMode: yolo` in the global or project config) | A | in a gated hage mode the call still asks; `answered`; the tool runs. hage starts omp with a `--config` overlay that sets `approvalMode` to null (#135) |
| S46 | A listed agy call under a gating agy policy (`request-review`, `strict`, or no `toolPermission` key) on a foreign agy | P | no ask and no **waiting on you** in hage; the shim gets no decision at once and agy's own dialog asks (`-p`: soft-denied, the tool does not run). The wait at agy's dialog is #161 / #175 (#173) |
| S47 | The same on an agy session that hage started (`-p` stream-json) | P | the ask offers only Deny; `hage allow` is refused, naming agy's policy and headless mode; at the **Deadline**: `ended-elsewhere` / `policy` / `not-run` (agy soft-denies). Since #174 only an agy started without `--dangerously-skip-permissions` (hage's hook installed after it started). Unit test only (#173) |
| S48 | A listed agy call when hage cannot read agy's policy (a file that is not JSON, a value it does not know) | P | the ask offers Deny and **Let agy decide** (`hage handback`); `hage allow` is refused, naming the policy. Let agy decide: the shim gets no decision; agy's `PostToolUse` → `ended-elsewhere` / `policy` / `ran`. Unit test only (#173) |
| S49 | A listed call on an agy that hage started (`hage new --agent agy`) with hage's agy hook installed | P | agy runs with `--dangerously-skip-permissions`, so the hook is the only gate: the ask offers Allow and Deny and has **no Deadline** (still `pending` past the foreign one); Allow → `answered`, the tool runs; Deny → the tool does not run. Unlisted tools run with no ask (#172, #174) |
| S50 | A foreign agy TUI under a gating policy stops at its own dialog (a call not on hage's list, or a listed one hage let through), then Yes | O | within T of agy's log line `Surfacing tool confirmation … at step N`: a **Handed back** ask (no options), the session **blocked on you**; `hage allow` is refused, naming agy's terminal. Yes: `ended-elsewhere` / `dialog` / `ran` (log `approved=true` or `PostToolUse`). The ask is made only when the line names a call the hook saw (same step and tool); a changed line shows nothing (#175) |
| S51 | The same, then No | O | `ended-elsewhere` / `dialog` / `not-run` (log `approved=false`, or the transcript's `ERROR` record "user denied permission") |
| S52 | The same, then Esc | O | `ended-elsewhere` / `dialog` / `not-run`, note "Esc …" (log `Interrupt cleared pending tool confirmation`). With no log line: the next `PreInvocation` → `nobody` / `unknown` |
| S53 | The same, then agy is killed | O | within T: `ended-elsewhere` / `nobody` / `not-run`, "the agy process ended at its own dialog" |
| S54 | codex: Allow / Deny in hage (Deny with `-m`) | P | `answered`; Allow: the tool runs, `PostToolUse` for the bound `tool_use_id` → result `ran`; Deny: codex shows "Blocked by hook" with the text, the model reads it, result `not-run` at once (#382, walked 0.164.0) |
| S55 | codex: Esc while hage holds the ask | P | within T: `ended-elsewhere` / `nobody` / `not-run`, note "codex's Interrupt: the turn was aborted (Esc or Ctrl-C)" (the shim is SIGKILLed; `Interrupt` ends the dropped ask). A subagent's ask: `unreachable` / `not-run` (no `Interrupt`) |
| S56 | codex: nobody answers before the **Deadline** | P | `cancelled` / `policy`, "no answer in N s; codex's own dialog or reviewer decides"; codex's dialog opens; its Yes → result `ran`, Esc → `not-run` (walked, Esc) |
| S57 | codex: `hage handback` on a held ask (main or subagent) | P | the shim gets no decision; codex's dialog opens; the ask stays `pending`, refuses answers; Yes → `ended-elsewhere` / `dialog` / `ran` (walked); Esc → `dialog` / `not-run` |
| S58 | codex `--no-daemon` killed while hage holds the ask | P | within T: `unreachable` / `nobody` / `not-run`, "the codex process that ran the hook exited"; no shim left (the shim leaves when its parent changes; walked, < 4 s) |
| S59 | codex on its shared daemon: the TUI quits or is killed while hage holds the ask | P | the ask stays `pending` and answerable (the hook lives in the daemon, #385); `codex resume <id>` shows the same request after a no-decision; the ask ends when the daemon exits. Walked 0.164.0 (#384): the hook's parent is the daemon; TUI SIGKILLed while held → still `pending`, Allow in hage web → `answered` / `ran`. The end at the daemon's exit: not walked (the Deadline came first) |
| S60 | codex: hage's entry is untrusted or modified (another group added before it, a changed timeout) | P, N | codex skips the hook: no ask; `hage hook status` says NOT TRUSTED naming the entry, `hage doctor` `codex-hook` is broken, Needs you shows the problem. Unit test |
| S61 | An OpenCode automation fire in a gated session hage drives (`default`) runs a tool call while no hage prompt is open | A | ACP carries no frame for it; hage's plugin in the session's server sends the ask (#1183). `pending` on the driven row, no row adopted; Allow → `answered` / `ran` and the fire ends; Deny → `answered` / `not-run`; Interrupt (no prompt waiting) → `cancelled`, the plugin rejects it in OpenCode and the fire ends `interrupted` (#1189); Stop → `cancelled`, and the reject races the process exit (it came first in both measured runs); `hage handback` refused; the server exits → not `pending`. While a hage prompt is open the plugin's copy is declined and the ACP gate is the one ask |

Rows S28–S41 are from #73 (`docs/research/codex-agy-ask-surfaces.md`, branch
`research/codex-agy-ask-surfaces`).

Notes from the runs (`docs/testing/results/`):

- claude raises one dialog at a time, so S11 needs one stale ask plus one live ask.
- `ExitPlanMode` carries `{"plan": …}` in the hook payload but `{}` in the transcript: a fix that
  matches on `tool_input` misses it.
- A subagent shows no dialog while hage's hook holds its ask; claude shows its dialog only
  when the hook ends with no decision (measured 2.1.285, #134). So `hage handback` exists.
- Ctrl+C at a claude dialog does nothing; Esc rejects the call.
- S15 on surfaces N and O: with hage's extension (omp, pi) the session stops being live at once when its connection drops; without it, within the 2 s pid check (#69). A pi without the extension is never live.
- A `HAGE_HOME` longer than about 90 bytes makes the socket path too long. The harness uses
  `/tmp/hage-t*`.
- The live daemon does not adopt a session a test daemon created: the test daemon claims it in
  `~/.local/state/hage` (#130). It still adopts the agents a test starts in tmux as foreign rows
  (they write to the real `~/.claude`, `~/.omp`, `~/.pi`). The harness forgets them at the end of a run.

## What the harness runs

`pytest -m ask_lifecycle` runs one test per scenario × surface × agent (id `S4-H-claude`). A row
the harness cannot drive is `NOT RUN` with its reason, and its manual steps are in
`tests/REAL_AGENTS.md`. A row for a bug that is still open is a strict xfail naming the ticket:
when the fix lands it XPASSes, which fails the run until the mark is removed. Each run writes
`docs/testing/results/run-<date>.md`. A failed test keeps its test home (`daemon.log`, `hage.db`)
and work folder, and its row names them.

For every test the record has: the ask's `state`, `chosenKind`, `endedBy`, `result`, `note`; the
delay from the agent's outcome (a key press, a kill) to hage's change; the session's `attention`;
whether a shim process is left; and the verdict.

## How it stays off the live system

- A new `HAGE_HOME` under `/tmp/hage-t*` and a daemon in the pytest process. The live daemon
  (`~/.hage`) is only asked to forget the test's sessions at the end.
- claude, surface H: the hook entries go in a throw-away settings file passed with
  `claude --setting-sources project --settings <file>`. `~/.claude/settings.json` is never
  edited. `--model haiku`.
- omp, surface O: `omp --no-extensions -e <the test home's extension>`. The live
  `~/.omp/agent/extensions/hage.ts` is not loaded.
- agy, surface P: agy reads only `~/.gemini/config/hooks.json`, so the test adds its own group
  (`hage <test home>`, #70) and removes it at the end.
- codex, surface P: a scratch `CODEX_HOME` (only `auth.json` copied, `approvals_reviewer = "user"`,
  the work folder trusted); the test home's tables go in its `config.toml` (`HAGE_CODEX_CONFIG` or
  `CODEX_HOME` for the daemon). `~/.codex` is never written. No automated rows yet: the #382 walk
  drove S54–S58 by hand in a private tmux server.
- Interactive dialogs are driven in a private tmux server per test (`tmux -L hgat-…`), killed
  afterwards, with every process in its tree stopped by exact pid.
- Work happens in a throw-away folder under `/tmp/hgat-*`, so tools act on scratch files only.
