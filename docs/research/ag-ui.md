# AG-UI and the hage UX

> Research on the AG-UI protocol (Agent-User Interaction) and how it can make the hage UX better.
> Date: 2026-11-28. Read: the spec, docs and SDK source of `ag-ui-protocol/ag-ui` at commit
> `ed94ca4a` (2026-11-23): spec **1.0** (frozen) and the **draft** (1.1). Registry: `@ag-ui/core`
> and `@ag-ui/client` **1.0.5** (npm, 2026-11-17), `ag-ui-protocol` **1.0.0** (PyPI, 2026-09-17),
> `@copilotkit/*` **1.90.2** (npm, 2026-11-23). Also read: `CopilotKit/CopilotKit` at `c17ce2d4`
> (2026-11-28, through `gh api`) and the bridge `namanrajpal/acp-to-agui` at `f1de1be`
> (2026-05-21). hage read at `b3228484`. Builds on `docs/research/assistant-prior-art.md` §4 (the
> interrupt row) and `docs/research/openbot-memory-and-learning.md` §7.3 (OpenBot's use of AG-UI
> state). Nothing was built or run from a clone. Nothing was measured on a running system.

Each fact has a tag:

- **[D]** documented: a spec or docs page. A path `docs/...` is in the AG-UI repo at `ed94ca4a`;
  the page is at `https://docs.ag-ui.com/<path without docs/ and .mdx>`.
- **[S]** read in source: a repo path at the commit above (AG-UI unless named). A hage path is in
  this repo at `b3228484`.
- **[R]** registry, release or GitHub API data, read on 2026-11-28.
- **[J]** my judgment.
- **[U]** claimed, not confirmed.

## Summary

**Verdict: use AG-UI 1.0 as the wire between hage's journal and a new native conversation view in
hage web. Keep it a view: hage stays the one writer, and Toad stays for driving at first. Do not
use AG-UI for the fleet, and do not take in CopilotKit or the AG-UI client libraries.** [J]

Why [J]:

- AG-UI is now a frozen, normative spec (1.0, 2026-09-17) with one JSON Schema, generated SDKs and
  conformance fixtures [D][S]. It describes one thread and its runs, streamed from a producer to a
  consumer. That is one hage session as seen by one view.
- hage already has the input. Every adapter turns its agent's records into ACP-shaped
  `session/update` items, for driven and for foreign sessions [S]
  `app/src/hage/adapters/transcripts.py`, `app/src/hage/daemon.py` `_rpc_session_read`. The
  daemon journal serves them with a cursor (`session.watch`), and hage web already streams that
  journal to the page as NDJSON [S] `app/src/hage/web/__init__.py` `follow_journal`. So one
  translator, in core or in a built-in extension, can turn every session of every agent into an
  AG-UI stream with no per-agent branch (ADR 0004).
- A view is never a second agent process (GLOSSARY **Drives**). A prompt or an answer from an
  AG-UI view goes through `session.prompt` and `ask.answer`, like `hage acp-proxy` [S]. ADR 0002
  does not change.
- **The honest limit**: the main UX gain (a fast conversation for every session, with no Toad
  process) does not need AG-UI. hage could render its own ACP-shaped NDJSON. AG-UI adds a spec'd
  run model (outcome success, interrupt, cancelled; token usage), subagent attribution, activity
  and state messages, replay rules, schema fixtures for tests, and an open door to outside clients
  (option 3). The extra cost over raw ACP is one mapping table (§5.1) [J].

Ranked UX options (detail and the comparison table in §5) [J]:

1. **A native read-only conversation view in hage web, fed by AG-UI events.** It opens at once for
   every session, also for sessions that hage does not drive: from the journal for a driven session,
   from `session.read` (with `peek`) for the others. Today the Conversation tab shows "there is no
   conversation to show" for those [S] `app/src/hage/web/static/conversation.js` `says()`. A Toad
   cold open takes 1.2-3.8 s (ADR 0012), and one Toad app took 96-366 MiB in the samples
   (`knowledge/toad-session-loading-performance.md`). Vanilla JS renders the events.
2. **Asks as AG-UI interrupts, in place in that view.** A permission or a question shows as a card
   at the tool call it concerns, built from `Interrupt.responseSchema`. The run closes with
   `outcome: interrupt` while the agent stays blocked, and the next run's `resume` answers it. The
   AG-UI Antigravity integration uses this "park, close run N, resolve from run N+1" pattern, with
   parks of 45 s and 180 s tested [D] `integrations/antigravity/python/README.md`.
3. **Drive from the native view** (prompt, steer, interrupt, mode, model), as a second step. AG-UI
   has no mid-run input, so these stay hage calls beside the stream. Then Toad becomes optional.
4. **AG-UI shared state** for status, attention, plan, mode, model, context fill. Cheap after 1.
   Small gain: `session.list` polls already carry most of it.
5. **A per-session AG-UI endpoint for outside clients** (phone, Slack/Teams, terminal, CopilotKit).
   Possible after 1, but the standard bindings cannot attach to a running turn, CopilotKit clients
   expect CopilotKit's own runtime routes, and an outside client must never answer an ask as an
   agent. Low value for a one-person local tool. Keep it as an open question.
6. **Reject**: CopilotKit or `@ag-ui/client` inside hage web (bundler, React or Lit, RxJS;
   hage web has no build step); the fleet as one AG-UI agent (no vocabulary for it); and the AG-UI
   framework adapters (`ag-ui-claude-sdk`, `ag-ui-antigravity`) as a way to run hage's agents
   (they start and own the agent process, against ADR 0002 and ADR 0004).

Main gaps (§6): no session list, no attach to a run another consumer started (no stream
resumption in the standard bindings), no mid-run input (steer, stop, an answer), no "ask ended
elsewhere", no fork lineage, no agent-to-agent message, no tool-call progress or title. `CUSTOM`,
`ACTIVITY_*`, `metadata` and `forwardedProps` can carry each of these, but only hage's own page
will read them [J].

## 1. What AG-UI is

| Fact | Value | Tag, source |
|---|---|---|
| Purpose | "An open, lightweight, event-based protocol that standardizes how AI agents connect to user-facing applications." One request in (`RunAgentInput`), one ordered stream of typed events out. | [D] `README.md`, `docs/spec/1.0/index.mdx` |
| Owner | "AG-UI was created by CopilotKit and is developed in the open with the community." GitHub org `ag-ui-protocol`. `CODEOWNERS`: `* @ag-ui-protocol/copilotkit`; each community SDK has its own owner. No foundation: a grep of the repo for "foundation", "Linux Foundation" and "AAIF" found no governance text. | [D] `README.md`; [S] `.github/CODEOWNERS` |
| License | MIT ("Copyright (c) 2025", no holder named). CopilotKit is MIT too. | [S] `LICENSE`; [R] npm, `gh api repos/CopilotKit/CopilotKit` |
| Repo | created 2025-05-07; 21,927 stars; 2,192 forks; 635 open issues; last push 2026-11-27 | [R] `gh api repos/ag-ui-protocol/ag-ui` |
| Spec version | **1.0, frozen**, "backed by a JSON Schema", SDKs "generated from it", compatible both ways with 0.x. The draft (1.1) has two minor additions so far: `encryptedValueType` (#2888) and `TOOL_CALL_RESULT.error` (#3232). | [D] `README.md`, `docs/spec/1.0/changelog.mdx`, `docs/spec/draft/changelog.mdx`; [S] `spec/1.0/schema.json` (`$id` `https://ag-ui.com/spec/1.0/schema.json`) |
| TypeScript SDK | `@ag-ui/core`, `@ag-ui/client` **1.0.5** (2026-11-17). 1.0.0 on 2026-09-17, then 09-29, 10-05, 10-16, 11-05, 11-17. Last 0.x: 0.0.59 (2026-08-27). `@ag-ui/client` depends on `rxjs`, `fast-json-patch`, `uuid`, `untruncate-json`, `compare-versions`, `@ag-ui/proto`, `@ag-ui/encoder`; 1.29 MB unpacked. | [R] registry.npmjs.org |
| Python SDK | `ag-ui-protocol` **1.0.0** (2026-09-17); last 0.x 0.1.22 (2026-08-31). Types and an encoder only, no server or client. One dependency, `pydantic>=2.11.2` (hage already locks pydantic 2.13). Python >= 3.9. | [R] pypi.org; [S] `sdks/python/pyproject.toml`, `sdks/python/ag_ui/`; [S] hage `app/pyproject.toml` |
| .NET SDK | first-party (`AGUI.Client`) | [D] `README.md` |
| Community SDKs | Kotlin, Go, Java, Dart, Rust, Ruby, C++, Swift | [D] `README.md`; [S] `sdks/community/` |
| Release cadence | date-named monorepo releases, often 2-4 a week (`release/2026-11-21`, `-11-17`, `-11-13`, `-11-12`, `-11-10`, ...) | [R] `gh api repos/ag-ui-protocol/ag-ui/releases` |
| Framework integrations | Partners: LangChain/LangGraph, CrewAI. "Built in": Microsoft Agent Framework, Google ADK, Google Antigravity, AWS Strands, Mastra, Pydantic AI, Agno, LlamaIndex, AG2. More: Claude Agent SDK, Claude Managed Agents, IBM watsonx, Langroid, Spring AI, Cloudflare Agents, Omnara, Genkit (Go), OpenAI Agents. Spec: Oracle Agent Spec. Deployment: Amazon Bedrock AgentCore. | [D] `README.md`; [S] `integrations/` |
| Clients | CopilotKit (React, Angular, Vue, React Native), Slack and Teams (`CopilotKit/channels-sdk`), a terminal client, OpenBot | [D] `README.md`; [S] `apps/client-cli-example/` |
| Adoption claim | "adopted by Google, Microsoft, Amazon, and Oracle" | [U] `README.md`; the vendors' own docs were not read |

## 2. The protocol

### 2.1 Model

- "Exactly one message flows the other way": a `RunAgentInput` opens each exchange [D]
  `docs/spec/1.0/basic/run-input.mdx`.
- "The protocol has no mid-run channel from the consumer, so the run does not wait: it ends" [D]
  `docs/spec/1.0/basic/patterns/interrupt-resume.mdx`. Each answer crosses a run boundary.
- A stream starts with `RUN_STARTED` (or `RUN_ERROR`). Each run closes with `RUN_FINISHED` or
  `RUN_ERROR`. One stream can carry several runs: "a replayed thread is the common case". A
  replayed history MUST be restated as snapshots (`MESSAGES_SNAPSHOT`, `STATE_SNAPSHOT`) [D]
  `docs/spec/1.0/events/lifecycle.mdx`.
- The schema rules the structure; the prose spec (BCP 14 words) rules the behaviour. "Tolerant
  reader, strict writer": a producer MUST emit only what the schema defines; a consumer strips
  unknown events and fields with a warning; a malformed known value is fatal [D]
  `docs/spec/1.0/index.mdx`, `docs/spec/1.0/architecture.mdx`, `docs/spec/1.0/basic/processing.mdx`.
  So hage MUST NOT invent event types; its own kinds go in `CUSTOM` or `metadata` [J].
- "Everything observable is in the exchange": a recorder of inputs and events can rebuild what the
  UI knew [D] `docs/spec/1.0/architecture.mdx`.

### 2.2 Event types (1.0: 31 types in 8 families)

| Family | Events | Notes for hage | Tag |
|---|---|---|---|
| Runs and steps | `RUN_STARTED`, `RUN_FINISHED`, `RUN_ERROR`, `STEP_STARTED`, `STEP_FINISHED` | `RUN_FINISHED.outcome`: `success` (may list `pendingToolCallIds`), `interrupt` (carries `Interrupt[]`), `cancelled`. `usage`: per provider and model, in one fixed accounting (cache reads and writes, reasoning tokens as parts of totals). `RUN_STARTED.input` may echo the input "so a consumer that did not make the request can still see what the agent was asked". | [D] `docs/spec/1.0/events/lifecycle.mdx` |
| Text messages | `TEXT_MESSAGE_START`, `_CONTENT`, `_END`, `_CHUNK` | Roles `developer`, `system`, `assistant`, `user` (absent = assistant). Triad or chunk form, with opener rules. | [D] `docs/spec/1.0/events/text-messages.mdx`, `docs/spec/1.0/basic/patterns/streaming.mdx`; [S] `spec/1.0/schema.json#TextMessageRole` |
| Tool calls | `TOOL_CALL_START`, `_ARGS`, `_END`, `_RESULT`, `_CHUNK` | Start has only `toolCallId`, `toolCallName`, `parentMessageId`. The result is a string or content parts (1.0), once. Draft 1.1 adds `error` on the result. | [S] `spec/1.0/schema.json#ToolCallStartEvent`; [D] `docs/spec/1.0/events/tool-calls.mdx`, `docs/spec/draft/changelog.mdx` |
| State | `STATE_SNAPSHOT`, `STATE_DELTA` (RFC 6902 JSON Patch), `MESSAGES_SNAPSHOT` | State is run-scoped and goes back on the next input. `MESSAGES_SNAPSHOT` reconciles by id and keeps client-only activity and reasoning messages. | [D] `docs/spec/1.0/events/state.mdx` |
| Reasoning | `REASONING_START`, `REASONING_MESSAGE_START/_CONTENT/_END/_CHUNK`, `REASONING_END`, `REASONING_ENCRYPTED_VALUE` | Replaces 0.x `THINKING_*` | [D] `docs/spec/1.0/events/reasoning.mdx` |
| Activity | `ACTIVITY_SNAPSHOT`, `ACTIVITY_DELTA` | A message with role `activity` and object content, patched by JSON Patch; open `activityType` ("a checklist filling in"); a consumer MUST tolerate unknown types and MUST strip activity messages from the next input | [D] `docs/spec/1.0/events/activity.mdx` |
| Subagents | `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR` | `subagentRunId` on attributable events; nesting by `parentSubagentRunId`; parallel and interleaved; a `suspended` outcome; no per-subagent state | [D] `docs/spec/1.0/events/subagents.mdx` |
| Passthrough | `RAW`, `CUSTOM` | `CUSTOM {name, value}` is the open extension point; every event also has an optional `metadata` object (key `ag-ui` reserved) | [D] `docs/spec/1.0/events/passthrough.mdx`, `docs/spec/1.0/basic/metadata.mdx`; [S] `spec/1.0/schema.json#CustomEvent` |

Count: 31 event definitions and the `Event` union in `spec/1.0/schema.json` [S].

### 2.3 `RunAgentInput`

Required: `threadId`, `runId`, `messages`. Optional: `protocolVersion`, `parentRunId`, `state`,
`tools` (frontend tools), `context` (description-value pairs for the model), `forwardedProps`
(opaque; intermediaries MUST NOT change it), `resume` (answers to interrupts) [S]
`spec/1.0/schema.json#RunAgentInput`. A producer "MUST treat [`messages`] as the complete history
it is being shown" [D] `docs/spec/1.0/basic/run-input.mdx`. hage is the opposite case: the agent
holds the history, and hage only shows it [J].

### 2.4 Transports and attach

| Binding | Status | Facts | Tag |
|---|---|---|---|
| HTTP + SSE | REQUIRED for an HTTP implementation | POST the input, `text/event-stream` back, one event per `data:`. **No resumption**: `Last-Event-ID` is not used, and "a broken stream cannot be re-entered". A drop with no terminal event is a truncated run; the consumer MUST NOT invent a `RUN_FINISHED`. | [D] `docs/spec/1.0/basic/transports/http-sse.mdx`, `docs/spec/1.0/basic/transports/index.mdx` |
| HTTP + Protobuf | OPTIONAL | The same POST; 4-byte length-prefixed protobuf frames, by content negotiation | [D] `docs/spec/1.0/basic/transports/http-protobuf.mdx` |
| WebSocket, buses, in-process | custom bindings are allowed | MUST keep the event model and the binding contract; SHOULD frame JSON as SSE does. A WebSocket transport is an open PR (#2085). | [D] `docs/spec/1.0/basic/transports/index.mdx`; [R] PR #2085 |

- `AgentCapabilities.transport.resumable` and `.pushNotifications` are declarations only:
  "neither HTTP binding ... resumes a stream, or defines a post-run channel" [D]
  `docs/spec/1.0/basic/capabilities.mdx`. Their design is open (#2105, #2106) [R].
- **Auth**: "AG-UI defines no credential". Auth belongs to the binding and the application [D]
  `docs/spec/1.0/basic/transports/index.mdx`.
- **Attach to a thread**: the TS client has `AbstractAgent.connectAgent()`, which "only reads the
  thread's history and answers nothing". Its `connect()` throws `AGUIConnectNotImplementedError`,
  and `HttpAgent` does not override it [S] `sdks/typescript/packages/client/src/agent/agent.ts`
  (about lines 60-65 and 444-447), `.../agent/http.ts`. A PR to add `HttpAgent.connect` and an ADK
  `/connect` route is open (#2837, 2026-09-25) [R]. So attach has no standard wire.
- **CopilotKit adds what AG-UI leaves out.** Its runtime v2 has the routes `handle-run`,
  `handle-connect`, `handle-stop`, `handle-threads` and `get-runtime-info` [S] CopilotKit
  `packages/runtime/src/v2/runtime/handlers/`. Its in-memory runner keeps a `ReplaySubject` per
  thread; `connect()` replays the kept runs and bridges the live run while one runs [S] CopilotKit
  `packages/runtime/src/v2/runtime/runner/in-memory.ts`. These are CopilotKit APIs, not AG-UI.
- **Cancel**: `outcome: cancelled` is "a producer's report about a run it was running". A consumer
  that closes the connection has a truncated run [D] `docs/spec/1.0/events/lifecycle.mdx`.
  `HttpAgent.abortRun()` aborts the fetch [S] `.../agent/http.ts` line 74. There is no cancel
  request in the protocol [J, from §2.1].

### 2.5 Interrupts and resume (stable in 1.0)

- A run that needs outside input ends with `RUN_FINISHED`, `outcome.type = "interrupt"`, and one
  or more `Interrupt {id, reason, message?, toolCallId?, responseSchema?, expiresAt?, metadata?}`
  [S] `spec/1.0/schema.json#Interrupt`.
- `reason` is an open string. Core values: `tool_call` (`toolCallId` must be set),
  `input_required` (`responseSchema` should be set), `confirmation`. Custom reasons use
  `<framework>:<name>`; `core:` is reserved. For an unknown reason, a client renders from
  `message`, `responseSchema` and `metadata` [D] `docs/concepts/interrupts.mdx`.
- "Approve with edits": `responseSchema {approved, editedArgs}`; `editedArgs` replaces the args
  [D] `docs/concepts/interrupts.mdx`.
- The next run carries `resume: [{interruptId, status: "resolved" | "cancelled", payload?,
  metadata?}]` [S] `spec/1.0/schema.json#ResumeEntry`. The list MUST cover every interrupt;
  "Omission is not abandonment"; the consumer enforces it [D]
  `docs/spec/1.0/basic/patterns/interrupt-resume.mdx`.
- "Pending interrupts block new input": any input on such a thread must carry a `resume` [D]
  `docs/concepts/interrupts.mdx` rule 4. The concepts page says an agent "must emit `RunError`"
  for a bad input; the normative spec only says the producer MAY reject it [D]
  `docs/spec/1.0/basic/patterns/interrupt-resume.mdx`. The spec wins [D] `docs/spec/1.0/index.mdx`.
- `expiresAt` has no fixed format; a consumer MUST NOT answer an expired interrupt, only abandon it
  [D] `docs/spec/1.0/basic/patterns/interrupt-resume.mdx`.
- `docs/drafts/overview.mdx` still lists "Interrupt-Aware Run Lifecycle" as a draft, but the 1.0
  changelog lists it as shipped [D]. The overview page is stale [J].

### 2.6 Frontend tools, state, generative UI, multi-agent, history, capabilities

- **Frontend tools**: `RunAgentInput.tools` are the application's. The producer MUST NOT answer
  them; the run ends as success with `pendingToolCallIds`; the next input answers each one with a
  tool message [D] `docs/spec/1.0/events/tool-calls.mdx` "Frontend tools". hage's coding agents
  run their own tools, so a hage view offers none [J].
- **State**: any JSON value; a snapshot replaces, a delta patches. State events are "remote writes
  into application state", which an application MUST validate [D] `docs/spec/1.0/events/state.mdx`.
- **Generative UI**: AG-UI is the "runtime protocol that carries those payloads"; A2UI (Google),
  MCP Apps / MCP-UI and Open-JSON-UI (OpenAI) are the UI specs [D] `README.md`,
  `docs/concepts/generative-ui-specs.mdx`. A tool-based "generate a UI" proposal is a **draft** [D]
  `docs/drafts/generative-ui.mdx`. Middlewares: `a2ui-middleware` 0.0.16, `mcp-apps-middleware`
  0.1.3 [S] `middlewares/*/package.json`.
- **Multi-agent**: subagents inside one run (§2.2). A separate agent run links back only by
  `parentRunId` [D] `docs/spec/1.0/events/lifecycle.mdx`.
- **History replay**: earlier runs restated by snapshots on the same stream, with no further input
  [D] `docs/spec/1.0/basic/transports/index.mdx`.
- **Capabilities**: `AgentCapabilities` groups (`identity`, `transport`, `tools`, `output`,
  `state`, `multiAgent`, `reasoning`, `multimodal`, `execution`, `humanInTheLoop`, `custom`).
  "Omitted means undeclared", and the way to get a declaration is not specified [D]
  `docs/spec/1.0/basic/capabilities.mdx`.
- **Meta events** (thumbs up, notes, signals outside a run): a **draft** [D]
  `docs/drafts/meta-events.mdx`.
- **Security**: "Model output is untrusted input"; applications "MUST NOT render streamed content
  as executable markup"; they SHOULD get consent before side-effectful tool calls [D]
  `docs/spec/1.0/index.mdx`. This agrees with `knowledge/agent-output-is-untrusted-html.md` [J].

## 3. AG-UI and its neighbours

| Protocol | Link | Overlap with AG-UI | Difference | Tag |
|---|---|---|---|---|
| ACP (Zed) | client to coding agent, JSON-RPC on stdio | streamed agent text, thoughts, tool calls (with kind, status, diffs, locations), plan, permission requests | ACP has a mid-turn request (`session/request_permission`), `session/cancel`, `session/load`, and a session in a process that the client starts. AG-UI has none of these; it adds run outcomes, subagent attribution, state with JSON Patch, activity, token usage. | [D] AG-UI pages above; ACP in `docs/research/assistant-prior-art.md` §4, `docs/research/acp-foreign-sessions.md`; hage README "Views: any ACP client" |
| MCP | agent to tools and context | `mcp-middleware`, `mcp-apps-middleware` let AG-UI front MCP tools and MCP Apps UI | another layer | [D] `docs/agentic-protocols.mdx`; [S] `middlewares/` |
| A2A | agent to agent | `a2a-middleware` 0.0.6 fronts A2A agents | A2A has task states (`input-required`) and push webhooks | [D] `docs/agentic-protocols.mdx`; [S] `middlewares/a2a-middleware/package.json` |
| A2UI, MCP Apps, Open-JSON-UI | UI payload specs | AG-UI carries them | they describe UI, not the run | [D] `docs/concepts/generative-ui-specs.mdx` |
| `codex app-server` | client to codex, JSON-RPC on stdio | items and deltas, approvals, turn interrupt, steer | one process holds many threads; fork, resume, steer; an approval is a mid-turn request | [S] `docs/research/codex-app-server.md` |

AG-UI sits on the other side of hage from ACP and `codex app-server`: those are how hage talks to
agents; AG-UI is a candidate for how hage talks to a UI [J].

Bridges and coding-agent adapters found:

- **`namanrajpal/acp-to-agui`** (MIT, 23 stars, created 2026-05-20, last push 2026-05-21) [R]. A
  FastAPI bridge that spawns an ACP agent for each session and serves AG-UI over SSE [S]
  `README.md`, `backend/bridge/acp_to_agui.py` at `f1de1be`. It is from before 1.0. It defines
  its own event classes, with a non-standard `STATE_UPDATE` type [S] `backend/agui/events.py`.
  It maps a permission request to that state plus a REST approval route, not to an interrupt [S]
  `acp_to_agui.py` `request_permission`. Its dict path maps only `agent_message_chunk`,
  `tool_call`, `tool_call_update`, `turn_end` and `current_mode_update` [S]. It owns the agent
  process, so by hage's rules it is a second writer [J]. Use: a sketch of the message open/close
  logic, nothing more.
- **`ag-ui-claude-sdk`** (Python 0.2.4, pins `claude-agent-sdk==0.2.170`) and
  **`@ag-ui/claude-agent-sdk`** (TS 0.0.9, `@anthropic-ai/claude-agent-sdk` 0.3.306) [S]
  `integrations/claude-agent-sdk/python/pyproject.toml`, `.../typescript/package.json`. They run
  the Claude Agent SDK as an AG-UI agent. Claude's `tool_deferred` stop becomes an interrupt with
  reason `tool_approval` or `tool_call` [S] `.../typescript/src/native-recovery.ts`,
  `.../typescript/src/recovery.ts`. A grep found no `can_use_tool` mapping [S]. Recovery across a
  restart is "unreleased" [D] `integrations/claude-agent-sdk/python/README.md`.
- **`ag-ui-antigravity`** (Python 0.2.1, `google-antigravity>=0.1.8,<0.2.0`) drives Antigravity's
  Go `localharness` [S] `integrations/antigravity/python/pyproject.toml`. Its human-in-the-loop
  parks the hook coroutine, closes run N and resolves it from run N+1 [D] its `README.md`. That is
  the pattern hage needs for option 2 [J].
- No AG-UI adapter for the `codex` CLI or `codex app-server`, omp, pi, or the Claude Code CLI was
  found. A code search for `@ag-ui/client` with `agentclientprotocol` gave 66 hits; the only bridge
  in the first page is `acp-to-agui` [R] `gh api search/code`. Repo searches for "ag-ui codex",
  "ag-ui claude code" and "agui coding agent" gave nothing [R].

## 4. What hage has to feed AG-UI

- **One normalized vocabulary for all agents.** Each adapter's reader turns records into ACP
  `session/update` items, plus hage kinds [S] `app/src/hage/adapters/transcripts.py`. The kinds in
  the source: `user_message_chunk` (with `provenance`), `agent_message_chunk`, `tool_call`,
  `tool_call_update`, `available_commands_update`, `current_mode_update`, `session_info_update`,
  `config_update`, `compaction`, `turn_started`, `turn_end` and `turn_ended`, `session_exit`,
  `permission_requested`, `permission_resolved`, `permission_withdrawn` [S] grep of
  `"sessionUpdate": "..."` in `app/src/hage/`. ACP kinds `agent_thought_chunk`, `plan` and
  `usage_update` pass to views too [S] `app/src/hage/acp_proxy.py` `ACP_KINDS`.
- **The journal and its cursor.** `session.watch` replays from `since` (a `seq`), or from the
  latest turn or compaction, folded and bounded (`limit`, `maxBytes`), then follows live. It
  refuses a session in a pane, in a terminal that hage does not drive, or one with no journal [S]
  `app/src/hage/daemon.py` `_rpc_session_watch`.
- **Any session's transcript.** `session.read` returns "content from the files, cursor plus delta,
  normalized into the same `session/update` vocabulary the live stream uses", for any session
  with a transcript on disk [S] `app/src/hage/daemon.py` `_rpc_session_read`. A view must read
  with `peek`, because the human shares one read cursor per target (GLOSSARY **Drives**) [J].
- **The page already streams.** `GET /api/sessions/{id}/journal` streams journal lines as NDJSON
  [S] `app/src/hage/web/__init__.py` `follow_journal`; extensions get it as `session.journal` [S]
  `app/src/hage/web/static/ext-host.js` `followJournal`. The README says "push exists only for
  sessions hage drives (the panel's **now** row)" [D] `app/README.md` "The browser view". The line
  "Polls; no WebSocket and no SSE" in `knowledge/hage-web-bridge.md` is now stale [J].
- **A view precedent.** `hage acp-proxy` makes any ACP client a view of a driven session: it
  replays, follows and drives "as the web does"; "Every view gets each ask; the first answer
  wins" [S] `app/src/hage/acp_proxy.py` header; [D] `app/README.md` "Views: any ACP client".
- **Asks.** One place holds every open ask, its options, feedback, answers, and how it ended:
  Answered, Ended elsewhere, Cancelled, Unreachable, Handed back [S] `app/src/hage/asks.py`;
  GLOSSARY **Ask**. Only the human answers; `ask.answer` is `NEVER` for an agent caller, and "The
  human and hage web skip" the grant check [S] `app/src/hage/grants.py`. So any client that comes
  in through hage web's token counts as the human [J].
- **The cost today.** The Conversation tab is Toad in an iframe, with one Toad app and one
  `hage acp-proxy` per WebSocket [S] `app/src/hage/web/conversation.py` header. A native browser
  renderer "remains a larger untested option" [D] `knowledge/toad-session-loading-performance.md`.

## 5. UX options

### 5.1 The mapping (needed by options 1-5)

| hage / ACP update | AG-UI 1.0 | Fit |
|---|---|---|
| `turn_started` (with prompt and origin) | `RUN_STARTED` with `input` echo (the prompt as a user message); origin in `metadata.hage` | good |
| `user_message_chunk` | `TEXT_MESSAGE_CHUNK`, role `user`; `provenance` in `metadata.hage` | good |
| `agent_message_chunk` | `TEXT_MESSAGE_START/_CONTENT/_END` live; `TEXT_MESSAGE_CHUNK` in a folded replay | good |
| `agent_thought_chunk` | `REASONING_START`, `REASONING_MESSAGE_*`, `REASONING_END` | good |
| `tool_call` | `TOOL_CALL_START` + `TOOL_CALL_ARGS` (raw input as JSON) + `TOOL_CALL_END`; ACP `kind`, `title`, `locations` and hage's effect in `metadata.hage` | partial: no title, kind or location fields |
| `tool_call_update` | the final state as one `TOOL_CALL_RESULT` (text, diff as text, content parts); interim progress as `ACTIVITY_*` or `metadata`; failure only by `ToolMessage.error` in a `MESSAGES_SNAPSHOT` (1.0) or `TOOL_CALL_RESULT.error` (draft 1.1) | partial |
| `plan` | `ACTIVITY_SNAPSHOT` / `ACTIVITY_DELTA`, `activityType: "hage:plan"` | good |
| `usage_update` | `RUN_FINISHED.usage` at the run end; context fill in `STATE` | partial |
| `available_commands_update`, `current_mode_update`, `config_update`, `session_info_update` | `STATE_SNAPSHOT` / `STATE_DELTA` keys, or `CUSTOM hage:*` | by extension |
| `compaction` | `ACTIVITY_SNAPSHOT`, `activityType: "hage:compaction"` | by extension |
| `turn_end` reason `completed` / `interrupted` / `error` | `RUN_FINISHED` success / `RUN_FINISHED` cancelled / `RUN_ERROR` | good |
| `turn_end` reason `inferred` / `not closed` / `session stopped`; `session_exit` | success with `metadata.hage.reason` / `RUN_ERROR` with a `code` (a truncated run cannot be told apart from a dead link) / cancelled; a closed stream | judgment |
| subagent records | `SUBAGENT_STARTED/_FINISHED/_ERROR`, `subagentRunId` = the parent tool call id | good where the record names its parent call |
| `permission_requested` (Permission) | `RUN_FINISHED` interrupt, `reason: "tool_call"`, `toolCallId`, `responseSchema` with the offered option kinds and feedback, `expiresAt` from the Deadline | good, with the run-model caveat below |
| `permission_requested` (Question) | `reason: "input_required"`, `responseSchema` from the choices, Other and Decline | good |
| `permission_resolved`, `permission_withdrawn`, hand-back, Unreachable | no event; `CUSTOM hage:ask_ended`, and the next run restates the state | gap |

The run model [J]: one AG-UI run is one hage turn. A view POSTs with no new message to attach; hage
replays the closed turns as earlier runs (snapshots) and streams the running turn as the requested
run. When the turn ends, the stream ends, and the view POSTs again to wait for the next turn. This
is conformant on hage's own page. A third-party client that expects its own POST to start agent
work will not understand it.

### 5.2 Comparison

| # | Option | Value to the person | Cost | Risk | Verdict |
|---|---|---|---|---|---|
| 1 | Native read-only conversation view on AG-UI events | High: instant open for every session, also the not-driven ones; less memory; no Toad start | Medium: a translator (§5.1) on the bridge; a vanilla renderer for text, reasoning, tool cards, diffs, plan, subagents, compaction | Medium: two renderers drift (Toad and native); big transcripts need the byte budgets that exist | **Do first** |
| 2 | Asks as interrupts, in place | Medium-high: the decision shows at the tool call, with its args and the agent's text | Low after 1: options become a `responseSchema`; the answer goes to `ask.answer` | Medium: the run must close while the turn goes on; "ended elsewhere" has no event; other views hold stale interrupts | **Do with 1** |
| 3 | Drive from the native view | High: one view for read and write; Toad becomes optional | Medium: prompt, steer, interrupt, mode and model as hage calls beside the stream (not in AG-UI) | Medium: parity with Toad (slash commands, drafts, Up/Down recall) | **Second step** |
| 4 | Shared state | Low-medium | Low | Low | Add when 1 needs it |
| 5 | Outside AG-UI endpoint per session | Low-medium for one person: a phone, Slack, a terminal | Medium-high: auth, a custom attach, CopilotKit's own routes for CopilotKit clients | High: a non-human client could answer asks; CopilotKit API churn (1.90.x) | **Defer**; open question |
| 6a | CopilotKit / `@ag-ui/client` in hage web | Low: ready components, but React or Lit | High: a bundler and a build step; `@copilotkit/core` 5.6 MB and `@copilotkit/react-core` 11.3 MB unpacked, `react-core` pulls `@scarf/scarf` | High: against "vanilla, no build step"; a fast-moving vendor | **Reject** |
| 6b | The fleet as one AG-UI agent | Low | Medium | High: no vocabulary; all of it would be `CUSTOM` | **Reject** |
| 6c | AG-UI framework adapters to run hage's agents | Low | High | High: a second writer; per-agent code outside adapter extensions | **Reject** |

Sources for the table: Toad costs [D] ADR 0012, `knowledge/toad-session-loading-performance.md`;
package sizes and dependencies [R] npm; "vanilla, no build step, no framework, no bundler" [D]
`knowledge/hage-web-bridge.md`, and no `package.json` in hage [S]. Values, costs, risks and
verdicts are [J]. Nothing in the table is measured.

### 5.3 Option detail

**1. Native read-only view.** [J unless tagged]

- Gives: a conversation for every row at once. For a driven session, from `session.watch`; for any
  other session with a transcript, from `session.read` with `peek`, refreshed on the 2 s fleet poll
  or on the session's own last-write change. No Toad process: the process start and first paint
  are about 0.8 s of each Toad cold open (ADR 0012).
  The view can also show a search hit in its place in the conversation.
- Where: a built-in hage extension with a page half, on `session.journal`, is a better home than
  core, if the extension API can reach `session.read` [J; to check]. The translator can be Python
  in the bridge (hage web) or JS in the page. In Python, the `ag-ui-protocol` types are a free
  dependency (pydantic only); plain dicts also do [R][J].
- Tests: the AG-UI repo ships valid and invalid fixtures per definition and a schema [S]
  `spec/1.0/fixtures/`, `spec/1.0/schema.json`. hage tests can check its output against a copy of
  the schema. A JSON Schema validator is not a hage dependency today [S] `app/pyproject.toml`.
- Rules to keep: render model output as untrusted (no HTML), as hage does now [D]
  `docs/spec/1.0/index.mdx`; [D] `knowledge/agent-output-is-untrusted-html.md`.
- Without AG-UI: the same view can render the ACP-shaped NDJSON that hage web streams today. Pick
  that if option 5 is never wanted [J].

**2. Asks as interrupts.** [J unless tagged]

- The journal already has `permission_requested`, `permission_resolved` and `permission_withdrawn`
  [S]. At `permission_requested`, hage closes the view's run with `outcome: interrupt`. The agent
  stays blocked; hage holds the ask, as `asks.py` does now. The view's next POST carries `resume`;
  hage turns `payload` into `ask.answer` (option id, feedback, answers).
- `status: "cancelled"` in a resume means "abandoned". It must not mean deny. hage's **Cancelled**
  ("hage declined to answer") is the closest match.
- Mismatch: "every view gets each ask; the first answer wins" [S] `acp_proxy.py`. A second view
  then holds an interrupt that no longer exists, and rule 4 makes it send a `resume` before any new
  input. hage must accept and drop an unrecognised resume entry, as the spec allows ("SHOULD
  proceed without the entry") [D] `docs/spec/1.0/basic/patterns/interrupt-resume.mdx`.
- Mismatch: a steer while an ask is open. In AG-UI, the steer must carry a resume for the open
  interrupt. hage can read it as "abandoned, then steer".
- Precedent: OpenBot hit the "answered elsewhere" case in production. A run that stopped for
  Allow once ends on an interrupt, and the AG-UI agent in the browser keeps it as pending. The
  server carries the conversation on "in a turn no browser streams", so the browser never hears
  the answer. The person's next message was then refused before it left the browser ("Thread has
  1 pending interrupt(s) not addressed by resume"), and the words were lost. The fix is a
  client-side release: `releaseServerOwnedInterrupts` drops each interrupt that carries OpenBot's
  waiting metadata before the next send. Other interrupts stay [S] OpenBot `8b185ee1`
  `app/src/lib/copilot/server-owned-interrupts.ts` (lines 42-62),
  `app/src/components/channels/channel-chat.tsx` line 1783,
  `app/tests/channel-task-conversation.test.tsx` lines 20-30. hage's page needs the same release
  on `CUSTOM hage:ask_ended`, or a mark on each interrupt that hage owns [J].

**3. Drive from the native view.** The page sends prompt, steer, interrupt and stop as the bridge
calls that hage web uses now. AG-UI carries only what comes back. A view that closes its stream
MUST NOT stop the agent: a closed stream is a truncated run for that view only, and the other views
go on [D] `docs/spec/1.0/basic/transports/index.mdx`; [J].

**4. Shared state.** One `STATE_SNAPSHOT` at attach, then `STATE_DELTA` for status, attention,
mode, model, effort, context fill and the open asks' ids. The spec makes state round-trip on the
next input; hage must ignore a state that a view sends back, because the agent is the source [J].

**5. Outside endpoint.** A route such as `/agui/sessions/{id}` on hage web, behind the hage web
token and the `Host` check, loopback only [J]. Limits [J, from §2.4]:

- A stock `HttpAgent` cannot attach (no `connect`). A CopilotKit frontend talks to a CopilotKit
  runtime (`/run`, `/connect`, `/stop`, `/threads`), so hage would either implement that vendor
  API or run a CopilotKit runtime with a hage `AbstractAgent`. Both are vendor coupling.
- `ask.answer` is for the human only. An outside client that is itself an agent (an LLM app on
  CopilotKit) must get a read-only token, or no interrupts at all.
- Gain: a phone or Slack view of one session. hage web on a phone may give the same at a lower
  cost.

## 6. Gaps

| hage needs | AG-UI 1.0 | Extension point | Tag |
|---|---|---|---|
| Many sessions at once (the fleet, Needs you) | one thread per stream; capabilities retrieval and a thread list are not specified | none in AG-UI; CopilotKit `handle-threads`, or hage's own `session.list` | [D] `docs/spec/1.0/basic/capabilities.mdx` "Retrieval"; [S] CopilotKit handlers |
| Observe a turn that hage, the CLI or another view started | no attach; SSE has no resumption; `connect()` is an SDK hook only (PR #2837 open) | hage's own attach POST (§5.1), or CopilotKit `connect` | [D] `docs/spec/1.0/basic/transports/http-sse.mdx`; [S] `.../agent/agent.ts` |
| Foreign sessions, never driven (no journal) | the producer is the agent; nothing for a read-only copy of someone else's run | `RUN_STARTED.input` echo, `MESSAGES_SNAPSHOT` from `session.read` | [J] |
| Steer, interrupt, stop, mode, model during a turn | "no mid-run channel from the consumer"; no cancel request | hage calls beside the stream | [D] `docs/spec/1.0/basic/patterns/interrupt-resume.mdx` |
| An ask decided elsewhere, handed back, unreachable | no event withdraws an interrupt; a stale pending interrupt blocks the next input (OpenBot hit this, §5.3 option 2) | `CUSTOM hage:ask_ended`; the next run restates; the client drops the interrupts that hage owns | [J]; [S] OpenBot `8b185ee1` |
| A deny with feedback; allow always; a standing grant that is too wide | `responseSchema` is open, so all fit | `responseSchema`, `metadata` | [D] `docs/concepts/interrupts.mdx` |
| Fork, resume, Take over, Move to a terminal, lineage | `parentRunId` links runs, not threads; no fork | `metadata.hage.lineage`, `CUSTOM` | [D] `docs/spec/1.0/events/lifecycle.mdx` |
| An agent message between sessions (sender, recipient, reply wanted) | no sender other than roles; no cross-thread message | a user message with `metadata.hage.sender`, or `CUSTOM` | [J] |
| Tool-call progress, title, kind, diff locations | one result per call; no title or kind | `metadata`, `ACTIVITY_*` | [S] `spec/1.0/schema.json#ToolCallStartEvent` |
| Turn starts no person typed (schedule, extension, agent) | `RUN_STARTED.input` echo only | `metadata.hage.origin` | [D] `docs/spec/1.0/events/lifecycle.mdx` |
| Background jobs, skill uses, artifacts | none | `ACTIVITY_*`, `CUSTOM` | [J] |

The extension points are enough for hage's own page, because hage writes both ends [J]. They do
not give interop: an outside client will drop or ignore `CUSTOM` and unknown `activityType`
values, as the spec lets it [D] `docs/spec/1.0/events/activity.mdx`,
`docs/spec/1.0/basic/processing.mdx`.

## Sources

AG-UI, `https://github.com/ag-ui-protocol/ag-ui` at `ed94ca4a` (2026-11-23), read in a shallow
clone:

- `README.md`, `LICENSE`, `.github/CODEOWNERS`, `CONTRIBUTING.md`
- `docs/spec/1.0/`: `index.mdx`, `architecture.mdx`, `changelog.mdx`, `basic/run-input.mdx`,
  `basic/capabilities.mdx`, `basic/processing.mdx`, `basic/patterns/interrupt-resume.mdx`,
  `basic/transports/index.mdx`, `basic/transports/http-sse.mdx`,
  `basic/transports/http-protobuf.mdx`, `events/lifecycle.mdx`, `events/state.mdx`,
  `events/activity.mdx`, `events/subagents.mdx`, `events/tool-calls.mdx`
  (https://docs.ag-ui.com/spec/1.0)
- `docs/spec/draft/changelog.mdx` (https://docs.ag-ui.com/spec/draft)
- `docs/concepts/interrupts.mdx`, `docs/concepts/generative-ui-specs.mdx`,
  `docs/agentic-protocols.mdx`, `docs/drafts/overview.mdx`, `docs/drafts/meta-events.mdx`,
  `docs/drafts/generative-ui.mdx`, `docs/integrations/omnara.mdx`
- `spec/README.md`, `spec/1.0/schema.json`, `spec/1.0/fixtures/`
- `sdks/python/pyproject.toml`, `sdks/python/ag_ui/core/__init__.py`
- `sdks/typescript/packages/client/src/agent/agent.ts`, `.../agent/http.ts`
- `integrations/claude-agent-sdk/python/README.md`, `.../python/pyproject.toml`,
  `.../python/ag_ui_claude_sdk/adapter.py`, `.../typescript/package.json`,
  `.../typescript/src/native-recovery.ts`, `.../typescript/src/recovery.ts`
- `integrations/antigravity/python/README.md`, `.../python/pyproject.toml`
- `middlewares/*/package.json`
- Issues and PRs: #2837 (HttpAgent.connect, open), #3468 (Mastra connect, open), #2105 (resumable
  transport design, open), #2106 (push notifications design, open), #2085 (WebSocket transport,
  open), #417 (connect, connectAgent, closed 2025-09-24)
- Releases: `gh api repos/ag-ui-protocol/ag-ui/releases` (latest `release/2026-11-21`)

Registries, read on 2026-11-28:

- https://registry.npmjs.org/@ag-ui/core (1.0.5, 2026-11-17; 1.0.0, 2026-09-17)
- https://registry.npmjs.org/@ag-ui/client (1.0.5)
- https://pypi.org/pypi/ag-ui-protocol/json (1.0.0, 2026-09-17)
- https://registry.npmjs.org/@copilotkit/react-core, `/runtime`, `/react-ui`, `/core`,
  `/web-inspector` (1.90.2, 2026-11-23)

CopilotKit, `https://github.com/CopilotKit/CopilotKit` at `c17ce2d4` (2026-11-28), read with
`gh api`:

- `packages/runtime/src/v2/runtime/handlers/` (listing), `.../handlers/sse/connect.ts`
- `packages/runtime/src/v2/runtime/runner/in-memory.ts`

OpenBot, `https://github.com/CopilotKit/OpenBot` at `8b185ee1` (2026-11-27), local clone, read on
2026-11-30:

- `app/src/lib/copilot/server-owned-interrupts.ts`, `app/src/components/channels/channel-chat.tsx`,
  `app/tests/channel-task-conversation.test.tsx`

Bridge, `https://github.com/namanrajpal/acp-to-agui` at `f1de1be` (2026-05-21), read in a shallow
clone: `README.md`, `backend/bridge/acp_to_agui.py`, `backend/agui/events.py`.

GitHub searches (2026-11-28): `gh search repos` for "ag-ui acp", "ag-ui claude code", "ag-ui
codex", "agui coding agent", "ag-ui agent-client-protocol", "ag-ui zed acp"; `gh api search/code`
for `"@ag-ui/client" "agentclientprotocol"` (66 hits).

hage at `b3228484`: `app/README.md` ("Views: any ACP client", "The browser view"), `GLOSSARY.md`
(**Drives**, **Ask**, **Agent message**), `docs/adr/0002-*.md`, `docs/adr/0004-*.md`,
`docs/adr/0012-*.md`, `app/pyproject.toml`, `app/src/hage/agent_api.py`,
`app/src/hage/adapters/transcripts.py`, `app/src/hage/acp_proxy.py`, `app/src/hage/asks.py`,
`app/src/hage/grants.py`, `app/src/hage/daemon.py` (`_rpc_session_watch`, `_rpc_session_read`),
`app/src/hage/live_channel.py`, `app/src/hage/web/__init__.py`, `app/src/hage/web/conversation.py`,
`app/src/hage/web/static/conversation.js`, `app/src/hage/web/static/ext-host.js`,
`knowledge/hage-web-bridge.md`, `knowledge/toad-session-loading-performance.md`,
`docs/research/assistant-prior-art.md`, `docs/research/openbot-memory-and-learning.md`,
`docs/research/codex-app-server.md`.

## Open questions

1. Does Max want any outside AG-UI client (phone, Slack, a terminal client)? If not, option 1 can
   render hage's ACP-shaped NDJSON, and AG-UI is optional.
2. Is the native view meant to replace Toad in the end (option 3), or to stay a read-only preview
   beside it? The answer sets the parity work.
3. Can a page-half extension reach `session.read` with `peek`, or does the not-driven case need a
   new bridge route? Not checked.
4. How well do each agent's subagent records name their parent tool call (for `subagentRunId`)?
   `session.subagents` exists [S] `app/src/hage/grants.py`; the mapping was not checked per agent.
5. The costs are not measured: translator time per update, page render time for a 250-update and a
   1,000-update session, page memory, against Toad's numbers in ADR 0012.
6. Will AG-UI standardize attach (PR #2837) or stream resumption (#2105)? Either one makes
   option 5 cheaper. The roadmap (https://github.com/orgs/ag-ui-protocol/projects/1) was not read.
7. The adoption claim for Google, Microsoft, Amazon and Oracle is not confirmed in their own docs.
