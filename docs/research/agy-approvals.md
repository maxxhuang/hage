# agy approvals: hooks, the TUI and `-p` stream-json

> Research for ticket [#96](https://github.com/maxxhuang/hage/issues/96), part of map
> [#95](https://github.com/maxxhuang/hage/issues/95). Measured on this machine on 2026-10-06
> against `agy 1.2.17`. Builds on `docs/research/agy-column.md` (agy 1.2.16) and on the
> sibling study `docs/research/agy-stream-json.md` (branch `research/agy-stream-json`).

**Status:** first study PARTIAL (policy `always-proceed`, agy 1.2.17). Section 8 adds the
measurements under `request-review` on agy 1.3.3 (ticket
[#153](https://github.com/maxxhuang/hage/issues/153), 2026-10-11): the tool confirmation dialog,
its keys, the hook events around it, the `-p` soft-deny, and hage's hook in front of it.
`strict` and "resolved by another client" are still not measured.

Each fact has a tag:

- **[M]** measured here (the probe is given).
- **[S]** read from the binary. Most of these come from a hooks manual that is embedded
  in the binary (`strings -n 6 ~/.local/bin/agy`, the section that starts with
  `# Lifecycle Hooks (hooks.json)`), or from agy's changelog, which is also embedded.
  A manual or changelog line says what the authors intended. It is not a measurement.
- **[I]** inferred from [M] and [S] facts. Not measured.

hage code is cited at commit `e5eb170`.

## Summary

| Question | Answer |
|---|---|
| Hook events | `PreToolUse`, `PostToolUse`, `PreInvocation`, `PostInvocation`, `Stop` **[S]/[M]**. No `PermissionRequest`, no `Notification` event **[S]** |
| Where hooks live | `~/.gemini/config/hooks.json` (global) and `<workspace>/.agents/hooks.json` (one workspace); agy merges both **[M]** |
| Which calls fire `PreToolUse` | every tool call, gated or not, before the permission check **[M]/[S]** |
| Call key in a payload | `stepIdx`, equal to `step_index` in stream-json. No tool-call id **[M]** |
| Can a hook return a decision | yes, `PreToolUse` only: `{"decision":"allow"\|"deny"\|"ask"\|"force_ask", "reason":…}` **[S]**; `deny` measured **[M]** |
| Neutral hook reply | **empty stdout**. A reply of `{}` **denies** the call **[M]** |
| Hook is blocking | yes: synchronous, default timeout 30 s **[S]** |
| Tool confirmation dialog | `always-proceed`: never opens, also on `force_ask` **[M]**. `request-review` (1.3.3): opens for `run_command`, `read_url_content`, and file writes in `default` mode; `accept-edits` approves file writes, also outside the workspace (§8.1) **[M]** |
| Dialog end, hook view | Yes: `PostToolUse` (`error: ""`). No or Esc: **no** `PostToolUse`, no `PostInvocation`, no `Stop`; the turn ends "Interrupted" (§8.2) **[M]** |
| Hook `allow` under `request-review` | does **not** skip the dialog (TUI) or the soft-deny (`-p`), also with `permissionOverrides`; `deny` blocks with no dialog; `force_ask` opens the dialog over a grant and shows `Reason:` (§8.4) **[M]** |
| Signal while the dialog is open | no hook event, no transcript record, no terminal title. Only agy's own log (`log/cli-<start>.log`, open on the process's fd 1 and 2): `Surfacing tool confirmation: "<Tool>" at step N` (§8.6) **[M]** |
| "Resolved by another client" | not measured (needs a second Remote Control client); strings exist for tool confirmations and for questions **[S]** |
| Question dialog (`ask_question`) | TUI: `PreToolUse` at open, `PostToolUse` at answer or skip, `error: ""` in both **[M]** |
| `-p`, question | auto-answered `User Skipped` in 0.19 s; no hook can answer it **[M]** |
| `-p`, gated tool | `request-review`: soft-deny in about 0.2 s, tool step `ERROR` "permission check failed … user denied permission", stderr `jetski: no output produced — …`, `result.denied_actions: [{action, display_name}]`, the run ends at once with `response: ""`, `status: SUCCESS`, exit 0; no `PostToolUse`, `PostInvocation` or `Stop` (§8.5) **[M]** |
| `-p`, hook `deny` | tool step `ERROR`, `TOOL_ERROR` "tool call denied by pre-tool hook: <reason>"; no `denied_actions` **[M]** |
| `--mode`, `--sandbox`, `--dangerously-skip-permissions` | none changes `permission_mode` (`always-proceed`); `-p --mode plan` still wrote a file **[M]** |
| Surface for hage | `always-proceed`: **P** for tools on hage's list, else **N**. `request-review`: hage's **P** hook first, then agy's own dialog for every gated call, also after a hage allow; so **P then O** for listed tools and **O** for other gated tools. hage's allow cannot skip the dialog (§8.3, §8.4, §8.7) **[M]/[I]** |

## 1. Hook configuration and events

- **[S]** The embedded manual lists five events. `PreToolUse` and `PostToolUse` take a
  group with a `matcher` regex on the tool name (`"*"` is all). `PreInvocation`,
  `PostInvocation` and `Stop` take a flat list of handlers. A handler is
  `{"type":"command","command":…,"timeout":<s>}`. The default timeout is 30 s.
- **[S]** "Hooks run synchronously and block the agent loop (no async execution)."
- **[S]** The command runs with `sh -c`, and its working directory is the directory of
  the `hooks.json`.
- **[M]** A workspace file `<cwd>/.agents/hooks.json` is loaded beside the global
  file. `timeout -s KILL 60 agy -p /hooks` in the probe workspace listed `herdr` and
  `orca-status` (global) and `probe` (workspace) together. All probes below used only
  the workspace file. `~/.gemini/config/hooks.json` was not changed (`cmp` against a
  backup: identical).
- **[M]** `agy -p /hooks` and `agy -p /permissions` with stdin from `/dev/null` end in
  about 1 s, exit 0. (The first research attempt ran `/permissions` in a tmux session
  and it did not end. The cause was not investigated.)
- **[S]** No event is named for a permission request or for a dialog. Compare claude,
  which has `PermissionRequest` (`docs/research/permission-decided-elsewhere.md`, branch
  `task/ask-lifecycle-tests`).

## 2. The tool execution policy on this machine

- **[M]** The stream-json `init` event has `permission_mode: "always-proceed"` in every
  `-p` run: default, `--mode plan`, `--mode accept-edits`, `--sandbox` and
  `--dangerously-skip-permissions`. `--mode plan` also adds `expanded_commands` to `init`.
- **[S]** The manual names four values of the "Tool Execution Policy":
  `always-proceed`, `request-review`, `strict`, `proceed-in-sandbox`. This is a
  persisted setting (`/settings`). It is not the cycle mode (`default`,
  `accept-edits`, `plan`, changed with shift+tab or `--mode`).
- **[M]** The TUI footer showed `accept-edits` at start. The probe cycled it to
  `default` (shift+tab twice). In `default`, with the policy `always-proceed`, these
  ran with no dialog: a write in the workspace, a write outside the workspace (the
  scratch dir's parent), `echo probe-p2` (not in the allow list), and a read of
  `https://example.com`.
- **[M]** A `PreToolUse` hook that returned `{"decision":"force_ask",…}` did not raise
  a dialog in the TUI either. `echo probe-t3` ran.
- The settings file was not read (tool policy). So the policy value comes only from the
  `init` event.

## 3. Hook payloads

All keys are camelCase **[S]/[M]**.

Common fields, in every event **[M]**:

```json
{"conversationId": "7d64ef81-…",
 "workspacePaths": ["…/scratch-agy-approvals/ws"],
 "transcriptPath": "~/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript_full.jsonl",
 "artifactDirectoryPath": "~/.gemini/antigravity-cli/brain/<id>",
 "modelName": "gemini-3.7-flash-high"}
```

- **[M]** `transcriptPath` names `transcript_full.jsonl`, not `transcript.jsonl`.
- **[M]** `workspacePaths` gives the cwd. `agy-column.md` §3 found no cwd in the
  transcript records. A hook payload has it.

Per event **[M]** (probe `p1`, `p2`, `q1`; `run_command` args shown):

| Event | Own fields |
|---|---|
| `PreToolUse` | `stepIdx`, `toolCall: {name, args}`; `args` for `run_command`: `CommandLine`, `Cwd`, `WaitMsBeforeAsync`, `toolAction`, `toolSummary` |
| `PostToolUse` | `stepIdx`, `toolCall` (same as before), `error` (`""` on success) |
| `PreInvocation` | `invocationNum`, `initialNumSteps` |
| `PostInvocation` | `invocationNum`, `initialNumSteps` |
| `Stop` | `executionNum`, `terminationReason` (`NO_TOOL_CALL`), `error`, `fullyIdle` |

- **[M]** No payload has a tool-call id. `stepIdx` is the key. In run `p1` the two
  `PreToolUse` payloads had `stepIdx` 2 and 3; the stream-json tool steps had
  `step_index` 2 and 3.
- **[M]** `PostToolUse` carries `toolCall`. The manual shows only `stepIdx` and `error`.
- **[M]** `write_to_file` args: `TargetFile`, `CodeContent`, `Overwrite`, `Description`,
  `toolAction`, `toolSummary`.

Event order for one turn with two tool calls **[M]** (probe `p2`, hook reply empty):

```
PreInvocation, PreToolUse, PostToolUse, PostInvocation,
PreInvocation, PreToolUse, PostToolUse, PostInvocation,
PreInvocation, PostInvocation, Stop
```

## 4. Hook decisions

The manual's `PreToolUse` reply **[S]**:

```json
{"decision": "ask", "reason": "…", "permissionOverrides": ["command(npm test)"],
 "overwrite": {"CommandLine": "ls -la"}}
```

`decision`: `allow` (approve), `deny` (block), `ask` (prompt; respects "Always
Allow"), `force_ask` (prompt; ignores cached grants). `overwrite` merges into the
tool args. `PostToolUse` expects `{}`. `Stop` takes `{"decision":"continue"}` to block
the stop.

Measured in `-p --output-format stream-json`, policy `always-proceed`, prompt "write
`p1.txt`, then run `echo probe-p1`" (probes `p1`, `p2`, `v_*`):

| Hook stdout | write | echo | `PostToolUse` fired | Stream |
|---|---|---|---|---|
| (empty) | ran | ran | yes | tool `DONE` |
| `{"decision":"allow",…}` | ran | ran | yes | tool `DONE` |
| `{"decision":"ask",…}` | ran | ran | yes | tool `DONE` |
| `{"decision":"force_ask",…}` | ran | ran | yes | tool `DONE` |
| `{"decision":"deny","reason":"probe says no"}` | blocked | blocked | **no** | tool `ERROR`, `{"type":"TOOL_ERROR","message":"tool call denied by pre-tool hook: probe says no"}` |
| `{}` | blocked | blocked | **no** | tool `ERROR`, message `tool call denied by pre-tool hook:` (empty reason) |

- **[M]** The `deny` and `{}` runs still ended `status: SUCCESS`, exit 0. The result had
  no `denied_actions` key. The model saw the error and replied.
- **[M]** In the TUI, `deny` also blocked `echo` and no `PostToolUse` fired. The tool
  line showed `● Bash(echo probe-t3)`, the same as a run.
- **[S]** Changelog 1.0.x: "safely handling empty decision strings returned by pre-tool
  hooks". The measurement says `{}` is still a deny in 1.2.17. **A neutral hook must
  print nothing.**
- **[I]** Herdr's hook is on `PreInvocation` only, so it is not affected.

## 5. The question dialog (`ask_question`)

The model has an `ask_question` tool. `init.tools` also lists `ask_permission` and
`ask_custom_permission` **[M]**, but the model said "`ask_permission` isn't a declared
tool" and used `ask_question` **[M]**.

TUI (tmux, probes after `prompt5` and `prompt6`) **[M]**:

- The question shows as a dialog: `Question 1/1: …`, the options, `3. Write-in...`,
  `↑/↓ Navigate · enter Select · esc Skip`.
- `PreToolUse` fires when the dialog opens. Its `toolCall` is
  `{"name":"ask_question","args":{"questions":[{"question":…,"options":[…],"is_multi_select":false}],…}}`.
- No hook process stays alive while the dialog is open (the hook exits at once).
- `PostToolUse` fires when the dialog ends, with the same `stepIdx`:
  37 s after open when answered ("No"), 22 s after open on Esc (skip). Both had
  `error: ""`. The payload has no answer. So the hook tells **that** it ended, not
  **how**.
- The transcript was not read for the answer (tool policy).

`-p` (probe `q1`) **[M]**: the question was answered `User Skipped` in 0.19 s. The
stream showed it as `step_type: "unknown"`, state `DONE`. `PreToolUse` and
`PostToolUse` both fired.

## 6. The tool confirmation dialog and "resolved by another client"

Not measured under `always-proceed` (section 2). Section 8 measures the dialog under
`request-review`. From the binary **[S]**:

- `Tool confirmation at step %d was resolved by another client` and
  `Question at step %d was resolved by another client`. So a session can have more
  than one client (the TUI and a Remote Control client), and either can answer.
  The key is the step index.
- `always-proceed auto-approve tool confirmation`: the policy path that approved the
  probe calls.
- `print-mode soft-deny failed for %s step %d`: the `-p` path for a call that needs
  confirmation.
- Changelog: headless `-p` runs "soft-deny such tools and print a stderr notice naming
  the allow-rule needed", and "report them as `denied_actions` in the JSON output".
  Also: "non-interactive runs now proceed through plan review automatically".
- Changelog: approval prompts read `Run this command?`, `Allow access to this URL?`,
  `Allow calling this tool?`, with a `Reason:` line "such as a hook flagging the action".
- **[I]** The order is: `PreToolUse` hook first, then the policy, then the dialog. So
  a dialog can only open after every `PreToolUse` hook has returned. A hook cannot see
  the dialog, and the dialog cannot win a race with a hook. This differs from claude,
  where the `PermissionRequest` hook runs beside the dialog.

## 7. What this means for hage

- **[I]** On this machine, with `always-proceed`, agy is surface **N**: it never asks
  about a tool. Only `ask_question` stops for the human.
- **[I]** With a gating policy, a hage hook would be a **pre-decision** surface, not
  claude's surface H:
  - `PreToolUse` fires for every tool, not only gated ones. The hook does not know
    whether agy would ask. A shim that waits for hage on every call stops every call.
  - The hook is synchronous. While it waits, the TUI shows no dialog, and its timeout
    (default 30 s, settable) bounds the wait. At the timeout agy kills the hook and
    **denies** the call; its own policy does not decide (measured 1.3.2, #128).
  - The reply `deny` is final. `allow` is final only under `always-proceed`: under
    `request-review` agy still opens its dialog after a hook `allow` (§8.4, measured).
    `ask` hands the call to agy's own dialog, which hage cannot then see except by
    `PostToolUse` (tool ran) or the transcript.
- **[I]** "Question ended" signal: `PostToolUse` with the same `stepIdx` as the
  `PreToolUse`. For a denied call, no `PostToolUse` fires; the next `PostInvocation`
  or `Stop` is the end. **Corrected in §8.2:** after a No or Esc at agy's dialog no
  `PostInvocation` and no `Stop` fire either; only the next prompt's `PreInvocation` or
  agy's exit follows. For `ask_question`, `PostToolUse` does not say answered or
  skipped.
- **[M]** The hook payload has `conversationId` and `workspacePaths`. So a hook gives
  hage the session id and cwd, which the transcript does not (`agy-column.md` §3).
- **[I]** A hage shim must print nothing when it has no decision. `{}` denies.
- **[M]** agy merges global and workspace `hooks.json`. **[I]** hage can install into
  the global file beside Herdr's entry, the same way it does for claude's settings.
- `-p` stream-json: **[M]** a question is auto-skipped; a hook `deny` shows as a tool
  `ERROR` step. **[S]** a gated tool is soft-denied and listed in `denied_actions`.
  No measurement found a way for a `-p` run to wait for an approval. So for an
  app-created agy session, the gate is decided at spawn: policy plus allow rules, or a
  `PreToolUse` hook that decides at once.
- The sibling note `agy-stream-json.md` says "headless runs soft-deny gated tools,
  report `denied_actions`". §8.5 **confirms** it under `request-review`. It **refutes** one reading of it: a hook `deny` is not reported in
  `denied_actions`.

## 8. Measured under request-review (agy 1.3.3, 2026-10-11)

Ticket [#153](https://github.com/maxxhuang/hage/issues/153). Max set the Tool Execution Policy
to `request-review`. Every `-p` `init` event showed `"permission_mode":"request-review"` **[M]**.
The policy was not changed by this study.

Set-up **[M]**:

- Scratch dir `/tmp/a153` (not committed). Workspace `ws` has only a probe hook in
  `ws/.agents/hooks.json`. The probe logs each payload with a time stamp to `events.jsonl` and
  prints a reply only when a reply file exists (else empty stdout).
- agy 1.3.3 loads the workspace file beside the global one: `agy -p /hooks` lists group
  `probe`, and the probe received every event. (`docs/testing/ask-lifecycle-scenarios.md`
  says "agy reads only `~/.gemini/config/hooks.json`". That is not true for 1.3.3.)
- A **test hage daemon** with its own home (`HAGE_HOME=/tmp/a153/home`,
  `HAGE_AGY_HOOKS=/tmp/a153/fake-hooks.json`, code at `f09e549`). Its hook group was put in a
  second workspace `w2/.agents/hooks.json`, beside the probe. It used the default list
  (`run_command`, `send_command_input`) and the default Deadline (60 s).
- Each agy ran with `HAGE_HOME=/tmp/a153/home`. So the live daemon's global hook declined
  every call (it prints nothing), and the live daemon got no ask. The live daemon's list is
  `askTools.agy = []` in any case.
- TUI in `tmux -L hage-agy153`. The cycle mode was set with shift+tab: the footer shows
  `accept-edits`, `plan`, or no label for `default`.

### 8.1 Which calls open the dialog

| Call | `default` (TUI) | `accept-edits` (TUI) | `-p` (always `accept-edits`) |
|---|---|---|---|
| `write_to_file` in the workspace | dialog | no dialog, runs | runs |
| `write_to_file` outside the workspace (`/tmp/a153/…`) | not measured | no dialog, runs | runs |
| `run_command` (`echo`, `printf`) | dialog | dialog | soft-deny |
| `read_url_content` (`https://example.com`) | not measured | dialog | soft-deny |
| MCP tool, `plan` mode | not measured | not measured | not measured |

All **[M]**. `-p --mode default` is refused: `warning: unrecognized --mode value "default"
(valid: accept-edits, plan)`, and the run continues in `accept-edits`. agy's log says
`accept-edits mode: auto-approving file write "WriteToFile" at step N` for a `-p` write.

The dialogs **[M]** (TUI text, verbatim):

- File write: header `Create file`, the path and a diff, then `Allow creation of this
  file?` with `1. Yes, allow creation`, `2. No, deny creation`; keys `↑/↓ Navigate · tab
  Amend · f full diff`, footer `esc to cancel`.
- Command: header `Command`, `Requesting permission for:` and the command, then `Run this
  command?` with `1. Yes, run command`, `2. Yes, and always allow in this conversation for
  commands that start with 'echo'`, `3. Yes, and always allow for commands that start with
  'echo' (Persist to settings.json)`, `4. No, cancel`; keys `↑/↓ Navigate · tab Amend ·
  ctrl+g edit/expand command`.
- URL: `Allow access to this URL?` with six options: Yes; Yes and always allow
  `example.com` in this conversation; the same, persisted to settings.json; No; No and always
  deny in this conversation; the same, persisted.
- Above a write dialog, the TUI already draws `● Edited 1 file (t1.txt)`. The file is not on
  disk until Yes.
- Option 3 (persist to settings.json) was never chosen, so agy's settings were not changed.

### 8.2 The answer, and what hook and transcript show

Probe-only workspace, one TUI conversation (`3526cbc4-…`). Times are local.

| Answer | Hook events after the answer | Transcript record for the step | agy log |
|---|---|---|---|
| Yes (write, step 2) | `PostToolUse` 34 ms after the key, `error: ""`; then `PostInvocation`, `PreInvocation`, `PostInvocation`, `Stop` (`NO_TOOL_CALL`) | `GENERIC`, `status: DONE`, written at the end; `content` has `Created At: 13:41:31` and `Completed At: 13:42:05` | `Responding to tool confirmation: … stepIdx=2, approved=true, … persistGrants=[]` |
| Yes, always allow in this conversation (echo, step 12) | `PostToolUse` 0.5 s after the key (the command ran) | `DONE` | `… approved=true, … persistGrants=[command(echo)]` |
| No (write step 6; echo step 20; URL step 39) | **none**: no `PostToolUse`, no `PostInvocation`, no `Stop` (checked 13 s later) | `GENERIC`, `status: ERROR`, `error: "permission check failed for write_file \"…/t2.txt\": user denied permission for write_file(…)"`, `Completed At` = the key time | `… approved=false …` |
| Esc (write, step 9) | **none** | **none**: no record for step 9, also after later prompts | `Interrupt cleared pending tool confirmation: "WriteToFile"` and `Cancelling conversation <id>` |

All **[M]**. After No and after Esc the TUI shows `User declined the tool call` (No only)
and `Interrupted · What should Antigravity CLI do instead?`. The turn ends. The model gets
no further call, so the next hook event is the `PreInvocation` of the next prompt (or agy's
exit).

While a dialog is open, the transcript has the `PLANNER_RESPONSE` with the `tool_calls` and
nothing for the step **[M]**.

### 8.3 hage's hook in front of the dialog

Workspace `w2` (test hage group and probe), TUI in `default`, conversation `e461b76d-…`.
Test daemon asks: `/tmp/a153/home/hage.db`, table `ask` **[M]**.

| Case | What happened |
|---|---|
| Nobody answers in hage (`echo probe-w1`) | hage held the call 60 s: ask created 13:47:24, then `cancelled` / `policy` at 13:48:24, note "no answer in 60 s; agy's policy decided". Then the probe ran and **agy's dialog opened** (13:48:25). While it was open: `hage pending` → "nothing waiting on you", session `live`. Yes at the dialog → `PostToolUse` → the ask got `result: ran` |
| Allow in hage (`echo probe-w2`) | `hage allow` at 13:49:18.04. **agy's dialog opened** in the same second. No at the dialog → no hook event. The ask stayed `answered` / `allow_once` with no result until the next prompt's `PreInvocation` (13:49:39, 21 s later), then `ended-elsewhere` / `dialog` / `not-run`, note "agy decided first — agy ended the invocation with no PostToolUse for this call. hage's allow_once by cli at 13:49:18 was not used" |
| Deny in hage (`echo probe-w3`) | no dialog. Tool line `● Ran (echo probe-w3) failed`; the model said "The command was denied."; `PostInvocation`, `Stop`; no `PostToolUse`. Ask `answered` / `reject_once`, `result: not-run`. The probe's `PreToolUse` did **not** run for this step |
| Tool not on hage's list (`write_to_file`) | hage gave no decision at once (no ask row). **agy's dialog opened.** `hage pending` → "nothing waiting on you"; session `live`. Esc → no hook event; hage recorded nothing |

- **[M]** Hooks of one event run one after the other, and a `deny` stops the later ones (the
  probe did not run after hage's deny). The order of the groups changed from call to call: the
  probe ran after hage's 60 s hold on step 2, and before hage's answer on step 6.
- **[I]** agy keeps the groups in a map, so the order is not fixed. A shim must not depend on
  running first or last.

### 8.4 Hook decisions under request-review

Probe reply, with the live hage shim silent in the same event **[M]**:

| Probe reply | Call | Result |
|---|---|---|
| `{"decision":"allow",…}` | TUI write, `default` | **dialog opened**; Yes → ran |
| `{"decision":"allow",…}` | `-p` `echo` | soft-deny, `denied_actions` |
| `allow` + `permissionOverrides: ["command(echo h5)"]` / `["command(echo)"]` / `["command(touch)"]` | `-p` command | soft-deny each time; log `Print mode: soft-denying …`, `approved=false`; no transcript step; the `touch` file was not made |
| `{"decision":"ask",…}` | TUI `echo` with a conversation grant for `echo` | no dialog, ran (the grant is respected) |
| `{"decision":"force_ask","reason":"probe forces this"}` | TUI `echo` with the same grant | dialog opened with the line `Reason: probe forces this` |
| hage `deny` | TUI `echo` | blocked, no dialog (§8.3) |

- **[S]** The manual says `allow` is "Automatically allow the tool execution", and the binary
  has `ResolveHookDecision`. The measurement disagrees with the manual under
  `request-review`. This study could not run a hook alone: the global hage group always runs
  too, and a workspace file with `"enabled": false` for a global group's name does not turn it
  off (`agy -p /hooks` still lists it as enabled). hage's real set-up is the same: Herdr,
  orca and hage's groups are global.
- **[M]** One `-p` run (`h6`) showed the step as `DONE` in the stream, but the log said
  `approved=false`, the transcript had no step, and `denied_actions` listed it. After a
  soft-deny, the stream's step state is not reliable; `denied_actions` is.

### 8.5 `-p` stream-json

**[M]** (runs `h1`, `h2`, `h4`–`h7`, workspace `ws`):

- A gated call is soft-denied in about 0.2 s. Tool step `ERROR`, `TOOL_ERROR` "permission
  check failed for command \"echo probe-h1\": user denied permission to run command: … Do not
  attempt to circumvent this denial …". For a URL: "… for read_url \"example.com\" …".
- stderr: `jetski: no output produced — a tool required the "command" permission that headless
  mode cannot prompt for, so it was auto-denied. Add an allow-rule under permissions.allow in
  settings.json (e.g. command(<target>)). Alternatively, re-run with
  --dangerously-skip-permissions to auto-approve all tools.` (`"read_url"` and
  `read_url(<target>)` for a URL.)
- `result`: `status: SUCCESS`, `response: ""`, exit 0, and `denied_actions: [{"action":
  "command", "display_name": "RunCommand"}]` (`{"action": "read_url", "display_name":
  "ReadUrlContent"}` for a URL).
- The run ends at the soft-deny: the model is not called again. After the `PreToolUse` of the
  denied step, **no** `PostToolUse`, `PostInvocation` or `Stop` fires.
- With hage in front (`w2`, foreign `-p`): hage held the call, `hage allow`, then agy
  soft-denied it. The ask stayed `answered` / `allow_once` with **no result** (checked 10 s
  after agy exited).
- App-created session (`hage new --agent agy --mode accept-edits`, the `AgySession` path,
  agy under `timeout -s KILL 300`): `hage allow` on `touch …/app1.flag`; the file was not made.
  hage stored the ask's `outcome` as `tool_call_update` `status: completed`, with no result;
  `hage read` showed `[tool_call] pending run_command`; the turn ended `end_turn` with no reply;
  the session stayed `live`. It was then stopped with `hage stop` (`exited-clean`).

### 8.6 A signal for "waiting on you" (surface O)

What changes when agy's dialog opens **[M]**:

- **Hook events:** none. `PreToolUse` fires for every call before the policy check; agy's
  log line for the dialog came 36 ms after it.
- **Transcript:** nothing until the dialog ends (§8.2). Esc writes nothing at all.
- **Terminal title:** the tmux `pane_title` stayed the host name in every state. agy sets no
  title.
- **Files under `~/.gemini/antigravity-cli/`:** at the dialog's open, only
  `log/cli-<start>.log` and `conversations/<id>.db-wal` changed. The SQLite file was not read.
- **agy's own log:** the agy process holds `log/cli-YYYYMMDD_HHMMSS.log` open on fd 1 and 2
  (`lsof -p`), one file per process. Lines (glog format, `I<MMDD> <time> <tid> <file:line>]`):
  - open: `tool_confirmation_manager.go:226] Surfacing tool confirmation: "WriteToFile" at step 2`
    (`"RunCommand"`, `"ReadUrlContent"` for the others);
  - answer: `input_loop.go:706] Responding to tool confirmation: convID=<id>, stepIdx=2,
    approved=true, sandboxOverride=false, persistGrants=[]`, then `server.go:2570] Tool
    confirmation for conversation <id> step 2 (… approved=true)`;
  - Esc: `input_loop.go:423] Interrupt cleared pending tool confirmation: "WriteToFile"` (no
    step) and `server.go:2385] Cancelling conversation <id> …`;
  - no dialog: `accept-edits mode: auto-approving file write …`, `-p`: `Print mode:
    soft-denying tool confirmation "RunCommand" at step N`.
- **[I]** This log is the only exact open signal found. It is an internal debug log with no
  contract: the format can change in any release. Compare omp (`observe-only-signal.md`,
  #65): omp gives extension events `tool_approval_requested` / `tool_approval_resolved`, a
  public API. The agy log needs a process-to-file join (fd 1 of the agy pid, which hage
  already knows from the shim's `parentPid`) and a step key (`at step N` = the hook's
  `stepIdx`). The open line has no conversation id; the file is per process, and the
  process's `presence/<id>.lock` gives the id.
- **[I]** Without the log, the best signal is a `PreToolUse` with no `PostToolUse` after a
  short time. That cannot tell a dialog from a slow tool.

### 8.7 What this means for hage

- **[M]/[I] Surfaces under `request-review`:**
  - a tool on hage's list (`run_command`, `send_command_input`): **P, then O**. hage's hook
    decides first; a deny is final; an allow, or no answer by the Deadline, hands the call to
    agy's dialog, which only the terminal can answer.
  - a gated tool not on hage's list (writes in `default`, `read_url_content`, commands when the
    list is empty, as on this machine today): **O**.
  - a call the policy does not gate (writes in `accept-edits`, granted commands, reads): **N**.
  - `-p` and app-created sessions: there is no dialog. A gated call is soft-denied whatever
    hage answers, so hage can only deny; an allow has no effect.
- **[I]** Under `always-proceed`, hage's allow runs the call (§4). So the meaning of hage's
  allow depends on agy's policy, which hage does not read. The policy shows in the `-p`
  `init` event (`permission_mode`); a foreign TUI gives hage no signal of it except the log.
- **[I]** End signals for agy's dialog: Yes → `PostToolUse` (exact). No → only the transcript
  `ERROR` record (written at the key) or the log. Esc → only the log; the next prompt's
  `PreInvocation` or agy's exit come later and maybe never.

## Rerun plan

Steps 1–4 of the first plan were done under `request-review` (section 8). Still open:

1. `strict`: needs Max to set it in `/settings`. Repeat §8.1 to §8.3.
2. Under `request-review`: a write outside the workspace and a URL read in `default`; `plan`
   mode; an MCP tool.
3. A hook `allow` with no other `PreToolUse` hook: needs a machine (or a `HOME`) where no
   global group is installed. It tells whether `allow` is ignored under `request-review` or
   lost in the merge with the silent hooks (§8.4).
4. `agy --remote-control` plus a second client: answer the dialog in one client and look
   for "resolved by another client" in the other. Not done: it needs a second, signed-in
   client and agy's remote-control daemon.

## Safety

- Every agy run was `timeout -s KILL 60` (headless: 90) or, in the TUI, `timeout -s KILL
  900`. The TUI ran in `tmux -L hage-research`, polled with bounded loops, and the
  server was killed at the end. No agy process of this research is left.
- Work was in `scratch-agy-approvals/ws` in the worktree (not committed). The prompts
  wrote `p1.txt` and `../outside.txt` there, ran `echo`, read `https://example.com`, and
  asked yes/no questions.
- The probe hook appended stdin to a scratch log and printed a fixed reply. It used only
  the workspace `hooks.json`. `~/.gemini/config/hooks.json` was backed up and is
  byte-identical (`cmp`).
- No input or signal went to the user's agy processes. The conversation SQLite, agy's
  log files, the auth files and the settings file were not read.

Section 8 (agy 1.3.3, 2026-10-11):

- Every `-p` run was under `timeout -s KILL 90`, every TUI under `timeout -s KILL 900` in
  `tmux -L hage-agy153`, the app-created session's agy under `timeout -s KILL 300` (through
  `HAGE_AGY`). Polling loops were bounded. The tmux server was killed and the two agy pids
  (77362, 84249) were checked gone. The test daemon was stopped by its exact pid.
- Work was in `/tmp/a153` (not committed): `ws`, `w2`, `w3`, files under `/tmp/a153` only.
  The two TUI workspaces were marked trusted in agy's trust prompt.
- `~/.gemini/config/hooks.json` was not edited (`cmp` against a copy: identical). The test
  daemon wrote only `/tmp/a153/fake-hooks.json`. The live daemon (`~/.hage`) and its settings
  were not changed, and no live ask was answered.
- agy's policy was not changed. No "persist to settings.json" option was chosen.
- agy's log files of the probe processes were read (only `grep` for the lines in §8.6). The
  conversation SQLite, the auth files and the settings file were not read.

