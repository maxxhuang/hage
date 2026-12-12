# Research: prior art for a coordinator bot above sessions

Date: 2026-11-28. Related: the design `docs/research/hage-coordinator-bot.md` (its section "What
the research says" cites this note), the broad note `docs/research/bot-memory-and-learning.md`,
and the deep dives `docs/research/openbot-memory-and-learning.md` and
`docs/research/openmausbot-memory-and-learning.md`. hage issues: the Assistant (#254), the
scheduler (#644), Sessions use hage (#397), and the attribution defects (#757, #758).

**Goal.** The owner of hage wants a coordinator bot above sessions. The person talks to one bot
about requests and requirements. The bot sends each part of the work to a worker (a session, or a
specialist bot). It tracks the status and progress of each task and moves the work toward the
goal. It asks the person only when something is unclear. An earlier design showed sessions to the
person and missed this goal.

**Question.** How do commercial products, frameworks, protocols and two open-source bots do six
things? The six are intake, routing, work states, the decision that work is done, clarification,
and the person's view. What do the numbers say about when to ask the person, and about specialists
against one generalist?

Evidence tags:

- **documented**: a vendor doc, blog, help article, changelog, paper or API spec says so. The page
  was fetched.
- **read-in-source**: read in the code. The path and the function or constant are given.
- **observed-in-demo**: seen in a vendor video, screenshot or mockup on a vendor page.
- **inferred**: a reading of the sources, not stated by the vendor or the paper.
- **unverified**: a search extract only, or a page that could not be fetched.

Nothing was built or run for this note. It joins four research reports made on 2026-11-28. Each
claim keeps the citation of its report, which is a URL, or a repo-relative path and a function.

## Summary

The cells are short. Each section below gives the evidence, the tag and the source.

| System | Intake | Routing | Work states | Who sets done | Clarification | What the person sees |
|---|---|---|---|---|---|---|
| Grok Bot (xAI) | Message the primary Bot; no plan step | Primary Bot passes work to specialist Bots, and may create one | Per Bot, not per task (idle, thinking, working, waiting, blocked, done) | The Bot replies with what it did; no close step for the person | Judgment calls and approval cards; "Ask first" rules win | Sidebar of Bots; status in the avatar; boards rejected |
| OpenAI dots | A responsibility; the dot names tasks | Background agents (hidden), cloud threads and Work or Codex tasks (visible) | In progress, Scheduled, Completed; chats Running, Needs input, Ready, Blocked | The person; "a completed run doesn't by itself confirm" the result | The person sets the threshold; four rules per action | One thread with the dot, and an Activity view |
| Claude Duet | One thread; a whole to-do list in one message | Tools and connectors; one agent | Tasks tab that highlights what needs you | Two Anthropic pages disagree (only you, or Duet with reopen) | Gate before send, pay, sign, delete; tuned against approval fatigue | A quiet main thread and a Tasks tab; no live browser |
| Lindy | Plain words; open loops in one line | Skills by name and description | No task states documented | Not documented | Depends on the action and saved settings | Home with the chat, not "a dashboard of buttons to configure" |
| Devin | Bots get "an outcome to own, not a task to finish" | A coordinator session starts managed Devins; a Bot starts sessions | `status_detail`; Bots show Needs you, Working, Done | Agent reports `finished`; the person merges and files "Mark done" | Typed "Needs you" items; a Decision marks the recommended option | Bot chat, Needs you list; child sessions one click away |
| Manus | A task request; plan approval for websites only | Wide Research controller with general sub-agents; Parallel Tasks with a main task | `running`, `stopped`, `waiting`, `error` | The agent (`stop_reason` "finish") | Typed waits with options; a new message skips a pending confirmation | A task chat; the main task reports on parallel tasks |
| Factory | A brief with "what done looks like"; Missions iterate on a plan | Orchestrator starts Droid sessions; Missions add workers and validators | Waiting on you, Agents working, Waiting on agents, Done, with sub-states | Validation contract; the person merges | "Asks you when a decision is yours"; asks most at the start | Orchestrator chat and a Tasks tab grouped by who waits |
| Cursor Projects | Describe it; the coordinator plans; no gate | Coordinator writes no code; it directs workers | For Review, In Progress, Queued, Done, Canceled; only the coordinator sets them | Coordinator closes tasks on PR evidence; the person merges | Cloud agents end the turn and wait; pushes only for asks | Coordinator chat and a task tracker |
| GitHub Copilot | An issue or a prompt; plan only if asked; app Projects take a goal | None for the cloud agent; `/fleet` and Projects coordinate | Projects show Needs input, Open, Working, Done | The person merges; Copilot's approval does not count | Cloud agent never asks ("ask" is treated as "deny") | Issue and PR; Projects Overview |
| Google Jules | Plan for approval; auto-approve on a timer | None; one task, one agent, with a Planning Critic | `QUEUED` to `COMPLETED` or `FAILED`, 8 states | Jules marks `COMPLETED`; the person publishes | At the plan, and `AWAITING_USER_FEEDBACK` | Task page with the plan, a feed and a diff |
| OpenAI Codex | Chat to cloud task; `/plan`; goals | Subagents when asked; proactive only with Ultra | Running, Needs input, Ready, Blocked; goals active, paused, complete, budget-limited | A goal is complete only on evidence; the person reviews | Non-interactive runs fail an approval back to the parent | Chat status, sorted needs input first |
| Claude Code Projects | One conversation; a go-ahead preference | The coordinator routes each message to a reply, a new thread or an existing thread | Ready for review, Waiting on you, Working, Landing, Idle, Resolved | The person, Claude after the person merges, or a week idle | `AskUserQuestion`; subagents cannot ask; thread approvals stay in the thread | Conversation and Overview; thread steps hidden |
| Amazon Kiro | Specs with approval per phase; Quick Spec has no gates | Sub-agents for research, code and verification | Queued, In progress, Needs attention, Completed, Cancelled | "Completed" means PRs are open | Specs ask at each phase; Needs attention mid-task | Spec files and task states |
| Microsoft 365 Copilot Cowork | A request that Cowork breaks into steps; plan shown only in GCC | Copilot Studio routes by description | Needs your input, In progress, Complete, Failed | Cowork marks Complete; "you make the decisions" | Choices with Skip | Task filters led by "Needs your input" |
| Magentic-One | Task Ledger (facts, guesses, plan) | LLM picks `next_speaker` from names and descriptions | Ledger step each round; re-plan at the stall limit | The orchestrator (`is_request_satisfied`) | None | Not a product (MAF emits events) |
| Magentic-UI | A directed question, then a plan to Accept | As Magentic-One | "Input needed" indicator per session | The orchestrator proposes; the person verifies | "As little as possible"; asked in 4% to 10% of tasks | Plan, steps and action guards |
| Anthropic research system | The lead plans and saves the plan to memory | The lead writes briefs for subagents | Not published | The lead, on diminishing returns | Never asks | Not a product |
| Anthropic long-running harness | Initializer writes a feature list | One coding agent per session | Feature `passes` false or true | Agent flips `passes` only after an end-to-end test | Not covered | Progress file, git log |
| A2A protocol | A `Task` once work is committed | Client picks from Agent Card skills | submitted, working, input-required, auth-required, completed, failed, canceled, rejected | The serving agent; terminal tasks never restart | `input-required` with a status message | Not a product |
| OpenAI Agents SDK, LangGraph, ADK | Varies | Manager calls workers as tools; handoffs pass control | Varies | Manager, or the active agent | ADK task mode asks "for clarification only" | Manager keeps the person; handoffs give a worker chat |
| OpenBot | The Bot answers or calls `delegate` | Up to 20 agents by description and A2A skills | `needs_input`, `working`, `ready_for_review`, `failed`, `resolved` | Bot reaches `ready_for_review`; only the person sets `resolved` | Closed ask test; unattended runs never ask | Task card in the chat; folded subagents; Needs you board |
| OpenMausBot | Chief of Staff takes the request | Chief picks from a roster; `create_bot` without asking, with Undo | `Assignment` tree, 8 states and 12 outcomes | The assignee's turn sets `completed` | Worker asks the requester bot; `personOnly()` goes to the person | "Sent to" row; worker threads only while they need attention |

**Main result.** The products that fit the owner's model best (Cursor Projects, Claude Code
Projects, Devin Bots, Factory Workstreams, GitHub Copilot app Projects, OpenAI dots and Grok Bot)
put one coordinator in front. Most keep its workers one click away, folded, not hidden; dots
hides only its background agents (inferred from section 1). Every framework that keeps one owner
of the conversation turns workers into tools that return a result. Handoffs give the person a chat
with a worker, which is the design that missed. The state that survives a reset lives in records,
not in one long context. Magentic-One keeps a Task Ledger, and taking the ledgers out cost 31% on
GAIA. A false "done" is a common error. Magentic-One names it as its second most common error, and
the products answer it in two ways. Done needs evidence (Codex goals, Claude Code `/goal` with a
fresh judge, Factory validators, OpenMausBot harness evidence), or only the person closes (OpenBot
`resolved`, OpenAI "You remain responsible", merge rights in GitHub and Devin). Every product has a
"needs you" state, and it sorts first (inferred). On clarification the evidence is strong. Ask early, ask once, ask little, and only when two readings lead to different
work or a fact only the person has is missing. On routing the evidence is also strong. For coding,
one generalist does all the writes. A fresh worker with no shared context does reviews. A
specialist comes only when the same kind of work comes back and no existing profile fits. One
warning sign stays. OpenBot 1.1.0 made every Bot hand each request to a task thread, and 1.1.2
turned task threads off by default so that "every Bot does the work in the conversation". The
entry names a defect as the trigger, 1.1.3 hid the Agents pages and 1.2.0 removed them; the
changelog gives no measured complaint. How each product serves a request from the person's seat is
in `openbot-request-journey.md` and `openmausbot-request-journey.md`.

## 1. Commercial bots

Where the sources allow it, each product follows the same order. Intake, routing, states, done,
clarification, failure, the person's view. Agent HQ (GitHub) has no current docs page in the
reports; section 1.8 gives the little that the sources say.

### 1.1 Grok Bot (xAI)

- A primary Bot "checks in with you on its own and coordinates your other Bots". It is "your main
  point of contact". (documented, https://docs.x.ai/grok-bot/how-grok-bot-works,
  https://docs.x.ai/grok-bot/bots)
- The pattern is "A chief of staff sits on top, with a specialist for each lane".
  (documented, https://x.ai/news/introducing-grok-bot)
- A job gets its own Bot when the same kind of request keeps coming back with its own sources,
  rules or schedule. "Your primary Bot can also create one." To keep the roster small, "Ask before
  creating several Bots". (documented, https://docs.x.ai/grok-bot/how-grok-bot-works,
  https://docs.x.ai/grok-bot/bots)
- Coordinating Bots route "so the user isn't the dispatcher". Each role keeps its own context and
  memory. Tools and skills are shared at account level. (documented,
  https://x.ai/news/designing-grok-bot)
- No plan or brief step is documented. The gate is per action (approval cards), not per plan.
  (inferred, https://docs.x.ai/grok-bot/how-grok-bot-works,
  https://docs.x.ai/grok-bot/chat-and-collaboration)
- Status is per Bot, not per task. The avatar shows "idle, thinking, working, waiting, blocked, or
  done". The sidebar has "Needs attention" and "Unread activity". (documented,
  https://x.ai/news/designing-grok-bot, https://docs.x.ai/grok-bot/settings-and-notifications)
- The designers tried "dashboards, assignment boards, and explicit handoff controls" and dropped
  them, because "each one gave the user more coordination work". Their test is "Did this help
  someone delegate, or did it give them one more thing to manage?" (documented,
  https://x.ai/news/designing-grok-bot)
- When a job ends, the Bot "replies with everything it did" and the avatar goes to "done". No
  close step for the person is documented. (documented, https://docs.x.ai/grok-bot/how-grok-bot-works,
  https://x.ai/news/designing-grok-bot)
- Bots pull the person in when "a decision requires judgment". "Ask first" rules always stop a
  matching action. No limit on how often a Bot may ask is documented. (documented,
  https://x.ai/news/designing-grok-bot, https://docs.x.ai/grok-bot/settings-and-notifications)
- In a group chat the docs recommend "one owner per stage", because parallel handoffs "create
  duplicate work and noisy updates". (documented, https://docs.x.ai/grok-bot/chat-and-collaboration)

### 1.2 OpenAI dots

- A dot is for "an ongoing responsibility". It can "figure out next steps as things change". Each
  member has one personal dot. (documented, https://learn.chatgpt.com/docs/dots,
  https://help.openai.com/en/articles/20001530-getting-started-with-your-dot)
- The dot names its tasks back to the person ("I'm investigating the issue and related reports in
  these tasks"). There is no plan document and no plan approval step. (documented,
  https://learn.chatgpt.com/docs/dots/tasks-and-memory)
- It "can use background agents, start new cloud threads, and create Work or Codex tasks".
  Background agents are hidden. Cloud threads are "separate, visible threads". (documented,
  https://learn.chatgpt.com/docs/dots, https://learn.chatgpt.com/docs/dots/tasks-and-memory)
- Each task "receives instructions and context from your dot for that work". It does not get every
  earlier conversation. (documented, https://learn.chatgpt.com/docs/dots/tasks-and-memory)
- The dot "can check results and send follow-up instructions to tasks it created". It "can decide
  when to pause and wake up to continue work". (documented, https://learn.chatgpt.com/docs/dots)
- "A completed run doesn't by itself confirm that the requested result was achieved or delivered."
  "You remain responsible for deciding whether the work is ready to use." (documented,
  https://learn.chatgpt.com/docs/dots/tasks-and-memory,
  https://learn.chatgpt.com/docs/working-with-agents)
- The person sees one thread with the dot and an Activity view with "In progress", "Scheduled" and
  "Completed". (documented, https://help.openai.com/en/articles/20001530-getting-started-with-your-dot)
- The person sets the threshold, for example "only if a deadline is at risk or you need a
  decision". The rules per action are "Take action without asking", "Take action when you say so",
  "Ask before taking action" and "Hand off to you". The help article names the second one "Take
  action if pre-approved". (documented, https://learn.chatgpt.com/docs/dots/controls,
  https://help.openai.com/en/articles/20001530-getting-started-with-your-dot)

### 1.3 Claude Duet (Anthropic)

- The person uses one main thread. "Give it your whole to-do list." Duet "can answer the quick
  questions right away and turn the rest into tasks". (documented,
  https://academy.claude.com/tutorials/use-claude-duet)
- No page describes a plan that the person approves. Gates sit at single risky actions. No page
  mentions sub-agents; routing goes to tools and connectors. (inferred, absence in
  https://support.claude.com/en/articles/17631495-get-started-with-claude-duet and
  https://claude.com/blog/claude-duet)
- The Tasks tab "shows what Claude Duet is working on and highlights tasks that need your input".
  Each task has its own page, and the person can steer it mid-task. (documented,
  https://support.claude.com/en/articles/17631495-get-started-with-claude-duet,
  https://claude.com/resources/articles/claude-duet-safety-privacy-and-security)
- Two primary sources disagree on who closes a task. The help centre says "only you can mark a task
  as completed". The academy says "it can close the task for you" and "you can reopen it". Both
  have a step where Duet suggests done. (documented,
  https://support.claude.com/en/articles/17631495-get-started-with-claude-duet,
  https://academy.claude.com/tutorials/use-claude-duet)
- Duet stops before it "sends a message, makes a payment, signs a document, or deletes anything".
  "Approval fatigue is a serious issue, because too many requests teach people to tap through
  them." (documented, https://claude.com/resources/articles/claude-duet-safety-privacy-and-security)
- An approval that waits does not stop the task. Duet "finishes the rest of the task and brings the
  approval back to you later". (documented,
  https://support.claude.com/en/articles/17631495-get-started-with-claude-duet)
- Duet posts in the main thread only "when a task is done or needs a decision from you". "You
  can't watch Claude Duet work in its browser or take over the browser." (documented,
  https://support.claude.com/en/articles/17631495-get-started-with-claude-duet)

### 1.4 ChatGPT agent, Work and Goal mode (OpenAI)

- The old agent is retired ("ChatGPT agent is no longer available"). ChatGPT Work runs one
  delegated task. Scheduled tasks run work again. dots track responsibilities (section 1.2).
  (documented, https://help.openai.com/en/articles/11752874-chatgpt-agent,
  https://learn.chatgpt.com/docs/get-started-with-work)
- The brief template has four parts. "Task", "Context", "Actions" ("What may it do independently,
  what needs approval, and when should it pause or stop?") and "Output". A plan before work is
  optional, and the person picks it. (documented, https://learn.chatgpt.com/docs/working-with-agents)
- In Goal mode, "/goal" makes the goal text "both the first prompt and the completion criteria". If
  the goal is unclear, "/plan" lets ChatGPT "interview you". (documented,
  https://learn.chatgpt.com/docs/long-running-work)
- Chats show "Running", "Needs input", "Ready" and "Blocked". The order is needs input, then
  blocked, ready and running. (documented, https://learn.chatgpt.com/docs/pets)
- Work "will always ask for confirmation before consequential actions". "Spoken approval is not
  supported." (documented, https://learn.chatgpt.com/docs/browser,
  https://help.openai.com/articles/20001275)

### 1.5 Devin (Cognition)

- With managed Devins, any session can be "the coordinator" that "scopes
  the work, monitors progress, resolves conflicts, and compiles results" (documented,
  https://cognition.com/blog/devin-can-now-manage-devins). Devin Bots are told "Give a Bot an
  outcome to own, not a task to finish" (documented, https://docs.devin.ai/work-with-devin/bots.md).
- The coordinator tools are "Spin up", "Message", "Monitor ACUs", "Sleep or terminate" and
  "Self-scheduled messages". Each child is "a full Devin, running in its own isolated virtual
  machine". Child sessions start without confirmation by default. (documented,
  https://docs.devin.ai/work-with-devin/advanced-capabilities.md)
- The coordinator is woken when a child "finishes or needs input", "even if it is asleep". It does
  not poll. No automatic stuck detection is described. (documented,
  https://docs.devin.ai/work-with-devin/advanced-capabilities.md)
- API v3 `status_detail` has `working`, `waiting_for_user`, `waiting_for_approval` and `finished`.
  The sidebar groups are Working, Ready, Blocked, Inactive. The Bots view shows "Needs you",
  "Working", "Done" and sorts "Needs you first". (documented, https://docs.devin.ai/v3-openapi.json,
  https://docs.devin.ai/release-notes/2026.md, https://docs.devin.ai/work-with-devin/bots/all-bots.md)
- "Mark done" moves a session to the Done folder "while it keeps running". It is the person's
  filing act. Merge stays with the person ("Review PR", "Merge PR"). (documented,
  https://docs.devin.ai/release-notes/2026.md, https://docs.devin.ai/work-with-devin/bots.md)
- "Needs you" item types are "Decision" ("Pick one of the options. The Bot marks the one it
  recommends."), "Review PR", "Merge PR", "Permission request", "Report" and "FYI". (documented,
  https://docs.devin.ai/work-with-devin/bots.md)
- "A Devin session can propose a new Bot". The Bot is made only after the person approves.
  (documented, https://docs.devin.ai/work-with-devin/bots.md)
- No rule says when to ask during a task. The docs name the main stall cause. "Devin can get stuck
  without a clear path or when faced with too many interpretations." (documented,
  https://docs.devin.ai/essential-guidelines/instructing-devin-effectively.md)

### 1.6 Manus

- "Manus plans the task and runs each step in its sandbox." Plan approval exists only for website
  builds. Mail Manus sends "a confirmation email before starting complex tasks". (documented,
  https://manus.im/docs/introduction/quickstart.md,
  https://manus.im/docs/website-builder/getting-started.md, https://manus.im/docs/features/mail-manus.md)
- In Wide Research a "main controller" splits work into parallel sub-tasks. Each sub-agent is "a
  fully capable, general-purpose Manus instance", with no fixed roles. It is not for "small tasks
  (fewer than 10 items)" or "deeply sequential tasks". (documented,
  https://manus.im/blog/introducing-wide-research, https://manus.im/docs/features/wide-research.md)
- In Parallel Tasks, "The task where you make the request is the main task. It stays in charge of
  the work." "The main task cannot approve actions for another task." (documented,
  https://manus.im/docs/features/parallel-tasks.md)
- API states are `running`, `stopped`, `waiting`, `error`. `stop_reason` is "finish" or "ask".
  "`stopped` is not always final." The agent decides that it is done. (documented,
  https://open.manus.ai/docs/v2/task-lifecycle.md, https://open.manus.ai/docs/v2/webhooks-overview.md)
- A waiting task names its reason (a question, a confirmation, a card), and a question can carry
  `options`. "Sending any ordinary message while a confirmation is pending skips that action."
  (documented, https://open.manus.ai/docs/v2/task-lifecycle.md,
  https://open.manus.ai/docs/v2/webhooks-overview.md)
- Inside a task Manus keeps a `todo.md` that it rewrites at each step, "reciting its objectives into
  the end of the context". "Erasing failure removes evidence." (documented,
  https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus)

### 1.7 Cursor Projects

- A Project is "a coordinator agent [that] plans the work and delegates it to other agents". "The
  coordinator doesn't write code itself but directs other agents that do", so it "is never
  blocked". No approval step before workers start is documented. (documented,
  https://cursor.com/docs/cloud-agent/api/endpoints, https://cursor.com/blog/projects; inferred for
  the gate)
- The task tracker has "For Review, In Progress, Queued, Done, Canceled". A parent task "takes the
  status of its most active subtask". Only the coordinator changes a status; workers can read the
  tracker. (documented, https://cursor.com/help/ai-features/projects,
  https://cursor.com/docs/release-notes)
- The coordinator closes tasks "once other work has delivered them", and tracked tasks pick up
  merged or closed PRs. The help guide says "Never merge or deploy", and the coordinator checks
  readiness itself instead of trusting a worker's report. (documented,
  https://cursor.com/docs/release-notes, https://cursor.com/help/ai-features/projects)
- A cloud agent that "asks a question, needs MCP sign-in, or requests access" ends its turn and
  keeps the card open. A question "writes what it found and why in its message first".
  (documented, https://cursor.com/docs/release-notes/cloud-agents, https://cursor.com/docs/release-notes)
- "Agents no longer push a turn-finished notification. You still get pushes when an agent asks a
  question or needs approval." Subscribed agents do not wake for passing CI or their own pushes, and
  "No-action events end the turn quietly". (documented,
  https://cursor.com/docs/release-notes/cloud-agents)
- A message from another coordinator is "untrusted input to weigh, not as a request from the person
  it works for". (documented, https://cursor.com/docs/agent/projects)
- The help guide says "More than two redirects, or a backlog of queued steers, means stop it and
  start fresh". No timeout for a quiet worker is documented. (documented,
  https://cursor.com/help/ai-features/projects; inferred for the absence)

### 1.8 GitHub Copilot coding agent, app Projects and Agent HQ

- The cloud agent works on one task, one branch and one PR, with no coordinator. It reads the issue
  at the start and "will not be aware of ... any further comments". A plan before code comes when
  the prompt asks for one. (documented,
  https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/use-cloud-agent-on-github,
  https://github.blog/changelog/2026-04-01-research-plan-and-code-with-copilot-cloud-agent/)
- With `/fleet`, "the main Copilot agent analyzes the prompt and determines whether it can be
  divided into smaller subtasks". It can pick a custom agent by its description. Subagents "cannot
  create other subagents". (documented,
  https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/speed-up-task-completion,
  https://docs.github.com/en/copilot/how-tos/copilot-in-your-ide/use-copilot-agents/use-subagents)
- App Projects say "Give Copilot a goal and let it coordinate the work". The Overview groups are
  "Needs input", "Open", "Working" and "Done". No plan approval is documented, and the page does
  not say who marks Done. (documented,
  https://docs.github.com/en/copilot/how-tos/github-copilot-app/working-with-projects; inferred for
  the gaps)
- The cloud agent never asks. "Under cloud agent there is no user, so `ask_user` does not produce a
  useful result." A decision of "ask" "is treated as "deny"". (documented,
  https://docs.github.com/en/copilot/reference/hooks-reference)
- The person merges. "your approval of a Copilot pull request won't count." Agent Merge "does not
  remove the need for human review". Stall detection is the person's job. (documented,
  https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/review-copilot-prs,
  https://docs.github.com/en/copilot/how-tos/copilot-on-github/use-copilot-agents/watch-and-fix-pull-requests,
  https://github.blog/ai-and-ml/github-copilot/how-to-orchestrate-agents-using-mission-control/)
- Agent HQ has no current docs page in the reports. Mission control is "a unified interface for
  managing GitHub Copilot coding agent tasks" across repos (documented,
  https://github.blog/ai-and-ml/github-copilot/how-to-orchestrate-agents-using-mission-control/).
  Claude and Codex as agents that a person can assign come from a search extract only (unverified,
  https://github.blog/changelog/2026-02-04-claude-and-codex-are-now-available-in-public-preview-on-github/).

### 1.9 Google Jules

- "Jules will wind down on December 31, 2026." One task is one agent; there is no coordinator.
  (documented, https://jules.google/docs/changelog, https://jules.google/docs/tasks-repos/)
- The person can "review and approve it before any code changes are made". If the person leaves,
  Jules "will eventually auto-approve the plan". In the API, plans are auto-approved unless
  `requirePlanApproval` is set. (documented, https://jules.google/docs/review-plan/,
  https://jules.google/docs/api/reference/sessions/)
- A Planning Critic reviews "all plans that do not require human intervention". It cut task
  failure rates by 9.5%. (documented, https://jules.google/docs/changelog/2026-01-26-1/)
- The states are `QUEUED`, `PLANNING`, `AWAITING_PLAN_APPROVAL`, `AWAITING_USER_FEEDBACK`,
  `IN_PROGRESS`, `PAUSED`, `COMPLETED` and `FAILED`. Jules retries failed steps, and "After
  multiple retries" marks the task failed. The task page has the plan, an activity feed and a diff.
  (documented, https://jules.google/docs/api/reference/sessions/, https://jules.google/docs/errors/,
  https://jules.google/docs/code/)

### 1.10 OpenAI Codex cloud

- A cloud task starts from a chat. "/plan" lets Codex "investigate and propose an approach before
  editing". The CLI option "Yes, clear context and implement" "hands the full approved plan to the
  fresh session". (documented, https://learn.chatgpt.com/docs/cloud,
  https://learn.chatgpt.com/docs/prompting, https://learn.chatgpt.com/docs/changelog)
- Subagents run when the person asks; with "Ultra", Codex "can proactively delegate". "Codex waits
  until all requested results are available, then returns a consolidated response." (documented,
  https://learn.chatgpt.com/docs/agent-configuration/subagents)
- "A Goal can be active, paused, complete, or budget-limited." "A Goal should not be marked complete
  because the model believes it is probably done." "Reaching a budget limit is not the same as
  completing the objective." (documented,
  https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex)
- After a continuation turn with no tool call, the next continuation is suppressed "so Codex does
  not spin". In non-interactive runs, an action that needs new approval fails and goes back to the
  parent. (documented, https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex,
  https://learn.chatgpt.com/docs/agent-configuration/subagents)

### 1.11 Claude Code subagents, agent teams and Projects

- Projects is "one ongoing conversation where Claude coordinates a stream of related work". The
  docs call it the "coordinator" and the threads "the workers". (documented,
  https://code.claude.com/docs/en/claude-projects.md)
- The coordinator routes each message. A quick question gets a reply in place. New work goes "to a
  new thread or to a thread already working in that area, and Claude tells you which". It "sees
  what threads report back, not every step they take". (documented,
  https://code.claude.com/docs/en/claude-projects.md)
- The go-ahead is a preference that the person sets. The two options are "Propose threads and wait
  for my go-ahead" and "Start these now without asking me to confirm". (documented,
  https://code.claude.com/docs/en/claude-projects.md)
- Overview groups are "Ready for review", "Waiting on you" (failed threads too), "Working",
  "Landing", "Idle" and "Resolved". "Resolved" is set "by you from the thread's menu, by Claude once
  you've taken the last step, such as merging its pull request, or automatically after a week with
  no activity". (documented, https://code.claude.com/docs/en/claude-projects.md)
- The conversation "works from recent messages, recent threads, and project memory rather than its
  full history". (documented, https://code.claude.com/docs/en/claude-projects.md)
- With `/goal`, "completion is decided by a fresh model rather than the one doing the work". A
  check-in is due after 30 minutes of waiting, then after 1 hour, then every 2 hours, with at most
  three idle check-ins. (documented, https://code.claude.com/docs/en/goal.md)
- Subagents cannot ask; `AskUserQuestion` is removed from their tools. A thread's approval waits
  inside the thread. "Telling Claude in the project conversation to go ahead doesn't reach it." A
  message from another agent "doesn't count as your approval". (documented,
  https://code.claude.com/docs/en/sub-agents, https://code.claude.com/docs/en/claude-projects.md,
  https://code.claude.com/docs/en/agent-teams)
- In agent teams, "The lead can stop early too, deciding the team is finished before all tasks are
  actually complete." "Task status can lag." (documented, https://code.claude.com/docs/en/agent-teams)

### 1.12 Factory (Droids)

- The Workstream brief asks the person to "Describe the goal, the constraints, and what done looks
  like", with "Decisions you want to make yourself". In Missions, "Droid will push back, ask
  questions, and iterate with you until the plan is solid". (documented,
  https://docs.factory.com/workstreams/quickstart.md, https://docs.factory.com/missions/planning.md)
- Missions write a "validation contract", "a finite checklist of testable behavioral assertions".
  The roles are an orchestrator, workers with fresh context, and validators that do not fix. The
  fix loop took 2-4 rounds per milestone in the case study. (documented,
  https://factory.com/news/missions-architecture)
- The Tasks tab groups "Waiting on you", "Agents working", "Waiting on agents" and "Done", each
  with sub-states such as "Plan needs approval", "PR ready to merge" and "Fix failed". Merge is the
  person's by default. (documented, https://docs.factory.com/workstreams/tasks.md)
- The orchestrator "asks you when a decision is yours". An agent asks the person "only when the
  question is yours alone to answer". Mission worker permission requests "are now auto-denied".
  (documented, https://docs.factory.com/workstreams/steer.md,
  https://docs.factory.com/changelog/release-notes.md)
- "Subagents now automatically stop after 3 minutes of inactivity." The main Droid can create a
  specialist with `GenerateDroid`; a custom droid cannot. (documented,
  https://docs.factory.com/changelog/release-notes.md, https://docs.factory.com/harness/subagents.md)

### 1.13 Amazon Kiro

- A spec has three files and "You approve each one before the next begins". Quick Spec has no
  gates. (documented, https://kiro.dev/blog/faster-smarter-specs/, https://kiro.dev/docs/specs/)
- The autonomous agent "Coordinates specialized sub-agents: one handles research and planning,
  another writes code, and a verification agent checks output before moving forward". (documented,
  https://kiro.dev/blog/introducing-kiro-autonomous-agent/)
- Its states are Queued, In progress, Needs attention, Completed ("finished the work and opened pull
  requests") and Cancelled. No Failed state is defined. (documented,
  https://kiro.dev/docs/web/using-the-agent/creating-tasks/)
- The Kiro Crew task runner allows up to 3 retries per step and up to 2 re-plans per run. Three
  identical errors mark the step "Loop detected". An independent reviewer session checks each step.
  For subagents, "Silence alone is not treated as proof that work ended". (documented,
  https://kiro.dev/docs/crew/features/task-runner/, https://kiro.dev/docs/crew/features/subagents/)

### 1.14 Microsoft 365 Copilot

- "Cowork carries out the work; you make the decisions." Cowork breaks a request into steps and
  starts at once. It shows the plan first only in GCC. (documented,
  https://learn.microsoft.com/en-us/training/modules/delegate-work-copilot-cowork/3-how-cowork-works,
  https://learn.microsoft.com/en-us/copilot/cowork/use-cowork)
- Task filters are "Needs your input", "In progress", "Complete", "Automations" and "Unread"; the
  FAQ adds "Failed". A question shows choices, and "Skip" means "Cowork continues with the
  information it already has". (documented, https://learn.microsoft.com/en-us/copilot/cowork/use-cowork,
  https://learn.microsoft.com/en-us/copilot/cowork/cowork-faq)
- In Copilot Studio, "The agent selects child and connected agents based on their description". The
  docs say to split into connected agents past "30 to 40 choices of action". A child agent in a
  loop must not ask, because "An unanswered question pauses the loop". (documented,
  https://learn.microsoft.com/en-us/microsoft-copilot-studio/advanced-generative-actions,
  https://learn.microsoft.com/en-us/microsoft-copilot-studio/authoring-add-other-agents,
  https://learn.microsoft.com/en-us/microsoft-copilot-studio/add-agent-child-agent)
- "A missing or incomplete conversational response doesn't establish whether an external operation
  completed." (documented,
  https://learn.microsoft.com/en-us/microsoft-365-copilot/extensibility/orchestrator)

### 1.15 Lindy

- "Tell Lindy what you want back and which files or tools to use." "Ask it anything and it takes
  the request on as a task." Open loops go in one line, as in "Hand it the loop, then forget it."
  (documented, https://docs.lindy.ai/index.md, https://docs.lindy.ai/teammate/home.md,
  https://docs.lindy.ai/start-here/best-practices.md)
- "A precise brief tells Lindy when it's done; an open-ended one doesn't." (documented,
  https://docs.lindy.ai/account-billing/usage.md)
- "Lindy uses a skill's name and description to decide when to read its instructions." No task
  states are documented. (documented, https://docs.lindy.ai/teammate/skills.md; inferred for the
  absence)
- Home is "where you talk to Lindy and see what it's been doing for you", not "a dashboard of
  buttons to configure". No page says who marks a task done. (documented,
  https://docs.lindy.ai/teammate/home.md; inferred for the absence)
- "The more it knows about you, the less it has to ask." Whether it asks "depends on the action,
  where the job runs, and any saved approval settings". (documented,
  https://docs.lindy.ai/start-here/best-practices.md, https://docs.lindy.ai/integrations/overview.md)

### 1.16 Patterns across the products

These are inferred from the bullets above.

- A "needs you" state exists in every product, and it sorts first or has its own filter.
- Approvals gate single actions (send, pay, delete, merge), not plans. A plan gate exists in some
  products (Jules, Kiro specs, Factory Missions, Magentic-UI in section 2). Jules and Kiro also
  give a way around it (the auto-approve timer, Quick Spec).
- A waiting approval does not block the rest of the work (Duet, dots).
- The coding products keep merge with the person. A review state is tied to an open PR (Claude
  Code "Ready for review", Cursor "For Review", Devin "Ready", Kiro "Completed").
- Stall handling is weak in the docs. Explicit rules exist mainly in Claude Code `/goal`, Kiro Crew,
  Codex goals, Factory and the Cursor help guide.

## 2. Frameworks and protocols

### 2.1 Magentic-One ledgers, five questions and a stall counter

The sources are the paper (https://arxiv.org/html/2411.04468) and the autogen source folder
`python/packages/autogen-agentchat/src/autogen_agentchat/teams/_group_chat/_magentic_one/` in
https://github.com/microsoft/autogen.

- An outer loop builds the **Task Ledger**. An inner loop fills a **Progress Ledger** at each step.
  (documented, paper §4)
- The Task Ledger has fixed fact headings. "GIVEN OR VERIFIED FACTS", "FACTS TO LOOK UP", "FACTS
  TO DERIVE", "EDUCATED GUESSES". Then a short bullet plan, with "no requirement to involve all team
  members". (read-in-source, `_prompts.py` `ORCHESTRATOR_TASK_LEDGER_FACTS_PROMPT`,
  `ORCHESTRATOR_TASK_LEDGER_PLAN_PROMPT`)
- The Progress Ledger asks five questions at each step (read-in-source, `_prompts.py`
  `ORCHESTRATOR_PROGRESS_LEDGER_PROMPT`).
  1. "Is the request fully satisfied?"
  2. "Are we in a loop where we are repeating the same requests and / or getting the same responses
     as before?"
  3. "Are we making forward progress?"
  4. "Who should speak next?"
  5. "What instruction or question would you give this team member?"
- The answer is strict JSON. Each field holds `reason` before `answer`, so the model reasons before
  it commits (pydantic `LedgerEntry`). (read-in-source, `_prompts.py`)
- The stall counter goes up 1 when there is no progress, else up 1 when the team is in a loop, else
  down 1 (never below 0). At `max_stalls` the orchestrator re-plans. If `is_request_satisfied` is
  true, it writes the final answer; it alone decides "done". (read-in-source,
  `_magentic_one_orchestrator.py` `_orchestrate_step`) The defaults are `max_turns = 20` and
  `max_stalls = 3` (read-in-source, `_magentic_one_group_chat.py` `MagenticOneGroupChat.__init__`);
  the paper used "≤2 in our experiments" (documented, §4).
- A re-plan must name "the root cause of the failure" and add or update "at least one educated
  guess". Then every agent gets `GroupChatReset`, and only the new ledger carries over. (read-in-source,
  `_prompts.py` `ORCHESTRATOR_TASK_LEDGER_PLAN_UPDATE_PROMPT`, `_magentic_one_orchestrator.py`
  `_reenter_outer_loop`)
- Without the ledgers, "performance drops by 31%" on GAIA validation. The top error codes are
  `persistent-inefficient-actions` and `insufficient-verification-steps` (a task marked complete
  "although necessary criteria were unverified"). (documented, §5.3, §5.4)
- Magentic-One has no step that asks the user. The paper says a system "should be designed to
  pause, and to seek human input" before a high-cost or irreversible action. (documented, §6.3)
- Microsoft Agent Framework keeps this manager and adds `max_reset_count`, a cap on re-plans (sample
  values 10, 3, 2 for rounds, stalls, resets). The person can review a plan, also after a stall
  re-plan. It warns that "it is untested how well the Magentic orchestration will perform outside of
  the original Magentic-One design". (documented,
  https://learn.microsoft.com/en-us/agent-framework/workflows/orchestrations/magentic)

### 2.2 Magentic-UI, the same orchestrator with a person in the loop

- The orchestrator first checks if the task is clear. If not, it sends a "directed question". Then
  it shows a plan, and the person must "Accept" it. A re-plan goes back to the person. (documented,
  https://arxiv.org/html/2507.22358 §3, §6.2)
- The policy is to "interrupt the user as little as possible and only when necessary". The authors
  note "the lack of ground truth signals for when is the right time to interrupt the user".
  (documented, §4, §6.3)
- Each action has an irreversibility level set by the developer. "Always" needs approval, "never"
  runs, "maybe" goes to an LLM judge. (documented, §6.4)
- With a simulated GPT-4o user, GAIA completion went from 30.3% to 51.9%. Help was asked in about
  10% of tasks, about 1.1 times each. With an o4-mini user, 42.6%, help in 4.3% of tasks, 1.7 times
  each. Some users found approvals after plan changes "excessive". (documented, §7.3, §7.4)

### 2.3 Anthropic multi-agent research system

- The lead saves its plan to Memory, because "if the context window exceeds 200,000 tokens it will
  be truncated". (documented, https://www.anthropic.com/engineering/multi-agent-research-system)
- The lead must "coordinate, guide, and synthesize - NOT to conduct primary research yourself". It
  must "NEVER create a subagent to generate the final report". It is told "No clarifications will be
  given ... do not attempt to ask the user questions." (read-in-source,
  https://github.com/anthropics/anthropic-cookbook/blob/main/patterns/agents/prompts/research_lead_agent.md)
- "Each subagent needs an objective, an output format, guidance on the tools and sources to use, and
  clear task boundaries." A vague brief made subagents repeat each other's searches. (documented)
- Done is the lead's judgment on diminishing returns, confidence and time, not a checklist.
  (read-in-source, `research_lead_agent.md` `<important_guidelines>`)
- Multi-agent beat single-agent Opus 4 by 90.2% on an internal research eval, at about 15 times the
  tokens of a chat. "Most coding tasks involve fewer truly parallelizable tasks than research."
  (documented)

### 2.4 Anthropic long-running harnesses

- "Each new session begins with no memory of what came before." The two failures are to do
  everything at once and to declare the job done too soon. (documented,
  https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
- The harness keeps `claude-progress.txt`, a JSON feature list with `passes` (all start false), and
  git commits. Agents may change only `passes`, and only after an end-to-end test "as a human user
  would". JSON is used because the model "is less likely to inappropriately change or overwrite
  JSON files". (documented, same page)
- The 2026 harness agrees a "sprint contract" on what done means before any code. Agents "reliably
  skew positive when grading their own work". "Tuning a standalone evaluator to be skeptical turns
  out to be far more tractable." One app cost 20 min and $9 solo, and 6 h and $200 with the full
  harness. (documented, https://www.anthropic.com/engineering/harness-design-long-running-apps)
- ADaPT splits a task only when the executor fails, and beat ReAct by up to 28.3 points on ALFWorld.
  (documented, https://arxiv.org/html/2311.05772 §3, §5)

### 2.5 A2A task states and Agent Cards

The sources are `specification/a2a.proto`, `docs/specification.md` and
`docs/topics/life-of-a-task.md` in https://github.com/a2aproject/A2A, and
https://a2a-protocol.org/v0.3.0/specification/.

- v1.0 states are `TASK_STATE_SUBMITTED`, `WORKING`, `INPUT_REQUIRED`, `AUTH_REQUIRED`,
  `COMPLETED`, `FAILED`, `CANCELED` and `REJECTED` (plus `UNSPECIFIED`). v0.3 used strings such as
  "input-required". There are three groups. In progress (submitted, working), interrupted
  (input-required, auth-required) and terminal (the other four). (read-in-source, `a2a.proto`
  `enum TaskState`; documented, v0.3.0 spec)
- The serving (worker) agent sets the state. The client can only request `CancelTask`.
  (documented, `specification.md` §3.1)
- "Once a task reaches a terminal state ... it cannot restart. Any subsequent interaction related to
  that task, such as a refinement, must initiate a new task within the same `contextId`."
  (documented, `life-of-a-task.md`)
- An agent asks for more input by moving the task to `input-required`. The life-of-a-task doc uses
  it for ambiguity. (documented, `specification.md` §3.4.3, `life-of-a-task.md`)
- A "hybrid" agent uses messages to agree the scope, and creates a `Task` "once there is committed
  work to execute and observe". (documented, `life-of-a-task.md`)
- An `AgentCard` holds `name`, `description`, `capabilities` and `skills`. An `AgentSkill` holds
  `id`, `name`, `description`, `tags` and `examples`. A2A does not say how a client picks an agent.
  (read-in-source, `a2a.proto`; documented, `agent-discovery.md`)

### 2.6 Supervisor and handoff patterns

- OpenAI Agents SDK. With **agents as tools**, "A manager agent keeps control of the conversation
  and calls specialist agents". With a **handoff**, the specialist "becomes the active agent", sees
  "the entire previous conversation history", and does not hand back. (documented,
  https://github.com/openai/openai-agents-python/blob/main/docs/multi_agent.md, `docs/handoffs.md`)
- The OpenAI practical guide calls the manager pattern "ideal for workflows where you only want one
  agent to control workflow execution and have access to the user". It says "maximize a single
  agent's capabilities first". It names two triggers for human help, failure thresholds and
  high-risk actions; "For a coding agent, this means handing control back to the user". (documented,
  https://cdn.openai.com/business-guides-and-resources/a-practical-guide-to-building-agents.pdf
  pp. 16-18, 31)
- The `langgraph-supervisor` library is archived. Its README recommends "the supervisor pattern
  directly via tools". LangChain subagents are "stateless by design", and "All routing passes
  through the main agent". (read-in-source, https://github.com/langchain-ai/langgraph-supervisor-py;
  documented, https://docs.langchain.com/oss/python/langchain/multi-agent)
- The CrewAI delegate tool says "they know nothing about the task, so share absolutely everything
  you know". (read-in-source,
  https://github.com/crewAIInc/crewAI/blob/main/lib/crewai/src/crewai/translations/en.json)
- Across these frameworks, one owner of the conversation turns workers into tools that return.
  Every LLM router picks from names and descriptions. Only Magentic-One and MAF keep a structured
  status record at each step. (inferred, from the frameworks above)

### 2.7 Google ADK task mode

ADK 2.0 gives a sub-agent one of three modes (documented,
https://github.com/google/adk-docs/blob/main/docs/workflows/collaboration.md).

| Mode | Person in the loop | Return to the parent |
|---|---|---|
| `chat` (default) | Full interaction | Manual (`transfer_to_agent`) |
| `task` | "For clarification only" | Automatic, at `finish_task` |
| `single_turn` | None | Automatic, with the result |

A task-mode agent runs "in its own isolated session branch" and "must be leaf agents". A
coordinator picks sub-agents by their `description`. A loop ends at `max_iterations` or when a
checker sets `escalate=True`. (documented, `collaboration.md`, `docs/workflows/patterns.md`)

## 3. OpenBot and OpenMausBot coordinator mechanics

OpenBot at commit `8b185ee1`, OpenMausBot at commit `9d271c6b9`. Paths are repo-relative. Nothing
was run.

### 3.1 OpenBot (CopilotKit)

- **Warning.** The server is closed, so the task state machine and the `delegate` body are not in
  the repo. Point-of-contact task threads shipped in 1.1.0 and are off by default since 1.1.2. "Task
  threads are off unless you turn them on. No Bot hands a person's request to a task thread any
  more ... Set `OPENBOT_TASK_THREADS=on`". The app agrees (`TASK_THREADS_OFFERED: boolean = false`).
  The same entry says that "since 1.1.0 every Bot, the General and Personal Assistants included,
  handed requests in a person's own conversation to task threads even with Hand work to agents
  off". So it names a defect as the trigger, and the fix turned task threads off for every Bot.
  1.1.3 hid the Agents pages, and 1.2.0 removed them. It gives no measured complaint. The likely
  lesson (inferred) is that a task thread for every request was too much ceremony.
  (documented, `CHANGELOG.md` 1.1.2, 1.1.3, 1.2.0; read-in-source,
  `app/src/lib/bot-agents/queries.ts`)
- A `Task` has `status`, `next` ("One line on what comes next"), `failure`, `canTryAgain`,
  `tryingAgainAt` and `resolvedAt` ("When the person marked it done"). The states are
  `needs_input`, `working`, `ready_for_review`, `failed` and `resolved`. (read-in-source,
  `api/openapi/conversations.yaml` `Task`, `TaskStatus`)
- The Bot can reach `ready_for_review` and no further. Only the person sets `resolved`
  (`resolveTask`), and "a new turn in its conversation opens it again". (read-in-source,
  `resolveTask`, `reopenTask`)
- The model never sees the raw status. `taskStands` maps `ready_for_review` and `resolved` both to
  "done", because "Told `ready_for_review`, a Bot said a finished task 'may be waiting on you'".
  (read-in-source, `shared/orchestration.ts` `taskStands`)
- There is no coordinator loop in the code. Each turn, the Bot answers "in exactly one of these two
  ways, never both". It gives a direct answer, or one line and a `delegate` call.
  `DelegateResult.next` tells the model "what happens next, so it neither waits nor does the work
  itself". (read-in-source,
  `shared/orchestration.ts` `DELEGATING_GUIDANCE`)
- Each goal run is a fresh turn built from stored fields only. The instruction, "Success criteria",
  "Progress so far", the trigger and the event data, with no summary of earlier runs. A run records
  progress with `report_goal_progress`. (read-in-source, `shared/responsibility-turn.ts`
  `buildResponsibilityTurn`)
- An orchestrating Bot has 1 to 20 agents, each with a `description` and skills in the A2A Agent
  Card shape. The model picks; no code scores agents. No tool lets a Bot create a Bot. (read-in-source,
  `api/openapi/agents.yaml` `BotDelegation`, `BotAgentSkill`; documented, `CHANGELOG.md` 1.1.0)
- The report frame says "Your last message is your report". For make, change or send work it asks
  for "one paragraph of at most four sentences". Claude reports fell from 166-252 words to 81-114.
  (read-in-source, `shared/orchestration.ts` `BRIEF_FRAME`, `BRIEF_CLOSE` and the comment above it)
- The ask test says to ask "only when you cannot go on without them". A wrong guess would be hard
  to undo, the readings "would lead to materially different work", or only the person knows.
  "Otherwise make the most reasonable choice, say what you assumed, and carry on." The comment names
  the failure it fixes. "A routine that needed twenty lookups kept stopping to ask its person which
  issue mattered more, and never delivered." (read-in-source, `shared/bot-prompt.ts` `ASK_TEST_LINES`)
- Unattended runs never ask. "Nobody is watching this run ... make the most reasonable choice, say
  what you assumed, and keep going." (read-in-source, `shared/bot-prompt.ts` `ROUTINE_RUN_LINES`)
- The `delegate` call is drawn as the task's card, "updated in place". Subagents fold into one line,
  because three cards beside a search "put five boxes between a question and its answer". The Needs
  you board lists open tasks in the order ready for review, needs input, failed, working.
  (read-in-source, `app/src/lib/copilot/orchestration-tools.tsx`,
  `app/src/components/channels/tool-activity.tsx` `foldable`,
  `app/src/components/needs-you/needs-you.tsx`)

### 3.2 OpenMausBot

- The Chief of Staff is the person's "one point of contact. The bots that report to <person> ...
  are your team: you direct their work, and their incidents come to you". (read-in-source,
  `server/chief-of-staff.ts` `chiefOfStaffPrompt`)
- One `Assignment` record holds every hand-off, as a tree (`rootId`, `parentId`, `depth`). It has
  `origin` ("never changed"), `requester`, `assignee`, `brief`, `doneWhen`, `status`, `result`,
  `evidence` ("What the harness observed ... Never model text") and a question block. An append-only
  event log and one inbox ("The one wake lane") sit beside it. (read-in-source,
  `server/runtime/types.ts` `Assignment`; documented, `docs/runtime-contract.md` §1)
- The states are `queued`, `running`, `needs_input`, `waiting`, `resume`, `completed`, `failed`
  and `cancelled`, with 12 outcomes. No terminal state is the person's alone. `completed` comes
  from the assignee's turn. (read-in-source, `Status`, `server/runtime/runtime.ts`)
- "Wakes happen on terminal outcomes, `needs_input` and `stalled`, never on progress." A parent
  wakes once, with all child reports. A reply of 600 characters or less with no tool call goes to a
  small model that decides ACK or NEEDS; an ACK does not wake the parent. (documented, contract §2
  I9; read-in-source, `server/runtime/status-reply.ts`)
- Each report carries an evidence line ("3 commands, 2 files changed ...") and "That is @bot's own
  account, not verification ... check claims against what was observed". (read-in-source,
  `server/runtime/envelope.ts` `composeResume`, `composeReport`)
- The Chief is told "Say that work is assigned, not completed" and "Do not poll or wait".
  (read-in-source, `server/chief-of-staff.ts` `delegation`)
- Hard limits are depth 4; per root 64 requests, 96 executions and 48 wakes since the last
  progress; 300 turns and 5 failed hand-offs in a row per tree; 4 h with no durable progress; 24 h
  for queued work that never starts. (read-in-source, `server/runtime/types.ts` `DEFAULT_LIMITS`,
  `server/runtime-coordinator.ts` `REQUESTS_PER_ROOT`, `EXECUTIONS_PER_ROOT`,
  `server/runtime/handoff-limits.ts`)
- The goal run is a bounded lead loop of 13 turns, "Odd so the final bounded turn always falls to
  the coordinator". The lead ends each turn with a private JSON envelope (`continue` with `next` and
  `instruction`, or `completed`, `needs-input`, `blocked`). "Do not claim completion unless the
  requested deliverable or answer is present in the conversation." The same assignment 3 times
  gives `blocked`. (read-in-source, `server/group-goal-run.ts` `runGoalRun`)
- The Chief picks from a roster of up to 40 bots. It may "add one with create_bot without asking
  first, then tell the person in one line; they can undo it ... Never add a bot just to look busy".
  At most four per turn. (read-in-source, `server/peer-roster.ts`, `server/chief-of-staff.ts`
  `SPECIALISTS`, `server/drivers/agents-catalog.ts`)
- `coordinate_bots` takes 1 to 4 bots, a `message` of up to 12,000 characters, `done_when` ("the
  teammate is held to it") and a `reason` chip for the person. (read-in-source,
  `server/drivers/agents-catalog.ts`)
- At Full access, a worker's question goes to the requesting bot (`requesterDecides`). A
  `personOnly()` question (sign-in, password, API key, payment and similar) always goes to the
  person. The worker ends with `NEEDS INPUT:`, the question and `Default:`. (read-in-source,
  `server/runtime/questions.ts`, `server/runtime/envelope.ts`)
- Work parked on the person gets one reminder at 24 h and expires at 72 h; "expired is never
  completed". "A sibling waiting on the person does not hold its sibling." (read-in-source,
  `server/runtime-coordinator.ts`; documented, contract §2)
- Two continuations with no good tool call, or 3 identical errors, fail as stalled. A laptop sleep
  is not a stall, because the clock is monotonic. A cut turn reruns once, and never after an outward
  act. (read-in-source,
  `server/runtime/tree.ts`; documented, contract §5)
- The person sees a "Sent to <bot>" row with the reason chip. A thread that a bot opened shows in
  the sidebar only while it works, waits on the person or has an unread reply. (read-in-source,
  `src/components/sidebar-thread-labels.ts`)
- Incidents go to the Chief's "Problems to look at" thread, with at most 2 retries, a mute after 5
  per hour and 6 Chief incident turns per hour. (read-in-source, `server/incidents.ts`)

## 4. Clarification evidence and the distilled policy

All rows are documented in the paper or page named, unless the row says otherwise.

| Finding | Numbers | Source |
|---|---|---|
| Asking helps on vague coding tasks | Up to 74% better than no talk; Claude Sonnet 4 recovers 89% of its full-issue score | Ambig-SWE, https://arxiv.org/html/2502.13069v3 |
| Left alone, models do not ask | "models almost never interact" without a prompt to ask | Ambig-SWE §4 |
| A pushed model over-asks | Sonnet 3.5 false-ask rate 0.00, 0.24, 0.36 as the prompt gets stronger | Ambig-SWE Table 2 |
| A separate "is this under-specified?" step wins | Sonnet 4.5 full 70.80%, vague 54.80%, one agent with an ask tool 61.20%, separate detector 69.40%, "ask up front" 70.40% with 1.02 questions | Ask or Assume, https://arxiv.org/html/2603.26233 |
| One agent that decides mid-task asks late | 43.9% of its questions late, after code changes | Ask or Assume Table 2 |
| A good asker scales with task size | Ask rate 62.4% under 15 min, 78.6% at 1-4 h, 100% over 4 h | Ask or Assume Table 3 |
| Over-asking costs accuracy | One agent asked on 72.73% of items; its pass rate on clear problems fell from 65.58% to 27.45% | HumanEvalComm, https://arxiv.org/html/2406.00215v3 |
| Missing facts are seen, two readings are not | ChatGPT asks on 31.68% of incomplete items, 5.84% of ambiguous items | HumanEvalComm Table 4 |
| Self-judged ambiguity is near chance | ChatGPT best accuracy 57.38 | CLAMBER, https://arxiv.org/html/2405.12063v2 |
| The decision to ask is the bottleneck | 64-91% with all blockers answered; 2-38% when the agent must decide when to ask | HiL-Bench, https://arxiv.org/html/2604.09408v2 |
| Goal facts must come early | Goal pass@3 0.78 at 10% of the run (oracle 0.80, none 0.40); 0.39 at 70-90% | Ask Early, Ask Late, https://arxiv.org/html/2605.07937 |
| Late answers can hurt | Input answer at 90% scores 0.25, below no answer (0.33); wasted compute 38.4% to 52.9% | Ask Early, Ask Late Table 4, §5.2 |
| A behaviour test is a better trigger | ClarifyGPT (sample solutions, ask if they disagree) took GPT-4 from 68.02% to 75.75%; KnowNo needs 10-24% less help | https://arxiv.org/abs/2310.10996, https://ar5iv.labs.arxiv.org/html/2307.01928 |
| Why a real coding agent stops | Choice of approach 35%, diagnostics 21%, vague request 13%, credentials 12%, approval 11%; humans interrupt most for missing context (32%) | https://www.anthropic.com/research/measuring-agent-autonomy |
| Real agents rarely ask | Claude Code asks in 3.0-3.2% of turns | SWE-chat, https://arxiv.org/html/2604.20779 |
| A few questions go far | Magentic-UI asked in 4-10% of tasks and lifted GAIA from 30.3% to 42.6-51.9% | https://arxiv.org/html/2507.22358 §7.3 |
| People tire, and their answers are noisy | Users answered 11-21 questions; 12-17% of answers were wrong | https://arxiv.org/abs/2008.00279 |
| The question tool is built for batches | `AskUserQuestion` takes 1-4 questions, 2-4 options each, plus "Other" | https://code.claude.com/docs/en/agent-sdk/user-input |

No source tests one batch against one question at a time, and no source puts a money or time price
on one question. The batching rules rest on indirect evidence (see Not checked).

**The distilled policy.** These rules distil the findings above. Each rule names the number that
supports it.

1. Before delegating, run an explicit "is this under-specified?" check (69.40% against 61.20%).
2. Ask about the goal and hard constraints up front (0.78 at 10% of the run, nothing at 70%).
3. Write down the possible readings. Ask only if two lead to different results (5.84% against
   31.68%; CLAMBER near chance). Prefer a behaviour test, such as two plans that disagree.
4. Ask before an irreversible or high-stakes act, and after repeated failure (OpenAI guide;
   Magentic-UI action guards).
5. Ask for what only the person has. That is credentials, access, preferences, or a real trade-off
   (35%, 12% and 11% of stops).
6. Scale the ask rate with size and stakes. Show the plan for a big goal, not for a small one.
7. Do not ask what a read-only check can find in the repository, the logs or an earlier answer.
8. Do not ask on a clear task just to be safe (65.58% to 27.45%).
9. Late in a run, pick a default, say so, and go on (0.25 against 0.33).
10. Send one batch up front, at most 3 or 4 questions, in the order goal, constraints, inputs
    (1.02 questions matched the best scaffold).
11. Mid-run, ask at once only for a goal, a constraint or an irreversible act. Queue the rest with a
    stated default.
12. Never block other work on a question. Park only the blocked task.
13. Phrase each question as a decision with 2 to 4 options, a marked default, and what happens with
    no answer.
14. Do not ask the same thing twice. Store the answers.
15. Restate the resolved spec in one line in the brief, because asking well and using the answer
    well are separate skills (ClarifyCoder, https://arxiv.org/html/2504.16331v2).

## 5. Specialists against one generalist

All rows are documented in the source named.

| Finding | Numbers | Source |
|---|---|---|
| Multi-agent gives no general gain | 260 configurations, mean change -0.3% | Kim et al., https://arxiv.org/html/2512.08296 |
| Coding and sequential work get worse | SWE-bench Verified -2.1% to -14.9% for every multi-agent setup; PlanCraft -39.1% to -70.0% | Kim et al. §4.2 |
| Parallel work gets better | Finance-Agent +80.8% (centralized); BrowseComp-Plus +9.2% (decentralized) | Kim et al. §4.2 |
| A strong single agent saturates | Above about 45% single-agent success, more agents give negative returns | Kim et al. §4.3 |
| A single agent is cheaper | Successes per 1K tokens 67.7 single against 21.5 centralized; overhead 58% to 515% | Kim et al. Table 5 |
| Research is the exception | +90.2% over single Opus 4 at about 15 times the tokens of chat | https://www.anthropic.com/engineering/multi-agent-research-system |
| Verification fails often | About 23.5% of failures are verification; an objective check added +15.6% | MAST, https://arxiv.org/html/2503.13657 |
| Writes stay single-threaded | Extra agents "contribute intelligence rather than actions"; a reviewer with no shared context finds about 2 bugs per PR, 58% severe | https://cognition.com/blog/multi-agents-working |
| One agent with skills matches a team | Average +0.7% accuracy, -53.7% tokens | https://arxiv.org/html/2601.04748v1 |
| Too many or look-alike skills break routing | Over 95% right at 20 skills, about 20% at 200; one look-alike cuts 7-30%; two-stage routing keeps 72-85% | Same paper §5 |
| Tool overload has no fixed number | Some manage "more than 15 well-defined, distinct tools", others fail with "fewer than 10 overlapping tools" | OpenAI practical guide p. 16 |
| A library of specialists pays | GAIA 18.18 with no library, 29.09 with agents, 40.60 with agents and tools | Captain Agent, https://arxiv.org/html/2405.19425 |
| Captain Agent creates only on a miss | Embedding top-k per role, then an LLM picks one or says "None"; only "None" creates a new agent | Captain Agent |
| A long, warm context degrades | Multi-turn performance 39% lower than single-turn | https://arxiv.org/abs/2505.06120 |
| Warm and fresh both have a gain | Stateful patterns "save 40-50% of calls on repeat requests"; stateless subagents use "67% fewer tokens" | https://docs.langchain.com/oss/python/langchain/multi-agent |

**The distilled routing policy.** These rules distil the findings above.

1. Start with one worker that has tools and skills. For coding, keep all writes in one worker.
2. Before a split, try one prompt template and clearer, distinct skill descriptions.
3. Spawn a fresh worker for an independent review with only the diff and the goal, for
   self-contained read-heavy side work, or when the warm context is long or polluted.
4. Reuse the warm worker for follow-ups on the same files and decisions. After a re-plan, reset or
   re-brief it.
5. Keep a library of specialist profiles. Create a new one only when none fits, and merge
   look-alikes.
6. A separate specialist is worth it only for a different model, a context it must not see, private
   or long-lived memory, tool limits, or a skill set so large that one worker picks wrong.
7. Keep a specialist's name, definition, skills and notes. Start its context fresh for each task.
8. Route by an LLM over short, distinct descriptions. Past a few dozen, route in two stages.

No source compares a persistent named specialist with a per-task worker on the same tasks, and no
source gives a tested context length for "spawn fresh" (see Not checked).

## 6. What this means for hage

The design `docs/research/hage-coordinator-bot.md` turns this evidence into a proposal. Its eleven
findings in "What the research says" (numbered 0 to 10) map to this note. Coding tools already ship
this shape (sections 1.5, 1.7, 1.11, 1.12). One owner and workers that return (2.6, 2.7). State in
records (2.1, 2.4, 3.1). The five questions and the stall counter (2.1). Done with evidence and a
person (1, 2.4, 3). Evidence beside the worker's words (3.2). Clarification (4). Specialists (5). A
worker's approval stays with that worker (1.6, 1.7, 1.11). Folded workers (1, 3). The OpenBot
warning (3.1).

The hage rules study (32 rules, with code paths) gives this net result. A coordinator built as an
**agent session** breaks few rules. It needs a Drive grant for one session only, honest attribution
of its Drive prompts (sender and hop), and a goal record that stores only the person's words. A
coordinator built as **hage code** breaks core premises. Assistant code would direct sessions, hage
code would store model output, triggers would come from more than the clock (ADR 0010), and hage
would stop being "a gate, not a policy engine" (#29). The design proposes the agent session, and
that is its open decision 6. Four rules must not bend in any design. Only the person answers an
ask, or an acting rule that the person wrote, for a Question ask (ADR 0006). hage never decides
that work is done, and only the person closes a task (ADR 0013). No stored inference as fact. The
person sees every agent message.

Two later research results on map #769 continue this section. For finding 5,
`docs/research/agent-evidence.md` (#770, closed) recommends hage's own git check against a base
commit taken when an assignment starts, shown beside what the agent's records show. The grilling
#772 decides. For the Assistant, `docs/research/assistant-and-bot.md` (#771, closed) recommends one
front door with two roles. The Bot session is the only voice. The Assistant's code stays, and it
keeps its work for the sessions that you run yourself. The grilling #774 decides.

At the charting of map #769, the owner decided that the first release has no specialists. One
generalist worker does the writes, as rule 1 of the routing policy in section 5 says.

## Not checked

- Agent HQ (GitHub). No current docs page under that name; only the mission control blog and a
  search extract. Grok Bot routing, where one page says the primary Bot "can pass work to a
  specialist Bot" and the Bots page describes no automatic routing.
- Products. Devin MultiDevin (the page returns 404) and whether a Devin Bot can delegate to another
  Bot. Manus task states in the app, sub-agent failure handling and the Manus 2.0 year. Factory named
  droids (third-party pages only) and Mission retry numbers. Cursor's full status list and how a
  coordinator sees a quiet worker. GitHub `/fleet` internals and who marks a Projects item Done. The
  Jules auto-approve timer. Codex current cloud task states. Kiro autonomous "Failed" state and its
  notifications. Push notifications for Cowork. Lindy Goals and To-dos. Duet's closing rule (two
  pages disagree).
- Frameworks. Magentic-UI orchestrator prompts (the paper only, read in part). MAF from the doc
  page, not the source. The Anthropic research "Memory" format (not published). Claude Code
  cross-session task lists (third-party only).
- Clarification. ClarEval, AskToAct and HumanAgencyBench numbers (snippets only). A direct test of
  one batch against one question at a time. A price for one question.
- Routing. A head-to-head test of a persistent specialist against a per-task worker. A tested
  context length for "spawn fresh".
- OpenBot. The closed server holds the `delegate`, `follow_up` and `stop` bodies. Not known are
  whether a task report starts a Bot turn, who writes `Task.next`, the retry and expiry rules, and
  any measured complaint behind turning task threads off in 1.1.2.
- OpenMausBot. The Team Board code (docs only), the room decision model internals, and `runtime.ts`
  line by line.
- Nothing was built, run or measured. The numbers are source constants, doc text or paper tables.
  The repos' measured figures (report word counts) are their own comments, not reproduced.

## Sources

Read on 2026-11-28. Each claim above names its own URL or path; this list joins them.

**Commercial products.**

- Grok Bot. https://x.ai/news/introducing-grok-bot, https://x.ai/news/designing-grok-bot, https://docs.x.ai/grok-bot/how-grok-bot-works, https://docs.x.ai/grok-bot/bots, https://docs.x.ai/grok-bot/chat-and-collaboration, https://docs.x.ai/grok-bot/settings-and-notifications
- OpenAI dots, ChatGPT and Codex. https://learn.chatgpt.com/docs/dots, https://learn.chatgpt.com/docs/dots/tasks-and-memory, https://learn.chatgpt.com/docs/dots/controls, https://help.openai.com/en/articles/20001530-getting-started-with-your-dot, https://help.openai.com/en/articles/11752874-chatgpt-agent, https://help.openai.com/articles/20001275, https://learn.chatgpt.com/docs/get-started-with-work, https://learn.chatgpt.com/docs/working-with-agents, https://learn.chatgpt.com/docs/long-running-work, https://learn.chatgpt.com/docs/pets, https://learn.chatgpt.com/docs/browser, https://learn.chatgpt.com/docs/cloud, https://learn.chatgpt.com/docs/prompting, https://learn.chatgpt.com/docs/changelog, https://learn.chatgpt.com/docs/agent-configuration/subagents, https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex
- Claude Duet. https://academy.claude.com/tutorials/use-claude-duet, https://support.claude.com/en/articles/17631495-get-started-with-claude-duet, https://claude.com/resources/articles/claude-duet-safety-privacy-and-security, https://claude.com/blog/claude-duet
- Lindy. https://docs.lindy.ai/index.md, https://docs.lindy.ai/teammate/home.md, https://docs.lindy.ai/start-here/best-practices.md, https://docs.lindy.ai/account-billing/usage.md, https://docs.lindy.ai/teammate/skills.md, https://docs.lindy.ai/integrations/overview.md
- Devin. https://cognition.com/blog/devin-can-now-manage-devins, https://docs.devin.ai/work-with-devin/bots.md, https://docs.devin.ai/work-with-devin/bots/all-bots.md, https://docs.devin.ai/work-with-devin/advanced-capabilities.md, https://docs.devin.ai/v3-openapi.json, https://docs.devin.ai/release-notes/2026.md, https://docs.devin.ai/essential-guidelines/instructing-devin-effectively.md
- Manus. https://manus.im/docs/introduction/quickstart.md, https://manus.im/docs/website-builder/getting-started.md, https://manus.im/docs/features/mail-manus.md, https://manus.im/blog/introducing-wide-research, https://manus.im/docs/features/wide-research.md, https://manus.im/docs/features/parallel-tasks.md, https://open.manus.ai/docs/v2/task-lifecycle.md, https://open.manus.ai/docs/v2/webhooks-overview.md, https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus
- Cursor. https://cursor.com/docs/agent/projects, https://cursor.com/blog/projects, https://cursor.com/docs/cloud-agent/api/endpoints, https://cursor.com/docs/release-notes, https://cursor.com/docs/release-notes/cloud-agents, https://cursor.com/help/ai-features/projects
- GitHub Copilot and Agent HQ. https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/use-cloud-agent-on-github, https://github.blog/changelog/2026-04-01-research-plan-and-code-with-copilot-cloud-agent/, https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/speed-up-task-completion, https://docs.github.com/en/copilot/how-tos/copilot-in-your-ide/use-copilot-agents/use-subagents, https://docs.github.com/en/copilot/how-tos/github-copilot-app/working-with-projects, https://docs.github.com/en/copilot/reference/hooks-reference, https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/review-copilot-prs, https://docs.github.com/en/copilot/how-tos/copilot-on-github/use-copilot-agents/watch-and-fix-pull-requests, https://github.blog/ai-and-ml/github-copilot/how-to-orchestrate-agents-using-mission-control/, https://github.blog/changelog/2026-02-04-claude-and-codex-are-now-available-in-public-preview-on-github/ (search extract)
- Jules. https://jules.google/docs/changelog, https://jules.google/docs/tasks-repos/, https://jules.google/docs/review-plan/, https://jules.google/docs/api/reference/sessions/, https://jules.google/docs/changelog/2026-01-26-1/, https://jules.google/docs/errors/, https://jules.google/docs/code/
- Claude Code. https://code.claude.com/docs/en/claude-projects.md, https://code.claude.com/docs/en/goal.md, https://code.claude.com/docs/en/sub-agents, https://code.claude.com/docs/en/agent-teams, https://code.claude.com/docs/en/agent-sdk/user-input
- Factory. https://docs.factory.com/workstreams/quickstart.md, https://docs.factory.com/missions/planning.md, https://factory.com/news/missions-architecture, https://docs.factory.com/workstreams/tasks.md, https://docs.factory.com/workstreams/steer.md, https://docs.factory.com/changelog/release-notes.md, https://docs.factory.com/harness/subagents.md
- Kiro. https://kiro.dev/docs/specs/, https://kiro.dev/blog/faster-smarter-specs/, https://kiro.dev/blog/introducing-kiro-autonomous-agent/, https://kiro.dev/docs/web/using-the-agent/creating-tasks/, https://kiro.dev/docs/crew/features/task-runner/, https://kiro.dev/docs/crew/features/subagents/
- Microsoft 365 Copilot. https://learn.microsoft.com/en-us/copilot/cowork/use-cowork, https://learn.microsoft.com/en-us/copilot/cowork/cowork-faq, https://learn.microsoft.com/en-us/training/modules/delegate-work-copilot-cowork/3-how-cowork-works, https://learn.microsoft.com/en-us/microsoft-copilot-studio/advanced-generative-actions, https://learn.microsoft.com/en-us/microsoft-copilot-studio/authoring-add-other-agents, https://learn.microsoft.com/en-us/microsoft-copilot-studio/add-agent-child-agent, https://learn.microsoft.com/en-us/microsoft-365-copilot/extensibility/orchestrator

**Frameworks and protocols.** https://arxiv.org/html/2411.04468; https://github.com/microsoft/autogen (`_magentic_one/_prompts.py`, `_magentic_one_orchestrator.py`, `_magentic_one_group_chat.py`); https://learn.microsoft.com/en-us/agent-framework/workflows/orchestrations/magentic; https://arxiv.org/html/2507.22358; https://www.anthropic.com/engineering/multi-agent-research-system; https://github.com/anthropics/anthropic-cookbook/blob/main/patterns/agents/prompts/research_lead_agent.md; https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents; https://www.anthropic.com/engineering/harness-design-long-running-apps; https://arxiv.org/html/2311.05772; https://github.com/a2aproject/A2A (`specification/a2a.proto`, `docs/specification.md`, `docs/topics/life-of-a-task.md`, `docs/topics/agent-discovery.md`); https://a2a-protocol.org/v0.3.0/specification/; https://github.com/openai/openai-agents-python (`docs/multi_agent.md`, `docs/handoffs.md`); https://cdn.openai.com/business-guides-and-resources/a-practical-guide-to-building-agents.pdf; https://github.com/langchain-ai/langgraph-supervisor-py; https://docs.langchain.com/oss/python/langchain/multi-agent; https://github.com/crewAIInc/crewAI (`lib/crewai/src/crewai/translations/en.json`); https://github.com/google/adk-docs (`docs/workflows/collaboration.md`, `docs/workflows/patterns.md`).

**Clarification.** https://arxiv.org/html/2502.13069v3; https://arxiv.org/html/2603.26233; https://arxiv.org/html/2406.00215v3; https://arxiv.org/html/2405.12063v2; https://arxiv.org/html/2604.09408v2; https://arxiv.org/html/2605.07937; https://arxiv.org/abs/2310.10996; https://ar5iv.labs.arxiv.org/html/2307.01928; https://arxiv.org/html/2504.16331v2; https://www.anthropic.com/research/measuring-agent-autonomy; https://arxiv.org/html/2604.20779; https://arxiv.org/abs/2008.00279.

**Specialists.** https://arxiv.org/html/2512.08296; https://arxiv.org/html/2503.13657; https://cognition.com/blog/multi-agents-working; https://arxiv.org/html/2601.04748v1; https://arxiv.org/html/2405.19425; https://arxiv.org/abs/2505.06120.

**Repos.** https://github.com/CopilotKit/OpenBot at `8b185ee1`, with `CHANGELOG.md` (1.1.0, 1.1.2, 1.1.3, 1.2.0), `api/openapi/conversations.yaml`, `api/openapi/agents.yaml`, `shared/orchestration.ts`, `shared/responsibility-turn.ts`, `shared/bot-prompt.ts`, `app/src/lib/bot-agents/queries.ts`, `app/src/lib/copilot/orchestration-tools.tsx`, `app/src/components/channels/tool-activity.tsx` and `app/src/components/needs-you/needs-you.tsx`. OpenMausBot at `9d271c6b9`, with `docs/runtime-contract.md`, `server/chief-of-staff.ts`, `server/runtime/types.ts`, `server/runtime/runtime.ts`, `server/runtime/status-reply.ts`, `server/runtime/envelope.ts`, `server/runtime/questions.ts`, `server/runtime/tree.ts`, `server/runtime/handoff-limits.ts`, `server/runtime-coordinator.ts`, `server/group-goal-run.ts`, `server/peer-roster.ts`, `server/drivers/agents-catalog.ts`, `server/incidents.ts` and `src/components/sidebar-thread-labels.ts`.

**hage.** `docs/research/hage-coordinator-bot.md`, `GLOSSARY.md`, ADR 0002, 0006, 0008, 0010 and 0013, `app/src/hage/grants.py`; issues (#29), (#163), (#254), (#397), (#757), (#758).
