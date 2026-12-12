# cursor-agent: its column in the support matrix

> Research for ticket [#781](https://github.com/maxxhuang/hage/issues/781), part of map
> [#780](https://github.com/maxxhuang/hage/issues/780). Measured on this machine (macOS, arm64) on
> 2026-11-30 against `cursor-agent 2026.11.22-e9042b2` (`~/.local/bin/cursor-agent`). It covers
> the Discovery and reading rows, the Terminal and web rows and the non-ACP Control rows of Part 2
> of [`adding-a-coding-agent.md`](../agents/adding-a-coding-agent.md). `cursor-agent acp` (#782)
> and Cursor's hooks (#783) have their own tickets; facts for them are in the last sections.

Each fact has a tag:

- **[M]** measured here on 2026-11-30 with `cursor-agent 2026.11.22-e9042b2` (the command or the
  file is given). All real turns ran in scratch folders.
- **[S]** read from the installed bundle `~/.local/share/cursor-agent/versions/2026.11.22-e9042b2/`
  (`index.js` and its chunks, minified JavaScript), read 2026-11-30.
- **[D]** read from Cursor's docs (`https://cursor.com/docs/...`, the page is named), read
  2026-11-30. The docs call the binary `agent` only.

Placeholders: `<chat-id>` is a chat uuid, `<md5(cwd)>` is the hex MD5 of the workspace path,
`<slug>` is the workspace path with each `/` as `-` and no leading `-` (`Users-<user>-example-repo`),
`<v>` is a version folder name such as `2026.11.22-e9042b2`.

## Facts that change the plan

1. **Two on-disk forms of one chat, neither one documented as a format.**
   `~/.cursor/chats/<md5(cwd)>/<chat-id>/store.db` is the full chat: a SQLite content-addressed
   blob store whose root is a protobuf `agent.v1.ConversationStateStructure`. It has tool call ids,
   tool results, per-step epoch-ms timestamps, todos, the compaction summary and subagent refs
   (§3). `~/.cursor/projects/<slug>/agent-transcripts/<chat-id>/<chat-id>.jsonl` is a lossy JSONL
   view: user and assistant text and `tool_use` blocks only, **no tool results, no call ids, no
   timestamps, no compaction** (§3). The docs name the transcript ("transcripts persist to disk
   for tooling and hooks", [D] CLI changelog, January 2026); they name no format for either.
2. **The JSONL transcript is rewritten, not appended.** Only the last turn has a
   `{"type":"turn_ended",...}` line; at the next turn end that line is replaced (same inode, the
   bytes before it the same) [M]. A byte-offset reader must treat the last line as a trailer.
3. **A tool call is on disk only after it ends.** A foreground `sleep 14` was in neither file for
   its 11 s; both got it at its end [M]. Only the live stream (`--output-format stream-json`,
   ACP) shows a running call.
4. **One process can switch chats.** `/fork` (and, from the docs, `/new` / `/clear`) moves the same
   process to another chat id: after `/fork`, the process with argv `--resume=<old-id>` held only
   the new chat's `store.db` [M]. argv does not name the live chat; the held `store.db` does.
5. **One chat id can live in two workspace folders.** `-p --resume <id>` from another folder wrote
   a second `chats/<md5(other cwd)>/<id>/` (a full copy, `cwd` = the other folder) and a second
   transcript under the other `<slug>`; the first copy stayed as it was [M]. A reader must
   dedupe by id (newest `meta.json` `updatedAtMs`).
6. **Cursor runs the user's Claude Code plugins.** It reads `enabledPlugins` from
   `~/.claude/settings.json` and a project's `.claude/settings.json` /
   `.claude/settings.local.json` [S], and it ran a Claude plugin's hooks, MCP server, skills and
   slash commands in every real turn [M]. A plugin's Stop hook looped a TUI turn 8 times (§8).
   This reaches the hooks (#783) and skills (concern 26) work.
7. **No shared server writes chats** (concern 18). `persist` is a TUI in a Cursor-managed tmux
   server, one chat per process; the `worker-server` child holds no chat file (§5).

## Summary

| Row | cursor-agent 2026.11.22-e9042b2 |
|---|---|
| Executable | `~/.local/bin/{cursor-agent,agent}` → `~/.local/share/cursor-agent/versions/<v>/cursor-agent`, a bash script that `exec -a "$0"`s the bundled `node` on `index.js` |
| Chat store | `~/.cursor/chats/<md5(cwd)>/<chat-id>/` `meta.json` + `store.db` (SQLite: `blobs(id, data)`, `meta(key, value)`); WAL while open |
| Transcript | `~/.cursor/projects/<slug>/agent-transcripts/<chat-id>/<chat-id>.jsonl`; subagents in `…/<parent-id>/subagents/<sub-id>.jsonl` |
| Identity | the folder name (`<chat-id>`), `meta.json` `cwd`; store `meta` row `agentId` |
| Live process → chat | holds `store.db` (+ `-wal`, `-shm`) from the first prompt (new chat) or from start (resume) |
| Tool start / end | store: one step per finished call, `tool_call_id`, `started_at_ms`, `completed_at_ms`; JSONL: `tool_use` only |
| End of turn | JSONL `turn_ended` `success` / `error` / `aborted` (last turn only) |
| Title | `meta.json` `title`, model-made after the first TUI turn (none for `-p`); ` (forked)` on a fork |
| Resume / fork | `--resume[=<id>]`, `--continue`, `resume`, `ls`; `create-chat` prints an id; `/fork` in the TUI |
| Shell env | `CURSOR_CONVERSATION_ID=<chat-id>`, `CURSOR_AGENT=1`, `AGENT_TRANSCRIPTS=<dir>`, `CURSOR_REQUEST_ID` |
| Trust | a dialog in any new folder, git or not; `--trust` skips it; `projects/<slug>/.workspace-trusted` |
| Herdr | Herdr 0.9.3 knows kind `cursor` (alias `cursor-agent`); its optional cursor integration is a `sessionStart` hook |

## 1. Version, executable, update (concern 9)

- **[M]** `cursor-agent --version` → `2026.11.22-e9042b2`. `cursor-agent about` says "Latest
  2026.11.22-e9042b2 (up to date)". `~/.local/bin/cursor-agent` and `~/.local/bin/agent` are
  symlinks to `~/.local/share/cursor-agent/versions/<v>/cursor-agent`, a bash script. It sets
  `CURSOR_INVOKED_AS` to the name it was called by and runs
  `exec -a "$0" "<v>/node" --disable-sigusr1 --use-system-ca "<v>/index.js" "$@"`. The version
  folder (590 MB) also has `rg`, `cursorsandbox`, `cursor-askpass`, native `.node` addons and two
  unused single-executable builds (`cursor-agent-sea`, `cursor-agent-worker-sea`).
- **[M]** One version folder is installed. Each running process writes
  `versions/<v>/.running/<pid>` (text `<image>|<start time>`) and removes it at exit; the updater
  reads these markers so that it keeps a version a live process runs from [S]. The folder held 6
  markers (TUIs and `worker-server`s of three sessions).
- **[S]** Updates: `cursor-agent update [--channel cursor|prod|lab]`; in a session `/update` [D].
  Background auto-update is on by default ([D] installation page); a hidden flag
  `--disable-auto-update` turns it off [S] ([D] changelog, January 2026); config key `channel`
  [D]. An update installs a new `versions/<v>/` and moves the two symlinks [S]. The version is in
  the folder name only: no chat file records it. hage reads the version from `--version` or from
  the live process's `<v>` path segment.

## 2. argv and processes

All from `ps` [M]:

| Process | argv |
|---|---|
| TUI | `~/.local/bin/cursor-agent --disable-sigusr1 --use-system-ca ~/.local/share/cursor-agent/versions/<v>/index.js [user args]` (argv[0] is the symlink name, `agent` or `cursor-agent`) |
| TUI resumed | `… index.js --resume=<chat-id>` |
| headless | `… index.js -p --output-format stream-json --trust --force --workspace <dir> <prompt>` |
| worker server | `~/.local/share/cursor-agent/versions/<v>/node ~/.local/share/cursor-agent/versions/<v>/index.js worker-server` |
| persist launcher | `… index.js persist [--trust] [prompt]`, then `tmux -u -L cursor-agent -f /dev/null … attach-session -t <session>` |
| persist agent | `<v>/node --disable-sigusr1 --use-system-ca <v>/index.js --cursor-persist-restore <hex> <session>` under `tmux -L cursor-agent` |
| MCP servers | children of the TUI (a Claude Code plugin's MCP server ran as a child here) |

- The real executable is `<v>/node`; `ps -o comm` shows the argv[0] path. A signature matches
  `index.js` under `*/cursor-agent/versions/*/` and leaves out `worker-server`.
- **[M]** Each TUI and each headless run starts one `worker-server` per workspace, which listens
  on `~/.cursor/projects/<slug>/worker.sock` and logs to `projects/<slug>/worker.log`. It
  outlives the TUI (reparented to pid 1; one lived 7.5 min after its TUI's SIGTERM, then ended).
  A later TUI in the same folder used it again. It holds no chat file.
- **[M]** Each process writes a log `$TMPDIR/cursor-agent-logs-<uid>/session-<ISO time>-<pid>-1.log`;
  it has the chat id (`conversationClassification.meta.initial {"conversationId": …}`). It is a
  fallback for a pid → chat map; `/tmp` is not durable.

## 3. Chat files, format, identity

### Layout [M]

```
~/.cursor/chats/<md5(cwd)>/<chat-id>/meta.json
~/.cursor/chats/<md5(cwd)>/<chat-id>/store.db          (+ store.db-wal, store.db-shm while open)
~/.cursor/chats/<md5(cwd)>/<chat-id>/prompt_history.json   (TUI only: the typed prompts)
~/.cursor/projects/<slug>/agent-transcripts/<chat-id>/<chat-id>.jsonl
~/.cursor/projects/<slug>/agent-transcripts/<parent-id>/subagents/<sub-id>.jsonl
~/.cursor/projects/<slug>/terminals/<shell-id>.txt     (background shells, §9)
~/.cursor/projects/<slug>/{.workspace-trusted, repo.json, worker.sock, worker.log}
```

- `<md5(cwd)>` is the MD5 hex of the resolved workspace path (checked for 4 folders) [M][S].
- Chats root: `$CURSOR_CONFIG_DIR`, else `$XDG_CONFIG_HOME/cursor`, else `~/.cursor`, then
  `chats/` [S]. Projects root: `$CURSOR_DATA_DIR`, else `~/.cursor`, then `projects/` [S]. The
  two roots can differ (§12).
- A subagent's chat is `chats/<md5(cwd)>/<sub-id>/store.db` with **no `meta.json`** [M]; the
  chat lister needs `store.db` and reads `meta.json` [S].
- `meta.json` [M]: `{"schemaVersion":1,"createdAtMs":…,"hasConversation":…,"title":…,
  "updatedAtMs":…,"cwd":"<abs path>"}`. `title` appears after the first TUI turn.

### When the files appear [M]

- TUI in a new folder: the trust dialog; at that time `projects/<slug>/` exists and is empty, and
  no chat folder exists. After the trust answer: `chats/<md5>/<chat-id>/meta.json`
  (`hasConversation: false`), `.workspace-trusted`, `repo.json`, `worker.sock`.
- First prompt: `store.db` (+ WAL), `prompt_history.json`, `hasConversation: true`, the
  transcript (with the user line, before the model answers).
- Headless `-p`: `meta.json` at 5 s, `store.db` at 9 s, the transcript at 13 s (with a shell call).
- `cursor-agent create-chat` printed a uuid and wrote nothing. A later `-p --resume <that id>`
  made the chat folder under the cwd's hash; the id was the chat's id.
- On exit (SIGTERM or Ctrl-C twice) the WAL is checkpointed and `-wal`/`-shm` are removed.

### store.db [M][S]

- Tables `blobs (id TEXT PRIMARY KEY, data BLOB)` and `meta (key TEXT PRIMARY KEY, value TEXT)`.
  `meta` has one row, key `0`, value = hex of JSON: `agentId` (the chat id), `latestRootBlobId`,
  `name` (the title), `mode`, `isRunEverything`, `createdAt`, `lastUsedModel`, and a
  `blobEncryptionKey` (blobs were plain here).
- A blob id is the SHA-256 of its data. Some blobs are JSON (the model's messages in AI-SDK form:
  `{"role":"tool","content":[{"type":"tool-result","toolCallId":…,"toolName":…,"result":…}]}`),
  the rest protobuf. The bundle has compact descriptors (`"UserMessage|1 text 9|2 message_id 9|…"`)
  and a blob-reference map for each `agent.v1` message [S].
- Root `ConversationStateStructure`: `1 root_prompt_messages_json` (system prompt and context, JSON
  blob refs), `3 todos`, `6 summary`, `8 turns`, `13 summary_archives`, `16 subagent_states`,
  `26 conversation_started_timestamp_ms`, `9 previous_workspace_uris`, `22 agent_type` (`cli`) and
  more [S]; the field numbers seen in real chats agree [M].
- `turns` → `ConversationTurnStructure`: `1 agent_conversation_turn` or `2 shell_conversation_turn`
  (a `!` shell-mode command). `AgentConversationTurnStructure`: `1 user_message` (blob ref),
  `2 steps` (blob refs), `3 request_id`, `7 routed_model_display_name`, `9 dynamic_tool_names`.
- `ConversationStep`: `1 assistant_message {text, started_at_ms, completed_at_ms}`,
  `2 tool_call` (`ToolCall`, a oneof of about 90 typed calls: `1 shell`, `8 read`, `12 edit`,
  `9 update_todos`, `19 task`, `23 ask_question`, `42 await`, `44` a dynamic tool, …, with
  `57 tool_call_id`, `59 started_at_ms`, `60 completed_at_ms`), `3 thinking_message`.
- A reader of `store.db` must walk a protobuf blob graph with private, changing field numbers.
  A reader of the JSONL gets far less (next section). Which one the adapter reads is a decision
  for the build ticket.

### The JSONL transcript [M][S]

- One JSON object per line, no ids, no timestamps:
  `{"role":"user"|"assistant","message":{"content":[{"type":"text","text":…} | {"type":"tool_use","name":…,"input":…}]}}`,
  and last `{"type":"turn_ended","status":"success"|"error"|"aborted","error"?:…}`.
- Made from the conversation state by `generateTranscript` [S]: system messages and tool results
  are left out; thinking text is joined into the assistant text block. The model's
  `<user_info>` context message is dropped; the human text is wrapped:
  `<timestamp><Weekday>, <Mon> <d>, <yyyy>, <h>:<mm> <AM|PM> (UTC<±h>)</timestamp>\n<user_query>\n…\n</user_query>`.
- Tool names are the model's: `Shell`, `AwaitShell`, `Read`, `Write`, `Grep`, `CallDynamicTool`
  (`{namespace: "cursor", toolName: "TodoWrite"|"Task", arguments}`), and more.
- The transcript is written at each step's end and rewritten at the turn end (fact 2).

## 4. Live process → chat

- **[M]** A TUI holds `store.db`, `store.db-wal` and `store.db-shm` of its chat (`lsof`, fds
  29u/37u/38u) from the first prompt. A new TUI before its first prompt holds no chat file;
  only `meta.json` (`hasConversation: false`) exists. A resumed TUI holds the store at once.
- **[M]** `/fork` moves the hold to the fork's store in the same process (fact 4).
- **[M]** A headless `-p` run holds its store while it runs. A persist agent holds its store.
- **[M]** No lock file. The process holds the transcript only while it writes it.
- So: held `chats/*/<id>/store.db` = a live chat, as codex's held rollout. A held store whose
  folder has no `meta.json` is a subagent run inside its parent's process (not measured live).
- `.running/<pid>` (§1) lists every cursor process, without a chat id.

## 5. persist, worker, and concern 18

- **[M]** `cursor-agent persist [--trust] [prompt]` starts a session in a private tmux server
  (`tmux -L cursor-agent`), session name `cursor-<folder>-<hash>-<n>-<hex>`, and attaches to it.
  `persist list` printed the task title, status, session, chat id, workspace and attach command.
  The tmux session has options `@cursor_managed 1`, `@cursor_chat_id <chat-id>`,
  `@cursor_workspace_hash`, `@cursor_session_version 1`. `persist stop <session>` ended it.
- **[M]** The agent inside is one process per chat, argv `--cursor-persist-restore <hex>
  <session>` (no chat id), holding its `store.db`. It has a tty (the tmux pane), but no terminal
  the user sees while detached. hage can name its chat by the held store, or by
  `tmux -L cursor-agent show-options -t <session> @cursor_chat_id`.
- **[M]** Inside an existing tmux (`$TMUX` set) `persist` ran the TUI in place and `persist list`
  showed nothing; with `TMUX` unset it made its own tmux server. A persisted session's state
  folder is `$TMPDIR/cursor-agent-persist-<uid>/` (`bindings`, `claim-locks`). macOS and Linux
  only; it needs tmux [S].
- **[S]** A headless resume of a chat that a persist session runs fails: "Chat <id> is still
  running in persistent session <name>". So Cursor refuses a second writer only for persist.
  Not measured: a second TUI on a chat that another TUI holds.
- `worker` (a Cloud Agent worker) and the `worker-server` child do not write chats here [M];
  `worker` is out of scope (map #780).

## 6. Tool start and end, effect, command line, result

- **store.db [M]**: one `tool_call` step per call, written at the call's end, with the typed args
  and result and `tool_call_id` (`toolu_…`), `started_at_ms`, `completed_at_ms`. The JSON
  message blobs pair `tool-call` and `tool-result` by `toolCallId`.
- **JSONL [M]**: `tool_use` with `name` and `input` only. No end record, no result, no id.
- Shell: store `shell.args.command`, `args.working_directory` (empty when the cwd), `timeout`,
  `tool_call_id`; result `exitCode`, `stdout`, `stderr`, `executionTime`, and for a background
  start `is_background`, `pid`, `terminals_folder` [M][S]. JSONL: `Shell` `input.command`,
  `input.description`, `input.block_until_ms`.
- Edits: store `edit` `args.path`, result `linesAdded`, `linesRemoved`, `diffString`,
  `afterFullFileContent`; JSONL `Write` `{path, contents}` for a new file [M]. A partial edit's
  record is not measured.
- Effect map (draft, names from the JSONL and the `ToolCall` oneof): `Shell`, `AwaitShell`,
  `write_shell_stdin` → run; `Read`, `Grep`, `Glob`, `ls`, `sem_search`, `read_lints` → read;
  `Write`, `Delete`, `EditNotebook` → write; `WebFetch` → fetch; `WebSearch` →
  search. Not measured on a corpus.

## 7. In flight, exit, compaction, branches

- **In flight [M]**: none on disk (fact 3). The stream-json `tool_call` `started` event is the only
  sign.
- **Exit [M]**: none. SIGTERM and Ctrl-C twice wrote nothing; the TUI printed
  "To resume this session: agent --resume=<chat-id>".
- **Compaction [M]**: `/summarize` (alias `/compress` [D]) set root `6 summary` (a
  `ConversationSummary {1 summary}` blob, text "Summary:\n\n1. Primary Request and Intent: …")
  and `13 summary_archives` (the summarized message refs and the summary). The JSONL got no
  compaction record; it keeps the full history ("pre- and post-summary", the summary text says),
  and a user line with `<available_subagent_types>` came after it. Automatic compaction: not
  measured.
- **Branches [M]**: none in one file. `/fork` copies the store into a new chat folder (153 blobs,
  all), `meta.json` title `"<title> (forked)"`; no parent field was seen in `meta.json` or the
  store `meta`. `/rewind` [D] can cut history: not measured.

## 8. Markers and timestamps

- **Human-written [M]**: in the store, `UserMessage` (`text`, `message_id`, `4 mode`,
  `5 is_simulated_msg`, `9 simulated_msg_reason`, `21 hook_additional_contexts`, `24 turn_steer`,
  `25 started_at_ms`, `29 sender`, `27 sent_by_agent_id` [S]). Measured values:
  - a typed prompt: `mode` 1, no simulated flag;
  - a background-shell completion turn: `is_simulated_msg` 1, `simulated_msg_reason` 3
    (`BACKGROUND_TASK_COMPLETION`; the enum also has `PLAN_EXECUTION`, `USER_SENT_TO_SUBAGENT`,
    `MULTITASK`, … [S]); the model saw a JSON user message with `<system_notification>`;
  - a Stop-hook follow-up (a Claude plugin's hook): no `mode`, no simulated flag, plain text.
  In the JSONL all three are `role: user` with `<user_query>`; the completion turn's text was
  "Briefly inform the user about the task result and perform any follow-up actions (if needed)."
  So the JSONL cannot tell human from hook or task text; the store can, in part.
- A `beforeSubmitPrompt` hook's text is in `hook_additional_contexts` and, for the model, a
  `<system_reminder>` text block in the same user JSON message [M].
- **End of turn [M]**: JSONL `turn_ended` (`success`; `aborted` with `"error":"User
  aborted/interrupted manually."` after Ctrl-C). Only the last turn's line stays (fact 2). In the
  store a turn has no end record; a turn ends where the next `user_message` starts.
- **Steering [M]**: `steering: true` in `cli-config.json`. A message typed mid-turn showed
  "enter steer"; Enter sent it. It was written as its own turn after the running turn ended, with
  `mode` 1 and **no** `turn_steer` flag, and it ran twice (the TUI queued and steered the same
  text). So steering is by position only, as for omp/pi without a flag. Not measured further.
- **Timestamps [M]**: the store has epoch milliseconds per user message, step and tool call;
  `meta.json` has `createdAtMs` / `updatedAtMs`. The JSONL has only the `<timestamp>` text in the
  user query (local time, minutes, English words).

## 9. Subagents, background shells, skill uses, plan (concern 11)

- **Subagents [M]**: the model calls `CallDynamicTool {namespace: cursor, toolName: Task,
  arguments: {description, subagent_type: "explore", prompt}}`; the store has a `task` step and
  root `16 subagent_states {<sub-id> → SubagentPersistedState}`. The child has its own
  `chats/<md5>/<sub-id>/store.db` (no `meta.json`) and
  `agent-transcripts/<parent-id>/subagents/<sub-id>.jsonl` (same JSONL form, own `turn_ended`).
  Built-in types: `generalPurpose`, `explore` (the `<available_subagent_types>` list); custom
  ones in `.cursor/agents/`, `.claude/agents/` [D]. A background subagent writes to
  `~/.cursor/subagents/` [D] (not measured).
- **Background shells [M]**: a shell call with `block_until_ms: 0`, or one past its wait, moves
  to the background. Its result: "Background command started successfully.\nShell ID: <n>\nPID:
  <pid>…"; its output goes to `projects/<slug>/terminals/<n>.txt`, a file with a front-matter
  header (`pid`, `cwd`, `command`, `title`, `status`, `started_at`, `running_for_ms`), the output,
  and a footer (`exit_code`, `elapsed_ms`, `ended_at`). `AwaitShell {command_id,
  block_until_ms}` waits for it. At its end a simulated user turn (reason 3) starts; stream-json
  emits `{"type":"system","subtype":"task_notification","task_id":"<n>","status":"success",
  "title":…}`. A reader for background jobs can read `terminals/*.txt`.
- **Plan progress [M]**: `TodoWrite` (through `CallDynamicTool`); the store has `update_todos`
  steps and root `3 todos` (`TodoItem {id, content, status, created_at, updated_at}`, status 1
  pending, 2 in progress, 3 done). The JSONL has the `TodoWrite` `tool_use` input
  (`{todos: [{id, content, status: "in_progress"|…}]}`), a full snapshot each time. Plan mode's
  `create_plan` and `plans` (root field 20) are not measured.
- **Skill uses**: not measured. The model reads a skill with `Read` on its `SKILL.md` path (the
  system prompt says so); `/skill-name` in the TUI is a slash command. Root `18 read_paths` lists
  read paths [M].
- **Question tool**: the system prompt names `AskQuestion` ("structured multiple-choice answers");
  `ask_question_tool_call` is in `ToolCall`, and root field 34 is
  `completed_ask_question_tool_call_ids` [S]. Not exercised (concern 20; for #782).
- **Schedules**: not measured. `CreateGoal` / `UpdateGoal` tools and the built-in skills
  `loop` and `goal` (`~/.cursor/skills-cursor/`) exist [M].

## 10. Title and branch

- **Title [M]**: `meta.json` `title` and store `meta.name`, model-made at the end of the first
  turn of a TUI chat ("Shell Command Sleep", "Single Word Hi"). A headless `-p` chat got none (5 of
  5): its `meta.json` has no `title` and its store `name` stays "New Agent". A fork is "<title> (forked)". `/rename` [D].
- **Branch**: root `19 active_branch_name` and `21 tracked_git_repo_branches` exist [S]; not
  measured (the scratch folders were not git repositories).

## 11. Resume, fork, ls, create-chat, trust, readiness

- **[M]** `--resume=<chat-id>` (also `--resume <chat-id>`; with no id, a picker) resumes in the
  TUI and with `-p`. `--continue` = `--resume=-1` [D]; `resume` = the latest chat; `ls` = a picker
  of chats across all workspaces [D] (interactive, not run). The exit line and `/fork` both print
  `agent --resume=<id>`.
- **[M]** A resume from another folder copies the chat there (fact 5).
- **[M]** `create-chat` → a uuid on stdout, no files; usable at once with `--resume`.
- **Fork [M]**: `/fork` in the TUI only (no CLI flag or subcommand); same process, new chat (§7).
- **Trust [M]**: a "Workspace Trust Required" dialog (`[a] Trust this workspace`, `[q] Quit`) in a
  new folder that is not a git repository too. The answer writes
  `projects/<slug>/.workspace-trusted` `{"trustedAt": "<ISO>", "workspacePath": "<path>"}`.
  `--trust` skips it (TUI and `-p`). Headless in an untrusted folder fails without `--trust` or
  `--force` [D].
- **Ready [M]**: after the trust answer the TUI shows the prompt bar ("→ Plan, search, build
  anything") and the chat's `meta.json` exists, before any prompt. No hook or file marks
  readiness besides that `meta.json`.
- **Model and mode flags [M]**: `--model '<id>[effort=high,…]'`, `--list-models`, `models`;
  `--mode plan|ask`, `--plan`; `-f/--force` (`--yolo`), `--auto-review`, `--sandbox
  enabled|disabled`, `--approve-mcps`; `approvalMode` in `cli-config.json` is `allowlist` here
  (allowlist / auto-review / unrestricted [D]). In a new TUI, a shell call not in the allowlist
  opens "Run this command?" with Run once (y), add to allowlist (tab), Run Everything (shift+tab),
  Skip (esc / n).

## 12. Shell environment, Herdr, platform

- **Shell env [M]** (in the shell tool): `CURSOR_CONVERSATION_ID=<chat-id>` (the `session_env`
  value, as `CODEX_THREAD_ID`), `CURSOR_AGENT=1`, `CURSOR_INVOKED_AS`, `AGENT_TRANSCRIPTS=<the
  agent-transcripts dir>`, `CURSOR_REQUEST_ID`, `CURSOR_RIPGREP_PATH`. A persist agent also has
  `CURSOR_AGENT_PERSIST_SESSION` [S].
- **Herdr [M]**: Herdr 0.9.3 has agent kind `cursor` with alias `cursor-agent`, and an optional
  cursor integration: a `sessionStart` entry in `~/.cursor/hooks.json` that sends
  `pane.report_agent_session {source: "herdr:cursor", agent_session_id: <session_id or
  conversation_id>}`. Not installed here; not measured in a Herdr pane.
- **Linux (concern 10), [S] and [D]**: same install layout (`~/.local/bin`,
  `~/.local/share/cursor-agent/versions/<v>/`). Chats root follows `$XDG_CONFIG_HOME/cursor` when
  that variable is set (on macOS too), but `projects/` (transcripts, terminals, trust) stays at
  `~/.cursor` unless `$CURSOR_DATA_DIR` is set: the two roots can split. Sign-in: macOS Keychain;
  Linux system keyring, else an owner-only file ([D] changelog 2026.11.19); with
  `AGENT_CLI_CREDENTIAL_STORE=file` the file is `~/.cursor/auth.json` (macOS) or
  `$XDG_CONFIG_HOME/cursor/auth.json` / `~/.config/cursor/auth.json` (Linux) [S]. Compile cache:
  `~/Library/Caches/cursor-compile-cache` or `${XDG_CACHE_HOME:-~/.cache}/cursor-compile-cache`
  (the launcher). Process table: the same `node … index.js` argv. Not measured on Linux.
- **Test homes (concerns 6, 19)**: `CURSOR_CONFIG_DIR` and `CURSOR_DATA_DIR` move the chats and
  projects roots [S]; on macOS the sign-in stays in the Keychain. Not measured.
- A long workspace path gives a shortened `projects/<first 83 chars>-<sha256[:7]>` folder for the
  worker socket [S]; one such folder was seen [M].

## 13. Skills and standing text (concern 26)

Measured in a scratch folder with one probe skill in each of `.agents/skills`, `.claude/skills`,
`.cursor/skills`, `.codex/skills`, plus `AGENTS.md` and `CLAUDE.md`; the chat's system context
(store `root_prompt_messages_json`) was read [M]:

- Project skills: all four folders were listed (`<agent_skill fullPath=…/SKILL.md>`).
- User skills: `~/.cursor/skills-cursor/` (Cursor's built-in skills), `~/.claude/skills/`, the
  skills of every enabled Claude Code plugin (`~/.claude/plugins/cache/…/skills`) and of Cursor
  plugins (`~/.cursor/plugins/cache/…`). The docs add `~/.cursor/skills`, `~/.agents/skills`,
  `~/.codex/skills` [D]; here `~/.cursor/skills` is absent and the skills in `~/.agents/skills`
  and `~/.codex/skills` have the same names as ones in `~/.claude/skills`, which the list showed
  once each, so those two folders are not separately confirmed.
- Instructions: `AGENTS.md` and `CLAUDE.md` at the workspace root both became
  `<always_applied_workspace_rule name="<path>">` [M]. Nested `AGENTS.md` and `.cursor/rules/*.mdc`
  [D]. The CLI's slash-command list showed Claude plugin commands too [M].
- A hage skill reaches a Cursor session from `~/.claude/skills/hage/` (already read) or
  `.agents/skills/` in the repo. Standing text: a project rule file, or a hook (#783).
- The hage skill, measured 2026.11.30-6facbbb (2026-12-01, #817; scratch `HOME`, probe skills):
  - One name, two roots: `~/.cursor/skills/hage` and `~/.claude/skills/hage` give one entry, the
    `~/.cursor` file, in a new chat. The `~/.claude` file alone is listed [M]. Distinct names in
    both roots: both are listed [M], so the roots are read, and a shared name is listed once.
  - The list is taken when a chat starts. A `--resume` in a new process and a second prompt on a
    live `acp` session, after the file changed, both keep the old description; a new chat takes
    the new one [M]. The model's `Read` of the path gives the file as it is now [M].
  - A scratch `HOME` alone reports "Not logged in". A symlink of `$HOME/Library/Keychains` to the
    real folder in the scratch `HOME` keeps the sign-in [M].

## For #782 (`cursor-agent acp`)

- The bundle has an ACP session store under the config dir: `acp-sessions/<id>/store.db` and
  `meta.json` (title, cwd) [S], apart from `chats/`. Check whether an ACP session also shows in
  `chats/` (hage's own-session filter, the "hage's own calls" row).
- Live events exist only on the stream; files get a call at its end (fact 3). `--output-format
  stream-json` events: `system/init` (`session_id`, `model`, `permissionMode`, `cwd`), `user`,
  `thinking` deltas, `tool_call` `started` / `completed` (`call_id`, typed `shellToolCall` /
  `editToolCall` / `readToolCall` / `awaitToolCall` with `startedAtMs`, `completedAtMs`),
  `system/task_notification`, `assistant`, `result` [M].
- `AskQuestion` exists in default mode (§9): a Question ask candidate (concern 20).
- `--model` bracket overrides and `models` / `--list-models` are the model catalog sources.
- `create-chat` gives an id with no files; `-p --resume <id>` starts it.
- A persist-held chat refuses a headless resume (§5).

## For #783 (Cursor's hooks)

- Cursor ran Claude Code plugin hooks from `~/.claude/settings.json` `enabledPlugins` on every
  turn [M]: a `beforeSubmitPrompt`-style hook's text went into `hook_additional_contexts`; a Stop
  hook that returns a follow-up started a new turn 8 times in a row (each a plain user turn, no
  `mode`, §8), until Ctrl-C. A project `.claude/settings.json` with
  `"enabledPlugins": {"<plugin>": false}` is read [S] (used here to keep the scratch folders
  quiet).
- The live `~/.cursor/hooks.json` has `beforeSubmitPrompt`, `stop`, `beforeShellExecution`,
  `beforeMCPExecution` entries of two other tools (read only). Herdr's cursor integration uses
  `sessionStart` (§12).
- The hook payload gives the transcript path (`CURSOR_TRANSCRIPT_PATH` [D]); that file is the
  lossy JSONL (no results, rewritten at each turn end).

## Not measured

- Automatic compaction; `/rewind`; `/new` / `/clear` in a running TUI; a second TUI on a held
  chat; a subagent's store held live; a `!` shell-mode turn's records.
- `ls` (interactive picker); `--continue`; `/rename`.
- Linux; a scratch-HOME or `CURSOR_CONFIG_DIR` run; a Herdr pane; the official icon (concern 22).
- Skill-use records; schedules (`/loop`, goals); plan mode; `AskQuestion`; the git branch fields.
- A corpus: only this research's chats exist on this machine (Cursor was installed the same day).

## Side effects of this research

- Real turns (about 12 small prompts) ran in `~/Data/hage-notes/cursor-support/scratch/column/w1`
  to `w4` only, in the live `~/.cursor` (the chats and transcripts stay there). No quota, plan or
  sign-in error.
- `w2`, `w3` and `w4` got a `.claude/settings.json` that turns one Claude plugin off for those
  folders. The live `~/.cursor/hooks.json`, `~/.cursor/cli-config.json` and
  `~/.claude/settings.json` were only read.
- A private tmux server (`tmux -L cursorcol`) ran the TUIs; it and two lingering `worker-server`s
  this research started were stopped by exact PID. A Cursor-managed persist session was stopped
  with `persist stop`. A `worker-server` of the first TUI ended by itself.
