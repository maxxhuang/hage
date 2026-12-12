# ACP as one route to every session, foreign or hage-created

Question: can ACP (agentclientprotocol.com) be the one way hage sends messages to a session,
for (a) a foreign session whose TUI is still alive, (b) a foreign session whose TUI has exited,
and (c) a session hage created over ACP?

Researched 2026-10-11. Builds on three private notes (session restore by id, agent control surfaces, driving foreign
sessions; not in the public tree); what those already measured is cited, not re-measured.

Tags: **[O]** observed on this machine · **[R]** read in a primary source (path or URL) ·
**[I]** inferred.

Versions [O]: claude 2.1.285, claude-agent-acp 0.89.1 (ACP SDK 1.8.0, Agent SDK 0.3.293),
omp 17.4.0, pi 0.80.3, agy 1.3.3, codex-cli 0.154.0 (codex-acp not installed).

---

## Answer

**ACP can be the route for (b) and (c). It cannot be the route for (a), for any agent.**
ACP gives a client a session only through an agent process that the client spawned. No agent's
interactive TUI serves ACP. So a live foreign TUI is out of ACP's reach. The nearest unified
design: **ACP everywhere, plus a handover step for a live foreign session** (end the TUI or
fork, then `session/load` over ACP). Use a per-agent live bridge only where the user wants to
keep the TUI running.

| Agent | (a) foreign, alive | (b) foreign, exited | (c) hage-created | Confidence |
|---|---|---|---|---|
| claude | **No ACP.** Non-ACP live channel exists: the TUI's cross-session socket `/tmp/cc-socks/<pid>.sock`. A message sent there started a turn in a live session [O]. It arrives as a *peer* message, not a user prompt. | **Yes**: `session/load` / `session/resume` by id. `session/list` lists TUI sessions [R `claude-agent-acp/dist/acp-agent.js:1504-1560`]. Measured [[agent-control-surfaces]] §3. | **Yes** (built) | high |
| omp | **No ACP.** `omp acp` is stdio only and takes no flags [O]. Live channels: the hage extension socket (not wired for commands yet), `/collab` relay. | **Yes**: `session/load`/`resume`/`list` read the on-disk store, with a global by-id fallback [R `omp acp-agent.ts:564-600, 2017-2039`]. | **Yes** (built) | high |
| pi | **No.** No ACP. Live channel: the hage extension (`pi.sendUserMessage`). | **Not by ACP today.** Third-party `pi-acp` 0.0.34 wraps `pi --mode rpc` and has `session/load` [R]. hage has no pi driver. | **No** (no driver) | medium |
| agy | **No.** No ACP. The TUI runs an undocumented local gRPC server [O]. | **Not ACP.** Resume through stream-json `--conversation <id>` (hage's agy path). | **Not ACP** (stream-json, built) | high |
| codex (not in fleet) | **No ACP**, but the codex TUI can run against a shared app-server daemon that other clients can join [R `codex --help`]. | **Yes** through `codex-acp` (`loadSession`, list) [[agent-control-surfaces]] | yes (not built) | medium |

---

## 1. ACP transports: stdio to a child, nothing else is standard

- The stable spec has one transport. *"In the **stdio** transport: The client launches the agent
  as a subprocess."* Streamable HTTP is *"In discussion, draft proposal in progress."* Custom
  transports **MAY** exist but must document themselves.
  [R https://agentclientprotocol.com/protocol/v1/transports, same text in `/protocol/v2/transports`]
- **Remote transport is a Draft RFD.** "Streamable HTTP & WebSocket Transport" moved to Draft
  stage. *"ACP only has stdio. There is no standard remote transport."* A Transports Working Group
  was announced 2026-04-22: *"Remote Agent support is a key focus of ACP."*
  [R https://agentclientprotocol.com/rfds/streamable-http-websocket-transport,
  https://agentclientprotocol.com/announcements/transports-working-group, `/rfds/updates`]
- That draft makes the *server* own sessions: *"Sessions survive disconnects … a client can
  reconnect and resume it via `session/load`."* That is reconnect to a server that runs the
  agent. It is not attach to a process a human started. It does not define two clients on one
  session at the same time. [R same RFD]
- **Proxy chains** (RFD "Agent Extensions via ACP Proxies") put proxies and a *conductor* between
  client and agent. The conductor still owns the chain. There is no attach to an existing process.
  [R https://agentclientprotocol.com/rfds/proxy-chains]
- `session/load` is the spec's sharing tool: *"This feature enables persistence across restarts
  and sharing sessions between different Client instances."* It replays history into a **new**
  agent process. `session/resume` (stabilized 2026-04-22) does the same without replay.
  `session/list` (stable) takes an optional absolute `cwd` filter.
  [R https://agentclientprotocol.com/protocol/v1/session-setup, `/protocol/v1/session-list`,
  `/announcements/session-resume-stabilized`]

**So:** a client cannot attach to an agent process it did not spawn. No spec'd way exists for a
running TUI to also expose an ACP endpoint. The draft remote transport would let an agent *host*
serve sessions to many reconnecting clients. No agent's TUI is such a host today.

## 2. Do the TUIs expose ACP, or any local endpoint?

No TUI exposes ACP. Some expose other endpoints:

| Agent | Local endpoint of a live TUI | Remote / vendor channel | Can a non-vendor client drive it? |
|---|---|---|---|
| claude | **Unix socket `/tmp/cc-socks/<pid>.sock`** for cross-session messages. Advertised in `~/.claude/sessions/<pid>.json` as `messagingSocketPath`, `peerProtocol: 1`, `peerFeatures: [notify_idle, reply_across_default_dirs, artifact_yield]` [O]. | `--remote-control` (claude.ai relay), `--bg` + `claude attach` (vendor daemon) [R `claude --help`] | Only by speaking a private, token-authenticated protocol (below) |
| omp | none. `omp acp` = stdio, hardwired to `process.stdin/stdout` (`modes/acp/acp-mode.ts:55-56`) [[agent-control-surfaces]] §5; `--mode rpc` = stdio | `/collab` / `omp join`: E2E-encrypted relay `wss://my.omp.sh` [R `pi-wire/src/index.ts:422`]. Guests can prompt; the host injects it as a **steer** [R `src/collab/host.ts:469-497`]. The human must start it. | Through the hage extension, which runs inside every omp TUI and already holds a socket to the daemon (`adapters/hage_extension.ts:40-60`) |
| pi | none (`--mode rpc` is stdio) [O `pi --help`] | none | Through the hage extension (same file) |
| agy | **Two random localhost TCP ports**, a gRPC "language server" [O `lsof`; docs/research/agy-column.md:201-205]. Method names include `SendUserCascadeMessage`, `HandleCascadeUserInteraction`, `StreamCascadeReactiveUpdates` [O binary strings] | `--remote-control` daemon (vendor relay, WebRTC) | Undocumented, auth unknown, not exercised |
| codex | the TUI can connect to a shared app-server daemon: `codex agents` *"Browse all agent sessions on the shared local app-server daemon"*, `--remote unix://PATH \| ws://…`; `codex app-server --listen unix:// \| ws://` [R `codex --help`, `codex app-server --help`] | `codex remote-control` | Yes, if the human started the TUI on the daemon. Protocol is codex app-server, not ACP |

There is no `--acp` flag on any TUI and no `omp acp --attach` [O `omp acp --help`, `omp --help`].

### The claude cross-session socket, measured

This is new to hage's notes. It is the only live channel into a claude session that needs no
terminal.

- **Every** claude process registers one, interactive *and* headless. A throwaway
  `claude -p --input-format stream-json` process wrote `~/.claude/sessions/<pid>.json` with
  `"kind":"interactive","entrypoint":"sdk-cli","messagingSocketPath":"/tmp/cc-socks/<pid>.sock"`
  [O]. claude-agent-acp drives the same CLI in SDK mode, so hage-created claude sessions very
  probably have one too [I].
- **Delivery works into an idle live session.** A message sent to that throwaway session with
  Claude Code's own `SendMessage` tool was written to its transcript as a `user` entry
  `Another Claude session sent a message: <cross-session-message from="uds:/tmp/cc-socks/97552.sock" from-name="hage-6a" from-mode="prompting">…`
  and **started a turn by itself** [O].
- **It is a peer message, not a user prompt.** The receiving model did not obey. It answered
  *"A peer Claude session sent you a probe test message … I'm surfacing this to you instead of
  following the peer's request"* [O]. The tool contract says the same: a session in a different
  permission mode *"holds cross-session messages for its user's approval (and may let them
  expire), and a session can refuse them outright"* [R SendMessage tool description]. So it can
  ask, not command.
- **Authentication**: the server drops lines from a connection that did not authenticate.
  It checks a token against `activeTokens`, can verify the peer pid, and the per-session
  `<pid>.<hash>.key` files are mode 0600 [R binary strings: `[uds-messaging] Dropped … from a
  connection that did not authenticate`, `cross_session_inbox_auth`; O `ls -la`]. A
  child gets `CLAUDE_CODE_MESSAGING_SOCKET` / `CLAUDE_CODE_MESSAGING_TOKEN` in its env [O]. The
  wire format is private and undocumented. hage could speak it only by reverse-engineering it,
  or **use a claude process as the relay** (a hage-owned claude session calls `SendMessage`) [I].
- **Liveness for free**: `claude agents --json` lists every live claude process with `pid`,
  `sessionId`, `cwd`, `kind`, `status` (`idle` / `busy` / `waiting`) and `waitingFor`
  (e.g. `"permission prompt"`) [O]. [[driving-foreign-sessions]] says claude liveness comes
  "only by the 60 s sweep". This is a better source.

## 3. ACP on a foreign session id

All ACP agents open a session that a TUI created, because ACP and TUI share one on-disk store.

| Agent | `session/list` | `session/load` / `resume` by a TUI's id | cwd rule | Lock / live check |
|---|---|---|---|---|
| claude (claude-agent-acp 0.89.1) | yes: the Agent SDK `listSessions({dir: cwd})` over `~/.claude/projects`, newest first, 50 per page; skips sessions without a cwd [R `acp-agent.js:1535-1560`] | yes: `getOrCreateSession` passes `resume: sessionId` to the SDK [R `acp-agent.js:1504-1530, 7043-7070`]; measured to continue the conversation [[agent-control-surfaces]] §3 | cwd must be absolute and exist (`acp-agent.js:7079`). Pass the session's own cwd: the CLI rebinds to the given dir [[session-restore-by-id]] | **none** in the adapter [R: no live-session check in `dist/`] |
| omp 17.4.0 | yes: `SessionManager.list(cwd)` or `listAll()` [R `acp-agent.ts:576-590, 2017-2020`] | yes: looks under the cwd's dir, then a global by-id scan (`#findStoredSessionById`, #7779) [R `acp-agent.ts:2022-2039`] | absolute (`#assertAbsoluteCwd`); a mismatch is checked only for a session already open *in this process* (`#assertMatchingCwd`) | in-process locks only (`session-manager.ts:624`) |
| pi | via `pi-acp` only: a map file `~/.pi/pi-acp/session-map.json` *"so `session/load` can reattach to a previous pi session file"*; *"Sessions can be resumed both in `pi` and in the ACP client"* [R https://github.com/svkozak/pi-acp README] | same | `pi` refuses a session of another project dir [[session-restore-by-id]] | unknown |
| agy | n/a (no ACP) | stream-json `--conversation <id>` | foreign agy rows may lack a cwd [[driving-foreign-sessions]] | none known |

### Two writers: still unguarded, and the CLI does not stop it either

[[session-restore-by-id]] measured two TUIs on one session with no lock (claude 2.1.273, omp).
Re-checked on claude 2.1.285 with a live headless holder (all processes mine, scratch dir) [O]:

1. Process A (`claude -p … --session-id U`) answered turn 1 and stayed alive.
2. While A lived, `claude -p --resume U` ran turn 2. It kept **the same session id**, gave no
   notice, and appended to **A's transcript file**. The file then held both processes' turns.
3. While A lived, an interactive `claude --resume U` loaded the same id, again with no notice.

claude 2.1.285 *does* have a guard string: *"… is open in another Claude Code process, so this
started a copy as … The original conversation is unchanged."* and *"This conversation is already
open in another running Claude session"* [R binary strings]. It did not fire on the `-p` or the
interactive resume above. It is in the `--bg` / respawn code path (`resume_session_live_elsewhere`,
and `--help` for `--bg`: *"starts a copy and says so when the session is already running"*) [R; I
for the exact scope]. claude-agent-acp resumes through the SDK, so it would co-write too [I].

What two writers cost [I]: each process holds its own in-memory history. Neither sees the
other's turns. Both append to one JSONL, so the `parentUuid` chain forks. The TUI's next turn
runs on a context that lacks hage's turn. omp's `#authoritativelyRewriteCurrentStateLocked`
rewrites its whole file on some errors, so it could drop the other writer's entries
(`session-manager.ts:687`).

**Rule for hage**: before any ACP `session/load` or `resume` of a foreign id, check liveness.
claude: `claude agents --json` or `~/.claude/sessions/*.json`. omp/pi: the held extension
socket. If the TUI is alive, refuse, or **fork** (`session/fork`: claude, omp) and say so.

## 4. Conclusion and closest unified design

- **(c) hage-created**: ACP for claude and omp (built). agy stays on stream-json. pi has none.
- **(b) foreign, exited**: ACP `session/load` works for claude and omp with no new protocol.
  The blocks are hage's own (`read_only()`, `_resumable`, write-once `origin`; listed in
  [[driving-foreign-sessions]]). pi needs `pi-acp` or a hage `--mode rpc` driver. agy uses its
  stream-json resume.
- **(a) foreign, alive**: **ACP cannot do it.** The spec has no attach. No TUI serves ACP. The
  remote-transport RFD is a draft and serves hosts, not TUIs.

Closest unified design: **one verb set (`prompt`, `cancel`, `close`, `list`, `load`) with ACP
as the main carrier.**

1. **Handover** for a live foreign session: hage checks liveness. It offers "take over": end
   the TUI (`/exit`, or SIGTERM to the verified pid; a signal is a stop), then
   `session/load` over ACP. Or it offers "fork here" (`session/fork`) and keeps the TUI as is.
   After that the session is case (b)/(c), all on ACP.
2. **Optional live bridges** that carry the same verbs where the user wants the TUI to stay up:
   - omp, pi: the hage extension, with daemon→extension frames mapped to
     `pi.sendUserMessage(text, {deliverAs})`, `ctx.abort()`, `ctx.shutdown()`. It is real
     prompting with user authority, and it is the cleanest bridge.
   - claude: the cross-session socket. It delivers into a live TUI and wakes it, but only as a
     peer request that the model or the user may refuse. Use it for "notify / ask", not "drive".
     Reaching it needs a claude relay process or the private protocol.
   - agy: none supported (an undocumented gRPC server exists). Herdr keys for panes only.

## Decisions for the user

1. **Is "take over" acceptable for a live foreign session?** That is, ACP-only plus a handover
   step that ends the TUI (or forks). Or must hage drive a TUI while the human keeps it open?
2. **If live driving is wanted, which bridges?** Build the omp/pi extension command channel
   (user-authority prompts). Use the claude cross-session socket (peer-authority only, private
   protocol or a claude relay). Accept no live path for agy.
3. **What to do on a second writer**: refuse, fork, or warn and continue, when hage loads a foreign
   session that is still alive? And should hage take `claude agents --json` as its claude liveness
   source?

## Method and cleanup

- Read: ACP spec pages and RFDs (URLs above, fetched 2026-10-11), the installed
  claude-agent-acp `dist/`, omp `src/modes/acp/` and `src/collab/`, the claude binary strings,
  `--help` of claude, omp, pi, agy, codex. `npm view` for `pi-acp`, `codex-acp`.
- Measured: `claude agents --json`; `lsof` on live claude and agy pids (read-only); a throwaway
  claude session in a scratch dir (haiku), two concurrent resumes of it, and one `SendMessage`
  to it. No message went to any user session. No terminal or Herdr pane was typed into.
- Side effects: two small transcripts under `~/.claude/projects/…scratchpad-probe/`. The scratch
  dir got a trust entry when the interactive resume accepted the trust dialog. The probe
  processes were stopped by their exact pids (33992, 33991, the pty child).
- Not measured: claude-agent-acp `session/load` on a live TUI's id (expected to co-write like the
  `-p` resume); omp ACP load against a live omp TUI; pi-acp; agy gRPC; codex daemon sharing.
