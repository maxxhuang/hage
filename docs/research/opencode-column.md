# opencode: its column in the support matrix

> Research for ticket [#991](https://github.com/maxxhuang/hage/issues/991), part of map
> [#990](https://github.com/maxxhuang/hage/issues/990). Measured on this machine (macOS, arm64) on
> 2026-12-21 against `opencode v2.6.6` (`~/.opencode/bin/opencode`, the official installer). It
> covers the Discovery and reading rows and the Terminal and web rows of Part 2 of
> [`adding-a-coding-agent.md`](../agents/adding-a-coding-agent.md), and the non-ACP Control rows
> (sign-in, resume, fork, shell env). `opencode acp` (#992) and OpenCode's plugins, hooks and
> skills (#993) have their own tickets.

Each fact has a tag:

- **[M]** measured here on 2026-12-21 with `opencode v2.6.6` (the command or the table is given).
  All real turns ran in scratch folders, with a scratch `XDG_CONFIG_HOME`, `XDG_DATA_HOME`,
  `XDG_STATE_HOME` and `XDG_CACHE_HOME`, and `--standalone`, `acp` or a private `serve`. No run
  joined or replaced the user's shared service.
- **[S]** read from the v2.6.6 source tree (tag v2.6.6), read 2026-12-21. Paths are under
  `packages/`.
- **[D]** read from the opencode.ai docs.

Placeholders: `~` is the home folder, `<ses-id>` is a session id (`ses_…`), `<msg-id>` a message id
(`msg_…`), `<uuid>` a Claude Code session uuid, `$XDG_DATA_HOME` defaults to `~/.local/share`,
`$XDG_STATE_HOME` to `~/.local/state`, `$XDG_CONFIG_HOME` to `~/.config`.

## Facts that change the plan

(filled below as the facts are measured)

## Summary

(filled at the end)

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

- `id`: `ses_` + 12 hex + 14 base62 (`ses_d6bbe28a5ffeK91we55fS2HfyL`). The hex part falls as
  time goes on (`ses_d6bc19…` was made before `ses_d6bbe2…`, then `ses_d6bb91…`), so the newest
  session sorts first.
- `directory`: the absolute cwd of the session. `slug`: two random words (`mighty-tiger`).
- `version`: the opencode version that made the session (`2.6.6`).
- `model`: JSON `{"id":"haiku","providerID":"claude-agent"}`.
- `title`: `null` at first. A model side call sets it about 10 s into the first turn ("Shell env
  grep with sleep", "Running sleep"). A short `run` that ended before the side call returned kept
  `title` null.
- `project_id`: for a git folder, the hash of the repository's root commit (`git rev-list
  --max-parents=0 HEAD` gave the same 40 hex); for a folder that is not in git, another 40-hex
  value (not the SHA-1 of the path). `project.worktree` is the folder, `project.vcs` is `git` or
  null.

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
  23). The `event` table had no rows for these sessions.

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
  `kv` table (key `plugin:<hex of "opencode.provider.claude-agent">:models`), and
  `claude-agent/{haiku,sonnet,opus,fable,…}` work from then on.
- **[M]** Without a connected provider, the default model is a free `opencode/…` model (the first
  run used `opencode/deepseek-v4.1-flash-free`); it failed with `provider.free-limit` "Free usage
  limit reached…" after a few turns.
- **[M]** `auth list` also listed an `environment` credential for a provider whose API key was in
  the process environment. A scratch XDG home does not hide such credentials.
- **[M]** Each claude-agent assistant message records the Claude plan's use in
  `native.rateLimit` (`status: "allowed_warning"`, `seven_day.utilization: 0.64` here). No quota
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
- **[M]** Under the service, a `claude` child stays after its turn ends (one was still there 20 s
  after the idle message). hage's process scan sees it as a `claude` process (§5).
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
  `opencode acp` ran included.
