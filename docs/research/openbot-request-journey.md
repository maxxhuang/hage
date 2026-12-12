# Research: how CopilotKit OpenBot serves a request, from the person's seat

Date: 2026-11-28. Related: [openbot-memory-and-learning.md](openbot-memory-and-learning.md) (the
system view of the same repo), [bot-memory-and-learning.md](bot-memory-and-learning.md),
[hage-coordinator-bot.md](hage-coordinator-bot.md),
[coordinator-bot-prior-art.md](coordinator-bot-prior-art.md).

**Question.** hage plans a coordinator Bot. The person talks to one Bot about a request. The Bot
hands parts to workers, tracks them, and asks the person only when it must. The earlier note read
OpenBot from the system's side. This note reads it from the person's side. What does the person do
and see, step by step, from the moment they type a request to the moment it is closed? Where does
the product say why it works that way? What did it change because people were confused? What
should hage take, and where would that break a hage rule?

Evidence tags:

- **documented**: a repo doc, an API spec or `CHANGELOG.md` says so.
- **read-in-source**: read in the repo's code. The path and the component, function or constant
  are given.
- **unverified**: inferred, not checked, or said only by a comment that describes closed code.

Repo: https://github.com/CopilotKit/OpenBot at commit `8b185ee1` (2026-11-27). All paths are
repo-relative. Nothing was built or run. The server and CopilotKit Intelligence are not in the
repo, so a claim about server behaviour is **documented** at best. The UI strings are inline in
the components. The repo has no i18n files (search: `git ls-files` filtered for `locale`, `i18n`,
`translations`, `strings`; no UI string file came back). A quote below is exact. Where a string has
a variable, the variable is in braces, for example `{Bot}`.

**One default, one option.** Since 1.1.2, task threads are off unless the server sets
`OPENBOT_TASK_THREADS=on` (documented, `CHANGELOG.md` 1.1.2). Since 1.2.0 there are "No more
Agents pages" (documented, `CHANGELOG.md` 1.2.0). So the default journey today is one
conversation, where the Bot does the work itself and may fold parts into subagents. The task card
and task thread journey is opt-in. This note describes the default first, and the task-thread
journey where it differs. Both matter for hage, because hage workers are separate sessions.

## Summary

| Step | What the person sees | Where | Evidence |
|---|---|---|---|
| Front door | "Start a conversation", a box that says "Ask anything", and "OpenBot picks the right Bot. Type `@` to choose one." | Home (`app/src/routes/_authed/_app/index.tsx`) | read-in-source |
| Choose before typing | Nothing is required. A Bot (`@`) and a model ("Model: {label}") are optional | Home composer | read-in-source |
| First seconds | The conversation opens at once, the header reads "Picking a Bot", then a "Thinking" line | `start.$startId.tsx`, `chat-transcript.tsx` `Thinking` | read-in-source |
| Work under way | One shimmering line per tool call; steps fold into a summary; subagents fold into "Working on {n} subtasks…" | `tool-line.tsx`, `tool-activity.tsx`, `subtask-step.tsx` | read-in-source |
| Hand-off (opt-in) | One line ("On it, I'll …"), then a task card with "Working" and "Open thread" | `shared/orchestration.ts`, `tasks/task-thread.tsx` | read-in-source |
| A question | A drawer above the box, "{Bot} is waiting on your answer", options and "Or answer in your own words" | `approvals/question-notice.tsx` | read-in-source |
| An approval | A card with "Allow once", "Allow for this conversation", "Always allow here", "Deny" | `approvals/inline-approval.tsx`, `docs/approvals.md` | read-in-source, documented |
| Steering | A message typed during a turn shows as the person's bubble marked "Queued", with "Send now" and "Remove" | `chat-transcript.tsx`, `composer/queue.ts` | read-in-source |
| Away | A push when the conversation is still unread 45 seconds after the run ends | `CHANGELOG.md` 1.2.0 | documented |
| What waits | A sidebar badge, "{n} things need you", and the "Needs you" board | `bot-profile/attention.tsx`, `needs-you/board.tsx` | read-in-source |
| Result | The answer in the conversation; for a task, the whole report under its card | `shared/orchestration.ts` `resultForConversation` | read-in-source |
| Closing | "Mark done" and "Reopen" on a task row; only the person marks done | `tasks/task-row.tsx`, `api/openapi/conversations.yaml` | read-in-source, documented |
| Failure | "Couldn't finish: {reason}.", "Waiting to try again at {time}", "Try again" | `lib/tasks/queries.ts`, `tasks/task-thread.tsx` | read-in-source |
| Coming back | Home is "the greeting and the composer and nothing else", plus "{Bot} is working" while a turn runs | `channels/working-now.tsx` | read-in-source |
| Recurring | A routine row "{Bot} · {schedule} · Acts"; a firing reads "Routine ran." | `routines/routines-list.tsx`, `chat-transcript.tsx` | read-in-source |

**Main result.** OpenBot keeps the person in one place, the conversation. It answers at once, shows
work as folded lines, pins an open question above the box, and never folds away something that
waits on the person. It counts only what blocks a Bot. Only the person marks a task done. The
product moved away from showing delegation. 1.1.0 put a card and a thread on each handed-off
request. 1.1.2 turned task threads off by default, 1.1.3 hid the Agents pages, and 1.2.0 removed
them: "A person has Bots and picks their model". The changelog states the trigger for 1.1.2 as a
defect. It gives no measured complaint. The weak parts for a coordinator are these. A question
never times out and nothing reminds the person. The card word "Done" covers a result that the
person has not checked. There is no "since you were away" digest.

## 1. Front door

**Surfaces.**

| Surface | Where the person types | Which Bot gets it | Evidence |
|---|---|---|---|
| Web, Home | A box with the placeholder "Ask anything" ("Listening…" while dictation listens) | OpenBot picks, unless the person types `@` | read-in-source, `channels/composer/composer.tsx` `placeholder`; `index.tsx` |
| Web, new conversation (sidebar +) | The same box. To: reads "OpenBot picks the right Bot, or choose one…" | OpenBot picks, or the Bots in To:. Two or more Bots make a group | read-in-source, `routes/_authed/_app/channel/new.tsx`; documented, `CHANGELOG.md` 1.2.0 |
| Web, a conversation | The box in that conversation | That conversation's Bot. In a group, "`@Name` in the composer addresses one Bot; otherwise every Bot answers, one after another" | read-in-source, `channels/group-chat.tsx` header |
| Desktop | The same web app in a Tauri shell. Folders on the person's machine become part of the Bot's computer | As web | documented, `docs/how-openbot-works.md` step 6; `desktop/` listed, not read |
| Phone | A conversation screen with the placeholder "Message this Bot" | The Bot of that conversation | read-in-source, `mobile/app/conversation.tsx` |
| Slack, Teams, text | "Continue a conversation from Slack." (also Microsoft Teams, and text message) | The Bot of the linked conversation. "In a Slack or Teams channel that others can read, the Bot replies to you in a direct message." | read-in-source, `delivery/reaching-you.tsx` |
| Browser extension | Not a front door. It is the "OpenBot Recorder" (`@openbot/recorder-extension`), which records a demonstration | None | read-in-source, `extension/package.json`, `extension/src/pages/popup/` |

**Which Bot.** The person does not have to pick one. The hint under the Home box says "OpenBot picks
the right Bot. Type `@` to choose one." The comment beside it gives the reason: "a message that
silently reaches somebody you did not choose is the kind of surprise that costs trust the first
time it happens" (read-in-source, `index.tsx`). The spec for the router says: "Say which of the
caller's Bots should answer a message that names none: the Bot the message mentions, the one whose
role fits it, or the caller's default when nothing decides" (documented,
`api/openapi/conversations.yaml` `routeConversationMessage`). 0.3.0 says the router is a small model
call (`claude-haiku-5-5` or `gpt-6-luna`) on the deployment's key (documented, `CHANGELOG.md`
0.3.0). If routing cannot run, the message goes to the default Bot. Two cases stop the send instead.
A `/` skill goes only to a Bot that has it. A name that fits two Bots is refused, "and the person
must choose" (read-in-source, `app/src/lib/channels/start.ts` `pickBotFor`). The personal edition
starts with one Bot, the Personal Assistant (documented, `docs/personal-edition.md`).

**The route is not shown in the conversation.** The router returns a `reason`, but the start code
reads only the Bot id. The reason shows only in the audit trail, as "Sent to the Bot it was meant
for", "Sent to the default Bot" or "The person chose this Bot" (read-in-source, subagent read of
`app/src/lib/channels/route.ts` and `audit/audit-cells.tsx`; the audit strings are **unverified** by
me). The person learns who answers when the header changes from "Picking a Bot" to the Bot's name.

**What the person may choose.** A model picker sits in the box. It starts on the default and reads
"Model: {label}". A Bot that picks its own model gets a toast: "{Bot} picks its own model, so it
doesn't use the one you picked." (read-in-source, `index.tsx` `sayModelNotUsed`;
`composer/model-picker.tsx`). For a new person, four starter tasks sit above the box, for example
"Triage my inbox" and "Build a trip budget" (read-in-source, `starter-tour/suggestions.ts`).

**What the person reads first.** The heading is "Start a conversation". On a first visit with a
known name, the heading reads "Hi {name}, what would you like to work on?" instead (read-in-source,
`app/src/lib/auth/greeting.ts` `firstConversationGreeting`).

## 2. First response

**The first second.** Send opens a placeholder conversation at once, before a Bot is picked. Its
header reads "Picking a Bot" (read-in-source, `routes/_authed/_app/start.$startId.tsx`;
`channels/conversation-view.tsx`). A test pins it: "send opens the placeholder at once, before a
Bot is picked or a channel made" (read-in-source, `app/tests/home-fallback-routing.test.tsx`). The
earlier screen "did nothing visible for seconds" (read-in-source, `lib/channels/pending-start.ts`
header). 0.3.0 says a start that fails "returns you to home with the message in the box and the
reason under it" (documented, `CHANGELOG.md` 0.3.0).

**Before the first word.** A shimmering "Thinking" line shows, with `role="status"`. The reason is
in the code: "Between pressing send and the first token there was `aria-busy` and nothing else
... a Bot that is thinking is indistinguishable from a Bot that failed silently" (read-in-source,
`channels/chat-transcript.tsx` `Thinking`).

**While it works.**

- The answer streams at a steady pace a little behind what has arrived, at least 90 characters a
  second, "so it reads as being written" (read-in-source, `channels/paced-reveal.ts`).
- Each tool call is one line. "While it is still running the text shimmers, which is the only
  signal that the Bot is working on something with nothing to show yet" (read-in-source,
  `channels/tool-line.tsx`). A done line can read "{label}, didn't work", "{label}, interrupted",
  "{label}, not done yet" or "{label}, done by you".
- Steps fold into one summary line, such as "read 3 files" or "searched the web". Subagents fold
  into "Working on a subtask…" or "Working on {n} subtasks…" (read-in-source,
  `channels/tool-activity.tsx`).
- Work that another actor does shows as a status row: "Asking {Bot}…" or "{Bot} is running a
  routine…" (read-in-source, `channels/channel-work.tsx`).
- The Bot talks in plain words. 1.1.0 told Bots "never to name a tool, a function or an app
  action's code name", so a reply says "the Teams post didn't go through", not "No such tool
  available" (documented, `CHANGELOG.md` 1.1.0).

**Small and large.** A small request shows "Thinking", maybe one tool line, then the answer. A large
one shows folded step lines and subtask rows, up to 10 subagents at once and 100 in one answer
(documented, `CHANGELOG.md` 1.1.0; read-in-source, `shared/subagent.ts`). With task threads on, a
large request gets one line and a task card (section 4). I found no rule that the Bot states a plan
before work done in the conversation. The one-line opener is a rule only for a hand-off (search:
`what it will do`, `before it starts`, `plan first`, `says its plan` in `CHANGELOG.md` and
`docs/`; the only hit is 1.1.0 on task hand-off).

**The task-thread change, version by version.**

| Version | What the person saw | Reason the changelog states | Evidence |
|---|---|---|---|
| 1.1.0 | "It says in a line what it will do, and a task card follows in the conversation." A Bot's Agents page got a **Hand work to agents** switch. "Off, it works as before, and every existing Bot starts off." | Keep the conversation short. "Bots are told to hand off only work the person asked for." | documented, `CHANGELOG.md` 1.1.0 "A Bot hands work to tasks and agents" |
| 1.1.2 | "No Bot hands a person's request to a task thread any more: every Bot does the work in the conversation". The switch left the Agents page. Old cards and threads "still show and can still be followed up or stopped" | "since 1.1.0 every Bot, the General and Personal Assistants included, handed requests in a person's own conversation to task threads even with Hand work to agents off." With `OPENBOT_TASK_THREADS=on`, "only a Bot set to hand work to agents does so" | documented, `CHANGELOG.md` 1.1.2 |
| 1.1.3 | "Agents are hidden for now." **Work on it** on a check-in item "opened a task thread even where the server runs none". Now it opens the person's own conversation, "so the Bot works on it like any other request" | The check-in path still assumed task threads | documented, `CHANGELOG.md` 1.1.3 |
| 1.2.0 | "No more Agents pages. A person has Bots and picks their model." | None beyond that sentence | documented, `CHANGELOG.md` 1.2.0 |

So before 1.1.2, every request in a person's own conversation, even to the default assistants,
became a one-line plan, a card and a separate thread. After 1.1.2, the steps stream in the
conversation itself. **Earlier hage notes.** `openbot-memory-and-learning.md` section 10.1 and
`hage-coordinator-bot.md` finding 10 first quoted the defect but did not call it the trigger. They
said "The changelog gives no measured cause." They now say what the changelog states. It names a defect as the trigger, in which delegation ignored
the per-Bot switch. It gives no measurement of confusion. The later releases then removed the agent concept from the person's view
(1.1.3, 1.2.0). The lesson that per-request threads were too much ceremony stays an inference
(**unverified**). It fits the direction of all four releases.

## 3. Clarification

**When the Bot asks.** Every Bot's prompt carries a closed test (read-in-source,
`shared/bot-prompt.ts` `ASK_TEST_LINES`):

> Ask the person something yourself only when you cannot go on without them: a wrong guess would
> be hard to undo and OpenBot does not ask about it, the possible readings would lead to materially
> different work, or only they know the answer. Otherwise make the most reasonable choice, say what
> you assumed, and carry on with what was asked. Do everything that does not depend on the answer
> first, and ask at the end of a reply that delivers that progress.
>
> Which one they mean is theirs to say. When the person names someone or something (a person, a
> channel, a file, a record), more than one fits and their words do not tell them apart, ask which
> one before you act on any of them, giving the ones that fit as the choices: do not pick.

The comment gives the cause. The old rule said "prefer this to guessing", and "A routine that
needed twenty lookups kept stopping to ask its person which issue mattered more, and never
delivered" (read-in-source, same file). A second rule stops double asks. OpenBot itself asks
before a delete, send, share, post or payment, "So do not ask them first, in words or with an
approval card of your own: take the step, and they are asked once, by OpenBot" (read-in-source,
`ASKING_GUIDANCE_LINES`). The cause was "the person was asked twice for one delete"
(read-in-source, comment in the same file). `docs/architecture.md` "Asking a person" adds that
asking the person "costs nothing and cannot be aimed anywhere they cannot see" (documented).

**How a question looks.**

- In the transcript, the ask is a folded line, "Asked you", with the question and its why
  (read-in-source, `app/src/lib/copilot/escalation-tool.tsx`; `shared/tool-name.ts`).
- Above the box, a drawer stays in view "however far you scroll" (documented, `CHANGELOG.md`
  0.3.0). Its label is "{Bot} is waiting on your answer". It shows the question and why
  (read-in-source, `approvals/question-notice.tsx` `QuestionNotice`).
- One question can hold up to six decisions, "each with the answers it expects" (documented,
  `CHANGELOG.md` 0.3.0). The drawer takes them one at a time. Each shows numbered options and a
  field, "Or answer in your own words" ("Your answer" with no options). The buttons are "Back",
  "Next", and "Send answer" or "Send answers". A reply typed in the box instead answers the whole
  question in the person's own words (read-in-source, `question-notice.tsx`).
- The answer is stored as "In response to your question: " plus the question, and the transcript
  shows only what the person wrote (read-in-source, `ANSWER_LEAD`).
- Cards are the other form. A choice or a form "puts the Bot under Needs you" (read-in-source,
  `shared/decision-tools.ts`). A card shows a "Waiting on you" badge. Its first option is picked
  to start with, but a click or Enter still sends it (read-in-source,
  `decisions/decision-card.tsx`). An approval card from the gallery reads "Approve" or "Decline",
  with "Tell the Bot something else…" as free text (read-in-source, `gallery/decisions.tsx`). A
  form's button is "Submit answers", and its prompt says "Never request passwords or secrets"
  (read-in-source, `gallery/form.tsx`).

**If the person does not answer.** Nothing times out and nothing takes a default. The person can
dismiss the drawer ("Dismiss without answering"). Then "the Bot is not resumed, and nothing is sent
to it" (read-in-source, `question-notice.tsx`; `approvals/waiting.tsx`). A test pins it: "a question
can be put down without answering it" (read-in-source, `app/tests/bot-needs-you.test.tsx`). Only a
request to take over the Bot's browser or to type a secret expires, after ten minutes (documented,
`CHANGELOG.md` 0.0.9). The cause was a secret box that "sat there indefinitely, so every later conversation
with that Bot was flagged as needing a person" (documented, same entry). Search for a question
expiry: `expire|expiry|timed out|unanswered|remind|nudge|nag|indefinitely|until you answer` in
`CHANGELOG.md` and `docs/`, filtered to questions and approvals. The hits were take-control,
secrets and liveness checks only (subagent search; **unverified** that no timer exists in the
closed server).

**Where an unanswered question shows later.**

- The drawer, whenever the person opens that conversation (read-in-source,
  `question-notice.tsx`).
- A row on the Needs you board with "Answer" (read-in-source, `approvals/waiting.tsx`).
- The sidebar badge count (section 5).
- A browser notice, once, when the count rises: "{Bot} needs you" (read-in-source,
  `bot-profile/attention.tsx`).
- A phone push when a card waits and the conversation is still unread 45 seconds after the run
  ends (documented, `CHANGELOG.md` 1.2.0).
- The phone's "Questions and approvals" screen, with a free-text "Your answer" and "Send answer"
  (read-in-source, `mobile/app/approvals.tsx`).
- In Slack or Teams, "a reply to a Bot's question answers that question" (documented,
  `docs/configuration.md`).

## 4. Hand-off

**4.1 Default, subagents inside the conversation.** A subagent is "a fresh run of the same Bot, as
the same person" (read-in-source, `shared/subagent.ts`). The person sees one folded row, "Subtask".
Its status reads "Working", "Working · {n} steps", "Not completed", "Blocked", "Handed back",
"Didn't finish", "{n} steps" or "Answered directly" (read-in-source,
`channels/subtask-step.tsx`). The row opens to the brief, the answer and each step. It has no link
and no box, so the person can read a subagent's work but cannot type to it (read-in-source,
`subtask-step.tsx`; **unverified** that no other screen opens it). The word is chosen with care:
"'Agent' is a word OpenBot keeps for software somebody brings" (read-in-source, same file).

**4.2 Opt-in, a task card and a task thread.**

- The Bot writes one line, then hands off. "First write one short line saying what you will do
  ("On it, I'll chart those figures and sum them up."), then call `delegate` in the same reply".
  After that, "your reply is finished: the task's card already shows it" (read-in-source,
  `shared/orchestration.ts` `DELEGATING_GUIDANCE`).
- The card reads "Starting…", then one of "Working", "Needs you", "Done", "Couldn't finish" or
  "Stopped". It names the worker: "{agent} is on it", "Done by {agent}" or "Handed to {agent}". It
  shows a clock while it works, then "Finished {time}" or "Last activity {time}". Its buttons are
  "Stop" and "Open thread". When the task needs the person, the main button becomes "Go to thread"
  (read-in-source, `tasks/task-thread.tsx` `TaskCard`, `STATE`, `agentLine`).
- The thread opens with the brief and "Sent from {conversation}", as a link back (read-in-source,
  `task-thread.tsx`; documented, `CHANGELOG.md` 1.1.0).
- A **Task details** pane shows "Ran by", "Outputs", "Sources" and "Computer", with "Worked for
  {time}" (read-in-source, `tasks/task-details.tsx`).
- The person can type in the thread. The card in the asking conversation then shows "You told it:"
  with the person's words, quoted and cut at 120 characters, and only the latest one (read-in-source,
  `tasks/task-steer.tsx`; `shared/orchestration.ts` `STEER_MAX`). "The Bot there reads what you told
  the task on its next turn" (documented, `CHANGELOG.md` 1.1.0).

**4.3 One Bot asks another.** The line reads "Asked {Bot}", and it opens to "Constraints: …" and
"Wanted back: …". While the other Bot works, the row reads "Asking {Bot}…" (read-in-source,
`app/src/lib/copilot/handoff-tool.tsx`; `channels/channel-work.tsx`). A hand-off that ran out of
tries becomes a board row, "Stalled hand-off", because "only the person can pick it up"
(read-in-source, `needs-you/stalled-handoffs.tsx`).

**4.4 Whose approval a worker needs, and where it shows.**

- A subagent never asks the person. "It stopped before an action that needs the person's yes.
  Nothing was done and nobody was asked" (read-in-source, `shared/subagent.ts` `handedBack`). The
  person reads "It stopped before a step that needs your approval. If the step still needs doing,
  the Bot asks you in this conversation." (read-in-source, `subtask-step.tsx`). So the parent Bot
  does the step again in the main conversation, and the person approves it there.
- A task keeps its approval in its own thread, unfolded. The cause: "a payment's approval card
  folded into "Worked for 5s", so the thread showed nothing to answer" (read-in-source,
  `tasks/turn-work.ts`). The asking conversation gets a line "Needs you" with "Go to thread".
  After an answer it reads "Needed you" and, for example, "You answered this. It's carrying on."
  (read-in-source, `task-thread.tsx`).
- The person can answer from the board row, "Allow and Deny for an action, Answer for a question,
  without the person opening the thread" (read-in-source, `tasks/task-row.tsx`). A test pins it
  (read-in-source, `app/tests/needs-you.test.tsx`, "a task waiting on an approval is answered from
  its row on the board: Allow, Deny and the menu").
- A board row shows what the action would send, because "nobody allows something they were not
  shown" (read-in-source, `approvals/waiting.tsx`).

## 5. Progress

**Task status.** The spec enum is `needs_input`, `working`, `resolved`, `failed`,
`ready_for_review`: "Where a task stands: waiting on the person, being worked on, marked done,
failed, or finished and ready to read" (documented, `api/openapi/conversations.yaml` `TaskStatus`).
The status is derived from facts, by precedence: "an approval or a question in its conversation
waits on the person; its turn is queued or running; the person marked it done; its turn ran out of
runs; its Bot replied" (read-in-source, `app/src/lib/tasks/queries.ts` `KnownTaskStatus` comment;
the server side is **documented** only through this comment). Stopped is `failed` with
`stoppedAt` set (read-in-source, `task-thread.tsx` `cardState`).

| Status | Card word | Row word | Board word | Phone word |
|---|---|---|---|---|
| `working` | Working | Working | Working | Working |
| `needs_input` | Needs you | Needs input | Needs input | Needs input |
| `ready_for_review` | Done | Ready for review ("Done" when listed as finished) | Ready for review | Ready for review |
| `failed` | Couldn't finish | Failed | Couldn't finish | Failed |
| `failed` + `stoppedAt` | Stopped | Stopped | Stopped | Failed (**unverified**) |
| `resolved` | Done | Resolved | (not listed) | Resolved |

Sources: `task-thread.tsx` `STATE`; `lib/tasks/queries.ts` `TASK_STATUS_LABEL`,
`TASK_FAILED_LABEL`, `TASK_DONE_LABEL`, `TASK_STOPPED_LABEL`; `task-row.tsx`; `mobile/src/tasks.ts`
(all read-in-source). The two vocabularies caused friction once. The code says "the board read "Failed" beside a
card that said "Couldn't finish"" (read-in-source, `task-row.tsx`).

**The two `next` fields.** `Task.next` is "One line on what comes next" for the person, for example
"Read the draft and send it." (documented, `conversations.yaml`). The app takes it "from the last
thing said in its conversation" and draws it as each row's second line. A working task with no line
reads "Just started." (read-in-source, `queries.ts`, `task-row.tsx`). `DelegateResult.next` is "For
the model: what happens next, so it neither waits nor does the work itself" (read-in-source,
`shared/orchestration.ts`). The person never sees the second one.

**Inside a task.** Each turn folds into one row: "Working for {time}", then "Worked for {time}",
which opens to every step. "The time counts the turn's own run, not time spent waiting on you"
(documented, `CHANGELOG.md` 1.1.0; read-in-source, `tasks/worked-for.tsx`).

**The badge.** The sidebar badge counts what a Bot is blocked on: questions, approvals, stalled
hand-offs, and tasks to read, answer or retry. Its name reads "{n} things need you". Check-in finds
are "shown as a dot, never counted, so the number means a Bot is blocked" (read-in-source,
`bot-profile/attention.tsx` `waitingOnYou`, `BotsNavBadge`). Every count uses one rule, "so the
numbers agree wherever they are shown" (read-in-source, `lib/tasks/groups.ts` `countsAsWaiting`).

**The Needs you board.** Title "Needs you". Its header reads "{n} waiting · {m} found". Its halves
are "Waiting on you" (or "Your tasks") and "From check-ins". Each Bot group has a note, "waiting
since {time}" or "nothing waiting on you". With nothing to show, the board is not drawn
(read-in-source, `needs-you/board.tsx`). One wait inside a task is one row, the task's
(read-in-source, `groups.ts` `heldByTaskOf`).

**A Bot's Activity page.** It groups work as "Needs you", "Working", "Scheduled", "Done",
"Stopped", "Failed", "Recurring", and hides empty groups. Empty, it reads "No activity yet" and
"Tasks, routines and check-ins show up here once this Bot starts them." (read-in-source,
`app/src/lib/bot-lifecycle/activity-groups.ts`; `bot-profile/activity.tsx`).

**The sidebar and Home.** A conversation with a working task reads "Working" in place of its time.
A Bot's message, "and only a Bot's", lights an unread dot (read-in-source,
`app-sidebar/conversations-panel.tsx`). Home shows one floating note while a turn runs, "{Bot} is
working", with "Open" (read-in-source, `channels/working-now.tsx`).

**While the person is away.**

| Signal | Text | When | Evidence |
|---|---|---|---|
| Browser notice | "{Bot} needs you", body like "2 questions, 1 task to review" | The Bot's count rises and OpenBot is out of sight | read-in-source, `attention.tsx` |
| Reply notice | "{Bot} replied" and the first line | Only for a Bot set to "Everything"; not when the conversation now waits on the person | read-in-source, `lib/notifications/reply-notice.ts` |
| Ping | "One thing needs you" or "{n} things need you"; up to five "Bot: title" lines | Check-in finds, "at most once an hour, folded across their Bots" | read-in-source, `attention.tsx` `pingNotice` |
| Phone push | A reply in the Bot's name, or a card's push | The run ends and the conversation is still unread 45 seconds later. "A run you stopped, or one nobody asked for, sends nothing." | documented, `CHANGELOG.md` 1.2.0 |
| Task result | Push, Slack or Teams, once | "If that conversation is still unread a few seconds later" | documented, `CHANGELOG.md` 1.1.0 |

The push text itself comes from the server (**unverified**). The person routes each kind in
"Where updates go" (section 12).

## 6. Steering

**Typing during a turn.** The message is parked, and "everything parked runs as ONE follow-up turn
when the current one settles". The reason: "three quick corrections are usually one correction
typed in three breaths". Before, "The composer used to refuse it. Enter did nothing"
(read-in-source, `channels/composer/queue.ts` header).

- The parked message shows as the person's own bubble, faded, with "Queued" ("Up next" after
  **Send now**) and two buttons, "Send now" and "Remove". The design rule: "IT IS DRAWN AS THEIR
  MESSAGE, NOT AS A NOTICE ABOUT ONE" (read-in-source, `chat-transcript.tsx`).
- **Send now** "stops the turn as Stop does, keeping its finished steps and the reply so far, then
  sends that message as the next turn" (documented, `CHANGELOG.md` 1.1.3).
- **Stop** is an icon button, "Stop the Bot". Park a correction and press Stop, and "the correction
  is what runs next". So Stop is "a way of steering rather than a way of giving up"
  (read-in-source, `composer.tsx`, `queue.ts`). A failed stop reads "Couldn't stop the Bot. Try
  again." (read-in-source, `channels/channel-chat.tsx` `STOP_FAILED`).
- The queue is browser memory only: "a queue is not an outbox" (read-in-source, `queue.ts`).

**After Stop.** No notice shows. The finished steps and the partial reply stay (read-in-source,
`channel-chat.tsx`; search: `Stopped|You stopped|Stopped by` in `app/src`, hits only for tasks,
recordings, settings and audit). A turn that ended with no answer shows "Carry on"
(read-in-source, `chat-transcript.tsx`; `lib/copilot/stopped-turn.ts`).

**Steering a task (opt-in).** The person types in the task's thread (section 4.2), or asks the Bot,
which uses `follow_up` or `stop`. "When your words fit no task or several, it asks which"
(documented, `CHANGELOG.md` 1.1.0). The prompt records a failure here. Told "stop the Figma one", a
Bot stopped the only task, the venue's, in 2 of 3 runs (read-in-source, `shared/orchestration.ts`).

**What is not there.** No edit, regenerate or retry on a message; a reply has Copy only (search:
`regenerat|Edit message|editMessage|Send again` in `app/src/components/channels` and
`CHANGELOG.md`; no hit for messages). No pause for one run or task (search:
`pause (the )?(run|turn|task)|pauseTask|"Pause"` in `channels/`, `tasks/`, `lib/tasks/`,
`shared/`, `conversations.yaml`, and in `CHANGELOG.md`; no hit). A whole Bot can be paused:
"Paused. Nothing runs for you until you turn it back on." (read-in-source,
`bot-profile/profile.tsx`).

## 7. Result and closing

**How the result arrives.** In the default journey, the answer is the reply. For a task, its last
message is posted whole in the asking conversation, with every chart, table or card it drew, cut at
a paragraph after 8,000 characters, then "The rest is in the task's thread." (read-in-source,
`shared/orchestration.ts` `resultForConversation`, `ANSWER_MAX`). Under its own card the result has
no title chip, so "the task read as shown twice" no more (read-in-source,
`tasks/report-under-card.ts`).

**Report shape.** 1.1.0: "A Bot that finishes a job, itself or in a task, is told to say what it
did, with the link, in a few sentences and no list, then at most one sentence on what to check,
and to call anything it inferred rather than read unconfirmed" (documented, `CHANGELOG.md` 1.1.0).
An unattended run answers in this order: the result, then "What I could not confirm" with a reason
for each, then open questions, then the changes it made in the person's apps, each with a link
(read-in-source, `shared/bot-prompt.ts` near `UNATTENDED_LINE`).

**Who closes.** Only the person marks a task done.

- The spec: `resolveTask` "Mark the task done. It stays in the list for 7 days, and a new turn in
  its conversation opens it again." `reopenTask` "Take back that the task is done, so it stands
  where its conversation left it." `resolvedAt` is "When the person marked it done." (documented,
  `api/openapi/conversations.yaml`).
- The buttons: "Mark done" ("Saving…") and "Reopen" ("Reopening…"). Mark done is hidden while the
  task works, because "its conversation would carry on behind a row that said it was done"
  (read-in-source, `tasks/task-row.tsx` `canMarkDone`).
- The Bot has no tool to resolve. Its task tools are `delegate`, `link_to_thread`, `follow_up` and
  `stop` (read-in-source, `shared/orchestration.ts`). The endpoint also takes an app token with
  `tasks:write` or an API key, which act for the person (documented, `conversations.yaml`).
- A test name says the same for a hand-off: "a hand-off is marked done by the person, never allowed
  on their behalf" (read-in-source, `app/tests/bot-needs-you.test.tsx`).
- The Bots page lists "{n} tasks you marked done this week." under "Done" (read-in-source,
  `needs-you/needs-you.tsx`).

**But the card says "Done".** A task that the Bot finished (`ready_for_review`) shows "Done" on its
card and "Done by {agent}" (read-in-source, `task-thread.tsx` `cardState`). The model is told the
same thing on purpose. Both `ready_for_review` and `resolved` read "done: its result has been posted
in this conversation", because "Told `ready_for_review`, a Bot said a finished task "may be waiting
on you"" (read-in-source, `shared/orchestration.ts` `taskStands`). A delegated task that finished
leaves the Needs you board and the badge count, "since its result is already in the conversation"
(documented, `CHANGELOG.md` 1.1.0; read-in-source, `groups.ts` `finishedDelegation`). So for a
hand-off, marking done is optional tidying. Nothing asks the person to check the result.

**Goals.** A recurring goal's run "is refused `complete_goal`; only the person ends it"
(documented, `docs/routines.md`). Each run is told "Only the person ends it. If it looks finished for
good, say so in your reply." (read-in-source, `shared/responsibility-turn.ts`).

## 8. Failure and stuck

- **Passing and lasting failures.** "A passing failure (a rate limit, a provider or app outage, a
  timeout, a restart) is tried again after a wait ... up to three runs. A lasting one (a refused
  key, sign-in or permission, an admin's rule, your no) is not tried again ... A task that gives up
  says what was and wasn't done." (documented, `CHANGELOG.md` 1.1.0).
- **Waiting.** The card stays "Working" and reads "Trying again in a moment" or "Waiting to try
  again at {time}" (read-in-source, `task-thread.tsx` `tryingAgain`). "A failure a task will try
  again is now said only if the last try fails too" (documented, `CHANGELOG.md` 1.1.0).
- **Given up.** The row reads "Couldn't finish: {reason}." (read-in-source, `queries.ts`). "Try
  again" shows only when `canTryAgain` is not false. `canTryAgain` is "False when it couldn't
  finish for a reason asking again gets the same answer to" (documented, `conversations.yaml`). A
  test pins "a task refused for good reads Couldn't finish, as its card does, and is offered no Try
  again" (read-in-source, `app/tests/needs-you.test.tsx`).
- **No double act.** "A change is recorded before it is sent, so a task retried, timed out, picked
  up after your answer or after a restart doesn't send it again." A task that couldn't finish
  "names the changes it sent but couldn't confirm" (documented, `CHANGELOG.md` 1.1.0).
- **Stopped is not failed.** "You stopped this. Anything it had already done stays done." It has a
  quiet dot, "never the warning triangle and the red one" (read-in-source, `queries.ts`
  `TASK_STOPPED`; `task-row.tsx`).
- **Cut-off steps.** "This step was interrupted before its result came back. The Bot carried on
  from here." (read-in-source, `app/src/lib/plugins/tool-result.ts`).
- **Engine errors.** "OpenBot couldn't reach the AI model at {host:port}. Check that it's running
  and the address is right." and "The Bot stopped before it finished answering. Try again."
  (read-in-source, `agent-langgraph-ts/src/errors.ts`). A refused turn keeps its reason as a notice
  under the message, "where it was plain red text that went away" (documented, `CHANGELOG.md`
  1.2.0). Unreleased does the same for a Bot whose engine is not answering.
- **Quiet runs.** OpenBot asks a quiet run whether it still goes, and "says so only after three
  questions in a row go unanswered". Before, one missed answer ended the turn with "OpenBot lost
  touch with the Bot before it finished" while the run went on (documented, `CHANGELOG.md` 1.2.0).
- **Recurring work.** One message at the first failure after a success, and ten failures in a row
  switch the routine off with a final message (documented, `docs/routines.md`).

## 9. Coming back later

**Home draws the eye to the box.** The order is the greeting, starter tasks, the box, "Explore
Bots", then the working note (read-in-source, `routes/_authed/_app/index.tsx`). "An idle home is
the greeting and the composer and nothing else" (read-in-source, `working-now.tsx`). Home has no
Needs you list and no summary.

**No digest.** Search: `while you were (away|gone)|since you (were|last)|catch(ing)? up|digest|recap|morning brief|daily brief|the Brief`
in `app/src`, `mobile/`, `shared/`, `docs/`, `desktop/src`, `extension/src` and `CHANGELOG.md`. The
only hit is the OpenDots skin, which left out "the Brief", "Left out because OpenBot has nothing
behind them" (read-in-source, `app/src/skins/opendots/index.ts`). The away push and the ping are
the nearest things.

**Where the person looks.**

- The sidebar lists conversations, pinned first, then "newest activity first". Only two motions are
  allowed: a new row fades in, and a row just spoken in moves to the top (read-in-source,
  `conversations-panel.tsx` `pinnedFirst`).
- Search: "Search conversation names and recent messages", "Type at least 2 characters to search
  history" (read-in-source, `conversations-panel.tsx`).
- The Bots page puts "what needs the person first, then pinned, then their own, then the ones
  shared with them". Each row has a count and words like "2 questions, 1 task to review"
  (read-in-source, `bots/bot-roster.tsx`; `attention.tsx`).
- The phone's Home lists "Needs you", "Questions and approvals", "Bots, routines and computers",
  "Memory", "Enable notifications", then "Conversations" (read-in-source, `mobile/app/index.tsx`).
  "A ping's notification opens here" (read-in-source, `mobile/app/needs-you.tsx`).

**Skins.** Four looks draw the same rows (read-in-source, `app/src/skins/*/index.ts`). The default
is "The standard look, with your conversations in a sidebar." OpenDuet is "Bots that keep you in the
loop, in a column shaped like a phone", with Chat and Tasks tabs. OpenDots is "A compact sidebar of
your Bots, with each Bot's computer beside the conversation." OpenFuse is "One Bot at the centre of
a phone-shaped column, with five tabs" and a bell, "Needs you, {n} waiting".

## 10. Many requests at once

- **Order.** Tasks list "what to read, what to answer, what to retry, what is running, what is
  done", newest first in each state (read-in-source, `groups.ts` `TASK_ORDER`). The Activity page
  goes "what waits on the person, what is running, what is lined up, then how it ended"
  (read-in-source, `activity-groups.ts`).
- **Bot first.** "A row used to name its Bot in the faintest line at its foot, and with two Bots
  nobody could tell who was asking." Now each group opens with the Bot (read-in-source,
  `needs-you/board.tsx`).
- **One row shape.** "One shape for all of them, so the board reads as one list"
  (read-in-source, `needs-you/board-row.tsx`).
- **Found apart from blocked.** Check-in finds sit under "From check-ins". "It is quieter, and the
  Bots badge does not count it" (read-in-source, `board.tsx`).
- **Unattended work.** The audit page has a **Nobody watching** filter for runs started by a
  routine, a hand-off, a goal or a memory source. "An unattended run is the one nobody is there to
  notice going wrong" (read-in-source, `manage/audit-page.tsx`; documented, `CHANGELOG.md` 0.0.9).
- **No priority.** A task has no priority field (search: `priority|urgent` in
  `api/openapi/conversations.yaml`, `needs-you/`, `tasks/`, `lib/tasks/`; no hit). Order comes from
  status and time only.

## 11. Long-running, scheduled and proactive requests

**A routine is one sentence.** "Every routine has the same four parts": What, Starts, Does, Until.
"A routine with an outcome to reach is what you would call a goal ... A routine that only tells you
is a check-in" (documented, `docs/how-openbot-works.md`). "A routine reports into the conversation
you asked in. You make, change and stop routines by asking." The form asks "**Bot**, **What to
do**, **It should** (Act for you or Only tell you), **Starts** ..., **Done when** (optional),
**Posts in**, and **Name**", and "There is no edit form" (documented, `docs/routines.md`). The
phone's "Add routine" opens a chat with "Set up a routine to " typed in (read-in-source,
`mobile/src/routines.ts`).

- A row reads "{Bot} · {schedule} · Acts". A goal adds "Until: …" and "Progress: …". A paused one
  reads "Paused. Nothing starts it until you turn it on." A last run shows only when it failed or
  was skipped (read-in-source, `routines/routines-list.tsx`, `routines/routine-page.tsx`).
- A firing in the conversation reads "Routine ran." or "Routine didn't run." with the instruction.
  It was once drawn as the person's own bubble, and "a record that misattributes who said what is
  the one thing it cannot afford" (read-in-source, `chat-transcript.tsx`).
- The run is told "Nobody is watching this run, and nobody can answer a question until it ends."
  (read-in-source, `shared/bot-prompt.ts` `UNATTENDED_LINE`).
- The limits are these. A routine fires at most every 15 minutes, which is "what a sentence cannot
  talk its way past". At most 20 are on, where "a person's own list stops being something they can hold in their head". Missed windows
  are skipped, so "catching up is a silent drain, not a burst" (documented, `docs/routines.md`).

**A Bot that offers to watch.** After the person and the Bot look at one thing together, the Bot can
offer a card: "Keep an eye on {subject}?", "{who} reads it and tells you when something there
needs you. It only reads, and never changes anything." A select, "How often", starts on "Once a
day". The buttons are "Not now" and "Turn on" (read-in-source,
`app/src/lib/copilot/check-in-offer-tool.tsx`; `shared/check-in-offer.ts`).

**What a check-in brings.** A find is a row with "Work on it" and a dismiss. Dismiss tells the Bot
not to raise it, "or things like it, for 30 days" (read-in-source, `suggestions/suggestion-row.tsx`).
The last check reads "Checked {when}. Nothing needed you." (read-in-source,
`suggestions/proactive-panel.tsx`). **Work on it** sends the item into the person's own
conversation while task threads are off (documented, `CHANGELOG.md` 1.1.3).

**Who writes first.** A routine posts "into the channel as an ordinary message from that Bot: it
lights the recipients' unread dot" (documented, `docs/routines.md`). Check-in finds arrive as the
hourly ping. I found no Bot that opens a new conversation on its own (subagent search; **unverified**
in the closed server).

## 12. Settings that shape the journey

| Setting | Where | Words the person reads | Effect | Evidence |
|---|---|---|---|---|
| What always asks | Settings, Approvals, "Before a Bot acts" | "Bots ask for your approval before deleting, sending, sharing, posting, or paying in your apps or on websites. You can allow each one once, for a conversation, or always." | The approval card | read-in-source, `approvals/ask-first-copy.ts` |
| Extra vigilant | Same page | "Require your approval for every change to your apps, websites, and files, including routine edits and updates." Off by default | More cards | read-in-source; documented, `docs/approvals.md` |
| Auto-review | Same page | "OpenBot checks it against your request and your rules. If it can't tell, it asks you." | Fewer cards | read-in-source, `approvals/settings.tsx` |
| Admin per kind | Admin | "Members choose", "Ask every time" (Allow once and Deny only), "Members do it themselves" ("I did it myself", "Don't do it") | Which answers a card offers | documented, `docs/approvals.md` |
| Check-in tasks | Fixed | "A task started from a check-in asks before every change, whatever the above says." | Unasked work asks more | documented, `docs/approvals.md` |
| Per-Bot notifications | A Bot's page | "Everything", "Only when it needs me", "Nothing (badges only)". "Sidebar badges always show." | Which notices fire | read-in-source, `bot-profile/profile.tsx` |
| Active | A Bot's page | "Paused. Nothing runs for you until you turn it back on." | Stops all of a Bot's work | read-in-source, `profile.tsx` |
| Where updates go | Settings, Notifications | "Progress", "Decisions", "Questions", "Something needs you"; to "Push", "Slack", "Microsoft Teams", "SMS". "All updates remain available in the web app." | Routes each kind when away | read-in-source, `settings/update-routing.tsx` |
| Notify offer | In a conversation, after the first task | "Get notified when your Bot finishes or needs your approval." "Enable notifications" / "Not now" | Turns on browser notices | read-in-source, `notifications/notify-prompt.tsx` |
| Reaching you | Settings | "Link Slack", "Link Microsoft Teams", "Connect a phone" | Adds a front door | read-in-source, `delivery/reaching-you.tsx` |
| Task threads | Server env | `OPENBOT_TASK_THREADS=on` (also `true` or `1`) | Turns hand-off cards on for Bots set to hand work out | documented, `CHANGELOG.md` 1.1.2. Not in `docs/configuration.md` (search: `OPENBOT_TASK_THREADS`, `task.?threads` in `docs/`) |
| Hand work to agents | Removed | 1.1.2 "A Bot's Agents page has no Hand work to agents switch." 1.2.0 "No more Agents pages." | None now | documented, `CHANGELOG.md` |

## 13. Walkthroughs

### W1. A small one-step ask (default)

"What's on my calendar tomorrow?"

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Opens OpenBot | "Start a conversation", "Ask anything", "OpenBot picks the right Bot. Type `@` to choose one." | Home loads the roster and the default Bot | read-in-source, `index.tsx`, `composer.tsx` |
| 2 | Types and sends | The conversation opens at once; the header reads "Picking a Bot" | The router picks a Bot; the start waits for no row | read-in-source, `start.$startId.tsx`, `lib/channels/start.ts` |
| 3 | Waits | A shimmering "Thinking" line | The run starts | read-in-source, `chat-transcript.tsx` `Thinking` |
| 4 | Waits | One tool line that shimmers, then folds into a summary | The Bot calls the calendar app | read-in-source, `tool-line.tsx`, `tool-activity.tsx` |
| 5 | Reads | The answer streams in at a steady pace | Paced reveal, at least 90 characters a second | read-in-source, `paced-reveal.ts` |
| 6 | Done | No card, no status, no close step. Copy is the only button | A conversation, not a task | read-in-source, `telemetry-assistant-message.tsx` |

### W2. A large multi-step task that the Bot hands off (task threads on)

"Chart our signups for the last six months and write a one-page summary." The server runs with
`OPENBOT_TASK_THREADS=on` and the Bot was set to hand work out before 1.1.2. In the default journey
the same request streams in the conversation, with subtask rows (section 4.1).

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Sends the request | "On it, I'll chart those figures and sum them up." | The Bot writes one line, then calls `delegate` with a brief | read-in-source, `shared/orchestration.ts` |
| 2 | Waits | A task card, "Starting…", then "Working", "{agent} is on it", a clock, "Stop", "Open thread" | `DelegateResult` gives the task id; the card reads the task | read-in-source, `task-thread.tsx` |
| 3 | Opens the thread | "Sent from {conversation}"; one row per turn, "Working for {time}"; a Task details pane | The worker runs in its own thread | read-in-source, `task-thread.tsx`, `worked-for.tsx`, `task-details.tsx` |
| 4 | Types "use weekly bars" in the thread | Back in the asking conversation, "You told it: use weekly bars" under the card | A steer; the parent reads it on its next turn | read-in-source, `task-steer.tsx`; documented, `CHANGELOG.md` 1.1.0 |
| 5 | Goes away | A push, Slack or Teams message once the result lands unread | Results land in finish order | documented, `CHANGELOG.md` 1.1.0 |
| 6 | Comes back | The card reads "Done", "Done by {agent}". The whole report and chart sit under it | `resultForConversation`; status `ready_for_review` | read-in-source, `orchestration.ts`, `task-thread.tsx` |
| 7 | Reads the result | The task is off Needs you and off the badge | `finishedDelegation` | read-in-source, `groups.ts` |
| 8 | Optional | "Mark done" on the row; it stays listed 7 days. A new message reopens it | `resolveTask`; `RESOLVED_FOR_MS` | read-in-source, `task-row.tsx`; documented, `conversations.yaml` |

### W3. A request that needs a decision only the person can make

"Tag Alex in #launch with the release note." The workspace has Alex Clarke and Alexandra Moss.

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Sends the request | "Thinking", then the Bot drafts the note | The Bot does what does not depend on the answer first | read-in-source, `ASK_TEST_LINES` |
| 2 | Waits | "Asked you" in the transcript; a drawer above the box, "{Bot} is waiting on your answer", with both names as numbered options and "Or answer in your own words" | `ask_person`, because "Which one they mean is theirs to say" | read-in-source, `escalation-tool.tsx`, `question-notice.tsx`, `bot-prompt.ts` |
| 3 | Leaves without answering | The badge counts one; a browser notice "{Bot} needs you"; a phone push 45 s later if unread | The question waits; nothing times out | read-in-source, `attention.tsx`; documented, `CHANGELOG.md` 1.2.0 |
| 4 | Answers from the Needs you board | A row with "Answer" opens the conversation; picks Alex Clarke; "Send answer" | The answer is stored as "In response to your question: …" | read-in-source, `waiting.tsx`, `question-notice.tsx` |
| 5 | Waits | An approval card titled with the action, "Allow once" picked, then "Allow for this conversation", "Always allow here", "Deny" | Posting always asks; the server raises the wait | read-in-source, `inline-approval.tsx`; documented, `docs/approvals.md` |
| 6 | Presses "Allow once" | The card folds to "Allowed once: {action}" and stays in the transcript | The server resumes the run; the person never resumes it | read-in-source, `inline-approval.tsx`, `shared/waiting.ts` |

### W4. A request that fails or stalls (task threads on)

"Pull last week's tickets from Linear into a sheet."

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Sends the request | One line and a card, "Working" | `delegate` | read-in-source, `task-thread.tsx` |
| 2 | Waits | "Waiting to try again at 3:40 PM" on a card that still reads "Working" | A rate limit, a passing failure; up to three runs | read-in-source, `task-thread.tsx` `tryingAgain`; documented, `CHANGELOG.md` 1.1.0 |
| 3 | Waits | No failure line yet | "A failure a task will try again is now said only if the last try fails too" | documented, `CHANGELOG.md` 1.1.0 |
| 4 | Sees the end | "Couldn't finish", and a line under the card that says why and what was and wasn't done | A lasting failure, for example a refused sign-in | read-in-source, `queries.ts`; documented, `CHANGELOG.md` 1.1.0 |
| 5 | Looks at the badge | The count includes the failed task; the board row reads "Couldn't finish: {reason}." | `waitsOnYou` includes `failed` | read-in-source, `groups.ts`, `task-row.tsx` |
| 6 | Fixes the sign-in, presses "Try again" | "Starting…", then "Working" | `retryTask`; offered only when `canTryAgain` is not false | read-in-source, `task-row.tsx`; documented, `conversations.yaml` |
| 7 | Or presses "Stop" earlier | "Stopped", "You stopped this. Anything it had already done stays done." | `stopTask`; the finished steps stay | read-in-source, `queries.ts`; documented, `conversations.yaml` |

### W5. A scheduled, recurring request

"Every Monday, send my team last week's numbers from the sales sheet." (the product's own example,
`docs/how-openbot-works.md`).

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Asks in a conversation | The Bot confirms a routine | The Bot makes a routine with What, Starts, Does and Until | documented, `docs/how-openbot-works.md` |
| 2 | Opens Routines | A row "{Bot} · Every Monday at 9 · Acts" | One list for routines, goals and check-ins | read-in-source, `routines-list.tsx` |
| 3 | Monday, away | In the conversation, "Routine ran." with the instruction | The sweep fires it as the person, audited as `routine` | read-in-source, `chat-transcript.tsx`; documented, `docs/routines.md` |
| 4 | Away | The send waits on an approval card; the badge counts it; a "Decisions" update goes where the person routed it | Sending always asks; the run is unattended | documented, `docs/approvals.md`; read-in-source, `update-routing.tsx` |
| 5 | Allows it | The email goes; the reply gives the result, "What I could not confirm", then the change with its link | The unattended answer order | read-in-source, `bot-prompt.ts` |
| 6 | If it fails | One message at the first failure; after ten in a row it switches off with a final message | The fatigue rule, not a retry policy | documented, `docs/routines.md` |
| 7 | Wants it gone | Asks the Bot to stop it, or turns it off on the Routines page | "Until: You stop it." | documented, `docs/how-openbot-works.md` |

## 14. What the product says about why

The product's rules about the person's experience (all quoted exactly):

- "A Bot is a colleague, not a chat widget. It has a name, a computer and a record of its work."
  "Ownership feels calm and solid." "The conversation leads. Chrome that does not help the current
  job stays out of the way." "Control is visible but quiet. Approvals and audit are part of the
  product, not an alarm system." (documented, `app/PRODUCT.md` "Product Principles").
- The daily user is "Usually not technical" and "Expects the ease of ChatGPT, Claude or Grok"
  (documented, `app/PRODUCT.md`).
- "You talk to it, it does the work, and it asks you before anything you would want to be asked
  about." (documented, `docs/how-openbot-works.md`).
- "One question has one answer. Two pages never answer the same question at the same scope." "One
  word per thing, in the app, in the docs and in the copy glossary." (documented,
  `docs/how-openbot-works.md` "Rules for adding to OpenBot").
- "'goal' and 'check-in' stay as words a Bot uses in conversation. They stop being places of their
  own." (documented, `docs/how-openbot-works.md`). Tasks are not one of the eight primitives
  either. They seem to live inside Conversations (**unverified**, inferred from the primitives table
  in the same file).
- "`warning` is for what needs the person". "If none of those is what you mean, the answer is no
  color." "Add a card, a chip or an alert only when it groups something, shows a state, or can be
  acted on." (documented, `docs/app-guidelines.md`).
- "Say what happened, then what to do." "Errors: what failed, in the person's terms, and one next
  step." "Empty states say what will appear and how" (documented, `.claude/skills/openbot-copy/SKILL.md`
  "The Style").
- "A component goes with those words, never in place of them" (read-in-source,
  `shared/orchestration.ts` brief). "Reserve a notice card for a distinct actionable alert"
  (read-in-source, `shared/bot-prompt.ts`).
- "Keep the planning, the decisions, anything that needs the person's approval, and the final answer
  yourself." (read-in-source, `shared/bot-prompt.ts` `ORCHESTRATION_GUIDANCE_LINES`). This is the
  nearest thing to a coordinator rule.
- Code comments state intent too. Examples are the trust hint on Home, the "Thinking" line, "BOT FIRST", one
  count rule, and the queue drawn "AS THEIR MESSAGE" (sections 1, 2, 5, 6, 10).
- Tests hold the words. One is "A call waiting on the person asks in words a person would use, never the
  tool's name." (read-in-source, `app/tests/settings-tool-cards-personal.test.tsx`).

## 15. Friction points

Each row is a change the changelog or a code comment makes because what the person saw was wrong.
The changelog has no "confus", "surpris" or "revert" (search: `grep -c -i`, 0 each), so the rows
come from "where it showed", "used to", "no longer" and code comments.

| Where | What the person saw before | What changed | Evidence |
|---|---|---|---|
| 1.1.2 | Every Bot, the default assistants included, turned requests into task threads, switch or not | Task threads off by default; the switch removed; Agents pages gone by 1.2.0 | documented, `CHANGELOG.md` 1.1.2, 1.1.3, 1.2.0 |
| 0.3.0 | Send "did nothing visible for seconds" | The conversation opens at once | documented; read-in-source, `pending-start.ts` |
| Code | A thinking Bot looked like a failed one | The "Thinking" status line | read-in-source, `chat-transcript.tsx` |
| Code | Enter did nothing while the Bot worked | The queue, one follow-up turn | read-in-source, `queue.ts` |
| 1.2.0 | + opened a Bot menu; "Choose a Bot first." | + works like Home; OpenBot picks | documented, `CHANGELOG.md` 1.2.0 |
| 0.3.4 | "Nothing used to show it was waiting" on a card | A waiting card puts the Bot under Needs you | documented, `CHANGELOG.md` 0.3.4 |
| 0.3.4 | "The conversation used to look idle while the Bot was still going" | A second approval stops and asks | documented, `CHANGELOG.md` 0.3.4 |
| Code | An approval folded into "Worked for 5s", with nothing to answer | Waits never fold | read-in-source, `turn-work.ts` |
| Code | An answered approval folded away; only Activity said a Bot had asked | It folds to "{done}: {heading}" and reopens | read-in-source, `inline-approval.tsx` |
| Code | The board read "Failed" beside a card that said "Couldn't finish" | One word, "Couldn't finish" | read-in-source, `task-row.tsx` |
| Code | The board "said "18 waiting" beside a badge of 16" | One count rule | read-in-source, `board.tsx`, `groups.ts` |
| Code | "nobody could tell who was asking" | Bot first on each group | read-in-source, `board.tsx` |
| 1.1.0 | "A stopped task's result reads stopped, where it showed a green check" | Stopped has its own quiet look | documented, `CHANGELOG.md` 1.1.0 |
| 1.1.0 | A finished task stayed "Done until a reload" after it went on | The card re-reads its task | documented, `CHANGELOG.md` 1.1.0 |
| 1.1.0 | "about one multi-step run in 20 ended with "The Bot stopped before it finished answering" though the work was done" | The answer is kept | documented, `CHANGELOG.md` 1.1.0 |
| 1.2.0 | One missed liveness answer ended the turn as "lost touch" | Three misses first | documented, `CHANGELOG.md` 1.2.0 |
| 1.2.0 | A refused turn's reason "was plain red text that went away" | A notice that stays | documented, `CHANGELOG.md` 1.2.0 |
| 0.0.9 | A secret box sat there indefinitely and flagged every later conversation | Ten-minute expiry | documented, `CHANGELOG.md` 0.0.9 |
| Code | A routine firing looked like the person's own message | "Routine ran." | read-in-source, `chat-transcript.tsx` |
| 1.2.0 | Connecting Notion "could fill the Memory page with its pages, each waiting for review" | "Memory is about you, not an app's pages." | documented, `CHANGELOG.md` 1.2.0 |
| Phone | Every approval read "general-assistant asks to use openbot-settings/update_organization_settings" | Words, not ids | read-in-source, `mobile/src/approval-words.ts` |

## 16. Lessons for hage's coordinator Bot

Each row maps an OpenBot fact to a section of `hage-coordinator-bot.md`. "Agrees" means the design
already says it. "Differs" means the design chose otherwise. "Open" means the design names it as an
open question.

Status on 2026-11-30. The note first checked the design of 2026-11-28. On 2026-11-29 the design
took lessons 2, 16 and 17 from this research into its "What you see" section, and rules 10 and 11
of "When the Bot asks you" now cover lessons 4 and 5. Lesson 15 is its open question 7.

| # | OpenBot fact (section here) | hage section | Status | What hage should do |
|---|---|---|---|---|
| 1 | The default journey keeps work in the conversation. Per-request task threads were turned off in 1.1.2 and the agent pages removed by 1.2.0 (2) | "When the Bot asks you" item 3; "What you see"; finding 10 | Agrees, stronger | Keep "a small request stays one line". Make the task card the exception for work with an outward act or several parts, not the default. Finding 10 now states the defect as the trigger (section 2) |
| 2 | Send opens the conversation at once; a "Thinking" status line, because silence read as failure (2) | "What you see", "The first second" | Agrees | Keep it. hage draws the person's message and a "Thinking" line at once, before the Bot session answers |
| 3 | Work shows as folded lines; a subtask is one row that opens to its steps (2, 4.1) | "What you see", the work folded ("Show work") | Agrees | Keep it. Use one row per assignment that opens to the report and evidence, as the design says |
| 4 | A wait never folds; the open question sits in a drawer above the box (3, 4.4) | "Needs you"; "What the prototype must settle" (the strip) | Agrees | Keep it. Rule 10 of "When the Bot asks you" says that an open ask is never inside a fold. The prototype's "Needs you" strip matches the drawer |
| 5 | The ask test. Ask only for a hard-to-undo guess, readings that lead to different work, or what only the person knows; do the rest first; never pick between two that fit (3) | "When the Bot asks you", intake and while running | Agrees | Keep it. Rule 11 takes "Which one they mean is theirs to say", and the Bot first does the work that does not depend on the answer |
| 6 | An unanswered question never times out and takes no default; Dismiss sends nothing (3) | "When the Bot asks you" item 9 | Differs | hage lets a question take its default after a set time. Keep it only for a Bot-owned choice, and record it as the Bot's choice in the progress log, never as the person's answer (rule: only the human answers an ask) |
| 7 | Status is derived by precedence from facts; one count rule everywhere (5) | "Status: computed from events" | Agrees | Write the precedence order down in one function. Use one vocabulary for card, list, board and phone. OpenBot shows five sets of words for one state and paid for it (15) |
| 8 | The badge counts only what blocks a Bot; finds are a dot, never counted (5) | "What you see", "There is no count badge" | Differs | Consider one count, of open asks only. If hage keeps no count, it still needs one quiet signal that something waits, or the person must look |
| 9 | A worker's ask is answered from its row, without opening the worker; the row shows what the act would send (4.4) | "Questions from workers"; decision 4 | Agrees | Show a worker's structured ask in the Bot conversation and on the task row, with the action's full target, and let the person answer there. The Bot never answers it |
| 10 | A subagent that reaches an approval hands back; the parent does the step again and the person approves it in the main conversation (4.4) | Decision 4; finding 8 | Differs | Do not copy the hand-back. In hage the worker keeps its ask, and the person answers it (ADR 0006). The Bot may only point to it |
| 11 | The card says "Done" when the Bot finished; a finished hand-off leaves the board; "Mark done" is optional tidying (7) | "Ready for you to check"; ADR 0013 | Differs | Do not copy the word "Done". Keep "Ready for you to check" with done-when beside evidence, and keep it on the list until the person closes it. Fold old ones without closing them (open question). Where the evidence comes from is a research result, not a decision. `agent-evidence.md` (#770) recommends hage's own git check against a base commit. The grilling #772 decides |
| 12 | Only the person marks done; 7 days listed; a new turn reopens; the Bot has no resolve tool (7) | "Status" (Closed, Dropped); ADR 0013 | Agrees | Keep "Closed" person-only and give the Bot session no command that closes |
| 13 | The report shape is a few sentences, the link, one sentence on what to check, inferences marked unconfirmed; unattended runs add "What I could not confirm" and the changes with links (7) | "The task record", assignment report | Agrees, one gap | Add a "What I could not confirm" line and a list of outward acts with links to the four-sentence report |
| 14 | Passing failures retry up to three runs with "Waiting to try again at {time}"; lasting ones never retry; an act is recorded before it is sent (8) | "Limits that stop a runaway" | Partly agrees | Split worker failures into passing and lasting. Show the retry time. hage already never reruns after an outward act |
| 15 | Away signals. A push 45 s after an unread finish; never for a run the person stopped or nobody asked for; routing per kind (5, 12) | Open question 7, "How does the Bot reach you when hage web is closed?" The grilling #777 decides | Open | Start with one rule, as open question 7 suggests. Notify on a new open ask, and on "ready" left unread |
| 16 | Typing during a turn queues as one follow-up turn, with "Send now" and "Remove"; Stop plus a queued line is a steer (6) | "What you see", "A busy Bot" | Agrees | Keep it. The queue lives in the daemon, so it survives a reload, which OpenBot's does not. Queued messages reach the Bot as one wake |
| 17 | The person can type into a task thread; "You told it:" shows under the card, quoted, latest only (4.2) | "What you see", "You told it" | Agrees | Keep it. The assignment line quotes the person's words, never reworded, and the Bot reads them at its next wake. Whether the Bot also acts on them is open question 8 |
| 18 | No digest; Home is the greeting, the box and "{Bot} is working" (9) | "What the prototype must settle", home C | Neutral | OpenBot gives no evidence for a briefing home. hage's own review put C second; test it as the Bot's first message on return, as the design says |
| 19 | The Bot offers a watch with "Keep an eye on {subject}?", "Not now" / "Turn on"; routines report into the asking conversation; recurring goals end only by the person (11) | "What wakes it" (check-back times) | Agrees | A recurring watch starts only on the person's click. A Bot's own check-back on one task needs no click, as the design says |
| 20 | Agents pages removed: "A person has Bots and picks their model." (2, 12) | "Workers and specialists" | Agrees | No specialists in the first release (decided at the charting of map #769). After it, a specialist only on the person's click (decision 5, still open). Do not give the person a page of workers to manage |
| 21 | The route to a Bot is chosen for the person but said out loud on Home (1) | "The model in one picture" (one Bot per home) | Agrees | One Bot needs no router. Keep the principle. Say where a message goes. Which front door a message uses is still open. `assistant-and-bot.md` (#771) recommends one front door with two roles. The grilling #774 decides |

**Conflicts with hage's rules.**

- **Only the human answers an ask.** (ADR 0006 has one exception: hage may answer a Question ask
  for the human under an acting rule that the human wrote. An agent session never answers an
  ask.) OpenBot holds it. A card's first option is pre-picked but
  never sent by itself, and the server resumes a wait only after the person decides. hage's design
  item 9 (a default after a set time) is the one place hage would go further than OpenBot. It is
  safe only as the Bot's own attributed choice on a Bot question, never on a worker's structured
  ask or an approval.
- **No stored inference as a fact.** OpenBot's `Task.next` is taken from the Bot's last words.
  hage's "Next (for you)" is the Bot's attributed line, so it fits, if it is stored as the Bot's
  words.
- **The person sees every agent message.** OpenBot folds subagent steps but keeps them readable in
  the row, and never folds a wait. That fits. OpenBot's `DelegateResult.next` is for the model only.
  hage's "Next (for the Bot)" must stay readable to the person too, because it is an agent message.
- **hage never decides a task is done.** OpenBot's card says "Done" for a Bot-finished task, and a
  finished hand-off leaves the board with no check. Copying either would break ADR 0013.

## Not checked

- The server, the router model's prompt, the `ask_person` tool description, the push and Slack
  wording, the stalled hand-off text and the fatigue message text are in closed code.
- `desktop/src` and `desktop/src-tauri` were listed, not read. The phone app was read only for the
  screens cited.
- The audit strings for routing and some board details come from subagent reads. I spot-checked
  more than 25 strings against the repo. All were found, some after a second grep for wrapped
  lines.
- The changelog sweep for friction covered 1.0 to Unreleased in part. The 119 "used to" and 331 "no
  longer" hits were not all read.
- Whether the phone shows "Stopped" for a stopped task. It reads only the five row words.
- No code or test was run.

## Sources

Repo https://github.com/CopilotKit/OpenBot at `8b185ee1` (2026-11-27), read on 2026-11-28.

- Docs: `app/PRODUCT.md`, `docs/how-openbot-works.md`, `docs/app-guidelines.md`,
  `docs/approvals.md`, `docs/routines.md`, `docs/architecture.md` ("Asking a person"),
  `docs/configuration.md`, `docs/personal-edition.md`, `mobile/AGENTS.md`, `CHANGELOG.md`
  (Unreleased, 1.2.0, 1.1.3, 1.1.2, 1.1.0, 0.3.4, 0.3.0, 0.0.9).
- Specs and contracts: `api/openapi/conversations.yaml` (`TaskStatus`, `Task`, `resolveTask`,
  `reopenTask`, `retryTask`, `stopTask`, `routeConversationMessage`); `shared/orchestration.ts`,
  `shared/subagent.ts`, `shared/bot-prompt.ts`, `shared/decision-tools.ts`, `shared/waiting.ts`,
  `shared/check-in-offer.ts`, `shared/responsibility-turn.ts`, `shared/tool-name.ts`.
- Web app: `app/src/routes/_authed/_app/index.tsx`, `start.$startId.tsx`, `channel/new.tsx`;
  `app/src/lib/channels/start.ts`, `route.ts`, `pending-start.ts`; `app/src/lib/tasks/queries.ts`,
  `groups.ts`; `app/src/lib/auth/greeting.ts`; `app/src/components/channels/` (`composer/composer.tsx`,
  `composer/queue.ts`, `chat-transcript.tsx`, `tool-line.tsx`, `tool-activity.tsx`,
  `subtask-step.tsx`, `channel-work.tsx`, `channel-chat.tsx`, `paced-reveal.ts`, `working-now.tsx`,
  `group-chat.tsx`); `app/src/components/tasks/` (`task-thread.tsx`, `task-row.tsx`,
  `task-steer.tsx`, `task-details.tsx`, `worked-for.tsx`, `turn-work.ts`, `report-under-card.ts`);
  `app/src/components/needs-you/` (`board.tsx`, `board-row.tsx`, `needs-you.tsx`,
  `stalled-handoffs.tsx`); `app/src/components/approvals/` (`question-notice.tsx`, `waiting.tsx`,
  `inline-approval.tsx`, `ask-first-copy.ts`, `settings.tsx`); `decisions/decision-card.tsx`;
  `gallery/decisions.tsx`, `gallery/form.tsx`; `bot-profile/attention.tsx`, `profile.tsx`,
  `activity.tsx`; `bots/bot-roster.tsx`; `app-sidebar/conversations-panel.tsx`;
  `routines/routines-list.tsx`, `routine-page.tsx`; `suggestions/suggestion-row.tsx`,
  `proactive-panel.tsx`; `notifications/notify-prompt.tsx`; `settings/update-routing.tsx`;
  `delivery/reaching-you.tsx`; `manage/audit-page.tsx`; `app/src/lib/copilot/escalation-tool.tsx`,
  `handoff-tool.tsx`, `check-in-offer-tool.tsx`; `app/src/lib/notifications/reply-notice.ts`;
  `app/src/skins/*/index.ts`.
- Phone and extension: `mobile/app/index.tsx`, `conversation.tsx`, `approvals.tsx`,
  `needs-you.tsx`; `mobile/src/tasks.ts`, `routines.ts`, `approval-words.ts`;
  `extension/package.json`, `extension/src/pages/popup/`.
- Tests (titles read): `app/tests/home-fallback-routing.test.tsx`, `needs-you.test.tsx`,
  `bot-needs-you.test.tsx`, `handoff-approval-in-chat.test.tsx`, `channel-task-conversation.test.tsx`,
  `settings-tool-cards-personal.test.tsx`.

hage: `docs/research/hage-coordinator-bot.md`, `docs/adr/0013-the-human-closes-a-task-and-a-stated-goal-is-the-humans-words.md`,
`docs/research/openbot-memory-and-learning.md` (sections 6, 7, 8, 10.1).
