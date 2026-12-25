# opencode: its column in the support matrix

> Research for ticket [#991](https://github.com/maxxhuang/hage/issues/991), part of map
> [#990](https://github.com/maxxhuang/hage/issues/990). Measured on this machine (macOS, arm64) on
> 2026-12-21 against `opencode v2.6.6` (`~/.opencode/bin/opencode`, the official installer). It
> covers the Discovery and reading rows and the Terminal and web rows of Part 2 of
> [`adding-a-coding-agent.md`](../agents/adding-a-coding-agent.md), and the non-ACP Control rows
> (sign-in, resume, fork, shell env). `opencode acp` (#992), OpenCode's plugins, hooks and skills
> (#993) and the Herdr pane (#994) have their own tickets.

Each fact has a tag:

- **[M]** measured here on 2026-12-21 (Asia/Taipei) with `opencode v2.6.6` (the command or the
  table is given). All real turns ran in scratch folders, with a scratch `XDG_CONFIG_HOME`,
  `XDG_DATA_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME`, through `--standalone`, `acp`, a
  private `serve`, or a scratch service on its own state folder and port. No run joined, signalled
  or replaced the user's shared service. The model was `claude-agent/haiku` (Claude Code 2.1.311
  as OpenCode's model provider, §3) unless a fact says otherwise.
- **[M, first run]** read from the store of a first research run (2026-12-20, the same binary, the
  free model `opencode/deepseek-v4.1-flash-free`), whose commands were not recorded. Used only
  where this run could not repeat the turn (the free model had hit its limit).
- **[M, observed, not logged]** seen here (in `ps` or `lsof` output, for example) on 2026-12-21,
  but no saved log in the evidence folder holds it.
- **[S]** read from the v2.6.6 source tree (tag v2.6.6), read 2026-12-21. Paths are under
  `packages/`.
- **[I]** inferred from the measured facts. Not measured.

Placeholders: `~` is the home folder, `<ses-id>` is a session id (`ses_…`), `<msg-id>` a message id
(`msg_…`), `<uuid>` a Claude Code session uuid, `<v>` a version folder. `$XDG_DATA_HOME` defaults
to `~/.local/share`, `$XDG_STATE_HOME` to `~/.local/state`, `$XDG_CONFIG_HOME` to `~/.config`.
The scripts are in the evidence folder (`scripts2/poll.py` polls the store every 0.25 s and prints
each new or changed row; `scripts2/clean.sh` runs a command under `env -i` with the scratch XDG
folders).

## Facts that change the plan

1. **A dead writer's row looks the same as a live one.** During a turn a `session_v2` row has
   `time_busy` set, `time_idle` null and `time_suspended` equal to `time_busy`, and a running tool
   part has `state.status = running`. After `kill -9` of the writer all of this stays (§4). The
   store cannot tell a live turn from a crashed one; hage must also check the writer process. No
   process holds a per-session file: every writer (the service, each `serve --stdio`) holds the
   one `opencode.db`, and a TUI holds no store file at all (§5). So hage's "held file → session"
   liveness does not work for OpenCode.
2. **The next service boot runs a turn in every crashed session** (2 of 2): it marks the cut tool
   part `error`, writes a `synthetic` "The server restarted while you were working. Continue…"
   message and runs a new model turn (§4). A private server (`serve --port 0`) and a default
   `run` did not. So a session that hage's own `opencode acp` ran and that crashed mid-turn gets
   continued by the user's service the next time the TUI or the desktop app starts it [I].
3. **OpenCode's `claude-agent` provider writes real Claude Code sessions.** Each chat runs a
   `claude` child of the OpenCode server (`--session-id <uuid>`, `--permission-mode=dontAsk`,
   `--strict-mcp-config`), which stays alive after its turn, and writes
   `~/.claude/projects/<slug>/<uuid>.jsonl` with `entrypoint: "opencode"` on its records (§13).
   hage's claude reader and process scan will list these as claude sessions unless they filter
   on `entrypoint` and on the parent process. The OpenCode tool part names the uuid
   (`native.sessionID`), and the store's `kv` table maps each OpenCode session to its Claude Code
   session (§13). OpenCode's own tool pipeline runs no Claude Code hook (#993, probe X2). But the
   `claude` child runs the user's Claude Code hooks, although its argv has `disableAllHooks`
   (`logs2/r2.tree7`, §13). So hage's claude hook can fire in an OpenCode session that uses this
   provider.
4. **Tool calls are on disk while they run** (unlike Cursor): the `tool` part is written as
   `running` when the call starts, with its input, and is updated in place to `completed` or
   `error` with the output (§6).
5. **Rows change in place; `seq` is the stable offset.** `session_message.seq` is a per-session
   counter with gaps (4, 5, 15, 23); a message keeps its `seq` while its `data` and
   `time_updated` change, and its parts are updated in place. A turn scan can key on `seq` but must
   re-read the newest messages and their parts (by `time_updated`) on each pass (the #854 lesson).
6. **hage can choose the session id.** `opencode run -s ses_hagecolumn0001 …` made a session with
   exactly that id (an id must start with `ses`). This fits the claim of a created session (#130).
7. **The shell tool runs the user's shell setup.** Commands run as `/bin/zsh +o nomatch -c
   <command>`, and the environment had every variable that `~/.zshenv` exports, secrets
   included, even when OpenCode started under `env -i` (§12). A real-agent test or walk must
   never print the environment.
8. **A scratch home is not safe by XDG folders alone.** `opencode service start` in a scratch home
   tries the default port 49374; here it failed only because the user's service held that port.
   `opencode models` with no flag started a detached scratch service. A test home must set
   `opencode service set port <p>` (port 0 is refused) or use only `--standalone`, `acp` and
   `serve --port 0` (concerns 6, 19).
9. **The desktop app's service writes the same store** as the CLI:
   `~/Library/Application Support/rune-opencode.stable/cli/<v>/opencode-cli serve --service`
   holds `~/.local/share/opencode/opencode.db` (`lsof`, §5) [M, observed, not logged].

## Summary

| Row | opencode v2.6.6 |
|---|---|
| Executable | `~/.opencode/bin/opencode` (official installer), one Bun-built file; the desktop app ships its own `opencode-cli` under `~/Library/Application Support/rune-opencode.stable/cli/<v>-<arch>-<hash>/` |
| Sessions root | one SQLite store, `$XDG_DATA_HOME/opencode/opencode.db` (default `~/.local/share/opencode/opencode.db`), WAL; `$OPENCODE_DB` overrides [S] |
| Identity | `session_v2.id` (`ses_…`), `directory` (cwd), `version`, `title`, `parent_id`, `fork_session_id` |
| Format marker | newest `migration` row (`20261218030000_session_doorbell`, 79 rows) and `session_v2.version` |
| Live process → session | none by held file: every writer holds the shared store; busy = `time_busy` set and `time_idle` null or older, plus a live writer |
| Process signature | `opencode` (TUI, `[-s <id>]`, `[--standalone]`), `opencode serve --service`, `opencode serve --stdio --port 0`, `opencode run …`, `opencode acp`, `…/opencode-cli serve --service` (desktop) |
| Tool start / end | `session_part` `type=tool`, `call_id`, `state.status` `running` → `completed` / `error`; `data.time` `created`, `ran`, `completed` |
| End of turn | `session_message` `type=idle`, `outcome` `succeeded` / `failed`; row `time_idle`, `idle_outcome` |
| Compaction | `session_message` `type=compaction` (`reason: manual`, `summary`) |
| Title | `session_v2.title`, from a model side call 4-10 s into the first turn; ` (fork #n)` on a fork |
| Resume / fork | `-s <id>` (TUI and `run`), `-c` (latest in the cwd), `run --fork -s <id>`; the TUI prints `Continue  opencode -s <id>` at exit |
| Shell env | `OPENCODE=1`, `OPENCODE_SESSION_ID=<ses-id>`, `OPENCODE_TERMINAL=1`, `AI_AGENT=opencode`, `AGENT=1` |
| Subagents | child `session_v2` with `parent_id`; a `job` row (`kind=subagent`) while it runs; a `synthetic` `<background-result kind="subagent">` message in the parent |
| Background jobs | `job` row (`kind=shell`, id `sh_…`) while it runs, deleted at the end; output in `$XDG_DATA_HOME/opencode/shell/<project-id>/<shell-id>.out` |
| Skill uses | `tool` part `name=skill`, input `{"id":"<skill>"}` |
| Plan | `tool` part `name=todowrite`, input `{"todos":[{"content","status"}]}`, the full list each call [M, first run] |
| Branch | none in the store; the TUI status bar shows `<folder>:<branch>` |
| Sign-in in a scratch home | `opencode auth login claude-agent --method claude-login` (no secret copied; it runs the local `claude`) |

## 1. Version, executable, paths (concern 9)

- **[M]** `opencode --version` → `opencode v2.6.6`. The binary is one executable (a Bun single-file
  build; its stack traces name `/$bunfs/root/chunk-….js`).
- **[M]** `opencode debug paths` prints every folder. With the four XDG variables set to scratch
  folders:

  | Name | Path |
  |---|---|
  | data | `$XDG_DATA_HOME/opencode` |
  | cache | `$XDG_CACHE_HOME/opencode` |
  | config | `$XDG_CONFIG_HOME/opencode` |
  | state | `$XDG_STATE_HOME/opencode` |
  | tmp | `/private/tmp/opencode` (not moved by XDG) |
  | bin | `$XDG_CACHE_HOME/opencode/bin` (downloaded helpers: `opencode-pty`) |
  | log | `$XDG_DATA_HOME/opencode/log` (`opencode.log`, one file for every process of the home) |
  | db | `$XDG_DATA_HOME/opencode/opencode.db` |

  So the four XDG variables isolate the store, the config, the service registration and the log
  (concern 6). `home` stays the real `~`, which the claude-agent provider uses (§3).
- **[S]** `cli/src/database-path.ts`: the store file is `$OPENCODE_DB` when set (`:memory:` is
  allowed; a relative name resolves under the data folder), else `opencode.db` for the channels
  `latest`, `dev`, `beta`, `next`, `prod` (or with `OPENCODE_DISABLE_CHANNEL_DB=1`), else
  `opencode-<channel>.db`.
- **[M]** The CLI log line `cli starting` records `version`, `channel=latest` and the full argv
  (the prompt text too) for every command.

## 2. The store: one SQLite file for every session

- **[M]** `opencode.db` is in WAL mode (`pragma journal_mode` → `wal`; `-wal` and `-shm` files
  next to it). One file holds every session of every project of the home.
- **[M]** Tables (v2.6.6): `account`, `account_state`, `artifact`, `automation`, `blob`,
  `blob_ref`, `blob_ref_v2`, `blob_v2`, `codemode_repl_*`, `control_account`, `credential`,
  `env_secret`, `event`, `event_sequence`, `instruction_*`, `job`, `kv`, `machine`, `migration`,
  `permission`, `project`, `project_directory`, `session_asset`, `session_inbox`,
  `session_message`, `session_part`, `session_v2`, `space`, `workspace`, `worktree`.
- **[M]** `migration` has 79 rows; the newest is `20261218030000_session_doorbell`.

### session_v2 (one row per session) [M]

Columns: `id`, `project_id`, `workspace_id`, `parent_id`, `fork_session_id`, `fork_boundary`,
`slug`, `directory`, `path`, `title`, `version`, `share_url`, `summary_*`, `metadata`, `cost`,
`tokens_*`, `revert`, `permission`, `agent`, `model`, `time_created`, `time_updated`, `time_busy`,
`time_idle`, `time_viewed`, `idle_outcome`, `time_compacting`, `time_archived`,
`time_suspended`, `resume_attempts`, `doorbell`. Partial indexes exist on `time_suspended` (not
null) and on `doorbell = 1`.

- `id`: `ses_` + 12 hex + 14 base62 (`ses_<12 hex><14 base62>`). The hex part falls as
  time goes on (`ses_d6bc19…` was made before `ses_d6bbe2…`, then `ses_d6bb91…`), so the newest
  session sorts first.
- `directory`: the absolute cwd of the session. `slug`: two random words (`mighty-tiger`).
- `version`: the opencode version that made the session (`2.6.6`).
- `model`: JSON `{"id":"haiku","providerID":"claude-agent"}`.
- `title`: `null` at first. A model side call sets it 4-10 s into the first turn (polls: 9.4, 4.6,
  4.3 and 4.5 s; "Shell env grep with sleep", "Running sleep"). A short `run` that ended before the side call returned kept
  `title` null.
- `project_id`: for a git folder, the hash of the repository's root commit (`git rev-list
  --max-parents=0 HEAD` gave the same 40 hex); for a folder that is not in git, another 40-hex
  value (not the SHA-1 of the path). `project.worktree` is the folder, `project.vcs` is `git` or
  null.
- `time_updated`: set when a turn starts, not when it writes (measured on three v2.6.6 stores,
  2026-12-22: in 51 of 53 sessions it is 2-13 ms older than the newest message or part; in one
  session a 5.6 s turn wrote its messages and set `time_idle` after it). Setting `time_idle` and
  writing messages and parts do not raise it. A session's last write is the greatest of
  `time_updated`, `time_idle` and its newest `session_message.time_created`.

### session_message [M]

Columns: `id` (`msg_…`, rising with time), `session_id`, `type`, `seq`, `time_created`,
`time_updated`, `data` (JSON). Unique index on `(session_id, seq)`.

Types seen: `user`, `assistant`, `synthetic`, `idle`. Shapes:

- `user`: `{"time":{"created":…},"text":"<prompt>","files":[]}`.
- `assistant`: `{"time":{"created","firstToken","streamed","completed"},"agent":"build",
  "model":{"id","providerID","variant"},"credentialID":"cred_…","content":[],
  "snapshot":{"start","end","files"},"finish":"tool-calls"|"stop","rawFinish":"tool_use"|"end_turn",
  "cost":0,"tokens":{…}}`. With the claude-agent provider it also has
  `native.rateLimit` (the Claude plan's `five_hour` and `seven_day` use, §3).
- `idle`: `{"time":{"created":…},"outcome":"succeeded"}` (also `failed`, for a turn whose model
  was not available).
- `synthetic`: the restart notice (§4): `{"metadata":{"notice":"restart"},"text":"The server
  restarted while you were working. Continue from where you left off without repeating completed
  work.","description":"Continuing after restart"}`.

### session_part [M]

Columns: `message_id`, `session_id`, `ordinal`, `type`, `call_id`, `time_created`,
`time_updated`, `data`. Primary key `(message_id, ordinal)`. Types seen: `text`, `reasoning`,
`tool`.

- `tool`: `{"type":"tool","id":"<call id>","name":"shell","executed":false,
  "native":{"sessionID":"<uuid>","messageID":"<uuid>"},"state":{"status":…,"input":{…},
  "content":[{"type":"text","text":"<output>"}],"metadata":…,"time":…,"title":…}}`. `call_id`
  repeats the call id (the provider's own id: `toolu_…` with claude-agent). `native` names the
  Claude Code session and message that made it (claude-agent only).
- `state.status`: `running` while the call runs, with `input` and `metadata` only (no output);
  then `completed` with the output in `content`, or `error` with
  `error: {"type":"aborted","message":"Tool execution interrupted: shell"}`.

### event, event_sequence [M]

- `event_sequence` has one row per session (`aggregate_id` = the session id) whose `seq` equals
  the highest `session_message.seq` of the session (23 for a session whose last message had seq
  23). It also has rows for projects (`aggregate_id` = the project id): in the scratch store, 18
  rows, 17 for the 17 sessions and 1 for one of the 8 projects. The `event` table had no rows for
  these sessions.

## 3. Sign-in in a scratch home

- **[M]** `opencode auth login claude-agent --method claude-login --standalone` in the scratch
  home printed "Connected to Claude Agent" and logged `credential created … integrationID=claude-agent
  type=external`. `auth list` then shows `Claude Agent … stored`. No secret is copied: the
  provider runs the local `claude` (`/opt/homebrew/bin/claude`, Claude Code 2.1.311, found on
  `PATH` or at `$OPENCODE_CLAUDE_PATH` [S]), which uses its own sign-in. So a scratch home can run
  real turns with no copied credential (concern 6).
- **[M]** The provider's model list comes from a probe of `claude` that runs in the background
  when a server starts for a project folder. Until it has run once, `opencode models` lists no
  `claude-agent/…` model and `run -m claude-agent/haiku` fails with `provider.no-route` "Model
  unavailable: claude-agent/haiku". After one `opencode acp` session the list is saved in the
  `kv` table (key `plugin:<hex>:models`, where `<hex>` is the UTF-16 hex of the plugin id
  `opencode.provider.claude-agent`, 4 hex digits per character), and
  `claude-agent/{haiku,sonnet,opus,fable,…}` work from then on.
- **[M]** Without a connected provider, the default model is a free `opencode/…` model (the first
  run used `opencode/deepseek-v4.1-flash-free`); it failed with `provider.free-limit` "Free usage
  limit reached…" after a few turns.
- **[M]** `auth list` also listed an `environment` credential for a provider whose API key was in
  the process environment. A scratch XDG home does not hide such credentials.
- **[M]** Each claude-agent assistant message records the Claude plan's use in
  `native.rateLimit` (`status`, and `utilization` for `five_hour` and `seven_day`). No quota
  error came during this research.

## 4. Who writes the store, and liveness (concerns 18, 36)

### Processes [M]

| Command | Process tree (macOS, `ps`) | Holds `opencode.db` |
|---|---|---|
| `opencode run --standalone …` | `opencode run …` → `opencode serve --stdio --port 0` → `claude …` (one per chat, one per side call) and `opencode-pty daemon --runtime-dir $XDG_STATE_HOME/opencode/pty --name <uuid>` → `/bin/zsh +o nomatch -c <command>` | the `serve --stdio` child only |
| `opencode run …` with a live service | `opencode run …` with no child; the service runs the turn | the service |
| `opencode run …` whose registered service is dead | `opencode run …` → `opencode serve --stdio --port 0` (does not restart the service) | the child |
| `opencode acp` | `opencode acp` → `opencode serve --stdio --port 0` | the child |
| `opencode service start` | `opencode serve --service` (parent 1) → `claude …`, `opencode-pty daemon …` | the service |
| `opencode serve --port 0` | `opencode serve --port 0`; prints `server listening on http://127.0.0.1:<port>` and `server password <secret>` on stdout | itself |

- The `claude` child argv: `claude --output-format stream-json --verbose --input-format
  stream-json --thinking=adaptive --thinking-display=summarized [--effort=low] --model=<m>
  --allowedTools=mcp__opencode__* --tools= --setting-sources= --strict-mcp-config
  --permission-mode=dontAsk --include-partial-messages --session-id=<uuid> [--no-session-persistence]
  --settings {"disableAllHooks":true}`. The side call (title) has `--no-session-persistence`.
- **[M, observed, not logged]** Under the service, a `claude` child stays after its turn ends (one
  was still there 20 s after the idle message). hage's process scan sees it as a `claude` process (§5).
- **[M]** `opencode models` with no flag, in a home with no live service, started a detached
  `opencode serve --service` (parent 1) that stayed after the command ended. `opencode service
  stop` ended it and removed `$XDG_STATE_HOME/opencode/service.json`.

### Busy columns during and after a turn [M]

Polled every 0.25 s (`scripts2/poll.py`) during `run --standalone` turns with a `sleep 12` /
`sleep 25` shell call:

| Moment | `time_busy` | `time_idle` | `idle_outcome` | `time_suspended` | messages |
|---|---|---|---|---|---|
| session made, before the turn | null | null | null | null | none |
| turn start (+0.8 s) | T | null | null | **T** (same value) | `user` |
| tool call starts (+2 s) | T | null | null | T | `assistant`, part `tool` `running` |
| tool call ends (+14 s) | T | null | null | T | part `completed` |
| clean turn end (+18 s) | T | T2 | `succeeded` | **null** | `idle` `succeeded` |
| writer killed with `kill -9` mid-call | T | null | null | T | part stays `running`, no `idle` |

- `resume_attempts` stayed 0 and `doorbell` 0 in every case.
- So **a dead writer's row is the same as a live one**: busy, suspended, a `running` tool part.
  The store alone cannot tell them apart; a reader must also find the writer process (§5).

### After `kill -9` of the writer [M]

- Private writer (`serve --stdio` of `run --standalone`): the `run` client printed
  `{"type":"error",…"Transport: ECONNRESET: The socket connection was closed unexpectedly…"}` and
  ended; the `claude` child, the `opencode-pty` daemon and the shell's `sleep` all ended.
- The service (`serve --service`): the same for its children and for a `run` client joined to
  it. `$XDG_STATE_HOME/opencode/service.json` stayed (stale); `opencode service status` printed
  `stopped`.
- Then a private `serve --port 0` (15 s) and a default `run` both left the suspended row as it
  was.
- **The next `serve --service` boot resumed the session** (two times out of two): within 1 s it
  set the cut tool part to `error` (`aborted`), wrote the `synthetic` restart message, cleared
  `time_suspended`, ran a new model turn and wrote `idle` `succeeded`. So any client that starts
  the user's service (the TUI in default mode, the desktop app, `opencode service start`) runs
  a turn for every session that a crashed writer left suspended, a session that hage's own
  `opencode acp` ran included [I].

## 5. Live process → session, and process signatures

- **[M]** TUI argv (`ps`): `~/.opencode/bin/opencode` (default mode), `opencode -s <ses-id>`,
  `opencode --standalone -s <ses-id>`. In default mode the TUI has no child and the service runs
  its turns; with `--standalone` it has one child, `opencode serve --stdio --port 0`.
- **[M, observed, not logged]** `lsof` of both TUIs showed no store file and no per-session file: only the log
  (`$XDG_DATA_HOME/opencode/log/opencode.log`), the cwd and the binary. Only the server process
  (the service or the `serve --stdio` child) holds `opencode.db`, `-wal` and `-shm`.
- So argv names a session only when the user passed `-s <id>`; a TUI started bare, or one that
  moved to another session, names none. Which session a TUI shows is not on disk [M]
  (`time_viewed` was set on a session a TUI had shown; not studied further).
- **[M, observed, not logged]** Desktop app (read from `ps` and `lsof` only; the service was not
  contacted): `…/Library/
  Application Support/rune-opencode.stable/cli/2.6.6-arm64-<hash>/opencode-cli serve --service`
  (parent 1) holds `~/.local/share/opencode/opencode.db`, and its child
  `~/.cache/opencode/bin/opencode-pty/<v>/opencode-pty daemon --runtime-dir
  ~/.local/state/opencode/pty --name <uuid>` runs the shells.
- **[M]** The service registration is `$XDG_STATE_HOME/opencode/service.json` (mode 0600, written
  at `service start`, removed at `service stop`, left behind by `kill -9`). Its content was not
  read (it holds the server password [S]). `$XDG_CONFIG_HOME/opencode/service.json` is a
  different file: the service settings that `opencode service set` writes. In both scratch homes
  of this research its keys were `password` and `port` [M] (keys only; the values were not read).
  The source has also `disabled` [S] `cli/src/services/service-config.ts`.
- **[M]** `opencode service status` printed `http://127.0.0.1:<port>` for a live service and
  `stopped` for a killed one whose registration was still on disk.
- Process signature [I]: the TUI is `opencode` with no subcommand (flags only); the writers are
  `serve --service`, `serve --stdio`, and `serve` with a port. `run` and `acp` are clients that may
  own a `serve --stdio` child. The `claude` and `opencode-pty` children of a server are not
  sessions (§13).

## 6. Tool start and end, effect, command line, result

- **[M]** One `session_part` row per call, `type=tool`, `call_id` = the provider's call id. It is
  written when the call starts (`state.status = running`, `state.input`, `state.metadata`) and
  updated in place at the end. `data.time` has `created`, `ran`, `completed` (epoch ms).
- **[M]** Tool names seen: `shell`, `skill`, `subagent`, `write`, `execute` (Code Mode), `wait`;
  `todowrite` [M, first run]. The tool list in the source has also `read`, `edit`, `patch`,
  `glob`, `grep`, `webfetch`, `websearch`, `question`, `cancel`, `generate_image`,
  `generate_video`, `request_secret`, `classify` [S] `core/src/tool/plugin/`.
- Shell [M]: input `{"command": "<command line>"[, "background": true]}`; result in
  `state.content[0].text`; `state.metadata` `{"status":"completed","truncated":false,"exit":0}`
  (the exit code). Every shell call, foreground too, also writes its output to
  `$XDG_DATA_HOME/opencode/shell/<project-id>/<shell-id>.out`.
- Write [M]: input `{"path": "<abs path>", "content": "<whole file>"}`, result "Created file
  successfully: b.txt". An `edit` / `patch` record is not measured.
- Effect map, draft [I]: `shell` → run; `read`, `glob`, `grep` → read; `write`, `edit`, `patch` →
  write; `webfetch` → fetch; `websearch` → search; `subagent` → subagent; `skill` → skill;
  `todowrite` → plan; `question` → question.
- Message cwd: the session's `directory`; no part carried a per-call cwd [M].

## 7. In flight, exit, compaction, branches

- **In flight [M]**: the `running` tool part (fact 4); the row is busy (§4).
- **Exit [M]**: none in the store. The TUI exit (Ctrl-C) left the row unchanged and printed
  `Session` / `Continue  opencode -s <ses-id>`, exit status 0.
- **Compaction [M]**: TUI `/compact` wrote a `session_message` `type=compaction`, first `status`
  not done (84 bytes), then in place `{"status":"completed","reason":"manual","summary":"##
  Objective\n…","model":{…},"tokens":{…}}`; the compaction ran as a turn (busy, then `idle`
  `succeeded`); the message had no parts. `time_compacting` was null after. Automatic compaction:
  not measured.
- **Branches [M]**: none inside one session. `run --fork -s <id>` made a new session: `fork_session_id`
  = the source, `fork_boundary` = `{"type":"through","messageID":"<last idle msg of the source>"}`,
  title `"<title> (fork #1)"`. It copies every message of the source with the same `seq` and a
  new id `<msg-id prefix>_<seq>`, adds a `synthetic` message `msg_fork_notice_<ses-id>`, then the
  new turn.

## 8. Markers and timestamps

- **Human-written [M]**: `type=user` is a typed prompt. Text that OpenCode adds is
  `type=synthetic`, with `metadata`: `{"notice":"restart"}` (§4), `{"source":"subagent",
  "childID","agent","state"}` and `{"source":"shell","shellID","jobID","state","exit",…}` (§9);
  the fork notice (§7).
- **End of turn [M]**: a `type=idle` message (`outcome` `succeeded`; `failed` when the model was
  not available) and the row's `time_idle` / `idle_outcome`. A `kill -9` writes neither.
- **Agent-started turns [M]**: a background result wakes an idle session: the row went busy
  again (`time_busy` newer than `time_idle`, `time_suspended` set, `doorbell` 1 for a moment), a
  `synthetic` message came, then an `assistant` message and a new `idle`. One `run` had 3 `idle`
  messages.
- **Steering**: not measured.
- **Reported model [M]**: `session_v2.model` and each `assistant` message's `model`
  (`{"id","providerID","variant"}`). A change of the model (`POST /api/session/{id}/model`,
  body `{"model":{"providerID","id","variant"?}}`) writes a `model-switched` message
  `{"time","model":{"id","providerID","variant"?},"previous"?}` and sets `session_v2.model`; the
  next `assistant` message names the new model with `"variant":"default"`. A model set at create
  (`run -m`) writes no `model-switched` message. The column stays NULL for a session on the
  configured default (measured 2026-12-25, hage #1093).
- **Timestamps [M]**: epoch milliseconds everywhere: `time_created` / `time_updated` per row,
  `assistant.data.time` `{created, firstToken, streamed, completed}`, tool `time`.
- **Turns [M]**: `seq` per message (fact 5).

## 9. Subagents, background jobs, skill uses, plan, schedules (concern 11)

Measured in one `run` that asked for a subagent, a background shell and a skill:

- **Subagent [M]**: tool `subagent` with input `{"agent":"general","description","prompt"}`; its
  result says "The subagent is working in the background (sessionID: <ses-id>)". The child is a
  `session_v2` row with `parent_id` = the parent, `agent` `general`, its own title. While it ran,
  `job` had a row `{notification_id: <msg-id>, id: <child ses-id>, session_id: <parent>,
  child_session_id: <child>, kind: "subagent", title, status: "running", recovery: {"kind":
  "subagent","parentSessionID","childSessionID","agent","description"}}`. The row was deleted at
  the end; the parent got a `synthetic` message `<background-result kind="subagent"
  sessionID="<child>" state="completed" description="…">…</background-result>`.
- **Background shell [M]**: `shell` with `background: true` returned "Command moved to the
  background (shell ID: sh_…). PID: <pid>. Output is streaming to: <the .out file>". `job` had
  `{id: "sh_…", kind: "shell", title: "<command>", status: "running", recovery: {"kind":"shell",
  "sessionID","shellID","command"}}` until the end, then the row was deleted and a `synthetic`
  `<background-result kind="shell" id="sh_…" state="completed" command="…">` with the output
  came, in the session that ran the shell (a child's shell result is in the child). So `job`
  lists only running jobs; finished ones are in the synthetic messages of the session that ran
  the shell, and the `.out` files.
- **More measured on 2.6.6 (2026-12-24, #1088, scripted model, parent, child, grandchild)**:
  - `job` columns: `notification_id` (primary key), `id`, `session_id`, `child_session_id`,
    `kind`, `title`, `status`, `output`, `error`, `recovery` (JSON text), `time_created`,
    `time_updated`; indexes on `session_id`, `child_session_id` and `id`. Every row polled had
    `status` `running`, and `output` and `error` null. A subagent's row goes when the child's own
    work ends, not when its background shell ends.
  - A subagent result comes each time the child goes idle, not once. While the child has work
    (a shell job or a grandchild) the text has `state="running"` and a "Background work still
    running:" list; the last has `state="completed"`. `metadata.state` is `completed` in every
    one, so the state is read from the text's `state` attribute.
  - The child is offered `subagent`; the grandchild is not.
  - The parent's own rows (session, message, part) stop while a child writes: about 9 s in the
    run, from the parent's `idle` to the child's first result. A session's `time_updated` stays
    at its turn start, so the newest write is a message or `time_idle`.
  - Not measured here: a second turn that follows a child up.
  - End shapes (v2.6.6, 2026-12-25, hage #1100; the `state` attribute of the result text):
    subagent `error` (model HTTP 400; body is the provider message), `cancelled` (body `Subagent
    cancelled`; by `session.interrupt` on the child or `experimental.job.cancel`); a 5xx or
    stream error is retried and sends no result. Shell `completed` with `metadata.signal`
    `SIGTERM` or `SIGKILL` and no `exit` key when the shell was killed from outside (body ends
    `Exit code: 143 (SIGTERM)`), `completed` with `exit` N, `cancelled` (body `Cancelled`; job
    cancel), `error` (body `Shell.NotFoundError`; `DELETE /api/shell/{id}`). The job row is
    deleted at every end. A server that stops leaves the child busy and its job row standing.
    hage reads `completed` `done`, `error` `failed`, `cancelled` `stopped`; a signal `stopped`; else
    `ended`. It does not read `idle_outcome`.
  - hage (#1100): a top-level session reads live while it or any descendant has a busy row and a
    server holds the store, so a working subagent and its jobs read `running` after the parent's
    own turn ended. A standing `job` row alone does not count (`kill -9` leaves job rows).
- **Skill uses [M]**: tool `skill`, input `{"id":"probe-skill"}`, result
  `<skill_content name="probe-skill">…Base directory for this skill: <folder>…`. The project
  skill was in `<cwd>/.agents/skills/probe-skill/SKILL.md`. A person's pick sent with
  `POST /api/session/{id}/prompt` and `skills:[{id, mention?}]` makes no separate row (the TUI's
  pick sends the same list, from its client code; the TUI was not driven): the `user` message
  holds `skills:[{id, name, text, mention?}]`. The experimental
  `POST /api/experimental/session/{id}/skill` (`{id, resume}`) writes a `skill` message
  `{time, skill, name, text}`. `opencode run "/probe-skill"` is plain text (measured
  2026-12-25, hage #1093). A `subagent` tool call whose prompt names `/probe-skill` writes the
  child's `user` message with the mention in `text` and no `skills` key, and no `skill` message
  (measured 2026-12-25, hage #1175).
- **Plan [M, first run]**: tool `todowrite`, input `{"todos":[{"content":"load skill","status":
  "in_progress"},{"content":"reply","status":"pending"}]}`, result "Todos updated: 0/2 completed,
  1 in progress, 1 pending…"; each call sends the full list. With `claude-agent/haiku` the model
  was not offered `todowrite` (a Code Mode search for it found nothing); the tool has a flag
  (`flags.todo.enabled`, [S] `core/src/tool/plugin/todo.ts`).
- **Schedules [M, v2.6.6, 2026-12-25, #1089]**: the TUI lists `/automation`. With a scripted OpenAI-compatible
  model and the default config (Code Mode on), the model is offered Code Mode `execute`, not
  `automation_*` tools; the cancel prompt needs `execute` (real-model ask-cancel: #1130 below); `tools.automation.create({name, trigger, action,
  expires?})` makes a row in `automation` with the creator's `session_id`, `trigger` JSON
  (`{"type":"at","at":<resolved time>}`, `{"type":"cron","cron"}`, `{"type":"every","every"}`),
  `action` JSON (`{"type":"prompt","prompt","to":{"session":<creator>}}` or `{"type":"shell",
  "command"}`), `status` `active`, `next_due_at`, `expires_at`. A prompt fire is a `synthetic`
  `session_message` `msg_<automation id>_<run>` in the target session, with
  `metadata.source` `automation`, and starts a model turn; the row gets `run_count`, `last_run_at`,
  `last_message_id`, `last_outcome` `fired`. An `at` row is `done` after its fire; a shell fire
  writes no message (`last_output` holds the output). `tools.automation.delete` returns
  `{removed: true}` and the row is gone (no tombstone; old fire messages stay). A private `serve`
  fired them with the creating `run` gone: any opencode on the store fires them (leader lease
  `automation:leader`, TTL 60 s [S] `core/src/automation.ts`). Status values `active|paused|done`.
  **[M, #1111]** `tools.automation.pause({id})` returns the row with `status` `paused`; the row
  keeps its `next_due_at` (not cleared). `tools.automation.delete({id})` on the paused row returns
  `{removed: true}` and the row is gone (a scripted pause and delete in a scratch
  store on 2.6.6, 2026-12-25). hage reads a paused row as `paused`, not ended, with no next fire, and offers to
  cancel it. A fire is a hage turn: the turn scan starts a `scheduled` turn at the `synthetic`
  message, whose `recordId` is the message id, and the fire's `hageTurnId` links to it.
  **[M, #1111, v2.6.6, 2026-12-25]** OpenCode sends hage no ACP update for a fire: the driven
  session's journal has nothing from the three fires of the walk, though the store has their
  `synthetic`, assistant and idle messages. hage tells the fire's `turn.started` and
  `turn.ended` from the store scan, with the stored id (the `hageTurnId`), up to one sweep (60 s)
  after the fire, because nothing else prompts a scan of an idle driven session. A fire in a
  session hage drives is told by the scan only for a `scheduled` turn of a store-backed agent;
  the driven prompts keep their own turns. A scan that otherwise tells nothing (a first read, or a driven turn's end scan, which read the fire in the walk) still tells a fire that started after the daemon did. The first driven prompt's turn id is the stored id
  too: the leading `model-switched` and `agent-switched` messages of a new session are no turn,
  so `next_turn_offset` gives the offset of the user message after them. The reader
  also gives `every`, `at`, `tz` (the trigger's, else the row's `tz` column), `periodSeconds`
  (`every` parsed) and `command`; an `every` or `cron` with a past `next_due_at` gets the next
  fire computed (`nextFireApprox`). A row whose `trigger` or `action` is not JSON is skipped, and
  a `synthetic` message that is not JSON hides no fire. Config `automations: false` is not read
  (hage does not read OpenCode's layered config): such a session still lists its rows as
  cancellable, and an ask then ends with the schedule still running (recorded decision).
  hage reads them in `extensions/opencode/schedules.py`.
  **[M, #1130, v2.6.6, 2026-12-25]** Ask-cancel with the `claude-agent` provider
  (`claude-agent/haiku`): OpenCode ran each `execute` call. The store's tool parts show the create
  in both hage modes, and `{removed: true}` (the delete) only in `default`, because in `auto` the
  model made no delete call. In both modes, the provider's `claude` transcript has the tool result
  "Permission to use mcp__opencode__execute has been denied because Claude Code is running in
  don't ask mode". The provider hard-codes `permissionMode: "dontAsk"` with `allowedTools:
  ["mcp__opencode__*"]` in its query options (strings of the 2.6.6 binary; the argv is in
  [opencode-acp](opencode-acp.md) §1 and §4). In `auto`, the model then refused the second
  `execute` (the cancel) as a workaround of a denial: 3 of 3 runs kept the row. In `default`, it
  made the call and removed the row 2 of 2. In `default`, hage turns on OpenCode's gate, so the two
  modes take different paths. Why the model acts differently is not measured. In `auto`, a cancel
  prompt that said such a call runs did not help (3 of 3 refused), and hage does not use it. hage
  reads the record, so such an ask ends "the turn ended and the schedule still runs". The `auto`
  runs came from a temporary `parametrize(["default", "auto"])` of
  `test_opencode_automation_is_made_listed_and_cancelled_by_a_real_model`, which is not in the
  tree.
  Upstream note (OpenCode, not hage; no report filed, #1141): a report to OpenCode could ask for a
  `claude-agent` permission mode that does not report a denial for a call OpenCode ran.
  **[M, #1141]** A fire shows in the conversation of a session hage drives. OpenCode sends no ACP
  update for a fire. So when the store scan tells the fire's turn end, the daemon reads that turn
  from the store. It writes the turn to the session's journal: a `turn_started` from `scheduled`
  with the fire's prompt and the stored turn's offset, the reply, and a `turn_ended`. The turn
  waits while a driven turn runs. Before a prompt or an agent message starts a turn, the daemon
  scans the store and writes the fires that ended before it. It waits up to 1 s for a scan that
  already runs. Thus the journal keeps the store's order (#1157). A fire that still runs at the
  prompt is the agent's own turn (#1163): measured on 2.6.6, OpenCode writes a prompt sent during a
  fire only when the fire's step ends, then runs it in the same loop (one `idle` for both), so the
  fire gets no reply. The daemon holds the prompt (`queued`, no steer), scans the store every
  0.25 s until the fire ends, journals the fire, and then starts the prompt's turn. Only a fire that
  started after the current agent process did holds a prompt. A turn end told twice is written once, and two fires are
  written in store order. A fire not yet written at a daemon stop or a session restart can be
  missing; a later queued fire can still be written after a restart (inferred from the code). Measured in the walk (v2.6.6, scripted model,
  2026-12-25): `hage watch --no-follow` has the `▶ (scheduled) AUTOFIRE ping` line and two turn
  ends (S3d). The page's Conversation tab shows a "Turn running (from scheduled)" card and the
  reply `ok` (screenshot `S3d.conversation.png`). The card was closed; its note holds the prompt
  in the code (`acp_proxy._turn_started`), not looked at.
  Not measured (inferred from the code in the review of #1111): a fire stored between a driven
  prompt's `journal_position` read and OpenCode's user message could give both turns one id, and
  be told twice; turns stored before #1111 keep their old provenance until a rescan; a journal
  reset could tell a moved scheduled turn again; a driven store-backed turn with no `started_at`
  is not told on the non-quiet scan path; a fire between the daemon start and the adoption of a
  foreign session is history, not news; an `every` row's next fire is computed from
  `next_due_at` and its period (`nextFireApprox`), not compared with OpenCode's own next run. An id with a backtick would end the cancel prompt's code
  span: OpenCode makes the ids (`aut_` and base62), so an id has no backtick (`json.dumps` does
  not escape one).

## 10. Title and branch

- **Title [M]**: §2. `opencode session list` shows "Untitled session" for a null title. `run
  --title <t>` sets one (from `run --help`; not run).
- **Branch [M]**: `session_v2` has no branch column; `project.vcs` is `git` for a git folder. The
  TUI status bar showed `…/w2:probe-branch`.

## 11. Resume, fork, ids, readiness

- **[M]** `run -s <existing id>` added a turn to that session. `run -c` continued the latest
  session of the cwd (in a folder with one session it picked that one; the TUI has `-c` too, from
  `--help`). `opencode -s <id>` opened the session in the TUI. `-s <new id starting
  ses>` creates a session with that id; `-s hage-not-a-ses-id` failed: `Expected a string starting
  with "ses"`.
- **[M]** `opencode session list` (in the cwd's project, top-level sessions, newest first):
  `<ses-id>\t<title>\t<local date, time>`. Also `session delete|export|import` (help).
- **[M]** `run --fork -s <id>` (§7). The TUI fork command was not used.
- **[M]** `--title`, `--archived`, `--worktree [name]`, `-f <file>`, `--thinking`, `--agent`,
  `-m provider/model#variant`, `--auto` are `run` flags (help). No trust dialog appeared in a new
  folder, git or not.
- **Ready [M]**: a new `--standalone` TUI in a new folder showed its prompt bar ("Ask anything…")
  after 10 s with no `session_v2` row for the folder; the row is made with the first prompt. An
  `acp` `session/new` made a row at once, with no turn.
- **Model catalog [M]**: `opencode models` (one `provider/model` per line); claude-agent ids
  `claude-agent/{haiku,sonnet,opus,fable,claude-opus-4-8,…}`.

## 12. Shell environment, platform, test homes

- **Shell env [M]** (in the shell tool, OpenCode started under `env -i`): `OPENCODE=1`,
  `OPENCODE_SESSION_ID=<ses-id>`, `OPENCODE_TERMINAL=1`, `AI_AGENT=opencode`, `AGENT=1`, `TERM=dumb`,
  `NO_COLOR=1`, `PAGER=cat`, `GIT_PAGER=cat`, `GIT_EDITOR=false`, `GIT_TERMINAL_PROMPT=0`,
  `DEBIAN_FRONTEND=noninteractive`, `PIP_NO_INPUT=1`, and every variable of `~/.zshenv` (fact 7).
  `OPENCODE_SESSION_ID` is the `session_env` value, as `CODEX_THREAD_ID`. The system prompt tells
  the model "The current session ID is available in the OPENCODE_SESSION_ID environment variable"
  (seen in the Claude transcript, §13). When OpenCode starts with the caller's environment, the
  shell inherits it too (`HAGE_SESSION_ID` passed through in a first try).
- **Shell [M]**: `/bin/zsh +o nomatch -c <command>`, a child of `opencode-pty daemon --runtime-dir
  $XDG_STATE_HOME/opencode/pty --name <uuid>`, itself a child of the server. `opencode-pty` is
  downloaded to `$XDG_CACHE_HOME/opencode/bin/opencode-pty/<v>/` on first use.
- **Linux (concern 10)**: not measured; no Linux machine was at hand. [S] the paths follow XDG.
- **Test homes (concerns 6, 19)** [M]: the four XDG variables moved the store, config,
  registration, cache and log; `opencode debug paths` confirms them. `tmp` stays
  `/private/tmp/opencode`. Sign-in: §3. Port: fact 8.

## 13. Claude Code as OpenCode's model provider (concerns 18, 43)

- **[M]** Per chat, the server starts `claude --output-format stream-json --verbose
  --input-format stream-json --thinking=adaptive --thinking-display=summarized --model=<m>
  --allowedTools=mcp__opencode__* --tools= --setting-sources= --strict-mcp-config
  --permission-mode=dontAsk --include-partial-messages --session-id=<uuid> --settings
  {"disableAllHooks":true}`; a title side call adds `--effort=low --no-session-persistence`.
  Its environment has `CLAUDE_CODE_ENTRYPOINT=opencode` [S] `claude-agent/claude/query-options.ts`.
- **[M]** The chat writes `~/.claude/projects/<slug of the cwd>/<uuid>.jsonl` (records with
  `entrypoint: "opencode"`, `userType: "external"`, `version: "2.1.311"`). Five such folders came
  from this research (one per scratch folder).
- **[M]** In that transcript a tool call's result is "Permission to use mcp__opencode__shell has
  been denied because Claude Code is running in don't ask mode…", while OpenCode ran the tool and
  stored the real output in its own part. The model then often said its tools were "denied"
  although they had run. The Claude transcript is therefore not a record of the tool results.
- **[M]** A hook from the user's Claude Code setup (a transcript upload hook) ran as a child of
  both `claude` processes, although the argv says `disableAllHooks` and `--setting-sources=`
  (`logs2/r2.tree7`). Where that hook is configured was not checked. Two layers differ here.
  OpenCode's own tool pipeline runs no Claude Code hook (#993, probe X2). The `claude-agent`
  provider's `claude` child runs the user's Claude Code hooks. So hage's claude hook can fire in
  an OpenCode session that uses this provider.
- **[M]** The store's `kv` table maps each OpenCode session to its Claude Code session: key
  `plugin:<hex>:sessions/<ses-id>` (`<hex>` as in §3), value `{"claudeSessionID": "<uuid>",
  "history": [{"hash", "claudeMessageID"}, …], "interrupted": false}`. The scratch store of this
  run had 12 such rows. hage's claude reader can use this map to find the Claude Code transcripts
  that OpenCode drove, and filter them out.
- **[M, observed, not logged]** Under the service a `claude` child stayed alive after its turn;
  under `run --standalone` the children ended with the server.

## Not measured

- Linux; the Herdr pane (#994); `opencode acp` details, permission asks and questions (#992);
  plugins, hooks and the skill folders (#993).
- Steering; automatic compaction; `edit` / `patch` records; `todowrite` with this run's model; an
  agent-, model- or location-switch message; a `skill` or `shell` message type; `!` shell mode;
  `event` triggers, `code` actions, `{subagent}` targets, and two opencode processes at once on one store (the leader choice); `--worktree`; the meaning of `time_viewed` and `doorbell` beyond one
  sight each.
- Two writers on one session at once (a TUI in the service and an `acp` on the same id).
- `OPENCODE_DB` and the channel rules (source only); the non-git `project_id` rule.
- A turn run by the desktop app's service (only its process and held file were seen; its store
  was not read).
- The official icon (concern 22).

## Side effects of this research

- Real turns (about 20 small prompts) ran in scratch folders `…/opencode-research/column/w/w1` to
  `w6` with scratch XDG homes `…/column/home` (first run) and `…/column/h2`. No Claude plan limit
  error came.
- The claude-agent provider wrote Claude Code transcripts under
  `~/.claude/projects/-Users-<user>-Data-hage-evidence-opencode-research-column-w-w{2..6}/`
  (12 entries). A Claude Code hook from the user's setup (a transcript upload hook) ran with these
  sessions.
- One `env` probe printed the shell environment, which held API tokens from `~/.zshenv`. The
  copies in the scratch store, its shell output files and the run log were redacted, and the store
  was vacuumed. The Claude transcripts did not contain them. They remain in the research agent's
  own conversation log.
- Processes this research started, all ended (checked by PID): scratch services 86521 (`service
  stop`), 32393 (`kill -9`, the liveness test), 39702 (`service stop`); private servers 95927 and
  25929 (`kill`), 23780 (`kill -9`, the liveness test); the first run's tmux server `occol`
  (58162, TUI 61023, server 61042, pty 61466; `kill-server`); TUIs in tmux `occol2`, `occol3` and
  `occol4` (TUI 89199, server 89220) (`kill-server`). Each `run` and `acp` ended by itself. One `opencode service start` tried port
  49374, found the user's service there and exited; the user's service (PID 22514) ran on.
- The user's `~/.local/share/opencode`, `~/.local/state/opencode` and `~/.config/opencode` were
  not read or written; the desktop service was seen only through `ps` and `lsof`.
