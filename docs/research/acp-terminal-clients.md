# Terminal clients for ACP, and a terminal view of a hage session

Question: are there terminal (TUI/CLI) client components for the Agent Client Protocol that show an
ACP agent's session (messages, thoughts, tool calls, plans, permission requests, diffs, terminal
output) and let a human prompt, cancel, answer permissions, pick mode/model and load a session?
Can one of them be a **second view** of a session that hage's daemon owns (one writer, many views,
[ADR 0002](../adr/0002-drive-any-session-one-writer-at-a-time.md))?

Researched 2026-10-11. Builds on [[acp-foreign-sessions]] (ACP v1 is stdio to a child; no attach)
and [[acp-two-writers]] (a second agent process on one conversation damages the record).

Tags: **[O]** observed by a command on this machine (`gh api`, `git clone` + `grep`) · **[R]** read in
a primary source (repo file, spec page, PR) · **[I]** inferred. Stars and dates are `gh api` values of
2026-10-11 [O].

---

## Answer

- **Many ACP terminal clients exist. All good ones spawn an arbitrary command over stdio.** So the
  simple route works with no client change: a shim command `hage acp-proxy <session>` that speaks
  ACP-agent on stdio and talks to the daemon's Unix socket (the daemon already speaks ndjson
  JSON-RPC there, `app/src/hage/daemon.py:1-3, 416`). Toad, Nori CLI, acpx, CodeCompanion,
  avante, agentic.nvim and agent-shell can all run it.
- **ACP v1 has no attach.** A second client on a live session is not in the spec. The only
  proposal, RFD PR #533 "Multi-Client Session Attach", is open and still since 2026-05-20. ACP v2
  (Draft) is shaped for many clients but defines no attach method. So **hage must be the fan-out**:
  it answers `session/load` from its own record and never forwards it to the real agent.
- **Prior art exists.** `hydra-acp` (MIT, TS) is the same design as the hage idea: a daemon owns
  the agents, serves ACP over WebSocket to many clients, ships a stdio shim for editors, and
  races permission requests (first answer wins). `acp-multiplex` (Go) and `acp-mux` (Rust) do a
  smaller version.
- **No reusable ACP render widget** exists for Ink, ratatui, bubbletea or Textual [O: GitHub
  search, no hits]. Rendering code lives inside apps (Toad: AGPL; Nori, Martty: permissive but
  app-bound).

---

## 1. Standalone terminal clients

The official list (https://agentclientprotocol.com/get-started/clients, "CLI and TUI") names
acpx, Hash, Hydra, Martty, Nori CLI, pool, Raven, Toad, Intelligent Terminal [R].

| Client | Lang / license | Activity [O] | Renders | Interaction | Transport | Library? | Fit for hage |
|---|---|---|---|---|---|---|---|
| **Toad** github.com/batrachianai/toad | Python, Textual / **AGPL-3.0** | 3470★; last push 2026-05-26, v0.6.20 | message, thought, user chunks; tool_call + update; plan; commands; mode; usage; permission; side-by-side diffs; hosts `terminal/*` | prompt, cancel, permission, set_mode, session/load (Ctrl+R). No set_model, config option, list | stdio spawn; `toad acp "<cmd>"` takes any command | no | Best-looking full-screen view. Shim works. Quiet 4.5 months; no model/config UI. |
| **Nori CLI** github.com/tilework-tech/nori-cli | Rust, ratatui (Codex CLI fork), ACP crate 0.15.1 / Apache-2.0 | 190★; da0093e 2026-10-02, nori-v0.29.0 | full Codex-style TUI: chunks, tools, diffs, usage, session_info | prompt, cancel, permission, config options, load, list, resume, fork, close | stdio; `[[agents]] command/args` in `~/.nori/cli/config.toml` | no | Strong: widest session method set of the TUIs. Shim works. |
| **acpx** github.com/openclaw/acpx | TS, `@agentclientprotocol/sdk` / MIT | 3328★; 43ebad5 2026-10-11, v0.19.4 | line text or NDJSON: thinking, tools, text, diffs, usage | new, load, list, resume, prompt, cancel, set_mode, set_config_option, set_model, permission (policy or TTY ask), fs, terminal | stdio; `--agent '<cmd>'` | **yes** (`acpx/runtime`) | Not full-screen. Best coverage; good for scripts and as a library. |
| **hydra-acp** github.com/smagnuso/hydra-acp | TS, own ACP code / MIT | 36★; 03791e2 2026-10-10, npm `@hydra-acp/cli` 0.1.203 | full transcript, tool cards, plan, reasoning, sidebar | prompt, cancel, permission (many clients, first wins), list, attach/detach, fork | **daemon** serves ACP on WS `ws://127.0.0.1:55514/acp` (bearer token) + REST `/v1/*`; `hydra-acp acp` = stdio→WS shim | protocol in `PROTOCOL.md` | **Reference design for hage.** Its TUI uses hydra's REST and `_meta` extensions, so not a generic client [I]. |
| **Martty** github.com/openma-ai/Martty | Rust, ratatui, ACP crate 2.0 / MIT | 79★; 4f85c69 2026-10-03, v0.3.1 | replies, reasoning, tools, subagents, plan, tokens | prompt, steer, queue, cancel, /model, permission mode, /new, /resume | spawns `DSH_TUI_AGENT="<cmd>"` | plugins | Shim works. Docs mostly Chinese, DeepSeek-Harness first. |
| **pool** github.com/poolsideai/pool | binary / **proprietary** EULA | 437★; v1.0.16, 2026-08-18 | full TUI | prompt, steer, permission modes, config, list, load | `--agent-server <cmd>` **and remote ACP over streamable HTTP/WebSocket** (`agent_servers.<n>.url`) | no | Only finished TUI that takes a URL. Closed source. |
| **acp-tui** github.com/lsaether/acp-tui | Python / MIT | 1★; 7c6e10b 2026-06-10 | raw JSON-RPC frames | new, prompt, cancel, permission | **WebSocket only** (`--url ws://…/acp`) | no | Debug view for a hage WS endpoint. |
| Hash github.com/tfcace/hash | Go / MIT | 33★; 2026-10-10 | agent questions, permission asks in a shell | prompt, allow/deny | stdio | no | Shell add-on, not a session view. |
| Intelligent Terminal github.com/microsoft/intelligent-terminal | C++ / MIT | 2047★; v0.2.2572 | agent pane | prompt, model, config, permission | stdio | no | Windows only. |
| Raven github.com/EverMind-AI/Raven | Python / Apache-2.0 | 5376★ | orchestrator | — | stdio | — | Not a session viewer. |

Checked, not ACP session viewers [R]: Goose (uses ACP agents as model providers), fast-agent and
VT Code (agent side), Qwen Code (`qwen serve` owns the ACP child but serves its own HTTP API),
OpenCode, Mistral Vibe, Kiro CLI (agents), Crush and Chabeau (no ACP client).

## 2. Libraries and SDKs (client side)

| Library | License / release [O] | Client API [R] | Transports [R] |
|---|---|---|---|
| TS `@agentclientprotocol/sdk` github.com/agentclientprotocol/typescript-sdk | Apache-2.0 / v1.8.0, 2026-10-09 | `ClientSideConnection`: initialize, new, load, list, resume, close, delete, fork (unstable), set mode, set config option | `ndJsonStream` on any Web stream (Unix socket via Node adapters), WebSocket (`src/examples/ws-client.ts`), HTTP/SSE |
| Rust `agent-client-protocol` github.com/agentclientprotocol/rust-sdk | Apache-2.0 / v3.3.0, 2026-10-09 | `Client.builder().connect_with(transport, …)` | `Stdio`, `Lines`, `ByteStreams` (any AsyncRead/Write, so `UnixStream`); `agent-client-protocol-http` client + server (HTTP/SSE, WS) |
| Python `agent-client-protocol` github.com/agentclientprotocol/python-sdk | Apache-2.0 / 1.0.0rc2, 2026-09-21 | `connect_to_agent`, `spawn_agent_process` | asyncio streams (so `open_unix_connection`), `acp.http` streamable HTTP. No WS client |
| Go `coder/acp-go-sdk` | Apache-2.0 / v0.13.5, 2026-06-02 | `NewClientSideConnection(client, w, r)` | any io pair (so `net.Conn`) |
| Kotlin, Java (official) | Apache-2.0 / v0.33.0, v0.80.0 (2026-10) | client + agent | stdio, WebSocket, streamable HTTP |
| `use-acp` github.com/marimo-team/use-acp | Apache-2.0 / v0.2.6, 2026-01-12 | React hooks | WS only. Browser-first |
| `acp-components` github.com/zvzuola/acp-components | MIT / 1708c20, 2026-08-05 | React workbench + framework-free `@acp-components/core` store | stdio, HTTP, WS. Core store could feed a terminal renderer [I] |

hage is Python. The Python SDK's agent side over asyncio streams is the natural base for
`hage acp-proxy` or a socket endpoint [I].

## 3. Editors with terminal UIs

All four main plugins spawn any argv over stdio, so the shim works with no plugin change [R].

| Client | Lang / license | Activity [O] | Renders [R] | Sessions [R] | Transport [R] | Fit |
|---|---|---|---|---|---|---|
| **agentic.nvim** github.com/carlos-algms/agentic.nvim | Lua / MIT | 642★; 5ee5110 2026-10-10 | message, thought, tools + updates, plan, usage, session_info, mode/config, permission with diff preview. No terminal | load, list (`restore_session`), model and mode switch, cancel | stdio only (tcp/ws alias errors) | Very good: closest to a session viewer. |
| **avante.nvim** github.com/avante-corp/avante.nvim | Lua / Apache-2.0 | 18181★; 4f49656 2026-10-06, v0.4.0 | message, thought, tools, plan (as TODO), commands, mode/config, permission, diffs. No terminal | load (with replay), resume, close, list; set_mode, set_model, config | stdio; `tcp`/`websocket` are stubs: `error(... not implemented yet)` (`libs/acp_client.lua` ~L617) | Good: fullest method set in nvim. |
| **CodeCompanion.nvim** github.com/olimorris/codecompanion.nvim | Lua / Apache-2.0 | 6893★; 3dd1ef7 2026-10-02, v19.27.0 | chunks, tools + diffs, permission with diff preview. **Plan only logged; no terminal** (`doc/agent-client-protocol.md`) | load, list (`/resume` needs both caps), config options, cancel | stdio, any `commands` | Good, but no plan view. |
| **agent-shell** + **acp.el** github.com/xenodium/agent-shell | Emacs Lisp / GPL-3.0 | 1939★ / 173★; ee760a0, 5b3abb2 2026-10-10 | message, thought, user_message_chunk, tools, plan, commands, mode, session_info, config, usage, permission, diffs | load, resume, fork, list; cancel, mode, model, config; queued prompts; steering ext. **Experimental `session/push`**: agent-pushed turn ended by `session_push_end` (`agent-shell-experimental.el:27-141`) [O grep] | `make-process` stdio | Very good, richest session handling; `session/push` fits "show a turn typed in another view". Needs Emacs (`-nw` is fine). |
| hermes.nvim github.com/Ruddickmg/hermes.nvim | Rust + Lua / Apache-2.0 | 6★; v0.15.0 2026-10-11 | no UI, events and hooks only | — | **stdio, TCP, Unix socket, HTTP** | Only nvim layer that can dial a socket; UI must be built. |

Helix: PR #16312 (ACP assist panel) closed unmerged 2026-09-25 [O]; discussion #14347. Kakoune,
Vim: nothing found [O `gh search`]. GUI reference only: Zed (reference client), JetBrains AI
Assistant.

No terminal client advertises the `terminal` client capability except Toad and acpx. So a hage
endpoint must not rely on `terminal/*`; it should send command output as tool-call content [R+I].

## 4. Second view on a live session

### What the spec allows

- **v1 has no multi-client rule.** `session/load` replays the conversation as `session/update`,
  then responds; it enables *"sharing sessions between different Client instances"*, which means
  one after another [R https://agentclientprotocol.com/protocol/v1/session-setup]. stdio has one
  peer per agent process, so a second client cannot reach it [I].
- **claude-agent-acp** accepts `session/load` for a live id on the **same** connection and
  re-reads the transcript from disk (`src/acp-agent.ts` `loadSession`, 4e1fc1e8) [R]. Forwarding a
  view's load would mix that replay into the other views' live stream [I].
- **`session/request_permission`** is a normal request with one responder. Nothing covers two
  clients [R]. `$/cancel_request` (Completed, v1) lets the agent side cancel a pending request;
  the receiver MUST answer `-32800` or a result
  [R https://agentclientprotocol.com/protocol/v1/cancellation].
- **`user_message_chunk`** exists in v1 for replay; v1 does not require a live echo of prompts.
  v2 makes it a MUST, keyed by `messageId` (`docs/rfds/v2/prompt.mdx`: *"Only the submitting
  client has the request/response association. Other clients identify the message by
  `messageId`."*) [R, spec repo 7725341d].
- **End of turn** reaches only the prompting client in v1. Other views need a signal: v2
  `state_update idle`, the #533 `turn_complete`, or `_meta`. Issue #554 asks for it (open) [R].

### RFDs and proposals

| Item | Stage | Effect on multi-view [R] |
|---|---|---|
| PR #533 Multi-Client Session Attach | **open, not merged**, updated 2026-05-20 [O] | `session/attach`/`detach`; permission broadcast, first answer wins, then `permission_resolved {toolCallId, chosenOptionId, resolvedBy}` to others; re-send open asks on attach; `prompt_received`, `turn_complete`. All views equal (observer role dropped) |
| Streamable HTTP & WebSocket transport | Active (draft) | One `/acp` endpoint; a session belongs to one connection (unknown `Acp-Session-Id` → 404); reconnect = `session/load` with replay. No two live connections per session |
| Proxy chains / conductor (`sacp` → `agent-client-protocol-conductor`) | Draft | Straight chain behind one client. No fan-out |
| ACP v2 (prompt lifecycle, permission-requests, session-resume-replay) | Draft since 2026-07-20 | Built for "multiple clients observing one session" (`docs/protocol/v2/migration.mdx:357`), but no attach call; `session/load` replaced by `session/resume {replayFrom}` |
| Others open: #986 `session/status`, #1261 `session/inject`, issue #554 turn-complete | open | — |

### Multiplexers that exist

| Project | Lang / license | Activity [O] | What it does [R] |
|---|---|---|---|
| **hydra-acp** github.com/smagnuso/hydra-acp | TS / MIT | 36★; 2026-10-10 | Daemon; WS `/acp`; implements #533 attach/detach; treats plain `session/load` as attach with full replay plus open-permission replay (`src/daemon/acp-ws.ts` ~L2410); prompt queue; `user_message_chunk` echo; first answer wins + `permission_resolved`. Its stdio shim turns `permission_resolved` into a reply to the client (`src/shim/proxy.ts`). Does not send `$/cancel_request` |
| **acp-multiplex** github.com/ElleNajt/acp-multiplex | Go / **no license** | 10★; 2026-03-02 | stdio primary + Unix-socket secondaries; id rewrite; notification cache and replay on connect; `user_message_chunk` for secondaries' prompts; every client controls |
| **acp-mux** github.com/lsaether/acp-mux | Rust / MIT | 4★; 2026-06-15 | *"multiple clients attach to one agent session in real time"* over WS |
| happy github.com/slopus/happy | TS / MIT | 24086★ | Multi-device, but views use its own encrypted relay; ACP only toward agents |
| agent-client-protocol-http (rust-sdk) | Rust / Apache-2.0 | v3.3.0 | HTTP/WS server; one agent component per connection. No fan-out |

### What hage needs as an ACP-agent fan-out [I, from #533, hydra-acp, acp-multiplex]

1. **Attach = load.** On a view's `session/load` or `session/resume` of a live session, stream
   hage's own record as `session/update` (with stable `messageId`s), then respond. Never forward
   it to the real agent.
2. **Mirror prompts.** When view A prompts, send every other view `user_message_chunk`. Serialise
   prompts per session (one writer: hage).
3. **End of turn** to views that did not prompt: `_meta` or the #533 `turn_complete`; plain v1
   clients cannot see it.
4. **Permission.** Send the agent's ask to every view with its own request id. The first answer
   goes to the agent. Then send `$/cancel_request` to the others so a plain v1 client closes its
   dialog, drop what they return, and send `tool_call_update`. Re-send an open ask to a view that
   attaches later. If all views cancel or leave, answer `cancelled`. This matches hage's existing
   "decided elsewhere" model (`answeredBy`, [[permission-decided-elsewhere]]).
5. **Cancel**: pass one `session/cancel` to the agent; rewrite JSON-RPC ids per view both ways.
6. **agy** speaks stream-json, not ACP. The fan-out must translate hage's agy events into ACP
   `session/update` for agy sessions [I].

## Answer for hage

1. **`hage acp-proxy <session>` (stdio shim) + daemon fan-out.** Lowest cost, widest reach: Toad,
   Nori CLI, acpx, agentic.nvim, avante, CodeCompanion and agent-shell all run it unchanged. Follow
   hydra-acp's shape (attach as load, prompt echo, first-answer-wins permission plus
   `$/cancel_request`).
2. **Default terminal view: Nori CLI or Toad.** Nori has the widest session methods and an
   Apache-2.0 license; Toad renders best but is AGPL and quiet since May. For editor users:
   agentic.nvim or agent-shell.
3. **Later, a WS/Unix ACP endpoint** on the daemon, for pool, acp-tui, web components, and
   SDK-built clients. Design it near #533 so it can follow the spec if #533 or v2 lands.

**Gap.** No standard attach in ACP v1; no stock client shows turns another view started or closes a
permission dialog on `permission_resolved` (only `$/cancel_request` works, and only where the client
handles it, which is not measured here). No reusable terminal render widget. hage must own the
fan-out logic itself.

## Method

- Read: agentclientprotocol.com spec v1/v2 pages and RFDs; spec repo cloned at 7725341d; PR #533
  and its comments; repo READMEs and sources named above (tarballs and clones in the scratchpad,
  searched with `grep`). Repo metadata, last commit and release by `gh api` [O]. Re-checked by
  hand: PR #533 state, hydra-acp, acp-multiplex, acp-mux, Toad, acpx metadata, agent-shell
  `session/push` lines.
- Not run: no client was installed or started; no client's handling of `$/cancel_request` on a
  permission dialog was measured. GitHub code search hit its rate limit late in the client sweep.
