# Other ACP clients that can be a view through `hage acp-proxy`

Question: apart from Toad and Nori CLI, which ACP clients (terminal TUIs, line-mode CLIs, editor
plugins, desktop and web apps) can start `hage acp-proxy <session>` as their agent command over
stdio, and so become a **view** of a session that hage drives? What does each one use from ACP,
and what stops it from being a view?

Researched 2026-10-13. Extends [[acp-terminal-clients]] (branch `research/acp-terminal-clients`,
9a6130e). That doc already covers Toad, Nori CLI, acpx, hydra-acp, Martty, pool, acp-tui, Hash,
Intelligent Terminal, Raven, agentic.nvim, avante.nvim, CodeCompanion.nvim, agent-shell and
hermes.nvim. This doc does not repeat them.

Tags: **[O]** observed by a command on this machine (`gh api`, clone + `grep`) · **[R]** read in a
primary source (repo file, docs page, VSIX bundle, PR) · **[I]** inferred. Stars, dates and
licences are `gh api` values of 2026-10-13 [O]. Source paths are relative to each repo. No client
was installed or run.

Candidate list: the official client list,
`docs/get-started/clients.mdx` in `agentclientprotocol/agent-client-protocol`
(https://agentclientprotocol.com/get-started/clients) [R], plus a GitHub search for new terminal
clients [O].

---

## Answer

- **Many more clients can run `hage acp-proxy`.** About 15 editor clients and 11 desktop/web
  clients accept an arbitrary command, args and (mostly) env over stdio. One new terminal client,
  **devin-tui**, also does.
- **`$/cancel_request` is now handled by some clients, not by Toad.** Full handling (the
  permission prompt closes): **Zed**, **Qt Creator**, **ACP Patchbay**, **Athas** [R]. Toad main
  (dd4f90e, 2026-05-26, v0.6.20) has no `cancel_request` code [O grep]. Discussion #312 (opened
  2026-10-12) has no reply and no linked PR [O].
- **PR #533 (Multi-Client Session Attach) is still open**, not draft, not merged; last activity
  2026-05-20 (head 98e098b7, the hydra-acp comment). No other attach PR exists [O `gh pr list`].
- **Three rules for the proxy come out of this survey** (details in §5):
  1. Send only the base `sessionUpdate` kinds. TS-SDK clients drop unknown kinds; Qt Creator drops
     the whole notification.
  2. Expose model and mode as **config options** (`session/set_config_option`). Zed and Qt Creator
     never send `session/set_model`.
  3. Answer `session/list` and `session/load` (and `session/resume`). Most clients have one fixed
     command per agent entry, so the user must pick the hage session inside the client.
- **URL-only clients** (marimo, Agmente, acp-tui, Ferngeist option 2) can reach the proxy today
  through `stdio-to-ws` (marimo-team, Apache-2.0), with no change to hage [R].

---

## 1. Terminal clients (new since the first survey)

| Client | Lang / licence | Activity [O] | Launch | Methods [R] | `$/cancel_request` | Fit |
|---|---|---|---|---|---|---|
| **devin-tui** github.com/fenner888/devin-tui | TS / MIT | 18★; v0.3.0 2026-10-10 | `--agent "<cmd>"` takes any command; `-r <id>` loads a session, `-c` loads the newest from `session/list` (README:50-56) | new, list, load, set_mode, set_config_option, cancel, permission (`src/acp/`) | No | **Good.** Small but active; the `-r`/`-c` flags fit "open a hage session". |
| **mjolnir** (`mj`) github.com/BrokkAi/mjolnir | Rust / GPL-3.0 | 92★; v2.42.2 2026-10-12 | TUI drives 6 fixed harness kinds | — | — | Not a view. Its `mj acp` is an ACP *agent* front for its daemon (prior art for `hage acp-proxy`), but it supports only initialize, new, prompt, cancel and cannot attach to old sessions (`docs/src/content/docs/acp-agent.md`). |
| cyril github.com/dwalleck/cyril | Rust / MIT | 5★; 2026-10-09 | Kiro CLI only today (README) | load/resume via `/chat` | — | Not yet. |

## 2. Editors and IDEs

All rows except Athas take a custom command over stdio [R].

| Client | Lang / licence | Activity [O] | Where the command goes [R] | Session methods [R] | `$/cancel_request` [R] | Unknown kind [R] | Blockers |
|---|---|---|---|---|---|---|---|
| **Zed** github.com/zed-industries/zed | Rust / GPL+AGPL | 91.6k★; v1.23.2 2026-10-07 | `agent_servers.<n> {type:"custom", command, args, env}` in settings.json (`docs/src/ai/external-agents.md:163-171`) | new, load, list, resume, close, delete, set_mode, set_config_option, cancel, authenticate, permission. No set_model (`crates/agent_servers/src/acp.rs`) | **Yes**: permission uses `responder.cancellation()` (`acp.rs:5344,7419`) [O grep] | ignored, `_ => {}` (`crates/acp_thread/src/acp_thread.rs:4466`) [O] | GUI only. None for the protocol. |
| **JetBrains AI Assistant** | closed | IDE 2026.2+ | `~/.jetbrains/acp.json` `agent_servers.<n> {command,args,env}` (jetbrains.com/help/ai-assistant/acp.html) | not documented | ? | ? | Closed source; no WSL. |
| **Qt Creator ACP Client** (`src/plugins/acpclient`) | C++ / GPL-3.0 | in v20.0.0+; v21.0.0-beta1 | "Custom agent": executable, arguments, environment (doc.qt.io creator-how-to-use-acp-client) | new, load, list, resume, close, delete, set_mode, set_config_option, cancel, authenticate, permission. No set_model | **Yes**, both ways; replies Request_cancelled (`acpclientobject.cpp:124,253-262`) | **whole notification dropped** with a warning (`libs/acp/acp.cpp:4271`) | Strictest parser seen. |
| **ACP Patchbay** github.com/solutionsunity/acp-patchbay (VS Code) | TS / Apache-2.0 | 10★, 181 installs; v0.86.0 2026-10-10 | Settings › Agents: any command line (`README.md:76-77`, `src/orchestrator/pool.ts:402-407`) | new, load, list, resume, fork, close, set_mode, set_config_option, set_model, cancel, permission | **Yes**: SDK ^1.8.0; permission handler reads `ctx.signal` (`pool.ts:97-105,495-501`) [O grep] | generic stream (`sessions-store.ts:2293`) after SDK zod filter | Few users. |
| **ACP Client** github.com/formulahendry/vscode-acp (VS Code) | TS / MIT | 394★, 35k installs; v0.2.0 2026-05-16 | `acp.agents {command,args,env}`; starts through a login shell (`src/core/AgentManager.ts:86-107`) | new, load, list, resume, set_mode, set_config_option, `unstable_setSessionModel`, cancel, permission | No (SDK ^0.21.1) | ignored | Quiet since May; stale prompts. |
| ACP Pro (duclvz.acp-pro, VS Code / Open VSX) | closed | 1.1k installs; 0.3.8 2026-10-01 | `acpPro.agents [{name,command,args,env}]` (VSIX `package.json`) | new, load, list, resume, fork, close, delete, set_mode, set_model, set_config_option, cancel, permission (bundle strings) | not found | ? | Closed; paid remote sharing. |
| Multicoder (VS Code) | closed | 5.1k installs; 0.9.13 2026-08-01 | `~/.multicoder/settings.json` `agentServers` | load, list, resume, fork | in SDK ^1.3.0; UI use unknown | ? | Closed; own local server between editor and agent. |
| Exo github.com/skavans/Exo (VS Code) | TS / GPL-3.0 | 2★, 40 installs; v0.6.22 2026-09-21 | `~/.config/exo/config.yml` `agents: [{type: stdio, command, args}]` | new, load, list, resume, set_mode, set_config_option, permission | in SDK ^1.1.0 | SDK drop | Every new session gets its own git worktree. |
| Poolside Assistant (VS Code) | closed | 1.6k installs; 1.6.0 2026-10-02 | `poolside.agentServers` or `~/.config/poolside/assistant.json` | new, load, list, resume, set_mode, set_config_option, cancel, permission | not found | ? | Closed. The Visual Studio build is Windows only. |
| Sublime ACP github.com/debjan/sublime-acp | Python / MIT | 6★; push 2026-10-08, no release | `ACP.sublime-settings` `commands: [{title,cmd,args}]` | new, load, list, resume, fork, close, set_config_option, cancel, permission; set_mode only through a raw-request palette | No | ignored (`modules/rpc.py:265-279`) | Own idle daemon. |
| Pulsar github.com/hovancik/pulsar-acp-agent | TS / BSD-2 | 2★; v0.4.0 2026-08-14 | `config.cson` `agents.<id>.command` | new, load, list, set_config_option, cancel, permission | SDK gets it; handler ignores it (`agent-session.ts:729`) | ignored | Very small. |
| **Obsidian Agent Client** github.com/RAIT-09/obsidian-agent-client | TS / Apache-2.0 | 2.4k★; 0.13.0 2026-09-14 | Settings → Custom Agents: path, args, env (`docs/agent-setup/custom-agents.md`) | new, load, list, resume, set_mode, set_config_option, cancel, permission | No (SDK ^0.28.1) | ignored (`src/acp/acp-handler.ts:76`) | Desktop only. |
| Obsidian Agent Console / Obsidian Harness (forks of the above) | TS / Apache-2.0 | 18★ / 6★ | same | same (+ set_model in Console) | Console: SDK gets it, handler ignores it; Harness: no | ignored | Small forks. |
| Anycode github.com/anycode-ade/anycode | Rust + React / Apache-2.0 | 55★; v0.1.1 2026-10-09 | UI "Add agent": command, args (`AcpSettings.tsx:155-162`) | new, load, resume, list, set_config_option, cancel, permission | SDK 2.2 parses it; handler ignores it (`anycode-backend/src/acp.rs:1046`) | `_ => return` | Web IDE; the local backend spawns the agent, so stdio is fine. |
| Athas github.com/athasdev/athas | Rust+TS / AGPL-3.0 | 3.1k★; v0.16.3 2026-10-12 | **No custom command**: ACP Registry or extension manifests only (`crates/ai/src/acp/types.rs:282-296`) | new, load, list, resume, close, set_mode, set_config_option, cancel, permission | **Yes** (`bridge_init.rs:157-165`) | ? | Needs a registry entry or extension, or a fake binary on PATH. |

## 3. Desktop and web apps

| Client | Stack / OS / licence | Activity [O] | Custom stdio command [R] | new/load/list/resume/mode/cfg/model/cancel [R] | Unknown kind [R] | Blockers as a view [R] |
|---|---|---|---|---|---|---|
| **Gold Band** github.com/diodeme/Gold-Band | Tauri 2, Rust, React; Win/mac/Linux; AGPL-3.0 | 145★; v0.19.0 2026-10-12 | UI "Custom Agent": cmd, args, env (`src/config/mod.rs:480-489`) | Y/Y/Y/Y/Y/Y/N/Y | kept as `rawDiagnostic` (`src/acp/events.rs:3814-3828`) | Needs `loadSession` for history. Renders `user_message_chunk` and plan. |
| **AgentX** (agent-studio) github.com/sxhxliang/agent-studio | Rust, GPUI; Win/mac/Linux; **no licence file** | 512★; v0.3.1 2026-02-11, push 2026-06-04 | `~/.agentx/config.json` `agent_servers.{command,args,env}` (`crates/agentx-types/src/config.rs:39`) | Y/Y/Y/Y/Y/Y/N/Y | logged and ignored (`crates/agentx-acp-ui/src/message_stream.rs:456`) | No licence; quiet since June. |
| **ACP UI** github.com/formulahendry/acp-ui | Tauri 2, Vue; Win/mac/Linux (+ web/mobile over WS); MIT | 498★; v0.1.16 2026-05-25 | `agents.json` `{command,args,env}` or Settings (`src-tauri/src/config.rs:301-318`) | Y/Y/N/N/Y/N/Y/Y | logged, no zod (`src/stores/session.ts:137-253`) | No `session/list`; 60 s request timeout (`src/lib/acp-bridge.ts:293`) can expire a long permission wait [I]. |
| Panda github.com/lukaisluka/Panda | React + Tauri 2; mac/Win; Apache-2.0 | 2★; v0.2.0 2026-09-09 | cmd + split args, no env (`src/profiles.ts:23`) | Y/Y/Y/Y/Y/Y/N/Y | kept as `unsupported`; removes the SDK zod router on purpose (`src/acp/wire.ts:102-140`) | No Linux; tiny user base. |
| DeepChat github.com/ThinkInAIXYZ/deepchat | Electron, Vue; Win/mac/Linux; Apache-2.0 | 6.4k★; v1.1.3 2026-10-09 | Settings → ACP Agents, manual `{command,args,env}` | Y/Y/Y/Y/Y/Y/Y/Y | warn; SDK drops first | **Ignores `plan` and live `user_message_chunk`** (`acpContentMapper.ts:113-139`). |
| AionUi github.com/iOfficeAI/AionUi | Electron + `aioncore`; Win/mac/Linux; Apache-2.0 | 33.5k★; v2.2.2 2026-09-09 | Settings → Local Agents `{command,args,env}` | protocol code is in `aioncore`, not in this repo | ? | Protocol layer not readable here. |
| Harnss github.com/OpenSource03/harnss | Electron; Win/mac/Linux; MIT | 384★; v0.21.5 2026-03-19 | `agents.json` `{binary,args,env}` | Y/Y/N/N/N/Y/Y/Y | ignored | **Hides load replay** (`acp-sessions.ts:413`). |
| mitto github.com/inercia/mitto | Go + web UI; mac/Linux; no licence | 34★; v0.3.0 2026-03-11 | `~/.mittorc` `acp: {command}` | Y/Y/N/Y/Y/Y/Y/Y | ignored | **Discards load replay**, keeps its own `events.jsonl`. Sends `$/cancel_request` (Go SDK). |
| AcpAgent Client github.com/ClickPM/AcpAgentClient | Flutter + Rust; **Windows only**; GPL-3.0 | 8★; v1.5.2 2026-10-11 | Zed-shape `agent_servers` in `settings.json` | Y/Y/Y/Y/Y/Y/N/Y | dropped with notice | Windows only. |
| Jockey, Vibex, tlbx, Clover, ACP Inspector, Codeg | various | — | custom command yes (Codeg only through npx/uvx/archive) | partial | — | Jockey makes its own sessions; Vibex and tlbx **drop updates outside their own turn**; Clover reads `plan_update` not `plan`; ACP Inspector is a protocol debugger (useful for proxy tests, not a view). |

**Fixed agent list (no custom command):** Threadlines, Capsule, VibeAround, ngent, gemini-cli-desktop
[R]. Closed-source: Bellows says any ACP agent is "one command away" (docs 404); Braide accepts a
custom registry URL; Superlite and Outmake show no custom-agent docs [R sites].

## 4. Notebooks, mobile and bridges

| Item | Licence / activity [O] | Launch [R] | Fit |
|---|---|---|---|
| marimo github.com/marimo-team/marimo | Apache-2.0; 23k★; 0.25.1 2026-10-01 | 5 fixed agent ids on fixed WS ports; user runs `npx stdio-to-ws "<cmd>" --port N` (`frontend/src/components/chat/acp/state.ts:240-305`) | `MAX_SESSIONS = 1`; works only as "Claude on port 3017" hack. |
| agent-client-kernel, duckdb-acp | BSD-3 / MIT | env var / `SET acp_agent` | Always new session, auto-approve. Not views. |
| **Ferngeist** + gateway github.com/arafatamim/ferngeist-acp-gateway | MIT app / **AGPL-3.0** gateway; v1.0.0 2026-10-11 | `POST /v1/agents/custom {command,args}` (`docs/api.md:162-200`) | Android view: new, list, load, resume, set_mode, set_config_option, cancel, permission. Avoids `$/cancel_request` on purpose (`SessionGateway.kt:295`). |
| Runmote github.com/Raza-learner/Runmote | MIT; v1.0.2 2026-09-11 | `ACP_AGENT_COMMANDS` env JSON (`src/daemon/config.py:153`) | Android; list/load/resume. Env replaces auto-detect. |
| reemoat github.com/rends-east/reemoat | AGPL-3.0; v0.13.0 2026-10-04 | plugin `harness {command,args}` (`docs/PLUGINS.md:564-632`) | Sends `$/cancel_request` (`src/session.ts:1916`); needs a model pairing; probes harnesses. |
| Agmente github.com/rebornix/Agmente | MIT; 547★; no release | wss URL only, via `@rebornix/stdio-to-ws` | iOS view through a bridge. |
| mobvibe, AgentDeck, Shellular | — | registry or fixed list | Cannot start hage without a fake binary. |
| **stdio-to-ws** github.com/marimo-team/stdio-to-ws | Apache-2.0; v0.2.0 | one process per WS connection (`src/stdio-to-ws.ts:36,97,133`) | Bridge for URL-only clients; fine because hage keeps the state [I]. |
| acp_rpc_bridge, aptove/bridge, acpkit `acpremote`, stdiobus | Apache-2.0 | HTTP/SSE `/acp`; TLS WS with pairing; Python API only; raw NDJSON on TCP/Unix | Other transport bridges; pass `$/cancel_request` through [I]. |

## 5. What this means for `hage acp-proxy`

1. **Base update kinds only.** The TS SDK checks `session/update` against a closed zod union, logs
   and drops an unknown kind (1.8 `dist/jsonrpc.js:788`); SDK 0.21 and 0.28 do not know `notice`
   or `subagent_update` [R]. Qt Creator drops the whole notification. Send only `*_chunk`,
   `tool_call`, `tool_call_update`, `plan`, `available_commands_update`, `current_mode_update`,
   `config_option_update`, `session_info_update`, `usage_update`. Put hage extras in `_meta`.
2. **Config options for model and mode.** Most clients send `session/set_config_option`; only a
   few send `session/set_model`. Also answer `session/set_mode` (Toad, Nori, many plugins).
3. **List + load, not only `<session>`.** Most clients store one fixed command per agent entry.
   Advertise `loadSession` and `sessionCapabilities.list`, and answer `session/list` with hage's
   sessions, so one entry `hage acp-proxy` (no argument) can open any session. Keep
   `<session>` for Toad-style launchers. Some clients use `session/resume`; answer it the same way.
4. **Stale permission prompts.** Only Zed, Qt Creator, Patchbay, Athas close a prompt on
   `$/cancel_request`. Toad, vscode-acp, Obsidian Agent Client, Sublime and most others keep it
   open. So the proxy should drop a late answer from such a view, and show the result as a
   `tool_call_update` (status and content) so the user sees that the ask is decided.
5. **Prompts from another view.** DeepChat, mitto, Capsule, Clover, tlbx do not show live
   `user_message_chunk`; Vibex, tlbx, ngent drop updates outside a turn they started. These cannot
   show turns that hage or another view drives.
6. **Long permission waits.** ACP UI times out requests after 60 s [R]. Other clients may too [I].
7. **Empty `authMethods`** is safe for the clients checked (vscode-acp, Pulsar, Obsidian, Anycode
   call `authenticate` only when methods exist or after `auth_required`) [R].

## 6. Re-checks

| Item | State on 2026-10-13 [O] |
|---|---|
| ACP RFD PR #533 "Multi-Client Session Attach" | **OPEN**, not draft, not merged, no labels. Head 98e098b7. Last activity 2026-05-20 (smagnuso's hydra-acp implementation notes). 10 comments. No other PR with "attach" in the title. |
| Toad `$/cancel_request` (discussion #312) | **Not handled.** Discussion opened 2026-10-12, 0 comments, no answer, no PR that mentions cancel. Toad main dd4f90e = v0.6.20 (2026-05-26); `grep cancel_request` in `src/` finds nothing. The repro in #312: Toad answers `-32601 Method not found` and the prompt stays open. |

## Method

- Read: the official client list source (`docs/get-started/clients.mdx`); repo READMEs, docs and
  source in shallow clones; VSIX bundles for closed VS Code extensions; vendor docs for
  JetBrains, Qt Creator, Bellows, Braide. Metadata with `gh api`. Three parallel read-only
  agents did the sweep (editors, desktop/web, notebooks/mobile/bridges/new TUIs); the Toad and
  #533 checks and spot-checks of Zed (`acp.rs`, `acp_thread.rs`) and Patchbay (`pool.ts`) were
  done by hand [O].
- Not done: no client was installed or run. Closed-source clients are rated from docs and bundle
  strings only. Unity plugins were skipped.

---

## Recommendation: test next as views (ranked)

1. **Zed** — custom `agent_servers` command, load/list/resume, config options, and full
   `$/cancel_request` handling. It is the reference client with the most users, and the best
   place to prove the "decided elsewhere" permission path that Toad cannot show.
2. **devin-tui** — a second terminal view next to Toad and Nori. Any command; `-r <id>` and `-c`
   use `session/load` and `session/list`, so it tests the "one entry, pick a session" path (§5.3).
   MIT and active.
3. **ACP Patchbay** (VS Code) — current TS SDK 1.8, the widest method set (incl. fork, set_model),
   and its permission handler honours `$/cancel_request`. It covers VS Code users and the TS-SDK
   zod filter in one test.
4. **Qt Creator** (optional, conformance) — the strictest parser (drops a whole notification on
   an unknown field or kind) with `$/cancel_request` both ways. A clean run here shows that the
   proxy sends only spec-valid updates.

For a desktop app later: **Gold Band** (custom command, renders plans and `user_message_chunk`,
keeps unknown kinds as diagnostics).
