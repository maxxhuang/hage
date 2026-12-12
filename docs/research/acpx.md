# acpx as a shared ACP session owner

Question: acpx (github.com/openclaw/acpx) keeps one **queue owner** process per session. The owner
holds the one live ACP connection. Other CLI calls and apps send turns to it over local IPC, and
`sessions watch` shows the session without a turn. Is this the one-writer, many-views model that
hage needs ([ADR 0002](../adr/0002-drive-any-session-one-writer-at-a-time.md))? How can acpx
serve hage?

Researched and measured 2026-10-11. Builds on [[acp-two-writers]] (a second agent process on one
conversation damages the record) and the branch note `research/acp-terminal-clients` (ACP v1
has no attach; hage must be the fan-out).

Why now: "Open in Herdr" ran `claude --resume` beside hage's ACP process and branched the
transcript. We want many terminal views of a session that hage drives, with one writer.

Tags: **[R]** read in a primary source (URL + commit) · **[O]** observed in API metadata
(`gh api`, `gh release list`) · **[M]** measured by running it on this machine (outputs in the
scratch dir, not in the repo) · **[I]** inferred.

Source pin: `openclaw/acpx` at `43ebad5` (2026-10-11), cited as `acpx@43ebad5:<path>`, which is
`https://github.com/openclaw/acpx/blob/43ebad556858bb7bf8032cb16e59d9b907c18fae/<path>`.

Versions [M]: acpx 0.19.4 (npm, scratch prefix), node 24.7.0, claude-agent-acp 0.89.1 (model
`haiku` → `claude-haiku-5-5`), omp 17.4.0 (`omp acp`, model `openai-codex/gpt-5.6-luna`).

---

## Answer

- **The owner model is real and it works.** One detached owner per acpx record holds the ACP
  connection. A second prompt from another process queues behind the active turn. A watcher in a
  third terminal sees every turn, replayed and live [M].
- **The IPC is plain NDJSON on a Unix socket.** A 40-line Python client submitted a prompt to a
  live owner and got the stream back [M]. But the wire messages are internal TypeScript types, not
  a documented protocol, and they change with owner version gates [R].
- **Watching does not use the IPC.** `sessions watch` tails the on-disk journal
  `~/.acpx/sessions/<id>.stream.ndjson`. That format *is* documented (`acpx.session.journal.v1`)
  [R]. Watchers never take a lock and never answer anything.
- **Permissions are the blocker for hage.** In a shared session, each submitter gives a *static*
  policy. The owner is detached with no TTY, so nobody can answer an ask live. A TTY submitter got
  no `Allow?` question; the owner answered `reject` and the CLI exited 5 [M]. hage's browser asks
  have no place in this model.
- **acpx does not stop a second writer on the same provider session.** A second record on the same
  claude session got its own owner; two `claude-agent-acp` processes ran on one session [M]. It also
  cannot stop `claude --resume` in a terminal [I].
- **hage already has the view half.** `hage watch <session>` (`app/src/hage/cli.py:175`) calls
  `session.watch` (`app/src/hage/daemon.py:2534`): replay of the last 200 updates, then follow [R].

Recommendation: **option c** (keep hage as the owner and copy acpx's journal and watch design in
Python). Do not put acpx under hage. See [Answer for hage](#answer-for-hage).

---

## 1. Owner model

| Item | Fact | Tag |
|---|---|---|
| Session | JSON record `~/.acpx/sessions/<acpxRecordId>.json` + journal `<id>.stream.ndjson`. Scope key `(agentCommand, absoluteCwd, name)` | [R] `acpx@43ebad5:docs/sessions.md` "Scope key"; [M] |
| Who starts the owner | Every prompt calls `submitToRunningOwner()`; when none answers, it spawns `node cli.js __queue-owner` **detached**, `stdio: ["pipe","ignore","pipe"]`; startup options go in on stdin | [R] `src/session/execution/queue-owner-runtime.ts:605-630`, `src/session/execution/queue-owner-process.ts:217-219` |
| How it is found | Lease file `~/.acpx/queues/<sha256(recordId)[0:24]>.lock` (JSON: `pid`, `socketPath`, `ownerGeneration`, `heartbeatAt`, `processIdentity`, capability flags `sharedRuntime`, `sessionWatch`, `persistsControlState`) | [R] `src/session/queue/paths.ts`; [M] lease content |
| Socket | `/tmp/acpx-<sha256(home)[0:10]>/<key>.sock`, mode owner-only; Windows named pipe | [R] `paths.ts`; [M] `srwxr-xr-x` in a `drwx------` dir |
| Lease | Created with `writeFile(flag: "wx")` (exclusive create). Heartbeat; stale after 15 s; process identity = pid + start time, so pid reuse is detected | [R] `src/session/queue/lease-store.ts:43,177,478` |
| Framing | One JSON object per line, both ways | [R] `src/session/queue/ipc.ts:324`, `ipc-server.ts:664`, `socket-output.ts:166` |
| Requests | `submit_prompt`, `cancel_prompt` (optional `targetRequestId`), `set_mode`, `set_model`, `set_config_option`, `close_session`; each has `requestId`, optional `ownerGeneration` | [R] `src/session/queue/messages.ts:28-91` |
| Replies | `accepted`, `prompt_started`, `event` (raw ACP JSON-RPC message + direction), `permission_escalation`, `result`, `cancel_result`, `*_result`, `error` | [R] `messages.ts:93-180` |
| Auth on the socket | None besides file modes and the `ownerGeneration` check. "Local, same-user IPC; not an isolation boundary" | [R] `docs/shared-sessions.md` "Configuration" |
| Idle TTL | 300 s default; `--ttl 0` = never; watchers do not extend it | [R] `docs/sessions.md` "Queue ownership"; `docs/session-watch.md` |
| Crash recovery | Dead cached PID → respawn agent → `session/resume` (if advertised) else `session/load` → **CLI falls back to `session/new`**. Shared runtime uses `resumePolicy: "same-session-only"` and fails instead | [R] `docs/sessions.md` "Crash recovery"; `src/runtime/shared.ts:270` |
| Unknown outcome | Owner dies before `turn_result` → watch fails `WATCH_OUTCOME_UNKNOWN`; the next owner writes a failed result for that attempt. No auto retry | [R] `docs/session-watch.md` "Recovery" |

**Measured fallback [M].** `sessions new --name m1` created claude session `6440d941…` and closed
the connection. The first prompt sent `session/resume 6440d941…`, got `-32002 Resource not found`,
and then sent `session/new` → `04a3fab2…`. The record kept the new id with no warning in JSON
output. (claude-agent-acp writes no file for a session with no turn [I].) So the CLI path can
silently replace the conversation. The shared runtime path would fail instead [R].

**Is the IPC usable from Python? [M]+[R]** Yes, technically. `pyclient.py` (scratch) read the
lease, sent one `submit_prompt` line with `ownerGeneration` and `permissionMode: "deny-all"`, and
received `prompt_started`, `event` lines with `session/update` chunks, and `result`. But:

- The message types live in `src/session/queue/messages.ts`; no doc describes them as a contract
  [R]. `docs/CLI.md` documents only limits (request size, spool backlog).
- Owners advertise features in the lease and old owners are refused:
  `QUEUE_SHARED_RUNTIME_UNSUPPORTED`, `WATCH_OWNER_UNSUPPORTED`, and "Race-free persistence
  requires updated callers and an updated owner" [R] `docs/shared-sessions.md`.
- A non-TS client must copy lease reading, liveness (pid + start time + heartbeat), owner spawn
  (needs the acpx CLI anyway) and generation checks [I].

## 2. Views

**CLI exists** [R] `docs/session-watch.md`: `acpx <agent> sessions watch -s <name> [--cursor C]`,
`--format text|json|quiet`. `--agent '<cmd>' sessions watch -s <name>` also works [M].

| Item | Fact | Tag |
|---|---|---|
| Source | Reads the journal files. No lock, no writes, no agent start, no TTL refresh, does not answer permissions or cancel | [R] `src/session/watch.ts`; `docs/2026-02-27-acpx-session-model.md` "passive reader" |
| Event kinds | `turn_started {requestId}`, `message {requestId, message}` (raw ACP JSON-RPC, both directions), `turn_result {requestId, result: completed/cancelled/failed}` | [R] `docs/session-watch.md` "Event contract"; [M] |
| Cursor | Opaque, ordered, exclusive on resume; base64 of `[recordId, seq]` today [M], but docs say do not decode | [R]; [M] |
| Replay | No cursor → replay the retained window (5 × 64 MiB segments by default), then follow. A slow reader whose history rotated away gets cursor-expired | [R]; [M] watcher started at cursor 1 and printed all turns |
| ACP content | Whatever the agent sends: `agent_message_chunk`, `agent_thought_chunk`, `tool_call`, `tool_call_update` (with `diff` content), `plan`, `usage_update`, `available_commands_update`, `session_info_update`, and `session/request_permission` + its response | [R] journal = raw ACP; [M] seen: message chunks, tool calls with diff, usage, request_permission |
| Text rendering | Line mode, not a TUI. `[<requestId>] started cursor=…`, `[client] session/request_permission (running)`, `[tool] Write c2.txt (failed)` with `kind`, `input`, `files`, `output`, agent text, `[…] completed: end_turn`, `[…] cancelled: cancelled` | [M] `out/r2/watch.txt`, `out/r3/watch.txt` |
| JSON rendering | NDJSON of the three event kinds | [M] `out/r1/watch.json` |
| Not shown | The text renderer does not print the user's prompt text. The JSON stream has it in the outbound `session/prompt` params | [M] `grep "Count from"`: text 0, json 1 |

Each watcher is one process. Two watchers (text and JSON) ran at the same time on one session
with no effect on the owner [M].

## 3. Permissions with many clients

| Path | Who answers `session/request_permission` | Tag |
|---|---|---|
| Shared session (CLI prompt or `createSharedAcpRuntime`) | The owner, by the **submitting turn's static policy**: `permissionMode` (approve-all / approve-reads / deny-all), `permissionPolicy` (autoApprove / autoDeny / escalate / defaultAction), `nonInteractivePermissions` (deny / fail). These fields ride in each `submit_prompt` | [R] `messages.ts:28-45`; `docs/shared-sessions.md` "Configuration" |
| Escalate | Denied for the current turn; details go to the submitter as `permission_escalation` and in the response `_meta.acpx.permissionEscalation`, so an orchestrator can **resubmit** with a wider policy | [R] `docs/permissions.md` "Per-tool policy" |
| Interactive `Allow <tool>? (y/N)` | Only when stdin **and** stderr are a TTY in the process that holds the connection. The owner is detached, so a shared session never asks | [R] `src/permissions.ts:120`, `queue-owner-process.ts:218-219` |
| Per-turn callback `onPermissionRequest` | Only in the in-process `createAcpRuntime()`, which owns its own connection and does not publish the shared journal | [R] `docs/shared-sessions.md` "Configuration"; `docs/session-watch.md` |
| Watcher | Never answers | [R] |
| Agent "questions" sent as permission requests (Antigravity `interaction_` ids) | Cancelled; prompt fails `PERMISSION_PROMPT_UNAVAILABLE` | [R] `docs/permissions.md` "User questions" |

**Measured [M]** (claude mode set to `default` through the owner with `acpx set-mode default`,
because the user's claude settings start in `bypassPermissions`):

- C2: submitter run under `script` (it had a pty), default `--approve-reads`, "write c2.txt". No
  question appeared. Journal: `session/request_permission` (options allow-once,
  allow-with-updates, reject) → owner answered `{"optionId":"reject"}`. Tool failed "User refused
  permission". Exit 5. File not created.
- C3: same with `--format json`: same `reject`, exit 5.
- Watchers showed `[client] session/request_permission (running)` and the failed tool; they had no
  way to answer.

So a human cannot answer an ask from any terminal in a shared session. The only "human in the
loop" is: deny, then resubmit with a wider policy. That is a different product from hage, which
holds the ask open and routes it to the browser [I].

## 4. Agents

Built-in commands [R] `acpx@43ebad5:src/agent-registry.ts:10-130`:

| Name | Command | Note |
|---|---|---|
| claude | `npx -y @agentclientprotocol/claude-agent-acp@^0.81.2`; installed bin `claude-agent-acp` if in range | 0.x caret = `<0.82.0`, so the installed 0.89.1 is out of range [I]; `--agent claude-agent-acp` used it directly [M] |
| codex | `npx -y @agentclientprotocol/codex-acp@^1.1.5` / `codex-acp` | |
| pi | `npx pi-acp@^0.0.33` / `pi-acp`, needs `pi` | omp is not built in |
| gemini, cursor, copilot, devin, droid, fast-agent, fx, grok-build, iflow, junie, kilocode, kimi, kiro, mcode, mux, opencode, openclaw, pool, qoder, qwen, trae, zeroclaw | own ACP commands | |
| antigravity | `agy_acp_server.par` (macOS/Linux), `.exe` (Windows) | Google's **separate** ACP runtime (registry v1.3.0, f6c0f4e, 2026-10-02 [O]); separate download and sign-in; acpx says it "does not wrap `agy --print` or the CLI's streaming JSON interface" [R] `agents/Antigravity.md` |

- Any ACP command works with `--agent '<cmd>'` [R] `docs/sessions.md`. `--agent 'omp acp'`:
  `session/resume` on a fresh record worked, prompt answered `DONE-OMP` [M].
- agy (stream-json, no ACP): no route in acpx. The only ACP route is Google's `agy_acp_server`.
  Whether it can load conversations that the `agy` CLI created was not checked [I].
- Small defect [M]: with `--agent <cmd> sessions new`, the text output says `agent: codex`, but the
  record has the right `agent_command`. With `--agent`, `-s` must follow a subcommand
  (`prompt -s m1`), not the top level.

## 5. Prompts from other clients, steer, cancel

- **Echo**: the outbound `session/prompt` (with the full prompt text) is in the journal, under the
  submitting `requestId`. JSON watchers see it; the text renderer does not print it [M].
- **Queue** [M] run r2: A (a Bash `sleep 8` turn) submitted 22:10:02; B from another process at
  22:10:05; A ended 22:10:15; B ended 22:10:18. B ran after A, in one owner. Five more prompts
  from CLI and Python all went through owner pid 28547 with one `claude-agent-acp` child.
- **Steer**: shared runtimes reject `mode: "steer"`. ACP has no "add input to a running prompt";
  in-process steer only queues [R] `docs/prompting.md` "Steer turns". Open issue #836 asks for the
  adapters' `_session/steering` extension [O].
- **Cancel**: `acpx … cancel` sends ACP `session/cancel` for the session's active turn;
  `turn.cancel()` targets one request, and cancelling a queued request removes it without touching
  the active one [R] `docs/shared-sessions.md`. [M] run r3: cancel at 22:11:17 → submitter printed
  `[done] cancelled`, watcher `[…] cancelled: cancelled`, `cancel` printed `cancel requested`.
  With nothing active it prints `nothing to cancel` [M].

## 6. Two-writer safety

| Case | Stopped? | Tag |
|---|---|---|
| Two acpx processes, same scope `(agentCommand, cwd, name)` | Yes: one lease (`wx` create), one owner, others queue | [R]; [M] |
| Two acpx records, same provider session id (`sessions new --name m2 --resume-session 04a3fab2…` while m1's owner was alive) | **No.** Created m2, prompt `DONE-M2` ran; two leases (owners 28547 and 32750), two `claude-agent-acp` processes on `04a3fab2…` | [M] |
| Import of a record whose provider id is already used | Yes, refused | [R] `docs/sessions.md` "Export / import" |
| Same provider session, other scope (other cwd, other name, `--agent` spelling) | No: the lock key is the acpx record id, not the provider id | [R] `paths.ts`; [M] |
| `claude --resume <id>` / `omp` TUI / any non-acpx process on that session | No; acpx cannot see it | [I]; the result is the branch/clobber in [[acp-two-writers]] |
| acpx in-process runtime (`createAcpRuntime`) beside a shared owner | No; separate connection by design ("different ownership contract") | [R] `docs/shared-sessions.md` |

So acpx's guarantee is "one owner per acpx record". It is not "one writer per conversation". It
does not solve the Herdr bug; only the launcher can [I].

## 7. Fit options for hage

| Option | What it is | Cost | Risk |
|---|---|---|---|
| **a. acpx owns sessions; hage is a client** (Python IPC, or a Node sidecar on `acpx/runtime` `createSharedAcpRuntime`) | Each hage session = an acpx record; hage submits turns and reads the journal | High. Rewrite the adapters' connection layer; per-agent hooks and gates (`claude_hook`, `omp_gate`, `agy_*`) still need hage; agy has no path; a Node runtime in the install | **High.** No live permission answers (static policy only) → hage's browser asks are lost. Internal IPC tied to owner versions (pre-1.0, 40 "Breaking" sections in 49 releases). CLI path can fall back to `session/new`. claude adapter range pinned by acpx |
| **b. hage stays owner; acpx as a terminal client through `hage acp-proxy <session>`** (`--agent 'hage acp-proxy …'`) | acpx spawns the shim as its "agent"; its owner keeps a connection to hage | Low (the shim is needed for Nori/Toad anyway, see `research/acp-terminal-clients`) | Medium. acpx is then **one more submitter**, not a watcher. Its owner answers hage's forwarded asks by static policy (deny) unless the shim keeps asks in hage. `sessions watch` only sees traffic through acpx's own owner, and only while that owner is alive (TTL). Two queues (acpx's + hage's). Line output only; Nori/Toad give a better terminal |
| **c. Copy the owner/watch design in Python** | hage already is the one owner (daemon socket, `session.watch`, `hage watch`). Add: a durable per-session journal with opaque ordered cursors, `turn_started`/`turn_result` markers with a request id, resume from cursor after a daemon restart, a better text renderer, optional answer of asks from the terminal | Medium-low. Reuses `LiveSession.publish`/`subscribe` (`daemon.py:282-296`) and the `session.read` file cursor (`daemon.py:2323-2351`) | Low. No new runtime; agy included (hage normalizes stream-json to `session/update` already); asks stay in hage and can get a terminal answer path later |
| **d. Do not use acpx** | Keep hage as is | None | Leaves the Herdr bug and the 200-update in-memory replay limit as they are |

## 8. Maturity

- Activity [O]: 3328 stars, 13 open issues, MIT, created 2026-02-17, last push 2026-10-11.
  Releases v0.3.0 (2026-03-12) → v0.19.4 (2026-10-01 UTC): 11 releases from 0.14.0 (2026-09-06)
  to 0.19.3 (2026-09-25).
- Breaking changes [R] `CHANGELOG.md`: 40 `### Breaking` sections in 49 release headings. The
  latest are 0.16.0, 0.17.0 and 0.17.1; 0.18.0 to 0.19.4 have none. Shared runtime + watch
  arrived in 0.17.0 (2026-09-17) and changed the on-disk journal format (local records beside ACP
  messages). Shared controls arrived in 0.18.0. So the parts hage would depend on are 3-4 weeks
  old.
- Version gates [R]: `QUEUE_SHARED_RUNTIME_UNSUPPORTED`, `WATCH_OWNER_UNSUPPORTED`,
  `persistsControlState`; old owners must expire before new clients work.
- Tests [R] (counted in the clone): 211 `*.test.ts` files under `test/`; a `conformance/`
  directory and a mutation testing config (`stryker.conf.json`).
- Related issues [O]: open #854 (make `requestId` an idempotency key for retry), #857 (in-process
  runtime: expose raw ACP updates), #836 (mid-turn steering), #867 (named session lookup cost).
  Closed: #528 (passive watch), #526 (queue-backed sessions in runtime), #640 (controls failed on
  an idle owner), #825 (two flow runs shared one record when the agent reused a session id), #851
  (scope lock keyed on raw command; two ensures both created).

---

## Sources and method

- Source: `git clone https://github.com/openclaw/acpx` at `43ebad5`; docs read: `docs/sessions.md`,
  `docs/shared-sessions.md`, `docs/session-watch.md`, `docs/permissions.md`, `docs/prompting.md`,
  `docs/CLI.md`, `docs/2026-02-27-acpx-session-model.md`,
  `docs/2026-02-25-warm-session-owner-architecture.md`, `agents/Antigravity.md`, `CHANGELOG.md`.
  Code read: `src/session/queue/{paths,messages,ipc,ipc-server,ipc-transport,lease-store}.ts`,
  `src/session/watch.ts`, `src/session/execution/queue-owner-{runtime,process}.ts`,
  `src/agent-registry.ts`, `src/runtime/shared.ts`.
- Metadata [O]: `gh api repos/openclaw/acpx`, `gh release list`, `gh issue list`, registry entry
  `agentclientprotocol/registry/antigravity-acp/agent.json`.
- Runs [M]: acpx 0.19.4 in a scratch npm prefix, scratch cwd, env reduced to `HOME USER PATH LANG
  TERM`. Session m1 (`--agent claude-agent-acp`): r1 two watchers + prompts A/B; r2 tool turn +
  queued B + write in bypass mode; r3 `set-mode default`, asks from TTY and JSON submitters,
  cancel; a Python IPC submit; m2 on the same provider id; o1 with `--agent 'omp acp'`. All
  sessions closed with `sessions close`; watchers stopped by exact pid; no acpx or adapter process
  left. `~/.acpx` (absent before) and `/tmp/acpx-357e5c41de/` stay on disk with closed records.
- Not run: `createSharedAcpRuntime()` / `watchSession()` from Node (the CLI uses the same owner and
  journal [R]); codex and agy; a `claude --resume` TUI beside an acpx owner (the result is known
  from [[acp-two-writers]]).

---

## Answer for hage

**Recommended: option c.** Keep the hage daemon as the one owner. Copy acpx's journal and watch
design in Python. Do not run sessions under acpx.

What it buys:

- One writer stays a fact of the architecture: only the daemon holds the agent connection. Every
  terminal view is a reader. This fixes the Herdr bug class when "Open in Herdr" runs
  `hage watch <session>` (it exists today, `cli.py:175`) and never `claude --resume`.
- Asks stay in hage. The browser keeps answering them. A terminal answer path can come later as
  one more client of the same ask future (`daemon.py:277`), not as a static policy.
- All four agents, agy included, because hage already normalizes them to `session/update`.
- No Node runtime and no tie to a pre-1.0 internal IPC that changes each week.

What to copy from acpx (each is small):

1. A durable per-session journal (append-only NDJSON, segment anchor lines, rotation) beside the
   200-entry in-memory `recent` deque (`daemon.py:60, 274`).
2. Opaque ordered cursors, exclusive on resume, and an explicit "cursor expired" error.
3. `turn_started` / `turn_result` markers with the submitter's request id, plus an
   "unknown outcome" result when the daemon restarts mid-turn.
4. Passive readers: a watcher never takes a lock, never starts an agent, never answers.
5. Per-request cancel of a queued prompt, beside the session-wide cancel.

The gap:

- acpx gives a line renderer, not a full-screen TUI. A rich interactive terminal still needs the
  `hage acp-proxy` shim plus Nori CLI or Toad (see `research/acp-terminal-clients`).
- Nothing, in acpx or in hage, stops a user who types `claude --resume` or opens the omp TUI on a
  session that hage drives. hage can only refuse to launch one and warn when it sees one.
- acpx is still useful as a test client: `acpx --agent 'hage acp-proxy <id>'` would check the shim
  over plain ACP (option b as a test tool, not as a view).
