# The notes, todos and memory the agents keep already

> Research for ticket [#164](https://github.com/maxxhuang/hage/issues/164), part of map
> [#163](https://github.com/maxxhuang/hage/issues/163) "Notes, todos and triggers".
> Measured on this machine on 2026-10-11 against `claude 2.1.285` (driven through
> `claude-agent-acp 0.89.1`), `omp 17.4.0`, `pi 0.80.3` and `agy 1.3.3`.

Each fact has a tag:

- **[M]** measured here (the path or command is given).
- **[S]** read from source, docs or the binary's strings.
- **[I]** inferred. Not measured.

All reads were read-only. SQLite files were copied first. User text is not quoted.

## Summary

| Agent | Todos | Memory / notes | Per | Second process can read | Second process can write |
|---|---|---|---|---|---|
| claude | `Task*` tools: one JSON file per task in `~/.claude/tasks/<list>/<n>.json`. `TodoWrite`: no file, only the transcript. | Auto-memory: `~/.claude/projects/<git-root-slug>/memory/MEMORY.md` + topic files. `CLAUDE.md` files. | Tasks: session or team. Memory: project (git root). | Yes (plain JSON, Markdown). | Tasks: only with claude's lock; not safe from hage. Memory: yes between sessions; a live session does not see it. |
| omp | `todo` tool: phases of tasks; a whole-list snapshot in each tool result in the session JSONL. | `memory.backend`: `off` (default), `local`, `mnemopi`, `hindsight`. Here: `hindsight` (a remote service). `learn` tool. | Todos: session. Memory: project or global. | Yes (append-only JSONL). | Todos: no file write. Only `set_todos` in `omp --mode rpc`; not over ACP. |
| pi | None. README: "No built-in to-dos." An example extension keeps todos in tool-result details. | None built in. `AGENTS.md` only. | — | — | Through an extension tool (hage already installs one). |
| agy | `task.md` artifact in planning mode (a Markdown checklist). 0 files found here. `manage_task` is for background commands, not todos. | Knowledge items: in the protocol, marked deprecated; `knowledge/` holds only a lock. `GEMINI.md` / `AGENTS.md` rules. | Conversation. | Yes (`brain/<id>/task.md`, if made). | Not safe (agy owns the file during a turn). |

The answer in one line: **no agent keeps a note that a human or a second agent owns.** Each agent
keeps a **working todo list for its own turn** (claude, omp, agy) and some keep **long-term memory
for the model** (claude, omp). hage notes do not duplicate these. hage can **show** the todo lists
(all three emit them already, two of them over ACP), and can **seed** notes into an agent through
the first prompt or a tool, not through the agent's own files.

## 1. claude

### 1.1 Task tools (`TaskCreate`, `TaskUpdate`, `TaskGet`, `TaskList`)

- **[M]** `~/.claude/tasks/` has 361 dirs. 2 are named by a session UUID, 359 are named
  `session-<8 hex>`. Only 19 `.json` files exist in total; most dirs are empty. Each dir has a
  0-byte `.lock`.
- **[M]** One file per task, `<id>.json`, for example:
  `{"id":"7","subject":…,"description":…,"activeForm":…,"status":"completed","blocks":[],"blockedBy":[]}`.
  Status values seen: `pending`, `completed`.
- **[S]** (binary strings) The list id is, in order: `CLAUDE_CODE_TASK_LIST_ID`, else the team
  name, else the leader's team name, else the session id. The dir is
  `~/.claude/tasks/<list id with [^a-zA-Z0-9_-] replaced by ->`; a task file is `<taskId>.json`;
  a `.highwatermark` file keeps the highest id. Writes take a `proper-lockfile`-style lock with
  30 retries (`lockfilePath: <file>.lock`). There are `claimTask` and "unassigned N tasks"
  paths, so a task can have an owner agent.
- **[M]** `~/.claude/teams/session-c5b9ae90/config.json` has `"name":"session-c5b9ae90"` and
  `"leadSessionId":"c5b9ae90-…"`. So a `session-<8 hex>` list is a **team** (lead session plus
  its in-process teammates), named from the first 8 hex of the lead's session id.
- **[S]** `CLAUDE_CODE_ENABLE_TASKS=false` turns the Task tools off.
- **[M]** Over 962 transcripts in `~/.claude/projects`: 13 have a `TaskCreate` call, 1 a
  `TaskUpdate` call, 0 a `TodoWrite` call.

### 1.2 `TodoWrite`

- **[S]** `TodoWrite` still exists (`CLAUDE_CODE_ENABLE_TODO_TOOLS`). It keeps its list in the
  process (`agentLifecycle.clearTodos`) and in the transcript's `tool_use` input. `todos` is in
  claude's list of legacy dirs to clean.
- **[M]** `~/.claude/todos/` holds one 2-byte file (`[]`, 2026-09-26). No new files.

### 1.3 Memory

- **[M]** Auto-memory: `~/.claude/projects/<slug>/memory/MEMORY.md` plus one Markdown file per
  topic with YAML front matter (`name`, `description`, `metadata.type`). 157 project dirs have a
  `memory/` dir. `MEMORY.md` is an index of one-line links.
- **[M]** The slug is the **git root**, not the cwd: this session ran in a worktree under
  `.claude/worktrees/…`, and its system prompt loaded `-Users-<user>-Data-hage/memory/MEMORY.md`.
- **[S]** `MEMORY.md` is cut at 200 lines and 25 000 bytes when it is loaded.
  `autoMemoryEnabled`, `autoMemoryDirectory` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY` control it.
- **[I]** claude loads memory into the system prompt at session start. A file that a second
  process writes is seen by the **next** session, not the live one.
- Instruction files: `~/.claude/CLAUDE.md`, `<project>/CLAUDE.md`, and the `@AGENTS.md` imports.
  These are human-owned rules, not notes.

### 1.4 Over ACP

- **[S]** `claude-agent-acp` (`dist/acp-agent.js`) sends `TodoWrite` as an ACP
  `sessionUpdate: "plan"` with `entries`. It hides the `Task*` tool calls and sends their state as
  `plan` updates too (`planEntries`, `changedTaskPlanEntries`).
- **[M]** hage reads no `plan` update today (`grep sessionUpdate app/src/hage`).

### 1.5 Scheduled tasks (for the trigger tickets)

- **[S]** `CronCreate` and `ScheduleWakeup` tools exist. A durable schedule is in
  `<project>/.claude/scheduled_tasks.json`.
- **[M]** `~/Data/hage/.claude/scheduled_tasks.lock` exists; the `.json` does not.

## 2. omp (oh-my-pi)

### 2.1 `todo` tool

- **[S]** `src/tools/todo.ts`. Shape: `TodoPhase { name, tasks: TodoItem[] }`,
  `TodoItem { content, status, blocker? }`, status in `pending | in_progress | completed |
  abandoned | blocked`. Ops: `init start done rm drop block unblock append view`.
- **[S]** Storage is the session: each `todo` tool result has `details.phases` (the **whole**
  list after the op) and `details.storage` (`"session"` or `"memory"` when there is no session
  file). A human edit in the TUI writes a `custom` entry with `customType: "user_todo_edit"`.
  `getLatestTodoPhasesFromEntries` reads the newest of the two from the end of the file.
- **[M]** `~/.omp/agent/sessions/`: 359 JSONL files, 78 with a `todo` tool result, 0 with
  `user_todo_edit`. 159 `mid-run-todo-nudge` and 11 `todo-error-reminder` entries: omp prompts
  the model when it stops with open todos (hage already knows this text, `_OMP_TODO_CONTINUE` in
  `adapters/transcripts.py`).
- **[S]** `omp --mode rpc` has `set_todos` and returns `todoPhases` in its state. `omp acp` has
  no todo method (`modes/acp/acp-agent.ts` `extMethod`: only `_omp/sessions/listAll`,
  `projects/list`, `chats/byCwd`, `usage`, `extensions`, `extensions/toggle`).
- **[S]** `omp acp` sends each todo result, `todo_reminder` and `todo_auto_clear` as an ACP
  `plan` update (`modes/acp/acp-event-mapper.ts`). `abandoned` and `blocked` map to ACP statuses.

### 2.2 `goal` tool

- **[S]** `src/goals/state.ts`: `Goal { id, objective, status: active|paused|budget-limited|
  complete|dropped, tokenBudget?, tokensUsed, … }`. One goal per session, in session entries.
- **[M]** 1 session has a `goal` tool result.

### 2.3 Memory

- **[S]** `memory.backend` (`config/settings-schema.ts`), default `off`:
  - `local`: a summary pipeline over old sessions into
    `~/.omp/agent/memories/<encoded cwd>/` (`MEMORY.md`, `memory_summary.md`, `skills/`), plus
    `learned.md` from the `learn` tool (newest 100 lessons). Jobs are in `agent.db`.
  - `mnemopi`: SQLite at `~/.omp/agent/memories/mnemopi/mnemopi.db` (or `mnemopi.dbPath`).
  - `hindsight`: a remote Hindsight service. Tools: `retain`, `recall`, `reflect`,
    `memory_edit`.
- **[M]** `~/.omp/agent/config.yml`: `memory.backend: hindsight`, `hindsight.apiUrl:
  http://localhost:8888`, `bankId: default`, `scoping: global`. `~/.omp/agent/memories/` does
  not exist. 0 sessions call `retain`, `recall`, `reflect`, `learn` or `memory_edit`.
- **[M]** `~/.omp/agent/knowledge/` (`README.md`, `kb.index`, `log.md`) is from the user's
  `llm-kb` plugin, not from omp. 283 `llm-kb` custom entries are in omp sessions.

### 2.4 Safe access

- **[I]** The session JSONL is append-only, so a reader is safe. A second writer is not: omp keeps
  the list in memory and does not re-read the file during a session.

## 3. pi

- **[S]** `README.md` line 499: "**No built-in to-dos.** They confuse models. Use a TODO.md
  file, or build your own with extensions." Line 497: no plan mode. `dist/core/tools/` has only
  `bash edit find grep ls read write`.
- **[S]** `examples/extensions/todo.ts` shows the pattern: state in tool-result `details`, rebuilt
  from `sessionManager.getBranch()` on `session_start`. `pi.appendEntry(customType, data)` keeps
  extension state in the session (`docs/extensions.md`). `pi.registerTool()` adds a tool.
- **[M]** `~/.pi/agent/sessions/`: 0 `todo` tool results. Memory: only `~/.pi/agent/AGENTS.md`.
- **[M]** The user's own `~/.pi/agent/extensions/scheduler/` keeps cron or one-time jobs in
  `~/.pi/agent/scheduler/jobs.json` (`ScheduledJob { kind, cronExpression?, runAt?,
  executionPrompt, cwd?, concurrencyPolicy, misfirePolicy, … }`). Now empty. Not a pi feature,
  but a precedent for the trigger tickets.

## 4. agy (Antigravity CLI)

- **[S]** (binary prompt template `planning_mode_artifacts`) In planning mode agy writes three
  artifacts in `{{ArtifactDirectoryPath}}`: `task.md` ("A TODO list … `[ ]`, `[/]` in progress,
  `[x]` done"), `implementation_plan.md` and `walkthrough.md`.
- **[I]** The artifact dir is `brain/<conversationId>/` (the agent's `scratch/` is there).
- **[M]** `~/.gemini/antigravity-cli/brain/`: 227 dirs, 0 `task.md`, 0 `implementation_plan.md`.
  So these runs never used planning mode.
- **[M]** Tool calls over all transcripts: `manage_task` 3836 (3725 `status`, 85 `kill`, 25
  `list`, 1 `send_input`) and `schedule` 525. `manage_task` acts on background commands
  (`<conversationId>/task-<n>`), not todos. `schedule` sets a timer
  (`DurationSeconds`, `Prompt`, `TimerCondition` = a background task) that prompts the
  conversation again: an in-session trigger.
- **[S]/[M]** Knowledge items: `GetKnowledgeItems` and `max_knowledge_items` are in the
  protocol, with "GetKnowledgeItems is deprecated". `knowledge/` holds only `knowledge.lock`.
  No memory tool name was found in the binary.
- **[S]** Rules: `~/.gemini/config` may hold `AGENTS.md`, `GEMINI.md`, `rules/`. None exist here.
- **[M]** `implicit/*.pb`: 100 small protobuf files. Content not known (no readable strings).

## 5. Where hage notes would duplicate, show or seed

**No duplicate.** Every agent mechanism above is the model's own working state (a todo list for
this turn, or memory the model curates). hage notes are text that a human, an agent on purpose,
or a trigger writes, and that outlives the session (#163 Destination). Do not copy an agent's
todos into the notes table: the agent rewrites the whole list at each step, so a copy goes stale
and then reads as fact (the #163 rule against stored inferences).

**Show** (read only, no new storage):

- claude and omp send ACP `plan` updates already. hage can keep the **last** `plan` per session
  in memory and show it as the session's "agent todos". One reader serves both agents.
- For a foreign or past session: claude `~/.claude/tasks/<session id or team>/*.json`; omp the
  last `todo` result or `user_todo_edit` in the JSONL; agy `brain/<id>/task.md` if it exists.
- claude memory (`MEMORY.md` of the session's git root) can be shown as a link, not copied.

**Seed** (hage to agent):

- The first prompt (note injection, #163) works for all four agents and does not touch their
  files. Prefer it.
- pi and omp: hage already installs an extension (`adapters/hage_extension.ts`) that talks to
  the hage socket. It can `registerTool` a `hage_note` tool, so an agent reads and writes hage
  notes through the socket, not through a file.
- claude: a `hage note` CLI that the agent calls through Bash, or an MCP tool.
- Do **not** write into an agent's todo or memory files: claude Task files need claude's lock,
  omp and agy do not re-read their files during a turn, and claude memory is the user's own.

## Sources

- claude: `/opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe` (strings),
  `~/.claude/tasks`, `~/.claude/teams`, `~/.claude/todos`, `~/.claude/projects/*/memory`.
- claude-agent-acp: `/opt/homebrew/lib/node_modules/@agentclientprotocol/claude-agent-acp/dist/acp-agent.js`.
- omp: `~/.bun/install/global/node_modules/@oh-my-pi/pi-coding-agent/src/` (`tools/todo.ts`,
  `goals/state.ts`, `memories/index.ts`, `memory-backend/resolve.ts`, `mnemopi/config.ts`,
  `config/settings-schema.ts`, `modes/rpc/rpc-mode.ts`, `modes/acp/*.ts`), `~/.omp/agent/`.
- pi: `/opt/homebrew/lib/node_modules/@earendil-works/pi-coding-agent/` (`README.md`,
  `docs/extensions.md`, `examples/extensions/todo.ts`), `~/.pi/agent/`.
- agy: `~/.local/bin/agy` (strings), `~/.gemini/antigravity-cli/`.
