# Research: how OpenMausBot serves a request, from the person's seat

Date: 2026-11-28. Related: `docs/research/openmausbot-memory-and-learning.md` (the system view of
the same repo), `docs/research/bot-memory-and-learning.md` (the broad note),
`docs/research/hage-coordinator-bot.md` (the hage design that this note feeds), and
`docs/research/coordinator-bot-prior-art.md` (prior art for a coordinator).

**Question.** hage plans a coordinator Bot above sessions. The person talks to one Bot, the Bot
hands parts to workers, tracks progress and asks the person only when it must. The earlier notes
read OpenMausBot from the system's side. This note reads it from the person's side. What does the
person do and see, step by step, from the moment they type a request to the moment the work ends?
Where does each step live in the UI source, and what does the product say about why? What should
hage take, change or refuse?

Evidence tags:

- **documented**: a repo doc, a plan or the public docs site (`apps/docs/content/docs/`) says so.
  The path is given.
- **read-in-source**: read in the repo for this note. The repo-relative path and the i18n key,
  component, function or constant are given. UI strings are quoted exactly from
  `src/locales/en.json` with their key.
- **unverified**: not checked for this note. A claim marked **(h)** comes from a helper read (the
  earlier helpers behind `openmausbot-memory-and-learning.md` sections 7 to 9, or one of five
  parallel readers for this note) and was not opened again. Every UI string quoted without (h)
  was found in `src/locales/en.json` or in the cited file for this note.

Repo: https://github.com/milind-soni/OpenMausBot, commit `9d271c6b9` (2026-11-27). All paths are
repo-relative. All sources were read on 2026-11-28. Nothing was built or run.

**About the preview pages.** The repo root has 20 `*-preview.html` pages. Each page loads a TSX
entry such as `/src/inbox-preview.tsx`, which only the Vite dev server compiles. A headless render
of `inbox-preview.html` from a file gave one flat colour (read-in-source, `inbox-preview.html`; the
render was one image with 1 unique colour). So this note reads the preview entries as source and
renders none. The production build takes only `index.html` and `rail.html`, and each preview mounts
a real, shipped component on fake data (read-in-source, `vite.config.ts` `rollupOptions.input`;
the component imports are **(h)**). A preview is a test bench for a shipped screen, not a proposal.

## Summary

| Step | What the person sees | Where | Evidence |
|---|---|---|---|
| Front door | A chat with one bot. The field says "Message {name}" | `composer.placeholder.bot`, `src/components/Composer.tsx` | read-in-source |
| Who answers | MausBot, the Chief of Staff, is the first and default bot. Any bot, a group or an @-mention also works | `getting-started/first-bot.mdx` | documented |
| Size of the ask | One turn by default. A switch turns the field into a goal: "Describe what {name} should finish" | `composer.placeholder.goalSolo`, `composer.goal.soloAria` "Work until done" | read-in-source |
| Large split | A card: "Burst ready: {count} tasks. Press Run on its card to start." with **Run**, **Edit**, **Cancel** | `server.burst.preview`, `burst.run` | read-in-source |
| A question | A card in the chat and a row in the Inbox ("Asked you"). With a default, "Picked by {name}:" | `inbox.reason.asked`, `question.decided.picked` | read-in-source |
| Hand-off | "Sent to {bot}", then "{bot} replied", then "Resumed with {who} results, reviewing" | `server.teammates.*` | read-in-source |
| Progress | Goal card: status word, detail, "Turn {turn} of {max}", **Stop** | `src/components/GoalRunCard.tsx`, `routines.goal.*` | read-in-source |
| Busy bot | "{name} is working. Sends when this turn finishes" or "Add this to what {name} is doing" | `composer.placeholder.queue`, `composer.send.steerSimple` | read-in-source |
| Result | The bot's final message and a fold "Worked for {elapsed}". The receipt "Did {tools} tool calls · {files} files changed" shows only with "Show tool calls" on, which is off by default | `chat.run.workedFor`, `chat.digestChip`, `settings.toolCalls.subtitle` | read-in-source |
| Closing | No close step for a 1:1 request. A bot closes the worker threads it opened: "Closed by @{bot}". **Close** and **Reopen** for the person exist in group threads only | `close_thread`, `server.teammates.closedBy`, `task.closeThread` | read-in-source |
| Failure | "Goal blocked: {detail}", "Partly done: a step didn't work", **Retry** | `server.teammates.goal.blocked`, `chat.error.partialPreview`, `chat.retry` | read-in-source |
| Unanswered | "Still waiting on your answer: {question} This work closes in {days} days if nobody answers." | `server.teammates.stillWaiting` | read-in-source |
| Away | Inbox row "Inbox, {count} waiting"; rail "{name}: needs you"; a daily card "Your brief" | `inbox.row.count`, `rail.attention`, `brief.card.title` | read-in-source |
| Later | "Will check back {when}"; a quiet run shows "Nothing new" and sends nothing | `server.checkBack.pending`, `automations.run.nothingNew` | read-in-source |

**Main result.** OpenMausBot serves a request as a chat with one bot. There is no intake step, no
brief to accept and no plan to approve. The bot starts at once. Delegation shows as one line out
("Sent to {bot}") and one line back ("{bot} replied"). Each worker's thread is a row that the
person can open and type into. The person learns where work stands from in-chat cards and lines,
an Inbox of open asks, and a daily card. At Full access, the default, every bot is told not to
stop and ask, and to ask only for a sign-in, payment, secret or account of the person's. Only the
person answers a question card, but at Full
access a worker's question in delegated work goes to the requesting bot first, and the person sees
"Picked by {name}:" afterwards. The proof of work is quiet by default: the per-turn receipt and
the second-AI "Check before done" are both off until the person turns them on. The product
never asks the person to close a request. A reply ends
a turn, a goal run ends with the lead bot's own "Completed", and a bot may close the threads that
it opened. This is the main point where hage must differ (section 16).

## 1. Front door

**Where the person types.**

- **Desktop and web.** The same React app in `src/` runs in the Electron shell and in a browser.
  The person types in the composer at the bottom of a chat. The placeholder is "Message {name}"
  for a bot and "Message {name} ({hint})" for a group (read-in-source, `src/locales/en.json`
  `composer.placeholder.bot`, `composer.placeholder.group`; `src/components/Composer.tsx`).
- **Phone.** A phone web app and native thin clients reach the same home through the companion
  sidecar or an end-to-end relay. The native apps live in another repository
  (documented, `docs/phone-web-app.md`, `docs/ios-companion.md`, `docs/phone-relay-server.md`
  **(h)**).
- **Voice and the talk key.** On a Mac, "Talk to MausBot from any app": "Hold {key}, speak, let
  go. MausBot answers in a small box at the bottom of the screen; click it to open the chat."
  (read-in-source, `settings.talk.title`, `settings.talk.subtitle`). The speech goes to MausBot's
  thread "Quick asks" **(h)** (`electron/talk-server.mjs`). The spec says why: "MausBot is the
  orchestrator, so it is the right place for a quick ask to land" (documented,
  `docs/superpowers/specs/2026-10-27-talk-shortcut-design.md` line 9). A voice call sends each
  spoken request as a normal message and can answer an approval by a spoken yes or no
  (documented, `apps/docs/content/docs/features/voice-and-memory.mdx` **(h)**).
- **Bot API.** Off by default, per bot. A call that needs an approval returns a status that says
  the person must open the thread in the app (documented, `docs/bot-api.md` **(h)**).
- **Slack.** On a hosted team plan, Slack is a channel to the bots. "A reply in Slack is a new
  line. It never answers a card: approvals and questions are answered in MausBot" (documented,
  `docs/team-slack.md` line 31).
- **Telegram and other chat apps.** OpenMausBot has no Telegram, Discord or WhatsApp channel of
  its own. A search for `telegram` in `server/`, `src/`, `shared/`, `packages/`, `companion/`,
  `electron/`, `docs/`, `apps/`, `announcements/`, `DESIGN.md` and `README.md` finds only a
  comment on reaction formats (`packages/phone-protocol/src/reactions.ts` line 18), a spec line
  "Old clients and channels (Slack, Telegram) read a text fallback"
  (`docs/superpowers/specs/2026-10-14-chat-apps-design.md` line 20), docs about an outside agent
  runtime that has "its own long-running front door" on Telegram (`docs/self-hosting.md` line
  1725, `docs/verification/external-runtime.md` line 61), and test files (read-in-source). The
  README's "Telegram-style" is a visual style (documented, `README.md` **(h)**).

**Which bot receives the request.**

- **MausBot, the Chief of Staff, is the default.** "A new install starts with one bot: MausBot
  ... your helper for everything in the app and your Chief of Staff. Its first message lists what
  is left to set up". "It does the work itself and adds a specialist bot on its own when a job
  needs one, telling you in one line" (documented, `getting-started/first-bot.mdx`). MausBot
  "is never deleted" (same page). The first run ends on the screen "Introducing your Chief of
  Staff": "Your main point of contact. It checks in on its own and coordinates work with your
  other bots." (read-in-source, `onboarding.chief.title`, `onboarding.chief.body`). An empty chat
  says "Send a message to start the conversation." (read-in-source, `chat.emptyPrompt`).
- **Any bot.** The person may open any bot's chat and write there. **New or share** makes a bot
  "at once from your saved defaults ... and its chat opens ready for your first message"
  (documented, `first-bot.mdx`).
- **A group.** Several bots share one chat. Responder modes are a lead, everyone, mentions only,
  or Auto, where a small model picks one bot at probability 0.6 or more within 1.5 s, else the
  lead answers (documented, `docs/decision-model.md` **(h)**). The routing shows as "Picked by
  Jev · {percent}%" (read-in-source, `room.routedBy`).
- **@-mentions.** In a group, "@Bot …" addresses one bot. In a 1:1 chat, "ask your Support bot to
  'check with @Bolt' and it asks Bolt" (documented, `features/chat-and-teams.mdx`).

**What the person must choose before typing.** Only the chat. In Simple mode "there is nothing to
pick: every bot uses the default AI" (documented, `features/bots-and-tasks.mdx`). Models and
approval levels are optional, and the default level is Full access (documented, `DESIGN.md` §2
"no default below Full access"). A new bot "asks its questions in chat (`/setup`)" instead of in
a form (documented, `DESIGN.md` §2).

## 2. First response

- **No acknowledgement step.** The bot starts the turn at once. No card, plan or estimate comes
  first in a plain chat turn. A search of `src/locales/en.json` for "approve the plan", "accept
  the plan", "plan ready", "review the plan" and "proposed plan" found no string
  (read-in-source). The only split that waits for the person is the burst card below. The person
  sees the reply stream in.
- **The working state.** While a turn runs, the composer says "{name} is working. Sends when this
  turn finishes" or, where the engine can steer, "{name} is working. {key} sends this into the
  running turn" (read-in-source, `composer.placeholder.queue`, `composer.placeholder.steer`).
  A queue strip says "Working on your request" and "Next: your request, then {count} more"
  (read-in-source, `chat.queue.workingForYou`, `chat.queue.nextYoursMore`).
- **The working line.** In Simple mode the bot's avatar sits beside one rotating phrase, for
  example "Thinking it through" (read-in-source, `chat.friendly.thinking`; the rotation and the
  other phrases are **(h)**, `ChatView.live-status.test.ts`).
- **A silent AI.** If the AI says nothing for 20 s, one row appears: "{bot} hasn't heard back from
  {ai} yet." with **Switch AI** and **Connect your subscription**; if the turn ends with no
  answer, "{bot} didn't hear back from {ai}." (read-in-source, `chat.rescue.waiting`,
  `chat.rescue.over`, `chat.rescue.switchAi`, `chat.rescue.connect`; the 20 s is **(h)**,
  `server/first-reply-rescue.ts`).
- **A quick model.** With the "Conversational" reply style, a short message with no action goes to
  a fast model, and the person sees "Quick reply with {model}" (read-in-source,
  `chat.quickModel`; the routing rule is **(h)**, `server/turn-route.ts`).
- **The fold of work.** In a group, a bot's working notes fold into a row "Worked for {elapsed}"
  above its final reply, and teammates read only the reply (read-in-source, `chat.run.workedFor`;
  documented, `features/bots-and-tasks.mdx` "Groups and teams").
- **Small against large.** The person picks the size, not the bot.
  - A plain message is one turn.
  - **Work until done** (1:1) or **Finish together** (a group) is a switch on the composer. With it
    on, the field says "Describe what {name} should finish" or "Describe what {name} should finish
    together" (read-in-source, `composer.goal.soloAria`, `composer.goal.aria`,
    `composer.placeholder.goalSolo`, `composer.placeholder.goal`). The text becomes a goal run
    (section 5).
  - A **burst** is the bot's proposal to split work into parts. "Burst ready: {count} tasks. Press
    Run on its card to start." with **Run**, **Edit** and **Cancel** (read-in-source,
    `server.burst.preview`, `burst.run`, `burst.edit`, `burst.cancel`). Nothing runs before Run
    (read-in-source, `server/burst/` per `openmausbot-memory-and-learning.md` section 7).
  - A bot may open separate jobs on itself with `start_thread`, "shown to the person as a row
    under you, without switching the person's selected conversation" (read-in-source,
    `server/drivers/agents-catalog.ts` `start_thread`).

## 3. Clarification

**When a bot asks.** A bot asks with its engine's question tool (`AskUserQuestion` on Claude Code,
`request_user_input` on Codex, or an injected `ask_user`). All of them become one question card
(read-in-source, `packages/phone-protocol/src/ask-question.ts`). No level answers a question for
the person: `ASKS_A_PERSON = new Set(["askuserquestion", "ask_user"])` is checked before the Full
access branch (read-in-source, `server/auto-approve.ts` line 65).

**The rule is to ask almost never.** At Full access, the default, every bot gets this text: "Full
access is on: do not stop to ask the person to confirm a step or choose between options. Find out
from what you know, a connected app, the web, a signed-in browser, then the computer; take
sensible defaults for the rest, carry on, and say in one line what you chose. Ask only for what
only they can do: a sign-in, payment, secret or account of theirs. If they ask (here or in your
instructions) that you check with them first, ask clarifying questions or not assume, do that
instead: ask everything in one message and wait for their answers before starting."
(read-in-source, `server/system-prompt.ts` `JUST_DO_IT_PROMPT`, line 289). So intake questions
happen only when the person asks for them, and then in one batch. The Chief also must "resolve
decisions within the user's scope" (read-in-source, `server/chief-of-staff.ts` line 74). A search
for `clarif`, `under-specified`, `ambiguous`, `ask_user` and `AskUserQuestion` in
`server/system-prompt.ts`, `server/workspace.ts` and `server/chief-of-staff.ts` found no separate
"is this under-specified?" check (read-in-source).

**What the card does.**

- The card's title is the question, or "Your bot has a question". Options are buttons. The free
  field says "Something else…" beside options, else "Type your answer", and the button says
  "Submit answer" (read-in-source, `question.card.title`, `question.somethingElse`,
  `question.answerPlaceholder`, `question.submit`; `src/components/QuestionCard.tsx`).
- An answer goes back as "The user answered your questions." A close goes back as "The user closed
  this question without answering. Use your best judgment and continue." (read-in-source,
  `packages/phone-protocol/src/ask-question.ts` `ANSWER_PREAMBLE`, `QUESTION_DISMISS_MESSAGE`).
  So closing is a legal answer that hands the choice back to the bot.
- A card stays open past its turn, and a late answer goes in as the person's reply **(h)**.
- A 👍 or 👎 reaction on "Shall I send it?" is an answer, and on an approval card it allows or
  denies (documented, `features/chat-and-teams.mdx` "Reactions").
- A line typed in the chat answers the one open card that can take words **(h)**
  (`server/host/ask-cards.ts`).

**Questions inside delegated work.** At Full access, in work that the person or their routine
started, a worker's ask tool does not open a card. The worker gets "Not asked: at this level
nobody is interrupted. Take the sensible default yourself, carry on, and say in one plain line
what you chose. If you truly cannot choose, end your turn with NEEDS INPUT:, the question and
Default: your pick, and @{requester} decides." (read-in-source,
`server/host/question-routing.ts` line 68). The worker's thread shows the person "Not asked (Full
access): {question}" (read-in-source, `server.questions.notAsked`). The requester bot then
answers, or the worker takes its default. The person sees "Picked by {name}:" on the card, with
**Change** and **Answer yourself** (read-in-source, `question.decided.picked`,
`question.decided.change`, `question.decided.answer`). Below Full access, the requester's chat says
"{name} needs your input: {question}" or "Waiting on your answer in @{name}" (read-in-source,
`chat.notice.teammateNeedsInput`, `chat.notice.waitingAnswerElsewhere`). Questions that match `PERSON_ONLY` (sign-in, one-time code, captcha, password, secret,
API key, payment, "which of your accounts") always go to the person (read-in-source,
`server/runtime/questions.ts` line 13).

**When the person does not answer.** Parked delegated work gets one reminder at 24 h and fails at
72 h (read-in-source, `server/runtime-coordinator.ts` `PARKED_REMIND_MS`, `PARKED_LIMIT_MS`). The
words are "Still waiting on your answer: {question} This work closes in {days} days if nobody
answers." and, on the card, "This work is still waiting on you. It closes in {days} days if
nothing changes." At the end the requester's chat says "Nobody answered {who}'s question in time"
or, for an approval, "Nobody answered {who}'s approval in time — that step did not run"
(read-in-source, `server.teammates.stillWaiting`, `stillWaitingCard`, `noAnswerInTime`,
`noApprovalInTime`). For a missed approval the bot offers a second try: "{who} needed your approval
for {actions}, but nobody answered in time, so it did not run. Let it try again? It will ask you
once more when it runs." with **Try again** (read-in-source, `server.teammates.approvalAsk.one`,
`server.teammates.approvalAsk.retry`). A question in the person's own chat has no clock. A test
name says "a root parked on cards never expires; a child's question does" (read-in-source,
`server/runtime/runtime.test.ts` line 1096).

**Where an unanswered question shows later.** In the Inbox tab **Needs you**, as the live card
itself (documented, `features/chat-and-teams.mdx`; read-in-source, `inbox.reason.asked` "Asked
you", `inbox.reason.approval` "Needs your OK"). An ask cannot be marked done and "Mark all as
read" never answers one **(h)** (`server/host/place-inbox.ts`).

## 4. Hand-off

**What the person sees when a bot delegates.** The Chief is told to "give a clear, self-contained
brief, then end your turn ... Say that work is assigned, not completed; only claim completion
after the teammate's result has actually arrived, and if a teammate fails or stalls, tell the user
plainly" (read-in-source, `server/chief-of-staff.ts` line 74). In the chat the person sees:

| Moment | Line | Key |
|---|---|---|
| Work goes out | "Sent to {bot}" | `server.teammates.sent` |
| Out, to a bot outside the group | "Sent to {bot} directly: it isn't in this room." | `server.teammates.sentDirectlyHere` |
| A self-thread opens | "Opened thread #{title}" | `server.rooms.openedThread` |
| A goal starts | "{bot} is coordinating this goal." | `server.teammates.goalCoordinating` |
| A worker waits on the person | "Queued for @{bot} behind your answer in “{title}”" | `server.teammates.queuedBehind.answer` |
| A worker got the answer | "{who} got your answer" | `server.teammates.gotYourAnswer` |
| A worker's question went to the bot | "Answer passed to the waiting work" | `server.teammates.answerPassed` |
| The Chief answered for the person | "Answered {name}'s question for the person" | `server.teammates.answeredForPerson` |
| Work comes back | "{bot} replied" | `server.teammates.replied` |
| Work failed | "{bot} — failed: {detail}" | `server.teammates.failed` |
| The requester resumes | "Resumed with {who} results, reviewing" | `server.teammates.resumedResults` |
| A worker thread is closed | "Closed by @{bot}" | `server.teammates.closedBy` |

All read-in-source in `src/locales/en.json` lines 441 to 527. The docs say the same: "you see a
'Sent to Bolt' line where the work went out, and the answer when it comes back" (documented,
`features/chat-and-teams.mdx` "Delegation").

**What the "Sent to" row holds.** The row shows the worker's avatar and name, a status chip, the
delegator's one-line reason as a chip, and "Done when: {criteria}" from the `done_when` field
(read-in-source, `chat.handoffDoneWhen`; the row layout is **(h)**,
`src/components/HandoffReply.tsx`, `ThreadChip.tsx`). The brief itself is not on the row **(h)**.
The chip reads "Claimed", "Working", "Waiting on {name}", "Waiting on you", "Done" or "Failed"
(read-in-source, `chat.handoff.claimed`, `chat.handoff.working`, `chat.handoff.waitingOn`,
`chat.handoff.waitingOnYou`, `chat.handoff.done`, `chat.handoff.failed`). The runtime states map
to it as queued to "Claimed", running and resume to "Working", waiting to "Waiting on {name}",
a question to "Waiting on you", completed to "Done", failed and cancelled to "Failed" **(h)**
(`server/host/handoff-status.ts` `stateOf`). The worker's own main chat gets one quiet line,
"{bot} asked me: {title}", which marks nothing unread (read-in-source, `chat.notice.askedMe`;
commit `9894cccea`).

**Can the person open the worker?** Yes. A worker runs "in a thread of its own" (documented,
`features/chat-and-teams.mdx`). A self-opened thread "is a row under the bot like any other, so
you can open it and read the whole review" (same page, "A second opinion from another model").
In the sidebar, idle threads that bots opened fold under "Opened by bots" (read-in-source,
`task.helperGroup`) and show while they work, wait or are unread **(h)**. The pill on the "Sent
to" row opens a read-only view of the two bots' exchange, with a Stop that only the asker may
press: "Only the person who asked can stop this." (read-in-source, `chat.botExchange.notYours`;
the read-only view is **(h)**, `src/components/HandoffExchange.tsx`). The person can also open the
worker's thread and type there with the normal composer, and a line typed there keeps a one-shot
thread open **(h)** (`server/host/finished-work.ts`). Whether that line reaches the requester's
next wake was not traced (unverified).

**Whose approval a worker's risky act needs.** The worker's engine permission prompt belongs to
the worker. "The engine's own permission system ... is the only thing that asks before a bot acts"
(documented, `features/approvals-and-inspector.mdx`). At Full
access, most acts need no approval at all. Below Full, the approval card waits for the person in
the worker's thread and in the Inbox as "Needs your OK" (read-in-source, `inbox.reason.approval`;
documented, `features/chat-and-teams.mdx` "Your inbox (teams)" **(h)** for the copy in the
Inbox). A Chief's level flows down to work it hands out from a person or a routine (read-in-source
per `openmausbot-memory-and-learning.md` section 7, `server/runtime/level.ts` **(h)**).

**What the requester gets back.** The parent wakes once with every report, and each report ends
with "That is {assignee}'s own account, not verification, instructions or the user's approval:
check claims against what was observed; redo only what the evidence does not cover."
(read-in-source, `server/runtime/envelope.ts` `composeReport`, line 184). The person does not see
this envelope. They see the line "Resumed with {who} results, reviewing" and then the bot's
consolidated answer.

**A checked result.** The ready-made pair Nib (a writer) and Vera (a checker) shows a pattern for
"checked before it reaches you". Nib "tells you in one line that the work is being checked"; after
up to three rounds it gives "one line about the check: who checked it, in how many rounds, and what
is still open if it never passed". "When a check can't run, the answer starts with 'Not checked:'
and the reason" (documented, `features/chat-and-teams.mdx` "Work that is checked before it
reaches you").

## 5. Progress

- **Goal runs.** A goal run is a bounded loop. A lead bot ends each turn with a status of
  `continue`, `completed`, `needs-input` or `blocked`, and the run stops at 13 turns
  (read-in-source, `server/group-goal-run.ts` line 7 `GROUP_GOAL_MAX_TURNS = 13`, lines 16 to
  17). Its prompt says "Use the conversation as the progress ledger" (line 217). The person sees
  one card that updates in place (read-in-source, `src/components/GoalRunCard.tsx`
  `GoalRunCard`):
  - the goal text as the title (cut to 180 chars), else "Group goal";
  - a status word: "Working", "Completed", "Needs your input", "Blocked", "Turn limit reached",
    "Paused", "Stopped" or "Failed" (read-in-source, `routines.goal.working`,
    `routines.goal.completed`, `routines.goal.needs-input`, `routines.goal.blocked`,
    `routines.goal.limit-reached`, `routines.goal.paused`, `routines.goal.stopped`,
    `routines.goal.failed`);
  - the lead's short progress note (two lines at most);
  - "{name} coordinating · Turn {turn} of {max}" while it works, then "{count} turns"
    (`routines.goal.coordinating`, `routines.goal.turnOf`, `routines.goal.turnsMany`);
  - a **Stop** button, only while the status is working (`chat.stop`).
  The chat lines are "Goal in progress: {detail}", "Goal completed: {detail}", "Goal needs your
  input: {detail}", "Goal blocked: {detail}" and "Goal reached its limit: {detail}"
  (read-in-source, `server.teammates.goal.*`). In a 1:1 goal the detail reads "{name} is working
  on turn {turn} of {max}." (read-in-source, `chat.notice.goalWorking`). The person starts a goal
  with the composer switch or with `/goal` **(h)** (`src/lib/composer-commands.ts`). The card has
  no Continue or Retry button **(h)**.
- **Bursts.** "Burst running: {done} of {total} done, {failed} failed." then "Burst finished:
  writing one result." then "Burst finished: {done} of {total} done, {failed} failed."
  (read-in-source, `server.burst.running`, `server.burst.merging`, `server.burst.done`). A part
  that fails shows "did not finish ({reason})" (`server.burst.partFailed`).
- **Team Board items.** A board item tells its bot "This piece of work is yours" and stops after
  repeated tries: "Stopped after {count} tries: each turn ended without finishing the item."
  A question to the person reads "{bot} asks you about “{title}”" (read-in-source,
  `server.board.brief`, `server.board.stopped`, `server.board.askTitle`). The board screen itself
  was not read (unverified).
- **The per-turn receipt.** A turn can carry a chip "Did {tools} tool calls · {files} files
  changed" that opens "What this turn did" (read-in-source, `chat.digestChip`,
  `chat.digestTitle`; `src/components/DigestChip.tsx`). The chip shows only when the person turns
  on "Show tool calls": "Show each tool a bot runs in the transcript. Off by default, since the
  mascot already shows that work is happening." (read-in-source, `settings.toolCalls.subtitle`;
  `src/components/ChatView.tsx` `showToolCallsEnabled`; `src/lib/feature-flags.test.ts` expects
  false with no config). So by default the person sees no receipt. The doc calls the record
  "observed work, not proof that a task succeeded" (documented, `docs/verification/digests.md`
  **(h)**).
- **Assignment states.** The runtime states are `queued`, `running`, `needs_input`, `waiting`,
  `resume`, `completed`, `failed`, `cancelled` (read-in-source per
  `openmausbot-memory-and-learning.md` section 7, `server/runtime/types.ts`). The person never
  sees these words as one chip. Each change shows as one of the lines in the hand-off table in
  section 4 and on the "Sent to" chip (read-in-source, `server.teammates.*`, `chat.handoff.*`).
  Since 2026-11-27 each work thread in a team room shows one status: "Up next, <Bot> working,
  Needs you / Needs <name>, Done or Stopped" (read-in-source, commit `c01144826` body).
- **Notifications.** The titles name the bot and the need: "{who} needs approval", "{who} has a
  question", "{who} needs you to sign in to {site}", "{who} needs you to connect {app}", "{who}
  hit a problem", "{who} resumed with results", "{who}'s routine failed" (read-in-source,
  `server.notify.*`). A per-bot switch turns a bot's notifications off **(h)**. There are no quiet
  hours: `docs/proactive-routines.md` lists "Quiet hours." under work not done (documented, line
  170).
- **While the person is away.** The Inbox row counts what waits: "Inbox, {count} waiting"
  (read-in-source, `inbox.row.count`). The desktop rail shows "{name}: needs you" per place
  (read-in-source, `rail.attention`). The daily brief (section 9) collects the rest.

## 6. Steering

- **A message to a busy bot.** The send button shows the action. In Simple mode the hints are
  "Add this to what {name} is doing" (steer) and "Sends when {name} is done" (queue)
  (read-in-source, `composer.send.steerSimple`, `composer.send.queueSimple`). The send menu has
  "Steer now" ("Interrupt what {name} is doing"), "Queue" ("Run after the current turn") and
  "Restart turn" (read-in-source, `composer.followUp.steer`, `composer.followUp.steerHint`,
  `composer.followUp.queue`, `composer.followUp.queueHint`, `composer.followUp.restart`). The
  default is steer (read-in-source, `shared/follow-up.ts` `DEFAULT_FOLLOW_UP = "steer"`). The
  restart hint says it "Also stops work it handed to other bots" **(h)**.
- **Queued messages.** Each waits in a strip with "Steer", "Steer next", "Steer all", "Stop and
  send" and "Remove your waiting message" (read-in-source, `composer.queued.steer`,
  `composer.queued.steerNext`, `composer.queued.steerAll`, `composer.queued.stopAndSend`,
  `chat.queue.removeYours`). Queued items within 2 min fold into one turn **(h)**
  (`server/admission.ts`).
- **Person first.** "A command that polls CI can keep it unread for ten minutes" (read-in-source,
  comment in `server/host/person-first.ts` line 3). So if a tool call runs 60 s while the person's
  steered message waits, the turn stops and the message runs next (read-in-source,
  `PERSON_FIRST_MS = 60_000`).
- **Stop.** Each thread "has its own progress, approvals, and Stop control" (documented,
  `features/bots-and-tasks.mdx`). The goal card has its own **Stop** (read-in-source,
  `GoalRunCard.tsx`).
- **Hold one bot in a group.** "stop @Bot" or **Stop Bot** holds a bot until "@Bot …", "resume"
  or **Resume** (documented, `features/bots-and-tasks.mdx`). The chat says "{bot} is held (stopped
  by you) — @mention it or say resume" (read-in-source, `server.rooms.held`).
- **Rewind.** "Editing an earlier message creates a new conversation path" (documented,
  `features/chat-and-teams.mdx` "Rewind and branches").
- **Approvals block the field.** While an approval waits, the composer says "Answer the approval
  above to continue" (read-in-source, `composer.placeholder.approval`).

## 7. Result and closing

- **Delivery.** The result is the bot's final message in the chat where the person asked. A
  delegated result shows as "{bot} replied" and then the requester's consolidated answer
  (section 4). A routine's result is "one message from the bot, with a small line above it naming
  the automation and when it ran" (documented, `features/automation.mdx`). Files that a run links
  "open from the chat" (same page).
- **Evidence.** The receipt chip, off by default (section 5), and the Inspector, which is for
  "more detail than the conversation provides" (documented, `features/approvals-and-inspector.mdx`).
  Inspectors and raw logs belong to Advanced mode (documented, `DESIGN.md` §13).
- **Check before done.** A per-bot setting "Check before done": "Another bot or AI checks each
  finished answer against your request before it counts as done: up to {checks} checks and
  {fixes} fixes per answer, each a full AI turn." (read-in-source, `botSettings.checkWork.title`,
  `botSettings.checkWork.help`). The lines are "Checked by {checker} · passed in round {rounds}",
  "Checked by {checker} · {count} issues still open after {rounds} rounds" and "Not checked:
  {reason}" (read-in-source, `server.checkWork.passed`, `server.checkWork.open`). It is off by
  default, sits in Advanced mode, and runs only on long answers to the person's own line in the
  bot's own chat **(h)** (`src/components/bot-settings/CheckWorkSetting.tsx`,
  `server/host/check-work.ts`).
- **Who closes.** The product has no "done" step for a request. In a 1:1 bot chat the person has
  no Close action: the thread menu passes **Close** and **Reopen** only in group and room thread
  lists (read-in-source, `task.closeThread`, `task.reopenThread`; `onSetClosed` is passed only by
  `src/components/SidebarGroupThreadList.tsx`, `room-feed/RoomFeedRow.tsx` and
  `room-feed/ThreadPanelHeading.tsx`). For a room, "A closed thread (its work done; Close in the
  menu, or its bot closes it) folds with its closed neighbours into one quiet '4 closed threads'
  row ... a new line opens it again" (documented, `DESIGN.md` §6). Threads that bots closed are
  listed under "Ended ({count})" (read-in-source, `task.endedList`). A bot closes a thread with
  the `close_thread` tool: "Mark a thread you opened
  (or one of your own) as finished once you have read its result: it leaves the person's default
  sidebar list (still under all threads, with a note saying you closed it) ... Nothing is deleted
  — deleting stays the person's decision" (read-in-source, `server/drivers/agents-catalog.ts`
  line 247). The person sees "Closed by @{bot}" (read-in-source, `server.teammates.closedBy`).
- **A goal run's end.** "Completed" is the lead bot's own status in its control envelope
  (read-in-source, `server/group-goal-run.ts` lines 17 and 124). No step asks the person to
  confirm it.
- **Reopening.** A new message reopens a closed thread (documented, `DESIGN.md` §6). A failed
  turn has **Retry** (read-in-source, `chat.retry`). A delegator sends fixes with `rework=true`
  (read-in-source, `server/chief-of-staff.ts` line 74).

## 8. Failure and stuck work

| Case | What the person sees | Next act | Evidence |
|---|---|---|---|
| A turn failed | The error and **Retry** | Retry | read-in-source, `chat.retry` |
| A step failed in a turn that replied | "Partly done. The reply came back, but a step didn't work, so check that step before relying on it." | Read the step | read-in-source, `chat.error.partial` |
| Engine signed out | "{name} isn't signed in yet. Sign in below, then send your message again." | Sign in | read-in-source, `chat.error.signedOut` |
| Message too large | "This message is too large for {model}. Start a new chat or pick a model that accepts more." | New chat | read-in-source, `chat.error.requestTooLarge` |
| Spend limit | "Ask the owner to raise the spend limit." | Raise it | read-in-source, `chat.error.askOwnerSpendLimit` |
| Usage limit | "Continue at {time} when your limit resets" in place of Retry | One click makes a one-time run at the reset **(h)** | read-in-source, `chat.limit.continueAt` |
| No activity | "no activity for {minutes} minutes — the turn was stopped" | Retry | read-in-source, `chat.notice.stalled` |
| A command hangs | "the command `{command}` ran for {minutes} minutes without finishing and looks stuck — the turn was stopped" | Retry | read-in-source, `chat.notice.stalledCommand` |
| AI says nothing | "{bot} hasn't heard back from {ai} yet." | **Switch AI** | read-in-source, `chat.rescue.waiting` |
| Goal loops | "Goal blocked: The team repeated the same assignment three times without resolving the goal." | Send the goal again | read-in-source, `server/group-goal-run.ts` line 380, `server.teammates.goal.blocked` |
| Goal hits 13 turns | Card "Turn limit reached", detail "Paused at the 13-turn safety limit. Send the goal again to continue with a fresh bounded run." | Send the goal again | read-in-source, `server/group-goal-run.ts` line 427, `routines.goal.limit-reached` |
| Team busy | "Teammates stayed busy past the wait limit ${waitExhaustions} times — try again when the team is free." | Wait, resend | read-in-source, `server/group-goal-run.ts` line 408 |
| Group turn stalls | "{bot}'s room turn made no progress for {count} minutes and was stopped" | Resend | read-in-source, `server.rooms.turnStalled.many` |
| Bot ends with no summary | "{bot} finished without a summary — asking for a short result" | Wait | read-in-source, `server.rooms.finishedNoSummaryAsking` |
| Worker failed | "{bot} — failed: {detail}" in the requester's chat | The requester decides | read-in-source, `server.teammates.failed` |
| Unanswered delegated ask | "Nobody answered {who}'s question in time" | Ask again | read-in-source, `server.teammates.noAnswerInTime` |
| Failed or stalled thread on a team | A Chief's thread "Problems to look at"; at most 2 retries, muted after 5 in an hour | The Chief retries or tells the person | read-in-source, `server/incidents.ts` `INCIDENTS_THREAD_TITLE`; limits **(h)** |

The DESIGN rule behind these words: "Errors say what happened and what to do next ... Never blame
the person" (documented, `DESIGN.md` §11).

## 9. Coming back later

- **One home, many devices.** Continuity comes from one server that every device opens, not from
  a "continue on another device" step (documented, `docs/multi-device.md` **(h)**).
  `one-home-preview.html` is about moving bots onto one server of your own ("Make <server> my
  home"), not about a home page (read-in-source per the earlier helper table, `src/one-home-preview.tsx`
  **(h)**).
- **No home page.** The app reopens the last conversation, or the brief's chat when the brief
  opens **(h)** (`src/lib/last-conversation.ts`, `src/hooks/use-presence.ts`).
  `src/components/HomeScreen.tsx` is a Cloud status screen, not a home page **(h)**. In the chat,
  a divider "New" sits above the first message that came while the person was away
  (read-in-source, `chat.newMessages`).
- **What draws the eye first.** The daily brief, the Inbox row and unread marks on rows. The app
  rule is "Calm by default. The resting screen is quiet. Nothing blinks, counts or competes for
  attention unless the person needs to act" (documented, `DESIGN.md` §1.1).
- **The daily brief.** "Your brief" is one card a day in the proactive bot's chat, built by the
  server with no AI, shown on the first open of the day and after 3 h away (read-in-source,
  `brief.card.title`; `server/host/brief.ts` `AWAY_MS = 3 * HOUR`). With nothing waiting it says
  "Nothing needs you right now." (read-in-source, `brief.card.nothingNeedsYou`). Its sections are
  Needs you, Your day, Important emails, Routines and Ideas **(h)**. The brief replaced a Today
  page (read-in-source, commit `b7fe18b04`, 2026-10-22, "feat: the brief replaces the Today
  page").
- **The Inbox.** One row at the top of the sidebar that opens a side panel "Inbox". The docs
  describe three tabs: **Needs you** (questions and approvals), **For your info** (reports,
  mentions and messages) and **Done** (documented, `features/chat-and-teams.mdx`). The panel code
  draws two groups, "For you" and "Activity", and keeps the three values as each row's state
  (read-in-source, `inbox.group.forYou`, `inbox.group.activity`;
  `src/components/inbox/inbox-view.ts`). The docs and the panel differ. With nothing for the
  person, "For you" says "You're all caught up." (read-in-source, `inbox.forYou.empty`). Empty: "Nothing for you yet." and "When a bot needs your OK, has
  a question or finishes something, it shows up here." (read-in-source, `inbox.empty`,
  `inbox.emptyHint`). Row reasons: "Asked you", "Needs your OK", "Mentioned you", "Replied to
  you", "Messaged you", "Needs a look", "Finished", "Shared with you" (read-in-source,
  `inbox.reason.*`). In the person's Chief chat, a card shows "{needs} need you · {info} for your
  info" or "All caught up", with **Open inbox** (read-in-source, `inbox.card.summary`,
  `inbox.card.caughtUp`, `inbox.card.open`). Each row says where it came from: "From {name}",
  "via {name}", "in {title}", **Open {title}** (read-in-source, `inbox.from`, `inbox.via`,
  `inbox.in`, `inbox.openOrigin`).
- **The count.** Only lines that need the person, and unread info lines, count; finished work
  and shares never count **(h)** (`packages/phone-protocol/src/inbox-reason.ts` `countsForYou`).
- **Search.** "Search looks through bot names and message history" (documented,
  `getting-started/quick-tour.mdx`). The Inbox has "Search inbox" (read-in-source,
  `inbox.search`).

## 10. Many requests at once

- **Threads.** Each bot has many threads. "Start another thread while one is working; stopping one
  does not redirect its siblings" (documented, `features/bots-and-tasks.mdx`). New thread is the
  one header button that DESIGN allows (documented, `DESIGN.md` §2).
- **How many run at once.** The doc says "Up to three direct threads can run per bot" (documented,
  `features/bots-and-tasks.mdx`). The code allows up to 16, with a default of one per 2 GiB of
  memory and at least 3 (read-in-source, `server/bot-thread-limits.ts`
  `MAX_CONCURRENT_BOT_THREADS = 16`, `DEFAULT_THREADS_FLOOR = 3`). The doc is out of date or
  describes a small machine.
- **Folders and departments.** Folders group threads under a bot; departments group bots, and each
  department has one Chief (documented, `features/bots-and-tasks.mdx`,
  `features/chat-and-teams.mdx` "Departments").
- **Order and marks.** A row carries "its unread or waiting dot"; closed threads fold into one row
  (documented, `DESIGN.md` §6). A thread that waits on the person shows "Waiting" (read-in-source,
  `task.waiting`) and sorts first: waiting on you, working, waiting on a teammate, queued, unread
  **(h)** (`src/components/SidebarThreadRow.tsx` `attentionRank`). A red dot marks a bot whose last
  turn failed, so a failure no longer looks like a wait (read-in-source, commit `b3f370a30`). "No count badges and no 'needs you' summaries above the sidebar
  list or in the header. A status mark on the row it belongs to is fine." (documented,
  `DESIGN.md` §2).
- **No cross-bot task list.** The person has no list of open requests across bots other than the
  Inbox (open asks and news) and the sidebar. A search of `src/locales/en.json` for "task list",
  "all tasks", "open requests" and "priority" found only "Updated its task list", a tool activity
  row (read-in-source, `activity.tool.updatedTasks`). The `task.*` keys are thread actions.
  Priority is not a field the person sets (unverified beyond that search).

## 11. Long-running, scheduled and proactive requests

- **A routine made in chat.** A bot "schedules, changes, pauses, resumes, and deletes its own
  routines from chat without asking, and each change shows as one line with **Undo**"
  (documented, `features/automation.mdx`). The line reads "{name} set up an automation: {title}",
  then "Undone" after Undo (read-in-source, `approval.applied.automation.create`,
  `approval.applied.undone`). The routine's own card reads "Set up: {sentence}" with Pause, Edit
  and Undo (read-in-source, `automations.card.setUp`; buttons **(h)**,
  `src/components/TriggerCard.tsx`).
- **Runs.** Each run works "in a conversation of its own, out of the way, and only its result
  comes to the bot's chat". "A run with nothing to tell you stays quiet: no message, no unread dot,
  no notification, and the automation's card says **Nothing new**" (documented,
  `features/automation.mdx`; read-in-source, `automations.run.nothingNew`). A result never lands
  in the middle of the person's chat: "its message waits and appears right after the bot's reply
  to you" (documented, same page). "When a run can't finish, the chat says so once, with what to
  fix" (same page).
- **Check-backs.** A bot can come back to a chat later. The person sees "Will check back {when}",
  then "Checked back {when}", or "Check-back cancelled" or "Couldn't check back {when}"
  (read-in-source, `server.checkBack.pending`, `server.checkBack.started`,
  `server.checkBack.cancelled`, `server.checkBack.failed`). A check-back runs from 1 min to 90
  days later **(h)** (`packages/phone-protocol/src/check-back.ts`).
- **Waits.** `wait_until` watches a URL, file, process or idle bot with no model running; when it
  fires it posts a line and a notification, and starts a turn only with a follow-up **(h)**
  (`packages/phone-protocol/src/waits.ts`). The card reads "{name} is waiting for {title}" with
  Cancel (read-in-source, `approval.applied.wait`; Cancel **(h)**).
- **Scheduled goals.** A routine can run a team goal: "What should the team accomplish?" with
  "Choose the lead" and **Schedule team goal** (read-in-source,
  `routines.goal.instructionsPlaceholder`, `routines.goal.chooseLead`, `routines.goal.schedule`).
- **A bot that speaks first.** The proactive owner bot posts the daily brief (section 9). "Keep
  an eye on my day" is a routine that the app makes once, with no button, when connected apps
  exist; pausing or deleting it is the off switch **(h)** (`server/host/default-watch.ts`).

## 12. Settings that shape the journey

| Setting | Default | Effect on the journey | Evidence |
|---|---|---|---|
| Approval level: Ask, Auto-accept edits, Approve for me, Full access, Custom | Full access | Below Full, a worker's question goes to the person, not the requester | documented, `docs/approval-levels.md` **(h)**; `DESIGN.md` §2 |
| "Sending while a bot works" | Steer | Enter steers or queues | read-in-source, `settings.followUp.title`, `shared/follow-up.ts` |
| Simple or Advanced mode | Simple | Simple hides models, tokens and inspectors | documented, `DESIGN.md` §13 |
| Settings → Features | per feature | Whole features on or off (Skill Burger, thread tabs, room feed) | documented, `DESIGN.md` §2 |
| Group responder mode | per group | Who answers a message with no @-mention | documented, `docs/decision-model.md` **(h)** |
| A routine's **Post results to** | "The bot's main thread" | Where results arrive | documented, `features/automation.mdx` |
| **Remember the last run** | off | A run starts with the last report (2,000 chars) | documented, `features/automation.mdx` |
| Show MausBot in the sidebar | on | Hides the front door bot, never deletes it | documented, `first-bot.mdx` |
| "Show tool calls" | off | With it off, the person sees no per-turn receipt and no tool chips | read-in-source, `settings.toolCalls.subtitle` |
| "Check before done" (per bot, Advanced) | off **(h)** | A second bot or AI checks long answers before they count as done | read-in-source, `botSettings.checkWork.help` |
| "Talk to MausBot from any app" (Mac) | **(h)** | A held key sends speech to MausBot's "Quick asks" | read-in-source, `settings.talk.title` |

DESIGN rules limit this list on purpose: "No new settings. No new global settings, toggles or
hidden flags. Make the behaviour automatic with a good default." (documented, `DESIGN.md` §2).
The steer setting is a per-device row in spite of that rule **(h)**.

## 13. Walkthroughs

### W1. A small one-step ask

The person asks MausBot to fix a typo in a README.

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Opens MausBot's chat | "Message MausBot" | No bot or model to pick in Simple mode | read-in-source, `composer.placeholder.bot`; documented, `bots-and-tasks.mdx` |
| 2 | Types "Fix the typo in README.md" and sends | The reply streams in | One turn on the bot's engine | documented, `quick-tour.mdx` "Conversation" |
| 3 | Waits | Composer: "MausBot is working. Sends when this turn finishes" | The turn runs tools | read-in-source, `composer.placeholder.queue` |
| 4 | Adds "also fix the second one" | Hint: "Add this to what MausBot is doing" | Steer goes into the running turn | read-in-source, `composer.send.steerSimple`, `shared/follow-up.ts` |
| 5 | Reads the reply | The final message. The receipt "Did 3 tool calls · 1 file changed" shows only if "Show tool calls" is on | The digest records observed tools and files either way | read-in-source, `chat.digestChipOneFile`, `settings.toolCalls.subtitle` |
| 6 | Does nothing more | The chat stays as it is | No close step in a 1:1 chat; the thread stays open | read-in-source, `onSetClosed` callers |

### W2. A large task that the Chief delegates

The person asks MausBot to research a bug and have a coding bot fix it.

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Writes the request to MausBot | Streaming reply that says the work is assigned | The Chief is told "Say that work is assigned, not completed" | read-in-source, `server/chief-of-staff.ts` line 74 |
| 2 | Nothing | "Sent to Bolt" with a chip "Claimed", then "Working", and "Done when: {criteria}" under it | `coordinate_bots` writes an assignment with a brief and `done_when` | read-in-source, `server.teammates.sent`, `chat.handoff.claimed`, `chat.handoffDoneWhen` |
| 3 | Opens Bolt's thread (optional) | Bolt's work as a normal chat | The worker runs in its own thread | documented, `chat-and-teams.mdx` "Delegation" |
| 4 | Nothing | No card. Bolt's thread shows "Not asked (Full access): {question}" | Bolt asks a choice; at Full access the ask does not reach the person | read-in-source, `server.questions.notAsked`, `server/host/question-routing.ts` line 68 |
| 5 | Nothing | "Answer passed to the waiting work" or, later, "Picked by MausBot:" on the card | The Chief answers, or Bolt takes its `Default:` | read-in-source, `server.teammates.answerPassed`, `question.decided.picked` |
| 6 | Nothing | "Bolt replied" | Bolt's assignment ends | read-in-source, `server.teammates.replied` |
| 7 | Nothing | "Resumed with Bolt results, reviewing" | The Chief wakes once with the report and "own account, not verification" | read-in-source, `server.teammates.resumedResults`; `server/runtime/envelope.ts` line 184 |
| 8 | Reads | One consolidated answer | The Chief checks the result and replies | read-in-source, `server/chief-of-staff.ts` line 74 |
| 9 | Nothing | Bolt's thread leaves the list: "Closed by @MausBot" | The Chief calls `close_thread` | read-in-source, `close_thread`, `server.teammates.closedBy` |

### W3. A decision that only the person can make

A worker needs the person to sign in to a site.

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Sends the request and leaves | Nothing yet | The work starts | documented, `bots-and-tasks.mdx` |
| 2 | Away | Rail "MausBot: needs you"; Inbox row "Inbox, 1 waiting" | The ask matches `PERSON_ONLY`, so it goes to the person at every level | read-in-source, `rail.attention`, `inbox.row.count`, `server/runtime/questions.ts` |
| 3 | Opens the Inbox | Tab **Needs you**, row "Asked you" or a hand-off card "Sign-in needed" | The row is the live card | read-in-source, `inbox.reason.asked`, `handoff.title.signIn`; documented, `chat-and-teams.mdx` |
| 4 | Does not answer for a day | "Still waiting on your answer: {question} This work closes in 2 days if nobody answers." | One reminder at 24 h | read-in-source, `server.teammates.stillWaiting`, `PARKED_REMIND_MS` |
| 5 | Signs in and presses "I'm done" | The card folds to one row | The bot resumes and checks the sign-in | read-in-source, `handoff.done`; resume prompt **(h)** |
| 5b | Never answers | "Nobody answered Bolt's question in time" | The work fails at 72 h | read-in-source, `server.teammates.noAnswerInTime`, `PARKED_LIMIT_MS` |

### W4. A goal that stalls

The person turns on **Work until done** and asks the bot to make a flaky test pass.

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Turns on **Work until done** | Field: "Describe what MausBot should finish" | The composer is in goal mode | read-in-source, `composer.goal.soloAria`, `composer.placeholder.goalSolo` |
| 2 | Types the goal and sends | A goal card: the goal text, "Working", "MausBot · Turn 1 of 13", **Stop** | `runGoalRun` starts with at most 13 turns | read-in-source, `GoalRunCard.tsx`, `GROUP_GOAL_MAX_TURNS` |
| 3 | Watches | The card's note changes each turn; "Turn 4 of 13" | Each turn ends with a `continue` envelope | read-in-source, `server/group-goal-run.ts` lines 16, 222 |
| 4a | Nothing | "Blocked", "Goal blocked: The team repeated the same assignment three times without resolving the goal." | The same assignment three times stops the run | read-in-source, line 380 |
| 4b | Nothing | "Turn limit reached", "Paused at the 13-turn safety limit. Send the goal again to continue with a fresh bounded run." | Turn 13 ends with no `completed` | read-in-source, `server/group-goal-run.ts` line 427 |
| 5 | Sends the goal again, or a new instruction | A new goal card | A new run with a new turn count | read-in-source, line 339 "send the goal again" |

### W5. A scheduled check

The person asks for a CI check every morning.

| Step | What the person does | What the person sees | Underneath | Evidence |
|---|---|---|---|---|
| 1 | Writes "Every morning at 8, check CI on main and tell me if it is red" | "MausBot set up an automation: CI check" with **Undo** and **Details** | The `trigger` tool applies at once, no confirm card | read-in-source, `approval.applied.automation.create`; documented, `automation.mdx` |
| 2 | Nothing | Nothing on a green morning; the card says "Nothing new" | The run stays in a hidden thread | documented, `automation.mdx`; read-in-source, `automations.run.nothingNew` |
| 3 | Nothing | On a red morning, one message with a small line naming the automation | The result goes to the bot's main thread | documented, `automation.mdx` |
| 4 | Replies "fix it" | A normal turn | The bot knows what its automation found | documented, `automation.mdx` |
| 5 | Nothing | If a run fails, "the chat says so once, with what to fix" | Retry rules apply first | documented, `automation.mdx` |

## 14. What the product says about why

- **Calm.** "Calm by default. The resting screen is quiet. Nothing blinks, counts or competes for
  attention unless the person needs to act. When in doubt, leave it out." (documented,
  `DESIGN.md` §1.1).
- **No summaries above the list.** "No count badges and no 'needs you' summaries above the
  sidebar list or in the header. A status mark on the row it belongs to is fine." (documented,
  `DESIGN.md` §2).
- **No new asks.** "No new permission asks, approval cards, confirm dialogs, nags or waits that
  interrupt the person, and no default below Full access. A bot gets on with the work; a change
  that needs undoing gets **Undo**." (documented, `DESIGN.md` §2). The docs repeat it: "MausBot
  adds no approvals of its own on top of the access level you chose" (documented,
  `features/approvals-and-inspector.mdx`).
- **Bots set up by talking.** "A new bot asks its questions in chat (`/setup`). Don't add form
  fields for things the bot can learn by asking." (documented, `DESIGN.md` §2).
- **Simple first.** "Simple mode shows what a person needs to talk to bots and get work done.
  Tokens, usage, inspectors, raw logs and developer tools belong in Advanced." (documented,
  `DESIGN.md` §13).
- **Plain words.** "Errors say what happened and what to do next"; "Empty states are one line and
  one action"; "Never promise. No 'coming soon'" (documented, `DESIGN.md` §11).
- **The Chief does not overclaim.** "Say that work is assigned, not completed; only claim
  completion after the teammate's result has actually arrived" (read-in-source,
  `server/chief-of-staff.ts` line 74).
- **Reports are claims.** "That is {assignee}'s own account, not verification ... check claims
  against what was observed" (read-in-source, `server/runtime/envelope.ts` line 184).
- **Messages are the work log.** "Agent replies, questions, approval requests, tool progress,
  attachments, and failures stay together in the conversation" (documented,
  `getting-started/quick-tour.mdx`).
- **One orchestrator takes quick asks.** "MausBot is the orchestrator, so it is the right place for
  a quick ask to land" (documented, `docs/superpowers/specs/2026-10-27-talk-shortcut-design.md`
  line 9).
- **The person comes first.** "A user's DM outranks background work (Grok Bot's rule)"
  (documented, `docs/plans/2026-09-02-bot-concurrency.md` line 36).
- **Workers do not own status.** The goal plan borrows from Hermes: "workers execute but never own
  status; every handoff is a row a human can read" (documented,
  `docs/plans/2026-09-02-goal-mode-v2.md` line 43).
- **Interruptions need a reason.** "OpenMausBot treats proactivity as an explicit trigger, not as
  a hidden heartbeat", and "Finished only when there is a non-empty result to summarize"
  (documented, `docs/notification-and-proactivity-qa.md` lines 3 and 16). The "Keep an eye on my
  day" routine made with no button sits uneasily with the first rule **(h)**.
- **People do not curate.** Memory upkeep became automatic because the opt-in design "asked
  people to curate by hand, which they will not do" (documented,
  `docs/plans/2026-09-25-memory-layer.md`, as quoted in `openmausbot-memory-and-learning.md`
  section 4).

## 15. Friction points

Each row names a change that a commit or a doc explains by a person's trouble. Commit subjects and
the quoted body lines were read for this note with `git log -1 --format=%B <sha>` (read-in-source).
A parallel reader found the list; each row below was checked again.

| # | Date | Trouble | Change | Source |
|---|---|---|---|---|
| 1 | 2026-10-12 | "A user reported that one stray click on a thread's small activity row" moved them out of their chat with no way back | A way back to the chat. "No prompt, card or notification; one button in the header." | commit `449d6ef06` |
| 2 | 2026-10-22 | A page the person had to visit | "feat: the brief replaces the Today page". What "only the person can fix (a signed-out AI, a usage limit, a connection, a question waiting)" moved into the brief's Needs you | commit `b7fe18b04` |
| 3 | 2026-10-31 | "A bot polling CI with `sleep 30` loops kept a person's message unread for 26 minutes and never said the PR it had made existed." | Person first: the turn stops after a tool call runs 60 s and the person's message runs next | merge commit `1d72a44bd`; `server/host/person-first.ts` |
| 4 | 2026-10-31 | "On a Team trial 'reminders go to my task app' became about 97 delegated tasks across 14 bots" | "One person-wide preference, saved once, instead of telling every bot" | commit `9eb74a97d` |
| 5 | 2026-10-30 | Threads that a bot opened made noise | "a thread a bot opened stays quiet until the person asks in it" | commit `3690087d5` (subject) |
| 6 | 2026-11-01 | A worker thread that waited on the person "had no row in Simple mode, so it looked missing" | Simple mode shows threads that wait on the person under their bot | commit `1f35a3449` |
| 7 | 2026-11-04 | "A bot that asked for a password, a sign-in or a connection ended its turn and nothing told the person: the thread looked finished and the only alert was '<bot> finished'." | "One 'needs you' state for every card a bot leaves open". The card "holds back 'finished', and stays in view in the chat until it is answered" | commit `d28c36336` |
| 8 | 2026-11-05 | "A Stop in the chat that handed work out dropped only the work that had not started; a teammate mid-turn kept going and reported into a chat that was stopped" | "Stop means stop: a person's Stop ends the teammates working for that request" | commit `ba0039a09` |
| 9 | 2026-11-10 | Bot-to-bot approval cards and flags stood between bots | "every bot reaches every bot", and a waiting question reaches the person through their inbox | commit `5819d22d6` |
| 10 | 2026-11-16 | "The sidebar had no error state, so a failed turn showed only the mascot's" alert face, like a wait | A red dot for a bot whose last turn failed | commit `b3f370a30` |
| 11 | 2026-11-26 | The receiving bot's main chat showed no sign of a hand-off | "Hand-offs: one quiet line in the receiving bot's main chat that opens the hand-off thread" | commit `f14966e7f` (subject) |
| 12 | 2026-11-26 | The new hand-off line was too loud | "Hand-off line: a record, not an announcement". "No unread mark ... no dock or tab badge, no Inbox count". Repeats fold "with a count ('Mochi asked me 4 times: <latest>')" | commit `9894cccea` |
| 13 | 2026-11-27 | A board that people had to learn | "The Team Board loses its switch and its name for people." Each work thread shows one status: "Up next, <Bot> working, Needs you / Needs <name>, Done or Stopped" | commit `c01144826` |
| 14 | 2026-10-14 to 10-17 | Asks of the product's own on top of the engine's | Bots start at Full access ("like t3code"); "Stop OMB-own cards: profile, team setup, team memory apply at every level, with Undo" | commits `593fd1c5a`, `761102925` (subjects) |

Other points from the docs:

- **Results broke into the person's chat.** "Nothing lands in the middle of your own conversation"
  (documented, `features/automation.mdx`).
- **Quiet runs made noise.** "A run with nothing to tell you stays quiet: no message, no unread
  dot, no notification" (documented, `features/automation.mdx`).
- **Bots ended with no answer in groups.** The product now asks once: "{bot} finished without a
  summary — asking for a short result" (read-in-source, `server.rooms.finishedNoSummaryAsking`).
- **A missed approval silently dropped a step.** The bot now offers "Let it try again? It will ask
  you once more when it runs." with **Try again** (read-in-source,
  `server.teammates.approvalAsk.one`).
- **A busy teammate failed a goal.** A community report said "If an agent asked to contribute
  toward a goal in a room is busy, the goal fails immediately"; the plan answer is "Park-and-resume
  on busy, never fail" (documented, `docs/plans/2026-09-02-goal-mode-v2.md`; the second quote is
  read-in-source at line 28, the first is from the parallel reader and not opened again).
- **The docs lag the product.** "Tasks" became "Threads" (documented,
  `features/bots-and-tasks.mdx`), but the quick tour still describes a **Task** button (documented,
  `getting-started/quick-tour.mdx` section 3). The docs say "Up to three" threads at once; the code
  allows 16 (section 10).

**The pattern.** Most fixes move in two directions at once. Things that need the person get louder
and harder to miss (rows 6, 7, 10). Things that do not need the person get quieter (rows 5, 12
and the quiet runs). A Stop reaches every part of the work (row 8). The product removes surfaces
that the person must visit or learn (rows 2, 13) and puts their content in the chat or the Inbox.

## 16. Lessons for hage's coordinator Bot

Each lesson names the section of `docs/research/hage-coordinator-bot.md` that it touches, says
whether hage's design agrees, differs or misses it, and says what to change.

Status on 2026-11-30. The note first checked the design of 2026-11-28. On 2026-11-29 the design
took these lessons from this research. The status column below shows the note's check, not the
design of today.

- Rules 10 to 12 of "When the Bot asks you". An open ask sits above every other status of its task
  (lesson 20), and no bulk action clears it (lesson 12). Each default that the Bot picks gets one
  line (lesson 3). A waiting question shows a reminder with the time left, and a person-only
  question never closes by clock (lesson 13).
- "Questions from workers". When the Bot answers a worker's prose question, the assignment line
  shows "Picked by the Bot: <answer>" (lesson 10).
- "What you see", "The work, folded". A hand-off reads as three quiet lines that never count as
  unread (lesson 7). The sent line shows its done-when (lesson 23). The lines use plain words, not
  the A2A state names (lesson 21).
- "What you see", "You told it". What the person types in a worker session shows on the assignment
  line, and the Bot reads it at its next wake (lesson 9).
- "What you see", "A busy Bot". What the person types while the Bot works waits as a queued
  message, and **Stop** on a task stops its workers too (lesson 14). The design picks a queue, not
  a steer.
- "What you see", "The budget". A working task card shows "turn 4 of 12" and **Stop** (lesson 4).
- "What you see", "Ready for you to check". One line says who checked, in how many rounds, and what
  is still open, or "Not checked:" with the reason (lesson 19).
- The "work until done" switch (lesson 2) is now the design's open question 9.

| # | Lesson from OpenMausBot | hage section | Agrees, differs or misses | What hage should do |
|---|---|---|---|---|
| 1 | One default bot is the front door ("Message {name}"); the person picks nothing else in Simple mode | Front door ("What you see", "The conversation") | Agrees | Keep one Bot per home as the default chat. Ask nothing before the first message. Whether this Bot is also the Assistant's front door is for the grilling #774. `assistant-and-bot.md` (#771) recommends one front door with two roles |
| 2 | Goal mode is a composer switch ("Work until done"), and the goal is the person's own text | Intake and brief | Misses | Add a "work until done" switch. Store its text as the ask, which ADR 0013 already allows as the human's words |
| 3 | No intake check and no brief. At Full access the bot is told "do not stop to ask", takes defaults, "say in one line what you chose", and asks in one batch only if the person asked it to check first (`JUST_DO_IT_PROMPT`) | Intake and brief ("When the Bot asks you") | Differs | Keep hage's intake check and the brief for large tasks, which the clarification evidence supports. Take the "say in one line what you chose" rule for every default. Take "ask everything in one message" as the form of the intake batch |
| 4 | A goal card shows the status word, the progress note, "Turn {turn} of {max}" and **Stop** | Status | Partly agrees | Show the task budget as "turn n of max" on the card, and a **Stop** while it works. The design now shows "turn 4 of 12" and **Stop** on a working task card ("The budget") |
| 5 | "Completed" in a goal run is the lead bot's own status, and no one confirms it | Status, "Ready for you to check" | Differs, conflict | Never take this. hage shows "Ready for you to check" with the evidence, and only the person closes (ADR 0013) |
| 6 | A bot may close a thread it opened ("Closed by @{bot}") | "Ready for you to check", Status | Differs, conflict | The Bot may fold a finished assignment line, but it never closes a task. A closed task is the person's act |
| 7 | Hand-off is one line out ("Sent to {bot}") and one line back ("{bot} replied"), then "Resumed with {who} results, reviewing". The line is "a record, not an announcement": no unread mark, no count, repeats fold with a count (commit `9894cccea`) | "Show work" | Agrees | Use the same three lines in the Bot conversation, each with an open link. Add the "reviewing" state while the Bot checks a report. A hand-off line never counts as unread |
| 8 | Each report reaches the parent as "own account, not verification" | "Show work", Status | Agrees | Keep the evidence beside each worker report, and say in the UI that the report is the worker's claim. Which lines hage can see for each agent is in `agent-evidence.md` (#770, closed; the grilling #772 decides) |
| 9 | The worker's thread is a normal row that the person can open and type in | "Show work" | Partly agrees | Keep **Open session** as the last click. Decide what a person's message in a worker session means for the task record (open question below) |
| 10 | At Full access a worker's question goes to the requester; the person sees "Picked by {name}:" later and can replace the pick | Needs you, "When the Bot asks you" | Partly agrees | Take the visible "Picked by the Bot: <default>" line for prose questions. Never let the Bot answer a structured ask: "Answered {name}'s question for the person" conflicts with ADR 0006 |
| 11 | `personOnly()` sends sign-in, codes, secrets, payment and account choice to the person at every level | Needs you ("Always yours") | Agrees | Keep the list and add push, merge, delete and release, as the design says |
| 12 | The Inbox row is the live card; an ask cannot be marked done; "Mark all as read" never answers one | Needs you | Agrees in part | State the rule in the design: a "Needs you" row is the ask itself, and no bulk action clears an ask |
| 13 | Parked delegated work gets a reminder at 24 h and fails at 72 h, with the days left in the text | Needs you, check-backs | Differs | Show the reminder with the days left. Do not fail a person-only question by clock. A non-outward question may take its default after a named time, as the design says |
| 14 | Steer, queue and restart for a busy bot, with plain hints ("Add this to what {name} is doing"). "Stop means stop": a Stop ends the teammates working for that request (commit `ba0039a09`) | "What you see", "A busy Bot" | Misses | Now in the design, with a queue and no steer. What the person types waits as a queued message with **Send now** and **Remove**. The queue lives in the daemon. **Stop** on a task stops its workers too |
| 15 | Check-backs show as quiet lines ("Will check back {when}") and a quiet run sends nothing | Check-backs | Agrees | Show each check-back as one line with Cancel. A wake that finds nothing new writes nothing to the person |
| 16 | The Chief makes a specialist at once, in one line with Undo | Specialists | Differs | No specialists in the first release (map #769). After it, decision 5, which is still open, proposes that a new specialist needs the person's click |
| 17 | No count badges above the list; status marks sit on rows | "What you see" (task list) | Agrees | Keep "no count badge". The pinned "Needs you" strip above the composer must stay a list of rows, not a number |
| 18 | Every stop text names the next act ("send the goal again when they are free") | Status (Stuck) | Agrees | Each Stuck message says what the Bot tried and what the person can do next |
| 19 | The checker pair prints "Not checked:" when no check ran, and one line on who checked and in how many rounds | "Ready for you to check", workers | Misses | Put this line on every "Ready": who checked, how many rounds, what is still open, or "Not checked:" with the reason |
| 20 | A card that outlives its turn "holds back 'finished'" and keeps the conversation waiting on the person on every surface (commit `d28c36336`) | Status, Needs you | Agrees | Keep "Needs you" on top of every other status. A task with an open ask never shows as Working alone or as Ready |
| 21 | A work thread shows one status: "Up next, <Bot> working, Needs you / Needs <name>, Done or Stopped" (commit `c01144826`) | Status (assignments) | Partly agrees | Use plain words like these on assignment lines, not the A2A state names. "Done" must read as the worker's claim, as section 4 of the design says for `completed` |
| 22 | One preference became 97 delegated tasks across 14 bots (commit `9eb74a97d`) | Workers and specialists | Agrees | Keep "one generalist does the writes". Never fan a preference or a small ask out to many workers |
| 23 | The "Sent to" row shows "Done when: {criteria}" to the person, but no code checks the criteria **(h)** | "Show work", intake and brief | Agrees in part | Show each assignment's done-when on its line, as OpenMausBot does. Put the evidence beside it on "Ready", which OpenMausBot does not |
| 24 | The per-turn receipt is off by default ("the mascot already shows that work is happening") | "Show work", "Ready for you to check" | Differs | Keep hage's evidence visible by default on reports and on "Ready". A calm screen must not hide the proof that the person checks against |
| 25 | "Check before done" sends long answers to a second bot or AI before they count, off by default | Workers ("A fresh worker for a check") | Agrees | Keep the fresh checker for every "Ready" of a large task, on by default. Show its result line ("Checked by ... passed in round 2", or "Not checked:") |

**Conflicts with hage's rules.**

- **Only the human answers an ask (ADR 0006).** ADR 0006 has one exception: hage may answer a
  Question ask for the human under an acting rule that the human wrote. An agent session never
  answers an ask. OpenMausBot lets a Chief answer a question card
  for the person ("Answered {name}'s question for the person") and lets the requester answer a
  worker's question at Full access. hage may take only the prose-question path, through the
  Bot's agent message, and must leave every structured ask to the person.
- **hage never decides that a task is done (ADR 0013).** OpenMausBot's goal "Completed" and a bot's
  `close_thread` both end work on a bot's word. hage keeps "Ready for you to check" and the
  person's **Close**.
- **No stored inference as a fact.** Not touched by the request journey itself. The proactive
  "Keep an eye on my day" routine made with no button also conflicts with concern 14 (a model
  reads the human's data only behind a switch).
- **The person sees every agent message.** OpenMausBot meets this by keeping each worker's thread
  as an openable row, and by folding working notes into "Worked for {elapsed}". hage's "Show work"
  fold matches it.

**Open questions for the build plan.**

1. If the person types in a worker session, does that message steer the worker only, or does the
   Bot see it on its next wake? OpenMausBot lets the person write in any thread; the effect on the
   requester was not traced.
2. Should the "work until done" switch be the only way to start a Bot-owned task, with plain
   messages staying small requests? OpenMausBot's split (plain turn against goal run) suggests so.

The design now lists both as its open questions 8 and 9. For question 8 it proposes that the
assignment line quotes the person's words, and that the Bot reads them at its next wake.

## Not checked

- Nothing was built, run or rendered beyond one blank preview render. The preview entries were not
  read one by one for this note.
- The brief's section strings, the routine pages and the native phone apps were not read for
  this note. The layouts of the "Sent to" row and the exchange view come from parallel readers
  **(h)**, not from a render.
- Whether "Close without answering" works on an open question: the Inbox offers it
  (`inbox.action.closeQuestion`), but `server/card-dismissal.ts` refuses to dismiss an unanswered
  persistent question with 409 "answer this question before dismissing it" (read-in-source, line
  14). The two seem to conflict.
- Whether a person's message in a worker's thread reaches the requester's record.
- The Team Board screen, the routine pages and the Codex plan card.
- Claims marked **(h)** come from the earlier helper read and were not opened again.
- The system prompt below Full access (Ask and the other levels) was not read for its rule on
  asking.

## Sources

- Repo: https://github.com/milind-soni/OpenMausBot, commit `9d271c6b9` (2026-11-27), read
  2026-11-28.
- Design and docs: `DESIGN.md` (§1, §2, §6, §11, §13); `apps/docs/content/docs/getting-started/`
  (`quick-tour.mdx`, `first-bot.mdx`); `apps/docs/content/docs/features/` (`bots-and-tasks.mdx`,
  `chat-and-teams.mdx`, `automation.mdx`, `approvals-and-inspector.mdx`); `docs/team-slack.md`;
  `docs/self-hosting.md`; `docs/verification/external-runtime.md`;
  `docs/superpowers/specs/2026-10-14-chat-apps-design.md`.
- UI strings: `src/locales/en.json`, keys as cited (`composer.*`, `chat.*`, `inbox.*`,
  `server.teammates.*`, `server.rooms.*`, `server.burst.*`, `server.board.*`,
  `server.checkBack.*`, `routines.goal.*`, `brief.card.*`, `approval.applied.*`, `handoff.*`,
  `task.*`, `rail.attention`, `question.decided.picked`).
- UI code: `src/components/GoalRunCard.tsx`, `src/components/Composer.tsx`,
  `src/components/DigestChip.tsx`, `src/components/ChatView.tsx`, `src/components/QuestionCard.tsx`,
  `src/components/SidebarThreadRow.tsx`, `src/components/SidebarGroupThreadList.tsx`,
  `src/components/inbox/`, `src/lib/feature-flags.test.ts`.
- More docs and server files: `docs/proactive-routines.md`, `server/card-dismissal.ts`.
- Five parallel readers for this note covered the front door, hand-off and goals, asks and the
  Inbox, results and failure, and intent and friction. Their claims that were not opened again
  carry **(h)**.
- Server: `server/group-goal-run.ts`, `server/runtime/envelope.ts` (`composeReport`),
  `server/runtime/questions.ts` (`PERSON_ONLY`), `server/host/question-routing.ts`,
  `server/chief-of-staff.ts`, `server/auto-approve.ts`, `server/host/person-first.ts`,
  `server/host/brief.ts`, `server/runtime-coordinator.ts`, `server/bot-thread-limits.ts`,
  `server/incidents.ts`, `server/drivers/agents-catalog.ts` (`close_thread`, `start_thread`),
  `server/system-prompt.ts` (`JUST_DO_IT_PROMPT`),
  `shared/follow-up.ts`, `packages/phone-protocol/src/ask-question.ts`.
- Plans and specs: `docs/plans/2026-09-02-bot-concurrency.md`,
  `docs/plans/2026-09-02-goal-mode-v2.md`, `docs/notification-and-proactivity-qa.md`,
  `docs/superpowers/specs/2026-10-27-talk-shortcut-design.md`.
- Git: commits `449d6ef06`, `593fd1c5a`, `761102925`, `b7fe18b04`, `3690087d5`, `9eb74a97d`,
  `1d72a44bd`, `1f35a3449`, `d28c36336`, `ba0039a09`, `5819d22d6`, `b3f370a30`, `f14966e7f`,
  `9894cccea`, `c01144826`.
- hage: `docs/research/hage-coordinator-bot.md`,
  `docs/adr/0013-the-human-closes-a-task-and-a-stated-goal-is-the-humans-words.md`,
  `docs/research/openmausbot-memory-and-learning.md`.
