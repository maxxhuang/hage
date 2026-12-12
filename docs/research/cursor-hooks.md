# Cursor's hooks, measured

> Research for ticket [#783](https://github.com/maxxhuang/hage/issues/783), part of map
> [#780](https://github.com/maxxhuang/hage/issues/780). Date: 2026-11-30. Version:
> `cursor-agent 2026.11.22-e9042b2` (`~/.local/bin/cursor-agent`, macOS, arm64).

Each fact has a tag:

- **[M]** measured on 2026-11-30 with `cursor-agent 2026.11.22-e9042b2` (the probe is named, see
  "Method").
- **[S]** read on 2026-11-30 in the installed bundle
  (`~/.local/share/cursor-agent/versions/2026.11.22-e9042b2/`), mostly `9622.index.js` (the hooks
  module) and `index.js` (shell approval, `shell-hook-approval.js`, `claude-code-mapper.js`).
- **[D]** read on 2026-11-30 in Cursor's docs: <https://cursor.com/docs/agent/hooks> and
  <https://cursor.com/docs/reference/third-party-hooks>. The pages carry no date or version.
- **[I]** inferred from [M] and [S].

No quota, plan-limit or sign-in error happened. One TUI turn ended with "Error: Server error. The
server failed 4 times" after a reconnect loop (a network fault, not a limit).

## Answer in short

- **The hook decides first, but it cannot approve** [M][S]. `beforeShellExecution`,
  `beforeMCPExecution` and `preToolUse` run before Cursor's own dialog, and the dialog waits for
  them (a hook that slept 8 s delayed the dialog by 8 s). The hook can only **deny** (the call is
  rejected with the hook's message) or **force the dialog** (`"ask"` on `beforeShellExecution`).
  An `"allow"` does nothing: Cursor's own approval runs after it as if the hook was silent.
  `--force` (Run Everything) makes Cursor ignore `"ask"`; a deny still blocks.
- So **a Cursor hook gives hage a deny-only pre-gate and an observer, not an approval surface**
  [I]. For hage to answer Cursor's own dialog, it needs ACP's `session/request_permission`
  (`cursor-agent acp`, #782). A hook that holds the call for a human answer in hage, then says
  "allow", still leaves Cursor's dialog on screen: the user answers twice.
- **Many hooks on one event: all run, in parallel, and the most restrictive answer wins** [M][S]:
  `deny` > `ask` > `allow`. `user_message` and `agent_message` are joined with `\n\n---\n\n`. For
  other fields (`followup_message`, `updated_input`) the last source in the order wins; plugins
  are last. A hook that prints `{"continue": true}` (Superset's live hook) does not block.
- **Failure handling** [M]: silence, a crash and an exit other than 2 fail open. Exit 2 denies
  (the stderr text is the message). Invalid JSON from a permission hook **denies**
  (`beforeShellExecution` [M]; `beforeMCPExecution`, `beforeReadFile`, `preToolUse`,
  `subagentStart` [D][S]). The **default
  timeout is 60 s** [S]: at 59.9 s Cursor sent SIGTERM to the hook and ran the call (fail open)
  [M].
- **Cursor runs Claude Code hooks** [M][S]. It reads `~/.claude/settings.json`,
  `<project>/.claude/settings.json` and `<project>/.claude/settings.local.json`, maps
  `PreToolUse`, `PostToolUse`, `UserPromptSubmit`, `Stop`, `SubagentStop`, `SessionStart`,
  `SessionEnd`, `PreCompact` to its own events, and skips `PermissionRequest`, `Notification` and
  every other name. **A file loads only if at least one group has a `matcher` key** [S]; a file
  with no `matcher` anywhere is ignored [M]. A Claude hook gets **Cursor's payload unchanged**
  (`hook_event_name: "preToolUse"`, `tool_name: "Shell"`) [M].
- **hage's claude hook runs inside Cursor sessions** [M]. hage's claude entries, in the shape that
  `hage hook install --agent claude` writes, fired from a project `.claude/settings.json` (i5, i6)
  and reached a stand-in daemon socket with `"agent": "claude"`: `hook.standing` on
  `sessionStart`, `hook.permission` with `"event": null` on `preToolUse`, `postToolUse` and `stop`.
  The payload is Cursor's (`hook_event_name: "preToolUse"`). The stand-in's standing reply
  reached the model. The live `~/.claude/settings.json` passes the same gate (Herdr's
  `"matcher": "*"` group), so on the owner's machine every Cursor session runs hage's claude
  entries [I].
- **Claude Code plugins run too** [M]: the hooks of the plugins enabled in
  `~/.claude/settings.json` (`enabledPlugins`) ran in Cursor turns. One plugin's `Stop` hook looped a
  TUI turn (i4). A project `.claude/settings.json` with `"enabledPlugins": {"<id>": false}` stopped
  that loop (i6).
- **A Claude `Stop` hook's `{"decision": "block", "reason": "..."}` becomes an automatic
  follow-up** [M]: Cursor sends the reason as the next user message and fires `stop` again with
  `loop_count: 1`.
- **`AskQuestion` reaches no hook** [M]: no `preToolUse` or `postToolUse` fired from the prompt to
  the answer of an `AskQuestion` in the TUI (i6).
- **`sessionStart` can add standing text** [M]: `{"additional_context": "..."}` (Cursor form) and
  `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "..."}}` (Claude
  form) both reached the model. It can also set `env` for later hooks.
- **A killed `cursor-agent` (SIGKILL or SIGTERM) leaves the waiting hook alive** [M], under a
  `zsh -c` wrapper that moves to pid 1. **Ctrl-C** cancels the turn and fires `stop`
  (`status: "aborted"`), but it does not stop the waiting hook either. hage's shim must watch its
  **grandparent**, not its parent: the parent (the wrapper shell) stays alive.

## Method

Scratch project `~/Data/hage-notes/cursor-support/scratch/hooks/work` (`--trust --workspace`),
with a project `.cursor/hooks.json` that runs a probe on every event and a project
`.claude/settings.json` that runs the same probe on every Claude event. The probe
(`bin/probe.py <label>`) logs its stdin, argv, pid, parent chain, cwd and the `CURSOR_*`,
`CLAUDE_*` and `HAGE_*` env, and answers per a switch file keyed by label, event and a substring of
the payload: `allow`, `deny`, `ask`, `exit2`, `exit1`, `crash`, `badjson`, `sleep N`, raw JSON,
Claude-form `permissionDecision`, `additional_context`, `followup_message` once. Labels: `A` and
`B` in `.cursor/hooks.json` (two hooks on `beforeShellExecution`, `preToolUse`,
`beforeReadFile`), `C` in `.claude/settings.json` groups with `"matcher": ""`, `D` in a
matcherless Claude `Stop` group, and a matcherless `UserPromptSubmit` group that touches a marker
file.

The live `~/.cursor/hooks.json` (Superset and Orca entries) and `~/.claude/settings.json` were
only read; their hooks ran on every turn, as the brief accepts. A scratch `HOME` loses the
sign-in ("Authentication required"), and no hook runs before the sign-in check (h1), so the user
level was not measured with a scratch file.

For i5 and i6 the project `.claude/settings.json` also held hage's claude entries (section 5),
a copy of `hook_shim.py` as the command, and a stand-in daemon socket (`bin/fakedaemon.py`) that
logged each request and answered `hook.standing` with a Claude-form standing text. The live
`~/.hage` daemon was not used.

Runs: t1 `-p`, no `--force`; t2 `-p --force`; t3 `-p`, hook `allow`; t4 `sessionStart` context;
t5 decision matrix (10 commands, `--force`); t6 Claude-form decisions and the 60 s timeout; t1–t6
with and without a matcher in `.claude/settings.json`; k9 / k15 SIGKILL / SIGTERM of
`cursor-agent` while a hook waits; i1–i4 the TUI in a Python pty (dialog timing, `ask`, approve,
skip, Ctrl-C, `stop`, file edit); i5–i6 hage's claude entries, `AskQuestion`, a Claude `Stop`
block.

## 1. Events and where they fire

| Event | `-p` | TUI | Notes |
|---|---|---|---|
| `workspaceOpen` | yes | yes | before the session; no chat id [M] |
| `sessionStart`, `sessionEnd` | yes | yes | `sessionEnd` also on SIGTERM of the TUI (`reason: "aborted"`) [M] |
| `beforeSubmitPrompt` | **no** | yes | [M] |
| `preToolUse`, `postToolUse`, `postToolUseFailure` | yes | yes | every tool: `Shell`, `Read`, `Write`, `Grep`, ... [M] |
| `beforeShellExecution`, `afterShellExecution` | yes | yes | [M] |
| `beforeReadFile` | yes | yes | also for the Read that the edit tool does first [M] |
| `afterFileEdit` | – | yes | `edits: [{old_string, new_string}]` [M] |
| `afterAgentThought` | yes | yes | [M] |
| `afterAgentResponse`, `stop` | **no** | yes | [M] |
| `beforeMCPExecution`, `afterMCPExecution`, `subagentStart`, `subagentStop`, `preCompact` | – | – | not measured (no MCP server, no subagent, no compaction in the probes); in the code [S] |

- **`AskQuestion`** (the TUI's question tool, in the default mode) [M]: no hook fired from the
  prompt to the user's answer (i6): no `preToolUse`, no `postToolUse`. A hook cannot see or answer
  a Cursor question; concern 20 needs ACP or the transcript.

`cursor-agent acp` fires fewer hooks again; see "For #781 / #782".

## 2. Payloads

- **Common** [M]: `conversation_id`, `generation_id`, `model` (the slug, e.g. `auto-smart`),
  `session_id` (= `conversation_id`), `hook_event_name`, `cursor_version`, `workspace_roots`,
  `user_email`, `transcript_path`. `transcript_path` is `null` until the transcript file exists
  (null on `sessionStart` and the first `preToolUse`), then
  `~/.cursor/projects/<slug>/agent-transcripts/<chat-id>/<chat-id>.jsonl`. `generation_id` is the
  chat id on `sessionStart`, a turn id later.
- **`preToolUse`** [M]: `tool_name`, `tool_input`, `tool_use_id`, plus `cwd` for `Shell`.
  `Shell` input: `{"command", "cwd", "timeout"}` (`cwd` is `""` when the model gives none).
- **`beforeShellExecution`** [M]: `command`, `cwd`, `sandbox` (bool), `tool_use_id`. No
  `tool_name`.
- **`afterShellExecution`** [M]: `command`, `output`, `duration` (ms), `sandbox`, `tool_use_id`.
- **`postToolUse`** [M]: `tool_input`, `tool_output` (a JSON string, e.g.
  `{"output":"","exitCode":0}`), `duration`, `tool_use_id`.
- **`postToolUseFailure`** [M]: adds `error_message`, `failure_type`
  (`permission_denied` for a hook deny, `error` for a missing file), `is_interrupt`.
- **`stop`** [M]: `status` (`completed`, `aborted`, `error`), `loop_count`, token counts.
- **`sessionEnd`** [M]: `reason`, `final_status`, `duration_ms`, `is_background_agent`.
- **Call id** [M]: one id joins `preToolUse`, `beforeShellExecution`, `afterShellExecution`,
  `postToolUse` / `postToolUseFailure` for the same call. For `Shell` it is a UUID that Cursor
  makes, **not** the model's call id (the stream-json `toolCallId` was `toolu_…`). For `Read`,
  `Write` and `Grep` it is the model's id (`toolu_…`, or `call-…\nfc_…` with a newline inside, for
  another model).
- **A skipped or rejected shell call looks like a success** [M]. When Cursor's own dialog (or `-p`
  without `--force`) rejects a call, `afterShellExecution` and `postToolUse` still fire, with
  `output: ""` and `tool_output: {"output":"","exitCode":0}`. Only a hook deny gives
  `postToolUseFailure` (`failure_type: "permission_denied"`). So the post hooks cannot tell a
  user's No from a command that printed nothing [I]; the transcript or ACP must say it.

## 3. Decisions

| Probe | Hook answer | Result |
|---|---|---|
| t3 | `beforeShellExecution` `allow`, `-p`, no `--force` | **rejected** (Cursor's approval ran; `-p` rejects) [M] |
| i1 | silent, hook sleeps 8 s | dialog shows 0.1 s after the hook ends [M] |
| i2 | `ask` on `ls` (allowlisted) | dialog forced: "Hook requested approval: A says ask"; no "add to allowlist" option [M] |
| t5 m2 | `ask`, `--force` | ran (ask ignored) [M] |
| t5 m1 | A `allow` + B `deny` | rejected: "Command execution was blocked by a hook: A says allow\n\n---\n\nB says deny" [M] |
| t5 m10 | A `allow` + B `{"continue": true}` | ran [M] |
| t5 m3 | exit 2 | rejected, message from stderr [M] |
| t5 m4 | invalid JSON | rejected: "returned invalid JSON. The command was blocked for safety." [M] |
| t5 m5, m6 | crash, exit 1 | ran [M] |
| t6 n4 | sleep 75, no `timeout` | SIGTERM at 59.9 s, then ran [M] |
| t5 m8 | `preToolUse` `deny` | rejected with the hook's `user_message` [M] |
| t5 m9 | `preToolUse` `ask` | ran (not enforced) [M] |
| t6 n1 | Claude form `permissionDecision: "deny"`, `hookEventName: "PreToolUse"` | rejected [M] |
| t5 m7 | the same with `hookEventName: "preToolUse"` | **ran**: the nested form is read only when `hookEventName` is the Claude name (or empty) [M][S] |
| t6 n2 | Claude hook exit 2 | rejected [M] |
| t6 n3 | flat `{"decision": "block"}` on `PreToolUse` | ran [M] |

- **[S]** `beforeShellExecution`: `deny` throws; `ask` sets `hookApprovalRequirement =
  FORCE_PROMPT` with the message as the reason; `allow` sets nothing. The approval gate
  (`shouldBlockShellCommand`) then decides as for any command. With `skipApproval` (`--force`)
  the prompt is skipped unless the auto-review classifier is on and the hook forced a prompt.
- **[S]** `preToolUse` honours only `deny` (and `updated_input`); a deny fires
  `postToolUseFailure`.
- **The dialog** (TUI, `approvalMode: allowlist`) [M]: "Run this command?", the reason ("Not in
  allowlist: echo" or "Hook requested approval: …"), then `Run (once) (y)`, `Add Shell(echo) to
  allowlist? (tab)`, `Run Everything (shift+tab)`, `Skip & tell the agent what to do instead (esc
  or n)`. `n` opens "Tell the agent what to do instead (Enter to send, empty to skip, Esc to
  cancel)".
- **`-p` without `--force`** [M]: a command that is not allowlisted is rejected with an empty
  reason; no dialog, and no hook can change that.

## 4. Many hooks on one event

- **Order of the list** [S]: enterprise, team, project `.cursor/hooks.json` (and nested repo
  roots), user `~/.cursor/hooks.json`, runtime, `.claude/settings.local.json`,
  `.claude/settings.json`, `~/.claude/settings.json`, then plugin hooks.
- **They run in parallel** [S] (`Promise.all`) [M] (A, B and C started within 10 ms of each
  other on every event). A slow hook holds the call until the slowest one ends.
- **Merge** [S][M]: `permission` deny > ask > allow, regardless of source; `user_message` and
  `agent_message` joined; `additional_context` joined; `env` merged; other fields: the last source
  wins. [D] says the same. The third-party page says "higher-priority sources take precedence",
  which is wrong for these fields in this build.
- **Measured with a live plugin** [M] (i4): a Claude Code plugin's `Stop` hook on this machine
  answered a follow-up on every turn; its `followup_message` won over the probe's (plugins come
  last), and the turn looped (`loop_count` 1, 2, 3, 4) until the run ended.
- **Duplicates** [S]: a Claude hook with the same command string as a Cursor hook on the same event
  is dropped.
- **On the owner's machine** [M]: Superset's `beforeShellExecution` / `beforeMCPExecution` entry
  always prints `{"continue":true}` (no `permission`: no effect); Orca's entries print nothing
  outside an Orca pane. Neither blocks. hage's deny would win over both.

## 5. Levels and Claude Code hooks

- **Files** [S]: enterprise `/Library/Application Support/Cursor/hooks.json` (macOS),
  `/etc/cursor/hooks.json` (Linux); team `~/.cursor/managed/…/hooks.json`; project
  `<workspace>/.cursor/hooks.json`; user `homedir()/.cursor/hooks.json`; the three Claude files.
  Paths use `os.homedir()`, so `HOME` moves them, and a scratch `HOME` loses sign-in [M].
- **Project hooks need a trusted workspace** [D]; `--trust` was used [M].
- **Claude file gate** [S] (`claude-code-mapper.js`, `DP`): the file must have `hooks` with at
  least one known event whose group has a `"matcher"` key. Then every group in the file maps, with
  or without a matcher (probe `D` and the marker file fired from matcherless groups) [M].
- **Mapping** [S]: `PreToolUse`→`preToolUse`, `PostToolUse`→`postToolUse`,
  `UserPromptSubmit`→`beforeSubmitPrompt`, `Stop`→`stop`, `SubagentStop`→`subagentStop`,
  `SessionStart`→`sessionStart`, `SessionEnd`→`sessionEnd`, `PreCompact`→`preCompact`.
  `PermissionRequest` and `Notification`: "not supported"; any other name (`PostToolUseFailure`,
  `PostToolBatch`, `PermissionDenied`, `SubagentStart`): "unknown", skipped. Tool matchers map
  `Bash`→`Shell`, `Edit`→`Write`, `mcp__s__t`→`MCP:t`; `Glob` is dropped. `"*"` and `""` match
  all. A Claude hook's `async` key is ignored: Cursor waits for it. `loop_limit` is `null`
  (no limit) for Claude hooks, 5 for Cursor hooks.
- **Payload** [M]: the Claude hook gets the Cursor payload as is, with Cursor's event name and
  tool name; no `session_id`-only Claude form, no `tool_use_id` rename.
- **Gate in settings** [D]: "Include Third-Party Plugins, Skills, and Other Configs" (Cursor
  Settings → Agents → Third-Party Imports), on by default. [S] `getThirdPartyExtensibilityEnabled`
  defaults to `true`; no key for it in `~/.cursor/cli-config.json` on this machine.
- **Claude Code plugins** [M]: the hooks of the plugins enabled in `~/.claude/settings.json`
  `enabledPlugins` ran in these turns: a plugin's `Stop` hook answered a follow-up on every turn
  (i4, `loop_count` up to 4 before the run ended), and plugin hooks set `CLAUDE_PLUGIN_ROOT` /
  `CURSOR_PLUGIN_ROOT`. [S] Cursor merges `enabledPlugins` from `~/.claude/settings.json`,
  `.claude/settings.json` and `.claude/settings.local.json`. [M] `"enabledPlugins": {"<id>":
  false}` in the project `.claude/settings.json` stopped that plugin's loop (i6). So both
  settings `hooks` and plugin hooks fire, on the mapped events above; plugin hooks come last in the
  merge.
- **Claude `Stop` block** [M] (i6): `{"decision": "block", "reason": "<text>"}` from a Claude
  `Stop` hook made Cursor send `<text>` as the next user message; the model answered it, and
  `stop` fired again with `loop_count: 1`. [S] The nested `hookSpecificOutput` form and the flat
  form both map to `followup_message`; [D] Cursor-form hooks stop at `loop_limit` 5, Claude hooks
  have no limit.

### What hage's claude hook does in a Cursor session [M]

Measured in i5 and i6: hage's claude entries, as `hage hook install --agent claude` writes them
(`claude/hook.py` `install()`: matcherless groups, the observers `async: true` with 30 s, the
standing entry, `PermissionRequest` with a long timeout), went into the scratch project's
`.claude/settings.json` beside one group with a `matcher`. The command was a copy of
`hook_shim.py`, and `--socket` named a stand-in daemon in the scratch directory that logged each
request. The standing entry's `--unless-env` named a variable that is never set. The live
`~/.claude/settings.json` passes the same gate (Herdr's `SessionStart` group has `"matcher":
"*"`), so on the owner's machine the live entries run the same way against the live daemon [I].

| Cursor event | hage entry that fires | What the shim sends | What the daemon does |
|---|---|---|---|
| `sessionStart` | `--event SessionStart --standing --unless-env HAGE_STARTED` | `hook.standing`, `agent: "claude"`, `event: "SessionStart"`, Cursor payload [M] | the daemon may return claude's standing text as `hookSpecificOutput.additionalContext` [S]; the stand-in's text of that form reached the model [M], so a foreign Cursor session gets claude's standing text [I] |
| `preToolUse`, `postToolUse` | the observers | `hook.permission`, `agent: "claude"`, `event: null`, `herdrPane`, `hageHome` [M] | `claude.read()` sees `"preToolUse"` / `"postToolUse"`, not `"PreToolUse"`: action `pass` [S] |
| `stop` | the `Stop` observer | the same, `status: "completed"`, once per `stop` (also the follow-up's) [M] | `"stop"` is not in `TURN_EVENTS`: `pass` [S] |
| – | `PermissionRequest`, `PostToolUseFailure`, `PostToolBatch`, `PermissionDenied` | never: not mapped [M][S] | – |

Cursor waits for these entries (it ignores `async`); each one costs a daemon round trip on every
tool call. A Cursor adapter must not rely on the claude entries: it needs its own entries with
`--agent cursor`, and the claude reader should not treat a Cursor payload as claude's.

## 6. What hage can build

- **Approval**: not from hooks alone [I]. Choices: (a) **observe only** from hooks plus Cursor's
  own dialog; (b) a **deny-only pre-gate**: the hook holds a `beforeShellExecution` /
  `beforeMCPExecution` / `preToolUse` call, hage shows it, a Deny returns `permission: "deny"`, an
  Allow returns nothing and Cursor's dialog follows (double answer unless the command is
  allowlisted or Run Everything is on); (c) **ACP** for sessions hage starts (#782), where
  `session/request_permission` is the dialog.
- **Observe**: `preToolUse` (bind on `tool_use_id`), `postToolUse` / `postToolUseFailure` (end),
  `stop` (turn end, status), `sessionStart` (standing text, #531), `beforeSubmitPrompt` (a turn
  starts). All of them only in the TUI; `-p` has no `stop` or `beforeSubmitPrompt`.
- **Entry timeout**: set `timeout` explicitly; the default 60 s fails open and runs the call.
- **Install** (`hage hook install --agent cursor`): add entries to `~/.cursor/hooks.json`
  (`{"version": 1, "hooks": {...}}`, flat `{"command", "timeout"}` entries), keep every other
  entry. Cursor watches the file and reloads it [D]. No trust hash, unlike codex [S].
- **Shim parent check**: watch the grandparent (`cursor-agent`), or stop when the parent's parent
  is pid 1 (see 8).
- **The claude reader and the claude entries**: on a machine with Third-Party Imports on, every
  Cursor session also runs hage's claude entries (5). The daemon gets `agent: "claude"` calls with
  Cursor payloads, and claude's standing text can reach a Cursor session. A cursor build should
  make the claude path ignore a payload with a Cursor `hook_event_name` (or a `cursor_version`
  key), and should not add a second standing text on top of claude's.
- **Herdr** (from the coordinator's notes, not measured here): Herdr 0.9.3 knows agent kind
  `cursor` through an optional `sessionStart` hook. Herdr's claude `SessionStart` entry already
  runs inside Cursor sessions through the Claude bridge (its `"matcher": "*"` group is what makes
  the live file load).

## 7. Standing text and the hage skill (#531, #532)

- **[M]** `sessionStart` `additional_context` (Cursor form) and Claude-form
  `hookSpecificOutput.additionalContext` both reached the model in a `-p` turn (t4). Two hooks'
  texts were both delivered.
- **[S]** `sessionStart` also returns `env`, merged into the env of later hooks in the session.
- **[I]** `beforeSubmitPrompt` has no context output (only `continue`, `user_message`), so
  `sessionStart` is the only hook route for standing text. #532 (the skill) can ride on the same
  text, or on a skill folder Cursor reads (`~/.cursor/skills`, `~/.claude/skills`,
  `~/.agents/skills`, ... [S], #781).

## 8. A killed or cancelled `cursor-agent`

- **Process tree** [M]: `cursor-agent` (node) → `/bin/zsh -c <wrapper>` → the hook command. The
  wrapper is the same snapshot-restoring shell that Cursor uses for its shell tool: it reads the
  command from fd 5, replays a dump of the user's zsh state, removes aliases, and `eval`s the
  command. The hook's pgid is the wrapper's pid.
- **SIGKILL** (k9) and **SIGTERM** (k15) of `cursor-agent` [M]: the hook got no signal; the
  wrapper moved to pid 1 and the hook ran to its end. Its own `getppid()` never changed.
- **Ctrl-C in the TUI** (i3) [M]: the call shows "Cancelled", `stop` fires with `status:
  "aborted"`, and the waiting hook keeps running (no signal). When the TUI then ended, the
  wrapper moved to pid 1.
- **Timeout** [M]: SIGTERM to the hook at 60 s.
- **[I]** hage's shim (`hook_shim.py`) checks `os.getppid() != parent`. Under Cursor that check
  never fires, because the parent is the wrapper shell. A Cursor shim must compare the
  grandparent, or test whether the parent's parent is 1.

## 9. Security (concern 25)

- **[M]** A hook runs as the user, through the user's login shell wrapper (`/bin/zsh -c`), with
  `cursor-agent`'s whole environment (here also `CLAUDE_*` and `HAGE_*` of the parent shell) plus
  `CURSOR_PROJECT_DIR`, `CLAUDE_PROJECT_DIR`, `CURSOR_VERSION`, `CURSOR_USER_EMAIL`,
  `CURSOR_TRANSCRIPT_PATH`, and `CURSOR_PLUGIN_ROOT` / `CLAUDE_PLUGIN_ROOT` for plugin hooks.
  cwd: the project root for project and Claude-project hooks [M]; `~/.cursor` for user hooks,
  `~/.claude` for Claude-user hooks [S]. No sandbox.
- **[S]** A config path that contains a symlink is refused (`refusing to load config path that
  contains a symlink`).
- **[I]** hage's Cursor entry is an exec path in `~/.cursor/hooks.json` and, through the Claude
  bridge, in `~/.claude/settings.json`: `SECURITY.md` must name both.

## For #781 / #782

- **#781** [M]: `transcript_path` =
  `~/.cursor/projects/<slug>/agent-transcripts/<chat-id>/<chat-id>.jsonl`, where `<slug>` is the
  workspace path with `/` and `.` as `-`, without the leading `-` (e.g. `Users-<user>-Data-…-work`).
  Each project folder also has `worker.log` and `worker.sock`. Chats are under
  `~/.cursor/chats/<hash>/<chat-id>/` (`store.db`, `meta.json`, `prompt_history.json`).
  `session_id` = `conversation_id` = the chat id in every hook.
- **#781** [S]: skill folders Cursor reads: `.cursor/skills`, `.cursor/skills-cursor`,
  `.claude/skills`, `.codex/skills`, `.grok/skills`, `.agents/skills` (the third-party ones only
  with Third-Party Imports on); agents from `.cursor/agents` and `.claude/agents`.
- **#782** [M]: the `Shell` hook `tool_use_id` is a Cursor UUID, not the model's `toolCallId`
  seen in stream-json; for other tools they are the same. An ACP tool call may need the same
  check before hage pairs hook events with ACP updates.
- **#782** (from the #782 agent's notes, not measured here): under `cursor-agent acp` only
  `preToolUse`, `beforeShellExecution`, `afterShellExecution` and `postToolUse` fired; the
  project hooks file is read from `<CURSOR_DATA_DIR or ~/.cursor>/projects/<slug>/.cursor/hooks.json`,
  not `<cwd>/.cursor/hooks.json`; `transcript_path` is `null`.
- **#782** [M]: `-p` rejects a command that is not allowlisted, with an empty reason, and a hook
  `allow` does not change it; `--force` runs it.

## Open gaps

- `beforeMCPExecution`, `subagentStart` / `subagentStop` and `preCompact` not measured (no MCP
  server, subagent or compaction in the probes).
- The user-level Claude file was not swapped for a probe: a scratch `HOME` loses sign-in (the
  #782 agent reports that a scratch `CURSOR_CONFIG_DIR` keeps it, but hook paths use `homedir()`).
  That hage's live claude entries run in every Cursor session rests on the project-level
  measurement [M], the loader [S] and the live file's shape.
- What the live daemon does with a Cursor payload from the claude entries (`pass`, and the standing
  text) is read in the code, not measured against a daemon.
- Linux not measured (enterprise path and shell wrapper from the code only).
