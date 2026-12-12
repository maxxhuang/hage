# Observe-only surface: which signal shows that a foreign agent waits at its own dialog

> Research for ticket [#65](https://github.com/maxxhuang/hage/issues/65), part of map
> [#60](https://github.com/maxxhuang/hage/issues/60). Date: 2026-10-08. Agents on this
> machine: `omp` 17.4.0, `codex-cli` 0.154.0, `agy` 1.3.1.
> Evidence before this study: branch `task/ask-lifecycle-tests` (`docs/testing/results/nogate-N.md`,
> test T2; `docs/research/permission-decided-elsewhere.md`), branch `research/blocked-detection`
> (ticket 09), `docs/research/agy-approvals.md`.

Tags: **[M]** measured here (probe below), **[S]** read in the agent's installed source,
**[I]** inferred from [M] and [S], not measured.

## Answer

| Candidate signal (omp) | Open true within T? | Close true within T? | Cheap? | Verdict |
|---|---|---|---|---|
| Extension events `tool_approval_requested` / `tool_approval_resolved` | **yes**, same ms as the dialog [M] | **yes**, same ms as the human's key [M] | yes: one socket write per edge, no poll | **Use it** |
| Extension events `tool_execution_start` / `_end` with `toolName == "ask"` | yes [M] | yes [M] | yes | **Use it** (the model's question dialog sends no approval event) |
| Extension event `session_shutdown`, plus the drop of the extension's socket | n/a | yes on SIGHUP [M]; socket drop on any death [I] | yes | **Use it** to close every open wait of the process |
| Terminal title `π !` / `π >` | yes, ~40 ms [M] | **no**: after Approve it stays `!` until the tool ends (13 s in a `sleep 10` run) [M] | **no**: hage cannot read the title of a foreign terminal | Reject |
| Open `tool_execution_start` with no `toolResult` in the transcript | **no**: a running tool and a waiting tool are the same bytes [M] | no: an approval writes nothing [M] | no: needs a tailer (today 60 s sweep) | Reject (only the outcome is useful) |
| `--approval-mode` in argv | no: it says the process *can* wait, not *when* | no | yes | Use only as a hint (gate coverage), never as a wait |

**Recommendation for surface O:** hage ships its own omp extension (the Herdr extension is the
template), installed beside Herdr's in `~/.omp/agent/extensions/`. The extension sends the four
edges to the daemon socket as hook events. The daemon maps them onto the `observe` / `end`
`HookCall` actions that already exist for agy's `ask_question`. The extension keeps one socket
connection open per omp process, so a drop of that connection closes the process's waits at once
(SIGKILL included). The transcript stays the source of the *outcome text* only. The title and the
transcript are never the source of the wait.

## 1. What omp does at the gate [S]

Source: `~/.bun/install/global/node_modules/@oh-my-pi/pi-coding-agent/src/`.

- `extensibility/extensions/wrapper.ts:260-341`. When `approvalCheck.required`, omp emits
  `tool_approval_requested {sessionId, toolName, toolCallId, reason?, approvalMode}`, then opens
  `uiContext.select(prompt, ["Approve", "Deny"])`. Every exit emits
  `tool_approval_resolved {…, approved, reason?}`: Approve → `approved: true`; Deny →
  `approved: false, "denied by user"`; a throw from the selector → `approved: false` with the error;
  no UI → `approved: false, "no interactive UI available"`.
- Both events fire only when some extension has a handler (`hasApprovalHandlers`). On this machine
  Herdr's extension (`~/.omp/agent/extensions/herdr-omp-agent-state.ts`, version 9) has handlers, so
  every omp here already emits them.
- `tools/approval.ts:120` `resolveApproval`: the decision comes from each tool's own `approval`
  declaration (it can be a function of the args), the user's `tools.approval.<tool>`, and the mode
  tier (`always-ask` allows tier `read`; `write` allows `write`; `yolo` allows `exec`). A copy of
  this rule inside hage would have to copy every tool's declaration. That is not cheap and it drifts.
- The title (`modes/controllers/event-controller.ts:1360-1368`, `:1544-1553`;
  `utils/title-generator.ts:485-575`). At `tool_execution_start`, omp sets the state `attention`
  (`!`) when the tool is `ask` or when `resolveApproval(...).policy === "prompt"`. It sets `working`
  again only at `tool_execution_end` of the last such call. It is a *prediction* made before the
  gate, and it does not see `tool_approval_resolved`. The title is an OSC write to the terminal.
  Only the terminal emulator (or tmux / Herdr) holds it. hage cannot read it for a session in an
  ordinary terminal.
- The `ask` tool (`tools/ask.ts`) is a question dialog in every approval mode, also in `yolo`. It
  is tier `read`, so it raises no approval event. `ask.timeout` defaults to `0` (no timeout;
  `config/settings-schema.ts:2046`). Herdr's extension marks it as blocked with
  `tool_execution_start` / `_end` where `toolName === "ask"` (lines 415-433).
- Extensions load from `~/.omp/agent/extensions/*.ts` and from `-e <file>` (`omp --help`;
  `extensibility/extensions/loader.ts:561-590`).

## 2. Measured run [M]

Set-up: `omp --approval-mode always-ask -e probe.ts` in a private tmux server (`tmux -L hage65`),
in a scratch dir. `probe.ts` appended every `tool_approval_*`, `tool_execution_*`, `agent_*` and
`session_shutdown` event with `Date.now()`. A poller read `#{pane_title}` every 100 ms. The
transcript is the omp session `.jsonl`. No hage daemon was started. omp PID 87522 (verified by argv)
ended with the tmux server that this run started.

| Step | Extension events (ms epoch, last 4 digits shown as s.ms) | Title | Transcript |
|---|---|---|---|
| A. `echo one`, dialog opens | `tool_execution_start` and `tool_approval_requested` both at 11.363 | `π !` at 11.399 | `tool_execution_start` at 11.359 |
| A. Approve | `resolved approved:true` 27.919, `tool_execution_end` 27.941 | `π ⠋` at 27.981 | `toolResult` at 27.942 |
| B. `sleep 10; echo two`, Approve | `requested` 46.471, `resolved true` **49.509**, `end` 59.519 | `π !` from 46.539 to **59.584** | start 46.470, `toolResult` 59.520; nothing at 49.509 |
| C. Deny | `resolved approved:false "denied by user"`, `end isError:true` 1 ms later | `!` until `end` | `toolResult isError:true` "Tool call denied by user: bash" |
| D. Esc | same as Deny | same | same text as Deny |
| E. Ctrl-C with the dialog open | same as Deny | same | same text as Deny |
| F. `ask` tool | `tool_execution_start toolName:ask` 13.011; no approval event; `end` 23.015 | `!` 13.089 to 23.044 | `toolResult` "User selected: Yes" |
| G. tmux server killed (SIGHUP) with the dialog open | `requested` 53.345, then `session_shutdown` 54.389; **no `resolved`** | n/a | start, then `custom session_exit`; no `toolResult` |

What the run shows:

- The extension edge is the dialog edge: open and close come in the same millisecond as the
  dialog and the key press. So the extension meets T = 5 s with the transport delay only (one
  Unix-socket write).
- The title is wrong after Approve while the tool runs (B: 10 s of `!` after the human answered).
  This breaks "cleared within T" for every approved call that runs longer than T.
- The transcript has no approval record (`grep -c approval` = 0). In B the start and the result
  are 13 s apart, and the approval time is not in the file. An open start is a wait or a run, and
  the file cannot tell which. This confirms ticket 09 (`research/blocked-detection`).
- Esc and Ctrl-C at the dialog are a Deny (`denied by user`). This answers the open point in
  `permission-decided-elsewhere.md` (`wrapper.ts:332`) for the TUI.
- On SIGHUP omp emits `session_shutdown` and writes `session_exit`, but no `resolved`. A SIGKILL
  emits nothing [I], so a process-death close needs the socket drop or the pid sweep.

## 3. Recommendation for surface O

1. **A hage omp extension** (`hage hook install --agent omp`, like claude and agy). It sends:

   | omp event | HookCall | Key |
   |---|---|---|
   | `tool_approval_requested` | `observe`, tool from `toolName`, `reason`, `approvalMode` | `toolCallId` |
   | `tool_approval_resolved` | `end`, with `approved` and `reason` as the outcome | `toolCallId` |
   | `tool_execution_start`, `toolName == "ask"` | `observe` (a Question) | `toolCallId` |
   | `tool_execution_end`, `toolName == "ask"` | `end` | `toolCallId` |
   | `session_shutdown` | `end` with no key (all waits of the session) | — |

   The daemon code for this exists: `daemon.py` creates an ask with no options for `observe` and
   `_end_observed` closes it by `call_key`. `attention` then reads `blocked-on-you` from
   `pending_asks`, and the banner "Nothing is waiting on you" becomes false at the right moment
   with no change to `fleet.js`.
2. **Who and what.** `approved: true` → ended at the dialog, outcome allowed. `approved: false,
   "denied by user"` → ended at the dialog, outcome denied (Esc and Ctrl-C included).
   Other `approved: false` reasons → ended by the agent, reason as note. This feeds the #53 fields
   (`ended-elsewhere`, `ended_by: dialog`).
3. **Process death.** The extension keeps one connection open while omp runs. When it drops, the
   daemon closes every observed wait of that process (`ended_by: nobody`, note "the omp process
   ended"). This is a fact the daemon sees, not a clock. The 60 s pid sweep stays as the backstop.
4. **No answer offered.** An observed ask has no options, so `hage allow` / `deny` must be
   refused with "answer it in omp" (scenario O5 in `nogate-N.md`).
5. **Only foreign sessions.** An app-created omp session (`omp acp`) also loads the extension.
   The daemon already declines hook asks where the session has an ACP gate (`gated_over_acp`).
6. **Herdr is not a dependency.** Herdr gets the same events through its own extension. hage must
   not read Herdr's pane state for this: Herdr is optional (`web/terminal.py`).
7. **When the extension is not installed**, hage cannot know. Then the fleet must not say
   "Nothing is waiting on you" without scope for a live omp whose argv or config gates
   (`--approval-mode always-ask|write`). Use "Nothing is waiting on you through hage" (the text
   exists in `fleet.js:351`). argv is good enough for this hint, because it only widens the claim's
   scope.

## 4. Does it generalise?

| Agent | Exact "waits at its own dialog" signal | Close | Status |
|---|---|---|---|
| omp | extension `tool_approval_requested`; `ask` tool start | `tool_approval_resolved`; `ask` end; `session_shutdown`; socket drop | measured (this study) |
| agy | `ask_question`: `PreToolUse` → `observe` | `PostToolUse` same `stepIdx` | **built** (#102, `adapters/agy_hook.py`) |
| agy | tool confirmation dialog: **none**. `PreToolUse` fires for every tool before the policy, so it cannot tell whether a dialog opens (`agy-approvals.md` §6-7) | `PostToolUse`, else next `PostInvocation` / `Stop` | not measured: the policy here is `always-proceed`, no dialog opens |
| codex TUI | hook `PermissionRequest` fires only when a call needs approval, before the dialog; a hook that returns no decision at once is an exact `observe` [S] (`permission-decided-elsewhere.md` §2, codex 0.154.0) | `PostToolUse` (ran); for a deny there is no `PermissionDenied` event, so the next `PreToolUse` / `Stop` / `UserPromptSubmit` / `Interrupt` [I] | no codex adapter in hage; not measured |
| claude | surface H, not O (its hook can answer) | — | — |

So the rule generalises as **"a vendor event at the gate, sent by a hook or an extension that hage
installs"**. It does not generalise as "the title" or "the transcript": none of the three agents
writes an approval-open record that hage can tell from a running tool. agy's tool confirmation is
the one case with no exact signal.

## 5. Bug B3: "running" while a tool waits, lag up to 60 s

Cause [S]: the activity line is model prose from the last 12 transcript records
(`inference.py`, `ACTIVITY_RECORDS = 12`). `inferred.py` reruns it at most once per
`min_interval = 60.0` s per session, and only when the file size changes. An open
`tool_execution_start` reads as "running". The approval writes nothing (§2), so a close by Approve
does not even change the file until the tool ends.

Recommendation:

1. The activity line is not a state. While a session has an open ask (observed or answerable),
   the row and the web show the wait ("waiting on you — answer in omp: bash `echo …`") in place of
   the inferred activity. Then the line cannot contradict `attention`. This holds within T because
   it uses the ask store, not the model.
2. An ask edge (open or close) marks the session's activity stale and skips `min_interval` once.
   The model run still takes seconds, so this only shortens the lag. It is not part of the T claim.
3. A row whose process is not live must not show an activity in the present tense ("running …"
   for 40 s after death in T2). Show the activity with its age (`activityAt`), or in the past tense
   after exit.
4. "failed" after a deny (T2) is correct prose for an `isError` result. With the ask record,
   the row can say "denied at the dialog" from the `resolved` reason.

## 6. Open questions (candidate tickets)

- Do omp **subagent** tool calls raise a TUI dialog and the approval events in the root process?
  Herdr filters on its root session (`activateRootSession`). Not measured.
- agy tool confirmation under `request-review`: needs the policy change by Max (rerun plan in
  `agy-approvals.md`). Without it, agy surface O has no exact signal for tools.
- codex TUI: measure `PermissionRequest` with a no-decision hook, and the deny close, before a
  codex adapter is written.
- Does a hook-free omp (`--no-extensions`) need a scenario row? Then hage cannot observe, and only
  rule 7 of §3 applies.

## Safety

One omp process (PID 87522) in a private tmux server `-L hage65`, in a scratch dir. It was stopped
by `tmux -L hage65 kill-server` (only the server this run started). No hage daemon ran. No global
file changed: the probe loaded with `-e`. The omp session file stays in `~/.omp/agent/sessions/`
under the scratch path's name; the live hage daemon can adopt it as a foreign row.
