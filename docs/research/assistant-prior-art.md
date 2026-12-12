# Research: prior art for an assistant that watches coding agents for the human

Date: 2026-10-19. Issue: maxxhuang/hage #251. Related: #165 (the events hage can see).

**Question.** A person runs many coding agents at once. What do other tools do so that
the person does not poll each agent? For each tool: what it watches, how it gets the
events, what it tells the person and where, whether it reads the **content** of the
agent's final response, and whether it may **act for the person** (and the limits).

Evidence tags:

- **documented**: the vendor's docs, changelog or spec say so.
- **read-in-source**: read in the public repo. The repo and file are given.
- **unverified**: seen only in a search snippet or a third-party page, or not checked.

All sources were read on 2026-10-19.

## Summary

| Tool | Watches | Delivery | Tells the person | Reads final text? | Acts for the person |
|---|---|---|---|---|---|
| Claude Code | own session states, hooks | in-process hooks; Remote Control polls the API | desktop notification, bell, OSC 7501 status, mobile push, channels | gives it to hooks (`last_assistant_message`), does not interpret | hooks allow/deny, Stop hook re-prompts (cap 8) |
| Codex CLI/app | turn end, approvals | `notify` program, hooks, TUI OSC 9/bel | terminal or app notification, Slack/GitHub thread | gives it (`last-assistant-message`), does not interpret | PermissionRequest hook, Stop hook re-prompts |
| Copilot cloud agent | issue assignment, `@copilot` comments | GitHub server | review request through GitHub notifications | no hook; output is the PR | cannot approve or merge; workflows need human approval |
| Cursor cloud agents | agent status | push, Slack, webhook `statusChange` | iOS push and Live Activities, Slack thread | webhook has a `summary` only | follow-ups only |
| Conductor | questions, plan review, tool approval, unread | unverified (closed source) | status icons, "next needing attention", sounds | no evidence | Codex auto-approve setting |
| Vibe Kanban | process exit, tool approvals | own executor (SDK control protocol) | OS notification and sound on finish, in-chat approval card | no | auto-approve when no approval service |
| Crystal / Nimbalyst | Claude stream-json, exit, permissions | stream parsing, MCP permission bridge | browser notification and sound, status emoji | no | skip-permissions mode |
| Claude Squad | tmux pane content | polling, hash compare, fixed string match | TUI status only | scrapes prompt strings only | `--autoyes` sends Enter |
| Sculptor | Claude hooks / stream | hooks call `sculpt signal` | tab dot, toasts with importance levels | no | tools auto-approved in sandbox; questions go to the person |
| OpenHands | SDK execution status | WebSocket push | sound (off by default), tab title emoji | no | `ConfirmRisky` with a security analyzer |
| Devin | session status (`blocked`) | server side; API is polled | Slack DM, thread, status chip | unverified | sleep/wake, Apply button |
| Factory droids | hook events | user hooks | none built in; user builds it | no | autonomy levels Off/Low/Medium/High |
| LangChain EAIA | a Gmail inbox | LangGraph cron, every 10 min | Agent Inbox item | **yes, LLM triage of each email** | drafts only; a send needs the human |
| A2A / MCP / ACP / AG-UI | protocol | state, request, stream, webhook | n/a | final text is free text; no marker for open questions | ACP: client MAY auto-allow |

**Main result.** Every coding-agent tool decides "needs you" from **structured state**: a
permission request, a question tool, a turn end, a process exit, or a status enum. No
coding-agent tool reads the meaning of the agent's final prose to find open decisions.
Claude Code and Codex hand the final text to a hook, but they leave the interpretation
to the consumer. The only prior art that reads free text with an LLM to decide "the human
must see this" is LangChain's email assistant (EAIA, agents-from-scratch), and it watches
email, not coding agents.

## 1. Vendor coding agents

### 1.1 Claude Code

- **Watches:** Notification hook `notification_type` values: `permission_prompt`,
  `idle_prompt`, `elicitation_dialog`, `elicitation_url_dialog`, `elicitation_complete`,
  `elicitation_response`, `agent_needs_input`, `agent_completed`, `auth_success`,
  `quota_auto_resume_*`. `permission_prompt` fires after about 6 s with no typing.
  `idle_prompt` fires about 60 s after the turn ends, if the person did not type and no
  background agent runs. **documented**, https://code.claude.com/docs/en/hooks
- **Delivery:** in-process hooks; the command gets JSON on stdin. The Notification hook
  is side-effect only. **documented**, same page.
- **Final text:** the Stop hook input has `last_assistant_message`. The docs prefer it to
  the transcript, because the transcript "isn't guaranteed to include the final message
  at Stop time". Claude Code does not interpret it. **documented**, same page.
- **Where it tells the person:** desktop notification (default only in Ghostty, Kitty,
  iTerm2), terminal bell (`preferredNotifChannel: "terminal_bell"`), and OSC 7501
  "Program Status Protocol" (v2.1.295+) that shows working / waiting on you / done per
  session. **documented**, https://code.claude.com/docs/en/terminal-config
- **Remote Control:** the CLI "registers with the Anthropic API and polls for work" and
  streams to claude.ai/code or the mobile app. Mobile push has two toggles: "Push when
  Claude decides" and "Push when actions required". Push is skipped while the person is in
  the terminal; `CLAUDE_CLIENT_PRESENCE_FILE` extends this. Permission prompts and
  AskUserQuestion stay open until answered; other dialogs expire after 5 min.
  **documented**, https://code.claude.com/docs/en/remote-control
- **Channels (research preview):** an MCP server pushes events (Telegram, Discord,
  iMessage, webhooks) into a session. With the "permission relay" capability, people on
  the sender allowlist can approve or deny. **documented**,
  https://code.claude.com/docs/en/channels
- **Cloud sessions:** auto-fix PR subscribes to CI failures and review comments. It pushes
  clear fixes and asks first when a comment is ambiguous. **documented**,
  https://code.claude.com/docs/en/claude-code-on-the-web
- **Acts for the person:** PermissionRequest hook can allow, deny, or change input. Stop
  hook can re-prompt with `decision: "block"` and `reason`; after 8 blocks in a row the
  turn ends anyway (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`). Elicitation hook can accept or
  decline an MCP form. **documented**, hooks page.

### 1.2 OpenAI Codex

- **`notify`:** an external program gets one JSON argument. The only event is
  `agent-turn-complete`, with `thread-id`, `turn-id`, `cwd`, `input-messages`,
  `last-assistant-message`. Codex does not interpret the text. **documented**,
  https://learn.chatgpt.com/docs/config-file/config-advanced
- **TUI:** `tui.notifications` filters events (`agent-turn-complete`,
  `approval-requested`); `tui.notification_method` is `auto`, `osc9` or `bel`;
  `tui.notification_condition` is `unfocused` or `always`. **documented**, same page. The
  full event list is **unverified**.
- **Hooks:** SessionStart, SessionEnd, SubagentStart, SubagentStop, PreToolUse,
  PermissionRequest, PostToolUse, PreCompact, PostCompact, UserPromptSubmit, Stop,
  Interrupt. No Notification event. Stop input has `last_assistant_message` (may be null);
  `decision: "block"` makes `reason` a new prompt. For PermissionRequest, "any deny
  wins". **documented**, https://learn.chatgpt.com/docs/hooks
- **App, Slack, GitHub:** the app has turn-completion notifications
  (https://developers.openai.com/codex/app/settings). A Slack mention starts a cloud task
  and the result goes back to the thread (https://learn.chatgpt.com/docs/third-party/slack).
  `@codex` on GitHub starts a review or a task that can push to the branch if permitted
  (https://learn.chatgpt.com/docs/third-party/github). A mobile push for approval waits is
  only a community request: **unverified**.

### 1.3 GitHub Copilot cloud (coding) agent

- **Watches:** issue assignment, prompts, `@copilot` comments from users with write
  access. **documented**,
  https://github.blog/changelog/2025-08-05-copilot-coding-agent-improved-pull-request-review-experience
- **Tells the person:** when done it adds the person as a reviewer, so standard GitHub
  notifications fire. Tracking views (agents panel, `gh agent-task list`, Mobile, IDEs)
  are pull views. **documented**,
  https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/review-copilot-prs
  and
  https://docs.github.com/en/copilot/how-tos/copilot-on-github/use-copilot-agents/manage-and-track-agents.
  "Agent HQ" / mission control is not named in the current docs: **unverified**.
- **Final text:** no hook field; the output is the PR, commits and session log.
- **Limits:** draft PRs need a human to review and merge; the agent cannot mark ready,
  approve or merge; the requester's approval does not count; Actions workflows wait for
  "Approve and run workflows"; one branch only; 59 min per session. **documented**,
  https://docs.github.com/en/copilot/concepts/agents/cloud-agent/risks-and-mitigations

### 1.4 Cursor cloud (background) agents

- **Push:** iOS push and Live Activities "when an agent finishes, needs input, or is ready
  for review"; follow-ups and PR merge from the app. **documented**,
  https://cursor.com/blog/ios-mobile-app, https://cursor.com/docs/cloud-agent/web-and-mobile
- **Slack:** a notification when the agent completes; follow-up with `@Cursor` in the
  thread. **documented**, https://cursor.com/docs/integrations/slack
- **Webhook:** one event, `statusChange`, for `ERROR` or `FINISHED`, HMAC-signed, with a
  `summary` field (not the full final message). **documented**,
  https://cursor.com/docs/cloud-agent/api/webhooks
- **Acts for the person:** follow-ups only; no automated approval documented.

## 2. Multi-agent orchestrators

### 2.1 Conductor (closed source)

Status icons per workspace with "distinct icons for plan approval and user input states"
and "jump to the next session needing attention" (0.39.0); "Next Workspace" for chats that
"need your attention or have unread messages" (0.36.4); "Mark as unread" (0.25.11);
completion sounds (0.52.0, 0.83.0); a Codex setting "that automatically approves tool
requests" (0.83.0). **documented**, https://www.conductor.build/changelog (pages 1, 2, 7,
8). How it gets events and a Jan 2026 entry on question notifications: **unverified**.

### 2.2 Vibe Kanban (BloopAI/vibe-kanban)

- Claude runs under the SDK control protocol. Each tool call goes through
  `handle_approval` -> `create_tool_approval` -> `wait_tool_approval`, with a timeout.
  **read-in-source**, `crates/executors/src/executors/claude/client.rs`,
  `crates/services/src/services/approvals.rs`.
- On process exit, `finalize_task` sends "Workspace Complete" (success or failure); no
  notice on a user kill. `NotificationService` plays a sound and sends an OS notification.
  **read-in-source**, `crates/services/src/services/container.rs`,
  `crates/services/src/services/notification.rs`.
- Approvals show as an in-chat card; no OS notification for a pending approval was found
  (**unverified**, not every file checked).
- `auto_approve = approvals.is_none()`. Final text is not read.

### 2.3 Crystal (stravu/crystal, now Nimbalyst)

Parses Claude `stream-json`; a message with `type === 'prompt'` sets `waiting`; a zero exit
while not viewed gives `completed_unviewed`. Permissions go through
`--permission-prompt-tool mcp__crystal-permissions__approve_permission`. Browser
notifications and a sound ("'X' is waiting for your response", complete, error). The
`ignore` mode uses skip-permissions, and `approve` mode falls back to skip-permissions if
the IPC server is missing. **read-in-source**, `main/src/events.ts`,
`main/src/services/panels/claude/claudeCodeManager.ts`,
`frontend/src/hooks/useNotifications.ts`.

### 2.4 Claude Squad (smtg-ai/claude-squad)

Polls each tmux pane, hashes it (SHA-256), and compares. Changed = Running; unchanged =
Ready, unless a fixed prompt string matches (Claude "No, and tell Claude what to do
differently", Aider "(Y)es/(N)o/(D)on't ask again", Gemini "Yes, allow once"). TUI status
only. `-y/--autoyes` ("[experimental]") sends Enter to pick the default option; it also
confirms trust and new-MCP screens. It never answers free-text questions. Fragile if the
CLI wording changes. **read-in-source**, `app/app.go`, `session/tmux/tmux.go`,
`daemon/daemon.go`.

### 2.5 Sculptor (imbue-ai/sculptor)

Terminal agents: Claude Code hooks call `sculpt signal`. SessionStart/Stop = idle,
UserPromptSubmit = busy, PreToolUse on AskUserQuestion/ExitPlanMode = waiting,
Notification = waiting **only for permission prompts**. The docs call this filter
"load-bearing" because `idle_prompt` "is not a question". Hooks fail open. Integrated mode
replaces AskUserQuestion/ExitPlanMode with its own tools and tells Claude to prefer them
"because calling them raises a notification that is more likely to reach you". Tab dot
and toasts with importance levels (Passive, Active, Time Sensitive). Tools are
auto-approved in the sandbox; questions and plans still go to the person.
**read-in-source**, `samples/terminal_agents/claude-code/README.md`,
`docs/help/integrated_harnesses.md`, `sculptor/sculptor/database/models.py`.

### 2.6 OpenHands

SDK status enum: IDLE, RUNNING, PAUSED, WAITING_FOR_CONFIRMATION, FINISHED, ERROR, STUCK,
pushed over WebSocket. The UI maps them to AWAITING_USER_INPUT and
AWAITING_USER_CONFIRMATION, plays a sound (`enable_sound_notifications`, off by default)
and sets a tab title emoji. Confirmation policies: `AlwaysConfirm`, `NeverConfirm`,
`ConfirmRisky(threshold)`, with the risk from a security analyzer (an LLM can be one).
**read-in-source**, `OpenHands/software-agent-sdk`:
`openhands-sdk/openhands/sdk/conversation/state.py`,
`openhands/sdk/security/confirmation_policy.py`; `OpenHands/OpenHands`:
`src/hooks/use-agent-notification.ts`.

### 2.7 Devin (closed source)

Session status includes `blocked`: "Devin is waiting for user input or response".
**documented**, https://docs.devin.ai/openapi.yaml. Slack DMs, thread replies "with updates
and questions", and a working / blocked / done status chip. **documented**,
https://docs.devin.ai/integrations/slack.md. How Devin decides `blocked`: **unverified**.

### 2.8 Factory droids

Hooks with Notification (`permission_prompt`, `idle_prompt`, `elicitation_dialog`,
`auth_success`), Stop, SubagentStop. No built-in OS or Slack alert; the person builds it
with hooks. **documented**, https://docs.factory.com/guides/hooks/notifications.md.
Autonomy levels Off / Low / Medium / High; `ask` rules prompt even at High; `block` rules
have no approval path; an org maximum limits subagents. **documented**,
https://docs.factory.com/cli/user-guides/auto-run.md

## 3. Ambient agents and "chief of staff" assistants

### 3.1 LangChain ambient agents and Agent Inbox

- Concept: agents that listen to an event stream, not only to chat. Three human patterns:
  **notify** (flag, no action), **question** (ask, do not guess), **review** (approve,
  edit, feedback before an action). LangChain left Slack for an inbox because Slack
  notifications are easy to lose. **documented**,
  https://www.langchain.com/blog/introducing-ambient-agents
- Agent Inbox (now archived) lists interrupted threads of one LangGraph deployment. It
  shows only the structured `HumanInterrupt` (`action_request`, `description`, and
  `allow_ignore` / `allow_respond` / `allow_edit` / `allow_accept`). The answer is a
  `HumanResponse` of type `accept`, `ignore`, `response` or `edit`. It does not read free
  text and does not act. **read-in-source**, https://github.com/langchain-ai/agent-inbox.
  How it refreshes: **unverified**.
- The newer form is `HumanInTheLoopMiddleware` with per-tool `allowed_decisions`
  (approve, edit, reject, respond). **documented**,
  https://docs.langchain.com/oss/python/langchain/human-in-the-loop

### 3.2 Executive AI Assistant (EAIA) and agents-from-scratch

- Watches one Gmail account. A LangGraph cron (`*/10 * * * *`) polls it.
  **read-in-source**, https://github.com/langchain-ai/executive-ai-assistant
  `scripts/setup_cron.py`.
- **Reads content: yes.** An LLM triage step reads every email and sorts it into `no`,
  `notify`, `email`, `question`. The person writes the rules in plain English
  (`triage_no`, `triage_notify`, `triage_email` in `config.yaml`).
- Interrupts and allowed answers: `notify` and `send_message` (a question) allow only
  ignore and respond; `send_email_draft` and `send_cal_invite` allow all four.
  **read-in-source**, `eaia/main/human_inbox.py`.
- Acts for the person: drafts replies in the person's tone and finds meeting times. A send
  can only follow a human accept. Emails triaged `no` are marked read with no human step.
  **read-in-source**, `eaia/main/graph.py`.
- Learning: each accept, edit, respond or ignore runs a reflection step that updates the
  preferences. In agents-from-scratch, an ignore updates `triage_preferences`, so similar
  items stop reaching the person. **read-in-source**,
  https://github.com/langchain-ai/agents-from-scratch
  `src/email_assistant/email_assistant_hitl_memory.py`.

### 3.3 OpenAI Agents SDK

Per-tool `needs_approval` (a bool or an async predicate that fails closed). A run stops
with `interruptions`; the person calls `approve()` or `reject()`; the run state can be
saved and resumed. It gates tool calls only; no watcher or inbox. **documented**,
https://openai.github.io/openai-agents-python/human_in_the_loop/

An Anthropic first-party "orchestrator that reports to a human" example was not checked:
**unverified**.

## 4. Agent-to-human protocols

| Protocol | "Needs human" signal | Delivery | Final text | Acting for the user |
|---|---|---|---|---|
| A2A v1.0.0 | task state `TASK_STATE_INPUT_REQUIRED`, `TASK_STATE_AUTH_REQUIRED` (not terminal) | `GetTask` polling, SSE (`SendStreamingMessage`, `SubscribeToTask`), push webhooks (at least once) | Parts and Artifacts; no open-question markup | no rule found |
| MCP elicitation (2025-11-25) | `elicitation/create`, `form` (flat primitive schema) or `url` mode | in-band request; draft moves to `InputRequiredResult` + retry | n/a | client MUST show which server asks, MUST give decline and cancel, MUST let the user review a form; no secrets in form mode |
| ACP | only `session/request_permission` (options `allow_once`, `allow_always`, `reject_once`, `reject_always`) | JSON-RPC request; `session/update` stream; `stopReason` | free-text chunks; **no field or stop reason for "agent asks a question"** | "Clients MAY automatically allow or reject permission requests according to the user settings" |
| AG-UI | `RUN_FINISHED` with `outcome.type = "interrupt"`, reasons `tool_call`, `input_required`, `confirmation` | end of the run's event stream; resume with `resume[]` | free text | no rule found |

Sources: https://a2a-protocol.org/latest/specification/ (§3.2.2, §4.1.3, §4.3.3, §9.4),
https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation,
https://agentclientprotocol.com/protocol/prompt-turn,
https://agentclientprotocol.com/protocol/tool-calls,
https://docs.ag-ui.com/concepts/interrupts. All **documented**.

Note for ACP: if an agent asks a question in prose, the turn ends with `end_turn`. The
client cannot tell it from a finished turn. A2A and AG-UI have an `input_required` state;
ACP does not.

## 5. Lessons for hage

1. **Keep two classes apart.** Every tool separates "needs a decision" (permission,
   question, plan review) from "turn finished / idle". Sculptor's docs call the filter that
   keeps `idle_prompt` out of "waiting" load-bearing. hage asks are the first class; turn
   ends are the second.
2. **Prose questions are the gap nobody fills.** No coding-agent tool reads the final text
   for open decisions. Claude Code (`last_assistant_message` on Stop) and Codex
   (`last-assistant-message` in `notify`, Stop hook) give the text for free. ACP has no
   signal for it. If hage reads the final response, it is new ground. The closest model is
   EAIA's LLM triage with plain-English rules written by the person.
3. **Get the text from the hook, not the transcript.** Claude Code docs say the transcript
   may lack the final message at Stop time. hage does not install claude's Stop hook today
   (#165); installing it gives both a near-instant turn end and the final text.
4. **Steer the agent to structured asks.** Sculptor and Crystal replace or route
   AskUserQuestion / plan approval through their own tools, and Sculptor tells the agent
   to prefer them because they notify. This makes fewer questions hide in prose.
5. **Reduce noise.** Claude Code waits about 6 s / 60 s and skips push while the person is
   present; Codex notifies only when `unfocused`; Conductor and Crystal keep an "unread"
   mark that the person clears by viewing; EAIA learns from ignores. hage can use presence,
   delay and "unviewed" state the same way.
6. **One place, ordered by need.** Conductor's "jump to the next session needing
   attention", Claude Code's OSC 7501 per-session status, and the Agent Inbox all collect
   attention into one queue. LangChain moved from Slack to an inbox because Slack items get
   lost.
7. **Acting for the person needs hard, narrow limits.** Patterns in use: per-item allowed
   answers (Agent Inbox `allow_*`), risk tiers (OpenHands `ConfirmRisky`, Factory autonomy
   levels with `ask` and `block`), a cap on automatic re-prompts (Claude Code 8 Stop
   blocks), "any deny wins" (Codex), and actions that only a human may do (Copilot merge,
   workflow approval; EAIA send). Blanket auto-yes (Claude Squad, skip-permissions) is
   common but crude: it picks the default option and never answers free text. No tool
   answers an agent's prose question for the person.
8. **Delivery is mostly push from the agent's own process.** Hooks, stream parsing, SDK
   control protocols and WebSockets push. Polling appears only where no hook exists (Claude
   Squad screen hashing, LangChain cron, Devin API). hage's planned event bus matches the
   push majority; screen scraping is the fragile fallback.

## Not verified

- How Conductor gets events; its Jan 2026 question-notification entry.
- How Devin decides `blocked`.
- Whether Vibe Kanban notifies the OS for a pending approval.
- The full Codex `tui.notifications` event list; Codex mobile push for approvals.
- Copilot "Agent HQ" / mission control naming.
- Agent Inbox refresh method.
- A2A §13 and the rest of §7; ACP RFDs (for example, a proposed elicitation feature).
- An Anthropic first-party orchestrator-to-human example.
