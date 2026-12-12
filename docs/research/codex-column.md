# codex: its column in the support matrix

> Research for ticket [#375](https://github.com/maxxhuang/hage/issues/375), part of map
> [#374](https://github.com/maxxhuang/hage/issues/374). Measured on this machine on 2026-10-30
> against `codex-cli 0.164.0` (`/opt/homebrew/bin/codex`). Approval and control are out of scope:
> other tickets own them ([codex-agy-ask-surfaces](codex-agy-ask-surfaces.md) has the ask
> surfaces).

Each fact has a tag:

- **[M]** measured here on 2026-10-30 (the command or the file is given).
- **[S]** read from source: github.com/openai/codex at tag `rust-v0.164.0` (commit `6aaac69`),
  paths relative to `codex-rs/`, read 2026-10-30.

The corpus is `~/.codex/sessions`: 113 rollouts at the start (129 at the end, other sessions
ran beside this one), `cli_version` 0.124.0 to 0.165.0. All 113 had `history_mode: paginated`
in `state_5.sqlite`: codex migrated the older ones.

## Facts that change the plan

1. **The TUI is not the writer.** A plain `codex` TUI (also with `-s`, `-a`, `-m`) connects to a
   shared app-server daemon and starts it if needed (feature `daemon_auto_start`, stable, on). The
   daemon, not the TUI, holds the rollout and the thread lock. The TUI process holds no session
   file (§4). A TUI that runs the agent itself needs `--no-daemon`, any `-c`, `--enable`,
   `--disable`, `--search`, `--profile`, `--strict-config`, `--oss` or
   `--dangerously-bypass-hook-trust` (`tui/src/daemon_startup.rs:60-123` [S]).
2. **The daemon runs another codex version, and updates itself.** The daemon binary is
   `~/.codex/packages/app-server-daemon/releases/<version>/bin/codex`, not the Homebrew one. At
   10:11:50 the TUI 0.164.0 started daemon 0.165.0; at 10:16:58 the daemon's update loop replaced
   it with 0.166.0 (new pid), with no user action ([M], `daemon-updater.stderr.log`). The rollout
   says `cli_version: "0.165.0"` and the shell tool got `CODEX_VERSION=0.165.0` [M]. So hage
   reads files from a codex version that the Homebrew version does not tell.
3. **A thread stays locked after its TUI quits.** After `/quit` the daemon kept the thread's
   writer lock and rollout open (seen 3 min, until the daemon was replaced) [M]. The default
   `thread_unload_delay_secs` is 1800 (`core/src/config/mod.rs:4071-4072` [S]). So "lock held"
   does not mean "a terminal shows this session".
4. **Herdr cannot name a daemon session's pane.** Herdr's codex hook reads `HERDR_PANE_ID` from
   its own environment. Hooks run in the daemon, which has the environment of the terminal that
   started it. A codex pane on the daemon got no `agent_session`; with `--no-daemon` it got one
   [M] (§13).
5. **A fork does not copy the parent.** `codex exec fork <id>` wrote a 2-record file whose
   `session_meta` has `forked_from_id` and `history_base {thread_id, end_ordinal_exclusive,
   end_byte_offset}`: the history is the parent's file up to that byte, then the child's file
   (§10). A reader of a fork must read the parent first.
6. **codex refuses a second writer.** `codex exec resume <id>` on a thread the daemon held
   failed with `thread ... already has an active writer` [M] (§11).
7. **The title is not in the rollout.** It is `threads.name` in `state_5.sqlite` and the last
   line for the id in `session_index.jsonl` (§9).
8. **Code mode is on.** The model runs most tools through one custom tool, `exec`, whose input is
   JavaScript (`text(await tools.exec_command({cmd: "..."}))`). The real shell command, its cwd
   and its result are in a separate `item_completed` `CommandExecution` record; file writes are
   in `item_completed` `FileChange` (§6).

## Summary

| Row | codex 0.164.0 (daemon 0.165.0 / 0.166.0) |
|---|---|
| Executable | native Mach-O arm64; `codex` → `/opt/homebrew/Caskroom/codex/0.164.0/bin/codex`; daemon `~/.codex/packages/app-server-daemon/releases/<v>/bin/codex` |
| Rollout | `~/.codex/sessions/YYYY/MM/DD/rollout-<local time>-<id>.jsonl`, depth 3; written from the first prompt |
| Identity | first record `session_meta`: `payload.id`, `payload.cwd` |
| Live process → session | the writer (daemon, `--no-daemon` TUI, `exec`) holds `~/.codex/thread-writer-locks/<id>.lock` (flock) and the rollout open; a daemon TUI holds neither |
| Tool start / end | `function_call` / `custom_tool_call` and `*_output`, paired by `call_id` |
| End of turn | `task_complete` (with `error` on a failure); `turn_aborted` `reason: interrupted` |
| Steering | none: a plain user message mid-turn |
| Human marker | `provenance.type: "user"` in `internal_chat_message_metadata_passthrough.content_item_metadata` |
| Title | `threads.name` / `session_index.jsonl`; model-made ~5 s after the first prompt; `/rename` |
| Resume | `codex resume <id\|name>`, `codex exec resume <id\|name> [prompt]` |
| Fork | `codex fork <id>`, `codex exec fork <id> [prompt]`; no model turn needed; `forked_from_id` |
| Shell env | `CODEX_THREAD_ID`, `CODEX_SESSION_ID` (root session) |
| Herdr | kind `codex`; `agent_session {kind: id, source: herdr:codex, value: <thread id>}` only without the daemon |
| Icon | `https://developers.openai.com/favicon.png` (linked by the Codex docs page) or `/favicon.svg` (not linked) |

## 1. Version and executable

- **[M]** `codex --version` → `codex-cli 0.164.0`. `/opt/homebrew/bin/codex` is a symlink to
  `/opt/homebrew/Caskroom/codex/0.164.0/bin/codex`, `Mach-O 64-bit executable arm64`.
- **[M]** The TUI shows "Update available 0.164.0 → 0.166.0". In a Herdr pane this dialog
  blocks the start: `herdr agent start` returned `agent_not_ready` until Esc (§13).
- **[M]** Daemon versions in `~/.codex/packages/app-server-daemon/releases/`: `0.165.0`,
  `0.166.0`. The update loop (`codex app-server daemon pid-update-loop`) checks after 5 min and
  then on an interval (`app-server-daemon/src/update_loop.rs:68`, `:265` [S]).

## 2. argv shapes

All from `ps` [M]:

| Process | argv |
|---|---|
| TUI (daemon) | `codex -s workspace-write` (any user flags); new session: no id |
| TUI resumed | `codex resume <id>` (from `codex resume --help`; not seen live) |
| TUI, own agent | `codex --no-daemon -s workspace-write` |
| Daemon | `<home>/.codex/packages/app-server-daemon/releases/0.165.0-aarch64-apple-darwin/bin/codex app-server --listen unix:// --analytics-default-enabled --managed-daemon` |
| Daemon updater | `… /bin/codex app-server daemon pid-update-loop` |
| exec | `codex exec --skip-git-repo-check -s workspace-write --json <prompt>` |
| Code-mode host | `…/bin/codex-code-mode-host`, a child of the writer |
| Other tools | `codex app-server --stdio --strict-config` (3 children of `omp acp`), `codex app-server` (another session's probe) |

- `argv[0]` is `codex` for all but the code-mode host. The daemon's argv[0] is a full path.
- At start the TUI's daemon was its child (ppid = TUI); after the TUI quit it was reparented to
  pid 1 [M].

## 3. Rollout location, schema, identity

- **[M]** Path: `sessions/2026/10/30/rollout-2026-10-30T18-11-51-01a18c4b-5ae9-71e1-ac3f-0378d335261b.jsonl`.
  The time in the name is local time (UTC 10:11:51). Depth 3 (`YYYY/MM/DD`).
- **[M]** The id is a UUIDv7-like value (`01a18c4b-…`); `session_meta.payload.id` and
  `.session_id` are equal for a root thread.
- **[M]** The file appears at the first prompt, not at start: the thread existed (lock file
  held by the daemon) at 10:11:51; the file and its `session_meta` came at 10:12:16.8, with the
  first `task_started`. `session_meta.payload.timestamp` is the thread start (10:11:51.152).
- **[S]** Cold rollouts can be compressed to `.jsonl.zst` (min age 7 days,
  `rollout/src/compression.rs:26`, `:371`), behind feature `local_thread_store_compression`
  ("under development", off, [M] `codex features list`). 0 `.zst` files here [M]. A reader
  that keeps `*.jsonl` misses them if the feature turns on.
- **[M]** Every line: `{timestamp, ordinal, type, payload}`, some also `metadata`
  (20,507 + 7 lines of 20,514). `ordinal` counts records from 0 and continues across a fork
  (§10). Top-level types and counts in the corpus: `event_msg` (item_completed 5,763,
  token_count 2,185, task_started 430, task_complete 412, thread_settings_applied 83,
  turn_aborted 7), `response_item` (message 3,581, function_call 2,422 / output 2,422,
  reasoning 1,570, custom_tool_call 517 / output 516, web_search_call 97, agent_message 25,
  image_generation_call 12, tool_search_call 3 / output 3, additional_tools 1), `turn_context`
  246, `session_meta` 113, `world_state` 68, `inter_agent_communication_metadata` 25,
  `compacted` 7, `token_usage_record` 4, `realtime_item` 2.
- **[S]** In a paginated thread codex no longer writes the legacy events `user_message`,
  `agent_message`, `patch_apply_end`, `context_compacted`, `exec_command_end`: it writes
  `item_completed` with a turn item instead (`rollout/src/policy.rs:127-160`, `:229-260`).
  `exec_command_begin` and approval requests are never written. A legacy rollout (another
  machine, not migrated) has the older events.
- **Identity [M]**: `session_meta` is line 1 in all files, also in a fork (whose first ordinal is
  26). `payload.cwd` is the start cwd (`/private/tmp/...` form, as the process saw it).
- **cwd per turn [M]**: each turn has a `turn_context` with `cwd` and `turn_id`; each
  `CommandExecution` item has its own `cwd` as a `file://` URI.

## 4. Live process → session

- **[M]** `codex exec` (pid 20510) held, during its turn: `sessions/…/rollout-…-<id>.jsonl`
  (fd 61u), `thread-writer-locks/<id>.lock` (fd 43u), a second lock
  `thread-writer-locks/<other id>.lock` with no rollout and no `threads` row, and
  `thread_history_1.sqlite`, `state_5.sqlite`.
- **[M]** The daemon TUI (pid 26652) held only unix sockets. The daemon (pid 26664) held the
  thread lock **before the first prompt** and the rollout from the first prompt.
- **[M]** `codex --no-daemon` (pid 38341) held the rollout, `<id>.lock` and a second lock.
- **[S]** The lock is `File::try_lock()` (an exclusive `flock`) on
  `thread-writer-locks/<thread id>.lock`, taken under `.coordination.lock`; a held lock makes a
  second writer fail with `WouldBlock` "thread … already has an active writer"
  (`rollout/src/writer_lock.rs:17-80`). Stale lock files are removed at the next acquire
  (`:120-140`). A probe that takes the lock itself would block a real writer: use `lsof`.
- **[M]** After a clean exit (`exec` end, `exec resume` end) the lock file was gone. After
  SIGTERM to the `--no-daemon` TUI it stayed (the kernel lock is gone with the process).
- **[M]** The second lock appears with every session, ~0.06 s after the first id. It is most
  likely the Guardian (auto-review) reviewer prewarm (`core/src/guardian/review_session_setup.rs:420`
  [S]; `approvals_reviewer = "auto_review"` here). Not verified. One corpus rollout has
  `source: {"subagent": {"other": "guardian"}}`.
- **Route for hage**: `live_files` `*/.codex/thread-writer-locks/*.lock` (the id is the file
  name) and the rollout. This names the **writer** pid: for a daemon session the daemon, which
  holds every loaded thread and keeps it up to 30 min after its TUI quit (fact 3). No file links
  a daemon TUI pid to its thread. argv names it only for `codex resume <id>`. The app-server
  method `thread/loaded/list` exists (`app-server-protocol/src/protocol/common.rs:866` [S]), not
  tried.
- **SIGTERM → exit [M]**: `--no-daemon` TUI, 0.011 s; nothing written to the rollout.

## 5. Process signature

- names `codex`; native, no interpreter. The daemon also matches `codex` (full path argv[0]).
- Not every `codex app-server` is a user session: here three are omp's children
  (`codex app-server --stdio --strict-config`, parent `omp acp`) [M]. They took no session
  file in this run; their threads, if any, carry the client's `originator`.
- `live_files`: `*/.codex/thread-writer-locks/*.lock`, `*/.codex/sessions/*/*/*/rollout-*.jsonl`.

## 6. Tool start / end, effect, command line, result

**Pairing [M]**: start = `response_item` `function_call` or `custom_tool_call` with `call_id`;
end = `function_call_output` / `custom_tool_call_output` with the same `call_id`. Corpus: 2,943
starts, 2,941 ends; 2 unpaired, in 2 files. `web_search_call`, `image_generation_call` have no
output record (they are one record each, `status` on it).

**Tool names in the corpus [M]** (count): `exec_command` 1,876 (args `cmd`, `workdir`,
`yield_time_ms`, `max_output_tokens`, `tty`, `sandbox_permissions`, `justification`,
`prefix_rule`), `write_stdin` 399 (`session_id`, `chars`), custom `exec` 347 (JavaScript),
custom `apply_patch` 171 (patch text), `web_search_call` 97, `view_image` 41 (`path`),
`wait_agent` 26, `spawn_agent` 21, `update_plan` 15, `send_message` 12, `image_generation_call`
12, `wait` 9 (`cell_id`), `list_agents` 9, `close_agent` 6, `interrupt_agent` 4,
`tool_search_call` 3, `run` 2 (`search_query`), `followup_task` 2. Inside `exec` inputs:
`tools.exec_command` 125, `tools.apply_patch` 76, `tools.web__run` 169, `tools.write_stdin` 3.
34 of 129 files use code mode; all new ones do.

**Code mode [M]**: the `custom_tool_call` `exec` input is JS. Its output starts "Script
completed\nWall time N seconds\nOutput:\n", then a JSON chunk (`chunk_id`, `wall_time_seconds`,
`exit_code`, `original_token_count`, `output`). If the script outlives its yield, the output is
"Script running with cell ID N" and the model later calls `wait {cell_id: N}` (10 in the corpus;
seen live: `sleep 12` → "Script running with cell ID 1" at 10:12:23, `wait` result at 10:12:34).
For hage the `exec` call then ends while the command still runs, as agy's `RUNNING`.

**Turn items [M]**: `event_msg` `item_completed` carries `item.type`: `CommandExecution` (1,255:
`command` argv list such as `["/bin/zsh","-lc","<cmd>"]`, `cwd` `file://…`, `parsed_cmd`,
`process_id`, `source` `unified_exec_startup` 1,251 / `user_shell` 4, `status` completed 1,166 /
failed 89, `aggregated_output`, `exit_code`), `FileChange` (248: `changes` maps an absolute path
to `{type: add|update|delete, unified_diff}`; add 63, update 225, delete 1), `UserMessage` 420,
`AgentMessage` 2,984, `Reasoning`, `WebSearch` 280, `McpToolCall` 15, `SubAgentActivity` 30,
`Extension` 12, `ContextCompaction` 7. Only completions are written; there is no
`item_started`. A `CommandExecution` has its own id (`exec-<uuid>`), not the model's `call_id`.

**Effect, a proposal from the names above**:

| codex tool | effect | write |
|---|---|---|
| `exec_command`, `write_stdin`, custom `exec` (code mode) | run | |
| custom `apply_patch` | write; paths from `*** Add File:` (whole), `*** Update File:` (part), `*** Delete File:` lines | |
| `view_image` | read | |
| `web_search_call`, `run` (`search_query`), `tool_search_call` | search | |
| `update_plan`, agent tools, `image_generation_call` | other | |

For code mode the better evidence is `FileChange` (`add` = whole, `update` = part, absolute
paths) and `CommandExecution` (`command[2]`, `cwd`).

**Shell command line**: `exec_command` `rawInput.cmd` with `workdir` (not `command`/`Cwd`);
code mode: only in the JS text, or in the `CommandExecution` item. `_COMMAND_KEYS` and
`_CWD_KEYS` need `cmd` and `workdir`.

**Result text [M]**: `function_call_output.output` is a string (2,371) or a list of
`input_text` blocks (51); `custom_tool_call_output.output` a list (336) or a string (180).
`CommandExecution.aggregated_output` is cut at `PERSISTED_COMMAND_OUTPUT_MAX_BYTES` [S]
(`rollout/src/policy.rs:251-254`).

**Message cwd**: `turn_context.cwd` per turn; `CommandExecution.cwd` per command.

## 7. In flight, exit, compaction, replay, branches

- **On disk before the end [M]**: in `exec`, the `exec` call that ran `sleep 8` was written at
  10:10:36.07 (file size 214,607 at 10:10:36.3, unchanged until 10:10:44), its
  `CommandExecution` at 10:10:44.25 and its output at 10:10:44.36. So a running call shows.
  No in-flight marker record exists (`exec_command_begin` is not written, [S] policy.rs).
- **Background terminals [M]**: after Esc the TUI said "1 background terminal running"; the
  `sleep 30` went on. An `exec_command` past its `yield_time_ms` keeps running as a session that
  `write_stdin {session_id}` reads.
- **Exit marker [M]**: none. `/quit` (daemon TUI) and SIGTERM (`--no-daemon` TUI) did not
  change the file size.
- **Interrupt [M]**: Esc wrote a developer message "<turn_aborted>…" and `event_msg`
  `turn_aborted {turn_id, reason: "interrupted", duration_ms}`.
- **Failure [M]**: `task_complete` with `last_agent_message: null` and
  `error {message, codexErrorInfo}` (a spend-cap turn, 2026-08-25). `thread_history_1.sqlite`
  `thread_turns.status`: completed 404, failed 6, interrupted 12, inProgress 1.
- **Compaction [M]**: `compacted {message, replacement_history}` then `item_completed`
  `ContextCompaction {id}`. `message` is `""` in 7 of 7. `replacement_history` holds the kept user
  messages, a developer message and one `{type: "compaction", encrypted_content}`: **the summary
  is encrypted**, so hage has no summary text (as omp's "Remote compaction" stub). The kept user
  messages must not become new `user_message_chunk`s.
- **Replay from the latest compaction**: not measured.
- **Branches [S]**: `thread_rolled_back {num_turns}` is written (`rollout/src/policy.rs:135`,
  `protocol/src/protocol.rs:3816`): the last N user turns leave the context but stay in the file.
  0 in 129 files [M]. Forks are other files (§10).

## 8. Markers and timestamp

- **Human-written [M]**: a user-role `response_item` `message` has
  `internal_chat_message_metadata_passthrough.content_item_kinds` and
  `.content_item_metadata[].provenance`. Seen: `user` (`user.text`, the typed prompt and the
  steer), `agents_md` ("# AGENTS.md instructions"), `harness` with `hook: true`
  (`hooks.additional_context`) or `false`, `skills`, `tool` (`namespace: collaboration`),
  `model` (base instructions). 28 of 129 files have provenance; older ones do not, so fall
  back to the `item_completed` `UserMessage` (typed input only; injected text gets none) and
  the `<environment_context>`, `<turn_aborted>`, `<subagent_notification>`,
  `<user_shell_command>`, `<task-notification>`, `<recommended_plugins>` tags (start tags seen
  on user-role text in the corpus).
- **End of turn [M]**: `task_complete` → `completed` (or `error` with `error`);
  `turn_aborted` → `interrupted`.
- **Steering [M]**: "Also say the word steer" sent during `sleep 12` was a user `message` and a
  `UserMessage` item at ordinal 20-21, inside the open turn (no `task_started`), with the same
  `provenance: user`. `metadata.user_input_order` counts inputs in the turn. No steering mark:
  codex stays in `POSITION_STEERING`.
- **Timestamp [M]**: ISO `timestamp`, milliseconds, `Z` (20,530 of 20,530 lines).

## 9. Title and cwd in SQLite

- **[M]** `~/.codex/state_5.sqlite`: `PRAGMA user_version` = 0; the schema is kept by sqlx
  (`_sqlx_migrations`, max version 62). WAL (`-wal`, `-shm` files). Opened in place with
  `file:…?mode=ro` with no error while codex ran. `thread_history_1.sqlite`: `user_version` 0.
- **[M]** `threads` has `id`, `rollout_path`, `cwd`, `title`, `name`, `preview`,
  `first_user_message`, `source`, `originator`, `cli_version`, `agent_nickname`, `agent_role`,
  `agent_path`, `history_mode`, `archived`, `created_at_ms`, `updated_at_ms` and more (see
  the file). Table `thread_spawn_edges(parent_thread_id, child_thread_id, status)`.
- **[M]** `title` is the first user message text, not a title. `name` is the title:
  - TUI: "Capture CODEX environment" written ~4.5 s after the first prompt (10:12:21.8), in
    `threads.name` and as a line `{"id","thread_name","updated_at"}` appended to
    `~/.codex/session_index.jsonl`. Not in the rollout (grep: 0).
  - `/rename hage probe title`: both places at once (10:13:18). Not in the rollout.
  - `codex exec`: `name` stays empty.
- **[M]** `created_at_ms` is the thread start; `updated_at_ms` moves at turn end. The moment
  the row is first written was not measured.

## 10. Fork

- **[M]** `codex exec fork --skip-git-repo-check <parent id> < /dev/null` made a new thread
  `01a18c50-c056-…` with **no model turn**: 2 records (`session_meta`, `thread_settings_applied`),
  first ordinal 26. `session_meta`: `forked_from_id: <parent>`, `forked_from_ordinal_exclusive:
  26`, `history_base: {thread_id: <parent>, end_ordinal_exclusive: 26, end_byte_offset: 212049}`,
  `source: "exec"`. The parent had 26 lines and 212,049 bytes.
- `codex fork [<id>] [prompt]` (TUI) and `codex exec fork <id> [prompt]` take an id (or thread
  name for exec); the app-server has `thread/fork` (`common.rs:564` [S]). A fork point other
  than "now" and a fork of a busy parent were not tried.
- **[M]** 0.146 subagent forks (7 files) have `forked_from_id` and
  `subagent_history_start_ordinal` and no `history_base`.

## 11. Resume

- **[M]** `codex exec resume <id> "<prompt>"` on a thread with no live writer (its TUI got
  SIGTERM, stale lock file) worked and appended to the same rollout (26 → 48 lines).
- **[M]** On a thread the daemon held: `thread/resume failed: thread <id> already has an active
  writer (code -32600)`, exit 0.
- `codex resume [<id|name>] [prompt]`, `--last`, `--all` (help [M]). A daemon TUI's resume
  joins the daemon that holds the thread.

## 12. Shell environment

**[M]** `env | grep ^CODEX_` in the shell tool (daemon TUI): `CODEX_THREAD_ID=<thread id>`,
`CODEX_SESSION_ID=<thread id>`, `CODEX_TOOL_CALL_ID=exec-…`, `CODEX_VERSION=0.165.0`,
`CODEX_SANDBOX=seatbelt`, `CODEX_SANDBOX_NETWORK_DISABLED=1`, `CODEX_CI=1`,
`CODEX_APPLY_PATCH_PRESERVE_LINE_ENDINGS=1`. **[S]** `CODEX_SESSION_ID` is the root session id
(a subagent shares its root's), `CODEX_THREAD_ID` the thread (`core/src/exec_env.rs:30-45`,
`protocol/src/shell_environment.rs:6-7`). So `session_env = "CODEX_THREAD_ID"`.

## 13. Herdr

- **[M]** Herdr 0.9.3 has `--kind codex`. `herdr agent start <name> --kind codex --pane <id> --
  -s workspace-write` failed `agent_not_ready` while the update dialog showed; after Esc the TUI
  was ready.
- **[M]** Herdr's codex hook (`~/.codex/herdr-agent-state.sh`, integration version 8, on
  `SessionStart`) sends `pane.report_agent_session` with `agent_session_id = session_id` from
  the hook payload, only when `HERDR_ENV`, `HERDR_SOCKET_PATH`, `HERDR_PANE_ID` are set, and
  skips when `CODEX_THREAD_ID` differs.
- **[M]** Daemon TUI in the pane: after a prompt, `herdr agent get` had **no** `agent_session`.
  The daemon's environment had `TMUX=…` from the terminal that started it and no `HERDR_*`.
- **[M]** `--no-daemon` TUI in the pane: after the first prompt `agent_session = {agent:
  "codex", kind: "id", source: "herdr:codex", value: "01a18c4f-7df7-…"}`, the thread id. So
  `herdr_join_field = "agentSessionId"`, if hage starts codex panes with `--no-daemon`.
- No agent_session before the first prompt (no rollout yet either).

## 14. Subagents

- **[M]** Tools (namespace `collaboration`): `spawn_agent {agent_type, message, task_name,
  fork_turns | fork_context}`, `wait_agent {timeout_ms}`, `send_message {target, message}`,
  `followup_task`, `list_agents`, `close_agent {target}`, `interrupt_agent {target}`.
- **[M]** A child is its own rollout at the same depth. Its `session_meta.source` is
  `{"subagent": {"thread_spawn": {"parent_thread_id": …}}}`, with `agent_nickname`,
  `agent_role`, `agent_path`, `parent_thread_id` (12 files). `state_5.sqlite`:
  `threads.agent_nickname`/`agent_role` (13 rows), `thread_spawn_edges` (open 7, closed 6).
- **[M]** The parent writes `item_completed` `SubAgentActivity {kind: started | interacted |
  interrupted, agent_thread_id, agent_path}` (9 / 16 / 5); the child's end shows as an
  `inter_agent_communication_metadata` record and a `<subagent_notification>` user-role text.
- The sweep must skip a child by `source.subagent` in its head, or hage files it as a session.
- **[M]** 0.164.0 (2026-10-30, three `codex exec` runs, #394): the parent also writes
  `SubAgentActivity {kind: completed, id: "subagent-completed-<child turn>"}` at the child's
  end, and `spawn_agent`'s `message` argument is encrypted (`task_name` is plain). The child's
  rollout starts with a copy of the parent's history up to `subagent_history_start_ordinal`
  (ends with the parent's `turn_aborted`), then its own `task_started` … `task_complete`;
  `interrupt_agent` gives the child a `turn_aborted` (`reason: interrupted`). A child's own child
  is a sibling rollout (`depth: 2`); its `SubAgentActivity` is in the child's rollout.
  `close_agent` was not offered. The parent writes nothing while `wait_agent` waits.
  In 0.133.0 and 0.146 rollouts `subagent_history_start_ordinal` is the file's length.

## 15. hage's own calls

hage starts no codex process today. Threads that hage will create over `codex app-server` carry
the client name as `originator` (a sibling probe wrote `originator: "hage-probe"`, `source:
"vscode"`) [M]. `codex exec --ephemeral` writes no rollout (`codex exec --help`).

## 16. Icon

- **[M]** `https://developers.openai.com/codex` (HTTP 200) links one icon:
  `<link rel="icon" type="image/png" href="/favicon.png">` (48×48 PNG, sha256 `8d5575ee…`).
- **[M]** `https://developers.openai.com/favicon.svg` exists (2,571 bytes, no `<script>`, no
  `href`, sha256 `8e1b976b…`): the OpenAI mark on a `#0080F7` circle; not linked from the page.
- **[M]** `https://openai.com/codex/` and `https://chatgpt.com/codex` answered 403 to `curl`
  (2026-10-31: also to WebFetch and headless Chrome, a Cloudflare check).
- The icon in use (`static/agents/codex.svg`) is the favicon of `https://openai.com/codex/`, saved
  from a browser: the OpenAI mark, black on a white circle; a `prefers-color-scheme: dark` rule
  flips the colours.

## Not measured

- A `/compact` turn on 0.164 (the corpus has 7 older ones).
- `thread/loaded/list` over the daemon socket.
- Fork of a busy parent; a fork point; `codex fork` (TUI).
- The `threads` row insert time; replay from a compaction; a rollback record.

## Side effects of this research

- Real turns ran in `/tmp/codexcol/ws`, `ws2`, `ws3` only (7 small prompts; no quota or spend
  error; the TUI showed "5h 88% left").
- My TUI started the shared daemon (pid 26664) and its updater (pid 26688). The updater
  replaced the daemon with pid 40204 (0.166.0). Both are left running: they are codex's normal
  shared daemon. My tmux session and Herdr workspace `codexcol-probe` are closed.
- `~/.codex/config.toml` and `~/.codex/hooks.json` were only read. The SQLite files were read
  with `mode=ro` or from a copy in `/tmp/codexcol/db`.
