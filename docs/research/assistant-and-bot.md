# Research: what the Assistant does today, and what each part becomes if it merges into the Bot

Date: 2026-11-29. Issue: maxxhuang/hage #771, on the map #769 (Coordinator Bot). Feeds: #774
(Grilling: The Bot and the Assistant, one front door). Related: #254 (the Assistant map),
`docs/research/hage-coordinator-bot.md` (the Bot design), ADR 0002, ADR 0006, ADR 0010, ADR 0013.

**Question.** The owner said: "evaluate if the assistant agent should be merged into and combined
with bot. they serve similar purposes." For each part of the Assistant, this note says what it does
for you today and whether it is on `main`, whether the Bot design covers the same need, what it
becomes under a merge, and which rules each choice touches. It then compares four options and
recommends one. It does not decide. One Bot for each hage home is already decided (#769).

Evidence tags:

- **built**: read in the code on `main` at 1f44bb4c, or in `app/README.md` at that commit. The file
  is given.
- **decided**: in a closed decision ticket of #254, an ADR or `GLOSSARY.md`. Nothing more is claimed
  about the code.
- **designed**: in the Bot design note. Nothing of the Bot is built ("Nothing here is built",
  `docs/research/hage-coordinator-bot.md`, header).
- **product**: from the two request-journey notes, which quote OpenBot and OpenMausBot source.
- **inferred**: my own reasoning from the cited facts.

The Bot design note, `docs/research/bot-memory-and-learning.md` and the two request-journey notes
are cited as they are at commit 9cd5460e ("Research: how OpenBot and OpenMausBot serve a request
from the person's seat"), which is newer than 1f44bb4c, the commit of the code that this note
read.

## Summary

- **The Assistant is built.** Every build ticket of #254 is closed. #490 to #502 merged in f200fdf
  (2026-11-08); the Running tier (#523) in 3fa05725; the result item, the split turn end and the
  quote filter (#524, #525, #526) in aa3e6d72 (built, `git log`). The extension is 3,331 lines of
  Python and 2,030 lines of JavaScript and CSS (built, `wc -l` of
  `app/src/hage/extensions/assistant/`).
- **The Bot design already takes one part.** "It takes the place of `hage-assistant` as the front
  door; the Rail chat goes to it." It leaves the queue open: "Whether the Assistant's loose-end
  queue becomes the Bot's 'needs you' list, or stays beside it, is open question 1" (designed,
  "Where it lives in hage").
- **The two have different jobs below one door.** The Assistant watches every session and finds what
  waits on you, in hage code, at about $0.06 a day for 500 turns (#361). The Bot owns tasks and
  drives its own workers, as an agent session. The Bot needs the Assistant's parts. Its asks to you
  are "a Queue Ask today" (designed, "What it may do"), and its away notices are to use the
  Assistant's notifications (#777).
- **The Assistant cannot fold into the Bot session.** ADR 0006 gives acting to "the Assistant, for
  the human" in code and says "An agent session, the Assistant sessions included, cannot answer an
  ask or write or turn on an acting rule". The design proposes that the Bot is an agent session
  (designed, decision 6, still open). So acting stays in hage code under every option (decided, ADR
  0006).
- **The queue cannot become the Bot's "Needs you" as it is.** A Bot task's "Needs you" comes from
  "open asks and questions" (designed, status table; ADR 0013). A loose end is inferred and "never
  makes `blocked-on-you`" (decided, `GLOSSARY.md` "Attention"). Loose ends can sit beside "Needs
  you", in a quieter place, as both products do (product).
- **Some conflicts exist under every option.** The Assistant's standing text tells every session
  with a question tool to ask you through it, but a Bot worker must ask the Bot. Detection reads
  every turn end, the Bot's workers' turns too. Those need a "Bot-owned session" fact before the Bot
  drives a worker, merge or no merge (inferred, from `sessions.py` and `looseends.py`).
- **Recommendation. Option (b), one front door with two roles.** The Bot session is the only voice.
  The Assistant sessions retire, the global one and those of each Task. The Assistant's code stays,
  and it keeps the queue, detection, notifications, prepared replies and acting for the sessions you
  run yourself. The Bot reads it and adds to it. ADR 0006 does not change. The main tradeoff is that
  you keep two names (the Bot, and the Assistant's queue and rules) behind one door, and hage needs
  a "Bot-owned session" fact. In return, the built parts stay as they are.

## 1. The two designs in brief

**The Assistant** "works for the **human**, across all sessions. Its subject is what the human must
do next, not what a session is doing: it finds **loose ends** and asks, keeps them in one ranked
queue, tells the human, and prepares a reply. Where the human has given it a rule, it acts as the
human, and only there" (decided, `GLOSSARY.md` "Assistant"). It is "both" code and sessions: "A
built-in extension is the Assistant (detection, queue, notifications, rules, acting; one per hage
home); **Assistant sessions** ... are its voice" (decided, #257).

**The Bot** is "the coordinator. There is one for each hage home, and it is the only thing that
talks to you about work. It is an agent session that hage runs, not hage code" (designed, "The model
in one picture"). It owns a task record, hands assignments to workers, wakes on events, and asks you
"only when it must" (designed; #769 Destination). It is an extension (working name `bot`) with one
driven claude or codex session (designed, "Where it lives in hage").

**Where they meet.** Both work for you across sessions. The Assistant reads sessions that you, or
anyone, run. The Bot runs its own sessions. The Assistant may act as you, only under a rule you
wrote. The Bot acts as itself, with its own sender and hop (#757). The design note's own table says
the agent-session shape "Fits the Assistant today: yes: `hage-assistant` is already an agent session
that you chat with" (designed, "The Bot is an agent session").

## 2. Part by part

The table gives each part in brief. The sections after it give the evidence. "Under a merge" names
the shape that option (b) gives; section 4 compares the other options.

| Part | Today | On `main` | Bot design covers it? | Under a merge (option b) |
|---|---|---|---|---|
| Code part (extension) | Detection, queue, notifications, rules, acts | Yes, f200fdf | No. The Bot extension owns tasks, not what waits on you | Kept beside the Bot. It finds what waits on you in every session |
| Global Assistant session `hage-assistant` | Your chat in the Rail and the Desk | Yes, #496 | Yes. The Bot session "takes the place of `hage-assistant`" | The Bot's own. Retire `hage-assistant` |
| Task Assistant sessions | A voice scoped to one Task | Yes, #496 | Yes, through the task record and the bounded rebuild | Dropped. The Bot rebuilds each task from its record |
| `assistant` address | A session's message reaches its Task's Assistant session | Yes, #496 | Partly. Workers ask the Bot by message; no address is named | The Bot's own. `assistant` reaches the Bot session |
| Loose-end detection | Reads each turn end; lists what it left you | Yes, #495, #524 to #526 | No. The Bot reads its workers' reports itself | Kept beside the Bot for your own sessions. Skip or route Bot-owned turns |
| Result to review | A turn that ended with finished work | Yes, #525 | Yes for Bot tasks ("Ready for you to check") | Kept for your own sessions. Dropped for Bot workers |
| Question-tool standing text | Tells each agent to ask decisions through its tool | Yes, #496, #263 | Conflicts. Workers must ask the Bot | Kept for your own sessions. Off for Bot workers |
| Promotion rules | Make a landing offer an approval | Yes, #495 | No | Kept with detection |
| The queue and its record | One ranked list; 14-day record; row fields | Yes, #494 | Partly. Its asks are the Bot's "Needs you"; loose ends are not | Kept. The Bot reads it. Asks feed "Needs you" |
| The Rail | Queue column, Running tier, chat, folds | Yes, #498, #523 | Its chat only ("the Rail chat goes to it") | Chat goes to the Bot. Queue column stays in the fleet view |
| The Desk | The queue as a full page, one card at a time | Yes, #499 | Near "C, Briefing", which ranked second | Its opening becomes the Bot's "since you were away" line. Decide if the page stays |
| Notifications | Daemon banners per kind, with delays | Yes, #497 | Open question 7; #777 names #497 | Kept as the one notifier. The Bot adds its events. Quiet for Bot workers |
| Prepared replies and Send | A draft you edit and send as your own turn | Yes, #491, #495, #500 | No. The Bot writes to workers itself | Kept for your own sessions. The Bot may redraft on request |
| Acting rules and acts | Acts as you under a rule you wrote (ADR 0006) | Yes, #492, #501, #502 | Partly. The Bot's "action rules" are a different thing | Kept in hage code. Never in the Bot session |
| Unseen mark, card Next, Needs you lane | Other views read the queue fields | Yes, #493; `session-node`, `lanes` | No | Kept. Unchanged |

### 2.1 The code part (the extension)

- **Today.** One extension for each hage home keeps the queue and feeds it from asks (`ask.opened`,
  `ask.closed`) and from loose-end detection. It drops items at `turn.started`, `session.forgotten`
  and `session.archived`, and sets each session's attention (built,
  `app/src/hage/extensions/assistant/daemon.py`). Its manifest has nine settings: notifications,
  `webPort`, `recordDays`, `looseEndModel`, the Assistant sessions' `agent`, `model` and
  `idleMinutes`, and the two acting limits (built, `extension.json`).
- **Bot design.** The Bot is a separate extension that "owns the task record fields, assignments,
  specialist profiles and the wake rules" (designed, "Where it lives in hage"). It does not mention
  detection, the queue's ranking or notifications as its own.
- **Under a merge.** Kept beside the Bot. Section 4 gives the reasons not to fold it into the Bot
  extension.
- **Rules.** "A gate, not a policy engine" (#29). The Assistant's code acts for you only under a
  rule you wrote (decided, ADR 0006). Moving the Bot's judgment into this code would break #29; the
  prior-art study says "Assistant code would direct sessions" if the coordinator were hage code
  (designed, `docs/research/coordinator-bot-prior-art.md` section 6).

### 2.2 Assistant sessions, the global one and one for each Task

- **Today.** One global session, `hage-assistant` ("every task, and the sessions with no task"), and
  one for each Task, `<task key>-assistant`. Each is made with `hage.session.create` at its first
  use, filed in its Task, given a fixed name and the badge Assistant, and stopped when idle for
  `idleMinutes` (default 10). It works in the Task's launch directory, else `<hage home>/assistant/`
  (built, `sessions.py` `_create`, `stop_idle`; `extension.json`). Only an Assistant session can run
  `hage assistant queue`, `record` and `draft`, each within its scope (built, `sessions.py` `USAGE`,
  `NOT_ASSISTANT`). Its standing text tells it "Only the user answers an ask" (built, `sessions.py`
  `STANDING`). Its own turns are never read for loose ends (built, `looseends.py` `_check`).
- **Bot design.** "The Bot session. One driven claude or codex session per hage home, made and
  resumed by the extension. It takes the place of `hage-assistant` as the front door; the Rail chat
  goes to it" (designed, "Where it lives in hage"). One Bot per home is decided (#769). The Bot
  builds each wake "from the task record", and "the Bot's own session can compact, or be replaced,
  at any time with no loss" (designed, "The Bot's loop"). That covers what a Task Assistant session
  gives today, a voice that knows one Task, with one session (inferred).
- **Under a merge.** The global session becomes the Bot session. The Task sessions are dropped. The
  Bot needs the three `hage assistant` commands, or equal ones, in the global scope, so that it can
  answer "what waits on me?" across your own sessions (inferred). Detection must skip the Bot
  session's own turns, as it skips Assistant sessions today, because the Bot's words already show in
  its conversation (inferred, from `looseends.py`).
- **Rules.** ADR 0006 says that an agent session, "the Assistant sessions included", cannot answer
  an ask or write an acting rule. The Bot session inherits that (designed, decision 4). The Bot's
  Drive for its own workers needs the per-session grant of #397 (designed, decision 6). Today Drive
  is one switch, off by default, for all agent sessions (built, `app/src/hage/grants.py`
  `SWITCHES`). Workers start only in hage, so that hage records every act (#769, from ADR 0002).

### 2.3 The `assistant` address

- **Today.** `hage message send assistant` from a session reaches the Assistant session of the
  sender's Task, else the global one; from your own shell it reaches the global one (built,
  `app/README.md` "Assistant sessions"; `app/src/hage/extensions/agent-messages/daemon.py`
  `_assistant_session`). A held message to the Assistant never expires, and its delivery starts the
  session (built, `agent-messages/daemon.py` module docstring and `toAssistant`). The name
  `assistant` is reserved (built, `app/src/hage/store.py` `RESERVED_NAMES`). Named Assistants
  (`assistant:<ext>`) are refused as "not there yet" (built, `agent-messages/daemon.py`). A
  schedule's message can name `assistant` as its recipient (built,
  `app/src/hage/extensions/scheduler/page/detail.js`).
- **Bot design.** A worker "asks the Bot, not you. Its brief says so and gives the command (`hage
  message --reply-wanted`)" (designed, "When the Bot asks you"). The design names no address for the
  Bot.
- **Under a merge.** The Bot's own. `assistant` routes to the Bot session. That keeps the reserved
  name, the held-message rule and schedules that already name it (inferred). A new name such as
  `bot` is also possible, but it adds a second reserved word. That is a question for the owner
  (section 7).
- **Rules.** "The person sees every agent message" (decided, `GLOSSARY.md` "Agent message"). Only
  the Assistant extension and triggers send with the wake power, by extension id (built,
  `agent-messages/daemon.py` `SENDERS`, `may_wake`).

### 2.4 Loose-end detection, Results to review and promotion rules

- **Today.** At each `turn.ended` of "every session hage sees, driven or not", a regex and Jev read
  the final text. If either says yes, Haiku 5.5 lists the typed items, applies your promotion rules
  and drafts a reply, in one call. Errors and interrupts come from how the turn ended (built,
  `detect.py`, `looseends.py`; `app/README.md` "Loose-end detection"). A turn with no loose end that
  reports work is a Result to review (built, #525). The measured need is large. 51 of 160 claude
  turns waited on the human in prose and 0 on a structured ask (decided, #252). Haiku 5.5 finds 96%
  at 77% precision (decided, #362). A model on every turn costs about $0.06 a day at 500 turns
  (decided, #361).
- **Bot design.** Not covered for sessions you run yourself. For Bot workers, the Bot reads each
  worker's report and "the evidence that hage saw" (designed, "The task record"). Workers end a
  blocked report with `NEEDS INPUT:` and a `Default:` (designed, "When the Bot asks you").
- **Under a merge.** Kept beside the Bot, in hage code, for your own sessions. For a Bot-owned
  session, a loose end must not go to your queue, because the Bot owns that worker's questions. Two
  shapes are possible. Drop the item, as the Bot reads the report. Or hand it to the Bot as a wake,
  which catches a worker that asked in prose instead of by message (inferred). A Bot worker's Result
  to review is dropped, because the task's "Ready for you to check" covers it (inferred, from ADR
  0013).
- **Rules.** A loose end "is inferred, and labelled as inferred" (decided, `GLOSSARY.md` "Loose
  end"). The prior-art study says a coordinator in hage code "would store model output" (designed,
  prior-art note section 6). Detection stores only labelled inference, which today's rules allow.
  Moving detection into the Bot session would wake an agent turn at every turn end of every session,
  against one Haiku call of about 1,900 tokens (decided, #362). It would also break the "bounded
  rebuild", in which the Bot reads the task record and not every session (inferred).

### 2.5 The standing question-tool text

- **Today.** The Assistant adds this text to every session whose adapter says its question tool
  reaches you: "When you need a decision or an approval from the user ... do not ask it in prose at
  the end of your reply. Call `{tool}` with clear options instead" (built, `sessions.py` `QUESTION`
  and `standing`). Every form elicitation becomes a Question ask (decided, #263; built in a8882fa).
- **Bot design.** A worker's question goes to the Bot as an agent message. A worker's structured
  ask, "a permission ask, or its question tool", "is still yours under ADR 0006" (designed, "When
  the Bot asks you" and decision 4).
- **Conflict.** A Bot worker on claude, omp or pi would get both texts. If it follows the
  Assistant's text, its decisions become Question asks that only you, or your acting rule, can
  answer. The Bot cannot answer them (decided, ADR 0006). Then every worker decision reaches you,
  which is what the Bot design is there to stop (inferred).
- **Under a merge.** Kept for your own sessions. Off for Bot workers, whose brief tells them to ask
  the Bot. The Bot session itself keeps the text, because the Bot asks you through its question tool
  (designed, "What it may do", "Ask you").
- **Rules.** ADR 0006 (only you answer an ask). The design's rules 1 to 12 in "When the Bot asks
  you".

### 2.6 The queue and its record

- **Today.** One ranked list of open asks, loose ends and Results to review. The tiers are ask;
  decision or approval; error or interrupted; action; offer; result to review. Inside a tier the
  oldest comes first. An ask leaves only as it ends. A loose end leaves at a new turn, a dismiss, or
  when its session is forgotten or archived. The record keeps each item's events for 14 days (built,
  `queue.py`; decided, `GLOSSARY.md` "Queue"). The queue sets `unseen-result` and three row fields,
  `looseEnd`, `top` and `looseEnds` (built, `daemon.py` `_mark`). Other views read them. Card G's
  **Next** and **Needs** come from it (built, `app/src/hage/extensions/session-node/page.js`;
  decided, #567 on the map #566), and so does the Lanes' Needs you lane (built,
  `app/src/hage/extensions/lanes/page.js`; `app/src/hage/web/static/fleet.js`). The node's eraser
  bead calls `dismissSession` (built, `session-node/page.js`).
- **Bot design.** The Bot asks you through "the question tool, which makes a Queue Ask today"
  (designed, "What it may do"). So the Bot already depends on the queue for its own asks. A Bot
  task's "Needs you" is "computed from open asks and questions" (designed, status table). The task
  list has "no count badge" (designed, "What you see").
- **Under a merge.** Kept. Its asks feed the Bot's "Needs you". Its loose ends from your own
  sessions do not, and show in a quieter place (section 3). The Bot reads the queue through
  commands, so it can speak about it when you ask (inferred).
- **Rules.** ADR 0013 says that a Bot task's status is "computed from attributed events". A loose
  end "never makes `blocked-on-you`: hage infers it, and does not see it" (decided, `GLOSSARY.md`
  "Attention"). If loose ends made a task "Needs you", hage would present an inference as a wait,
  which the rule forbids (inferred).

### 2.7 The Rail

- **Today.** A column at the right edge of hage web. It holds the queue by tier, a seventh tier
  **Running**, the **Acting: on/off** switch, the folds **Done as you** and **Sent by you**, and the
  chat with `hage-assistant` at the bottom. Its header counts the items that wait and those you have
  not seen. Collapsed, it is a strip of kind icons with counts (built, `rail.js`, `page.js`;
  `app/README.md` "The Rail"). The chat is a view of the Assistant sessions' turn ends (built,
  `chat.py`).
- **Bot design.** "The Bot conversation is the home. The fleet views stay for the times you want
  them" (designed, "What you see"). "The Rail chat goes to it" (designed, "Where it lives in hage").
  Both earlier prototypes failed because "the fleet, the Rail and the Desk stayed the home, and the
  bot added drafts, pins and a day card to them" (designed, "Why the first two prototypes missed").
  The coordinator prototype draws no Rail, queue or loose end (measured, with no match for `rail`,
  `assistant` or `loose end` in `hage-coordinator.html` on the branch `prototype/coordinator-bot`,
  3c92a2ff).
- **Under a merge.** The chat goes to the Bot. The queue column stays in the fleet view, for your
  own sessions. The Running tier would show Bot workers' turns. The design folds workers ("Show
  work"), so in the Bot view their turns fold into the task's line (inferred, from "What you see").
- **Rules.** "Count only what blocks you, or count nothing" (product; designed, "Your seat" finding
  4). The Rail's header count includes offers and results, which do not block (built,
  `app/README.md` "The Rail"; inferred).

### 2.8 The Desk

- **Today.** The queue as a full page, one card at a time, opened from **Assistant · N** in the
  header. "The Assistant speaks first ('3 things wait: 1 ask, 1 decision, 1 offer.')". It has keys
  `j`, `k`, `e`, `d`, `o` and `b` (built, `desk.js`; `app/README.md` "The Desk"). The opening line
  is built by code, not by a model (built, `desk-model.js` `opening`).
- **Bot design.** Home C ("Briefing") says "The Bot speaks first: what moved, what needs you, what
  is ready." The review ranked it second and said it "fits best as the Bot's first message in A when
  you come back" (designed, "What the prototype must settle"). OpenMausBot's daily brief is "built
  by the server with no AI" (product, OpenMausBot note section 9).
- **Under a merge.** Its opening, built by code, becomes the Bot conversation's "since you were
  away" line. Whether the full page stays for your own sessions is a question (section 7).
- **Rules.** "**Assistant · N**" is a count that includes items that do not block (built; product
  rule as in 2.7).

### 2.9 Notifications

- **Today.** The daemon shows a macOS banner. An ask comes at once, a loose end after 15 s. Actions,
  offers and results share one banner 2 min after the first, then at most every 10 min. A banner is
  not shown when you see the item first. Turns found late after a restart get one summary. With
  `terminal-notifier`, a click opens the Desk at the item (built, `notify.py`; `extension.json`
  `notifications`, `webPort`). The policy is pure, with an injected clock (built, `notify.py`
  docstring).
- **Bot design.** Not decided. Open question 7 asks "How does the Bot reach you when hage web is
  closed? ... A first rule could be one notice for a new open ask and one for a 'ready' that you
  have not opened" (designed). #777 asks "How it uses the OS notifications that the Assistant map
  built ([Build: notifications] #497)". #765 asks the same for scheduled runs.
- **Under a merge.** Kept as the one notifier. The Bot adds its events ("Ready for you to check" not
  opened, Stuck). Banners for loose ends of Bot workers stop, because those items no longer enter
  your queue (inferred). A click opens the Bot view, not the Desk, when the item belongs to a Bot
  task (inferred).
- **Rules.** Channels off the machine are out of scope for both maps (decided, #254 and #769 "Out of
  scope").

### 2.10 Prepared replies and Send

- **Today.** The detection call drafts one reply for each decision, approval or promoted-offer item.
  You edit it and press **Send**. Send is your own prompt (origin `prepared reply`, sender human,
  hop 0) to a driven idle session, or through a channel that reads as you (omp, pi, a codex queue;
  never claude's socket), else **Copy and focus** or **Resume and send** (built, `send.py`;
  `app/src/hage/extension_api.py` `prompt` `origin`). An Assistant session can redraft with `hage
  assistant draft` (built, `sessions.py` `_draft`). Measured, drafts were sent as they were 25%,
  edited 42% and thrown away 33% (decided, #415).
- **Bot design.** Not covered. The Bot writes to workers itself. "If you type in a worker session,
  the assignment line quotes your words, and the Bot reads them at its next wake" (designed, "You
  told it").
- **Under a merge.** Kept for your own sessions. The Bot session takes the redraft role (`hage
  assistant draft`), because the Rail chat goes to it. A prepared reply to a Bot worker should not
  exist, because the worker's loose end no longer enters your queue (inferred).
- **Rules.** A prepared reply "is the human's prompt, never an **Agent message**" (decided,
  `GLOSSARY.md` "Prepared reply"). Send writes to a live session that hage does not drive only
  through the agent's own channel, and it resumes an exited one first, so one writer holds (ADR
  0002; built, `send.py`).

### 2.11 Acting rules and acts (managed acting)

- **Today.** Only you write acting rules: kind, scope, a condition in plain words, your answer text,
  act or never act. Deny wins. The core switch `assistantActing` is off by default, and core refuses
  an act while it is off. An act goes only to an idle driven session or a channel that reads as you,
  after a 15 s grace with **Stop**, at most 3 in a row. It is recorded as "the Assistant, for the
  human", hop 1. A Question ask is answered by option label through core `hage.asks.answer`. A rule
  never answers a permission ask or a plan approval (built, `acting.py`, `acts.py`, `rules.py`;
  `app/src/hage/daemon.py` `_assistant_acting`; `extension_api.py` `answer`; decided, ADR 0006).
  hage ships no rule (decided, #262).
- **Bot design.** The task record has **Action rules**, which hold "What workers may do without
  asking (edit and test in a worktree) and what always asks you (push, merge, delete, release) ...
  you, at the OK; hage enforces them" (designed, "The task record"). Open question 4 asks whether a
  per-task action rule could cover a worker's permission asks while you are away. The Bot never
  answers a structured ask (designed, decision 4).
- **Under a merge.** Kept in hage code. Never in the Bot session. Two decisions are new (inferred):
  - A rule with the scope "all sessions" also covers Bot workers today. The Bot's person-only list
    puts "a push, a merge" with you. Which one wins needs an answer.
  - "Action rules" and "acting rules" are two names for two different things. If an action rule were
    to answer a worker's permission ask, it would reverse ADR 0006 ("A **permission** ask and a
    **plan approval** are answered only by the human"). If it only sets the worker's mode at the
    start, it answers no ask and ADR 0006 holds.
- **Rules.** ADR 0006. ADR 0010 also names the Assistant ("The Assistant may still answer a Question
  ask there under an acting rule the human wrote"). #521 is open. It says that "a raw socket client
  that sends no caller facts can turn acting on and add acting rules" (#521). A Bot with Drive is
  one more agent client, so this gap matters more (inferred).

### 2.12 What other parts of hage take from the Assistant

These are not parts of the Assistant, but they read it, so a merge must keep them working.

- The session node's **Next** and **Needs** line, and the eraser bead (built,
  `session-node/page.js`).
- The Lanes' **Needs you** lane, which falls back to open asks "Without the Assistant" (decided,
  `GLOSSARY.md` "Needs you lane"; built, `lanes/page.js`).
- Agent messages to `assistant` (built, `agent-messages/daemon.py`) and a schedule's message to it
  (built, `scheduler/page/detail.js`).
- The core setting `assistantActing` and `hage.asks.answer` (built, `daemon.py`,
  `extension_host.py`).

## 3. What the two products do

Both products have one front door, and both keep a separate list of what waits, which the front door
points to.

- **One default bot is the front door.** In OpenBot, "OpenBot picks the right Bot", and "the
  personal edition starts with one Bot, the Personal Assistant" (product, OpenBot note section 1).
  In OpenMausBot, "MausBot, the Chief of Staff, is the default", and it is "Your main point of
  contact. It checks in on its own and coordinates work with your other bots" (product, OpenMausBot
  note section 1). In OpenBot the assistants are Bots ("every Bot, the General and Personal
  Assistants included"; product, OpenBot note section 2, `CHANGELOG.md` 1.1.2).
- **What waits is a list beside the conversation.** OpenBot has a **Needs you** board with two
  halves, "Waiting on you" and "From check-ins". Check-in finds are "quieter, and the Bots badge
  does not count it" (product, OpenBot note sections 5 and 10). OpenMausBot has an **Inbox** with
  "Needs you" and "For your info". The Chief's chat shows a card "{needs} need you · {info} for your
  info" with **Open inbox**, and "finished work and shares never count" (product, OpenMausBot note
  section 9, which marks this count rule (h). A helper read found it, and that note did not open it
  again).
- **Watching is a bot's job, and it only reads.** OpenBot's check-in offer says "{who} reads it and
  tells you when something there needs you. It only reads, and never changes anything." A dismiss
  tells the Bot not to raise it, "or things like it, for 30 days" (product, OpenBot note section
  11).

The shape that matches hage is this (inferred). The Bot is the one door. Open asks are loud and
counted. Loose ends from your own sessions are a quieter, uncounted list beside them, as OpenBot's
"From check-ins" is. OpenMausBot's "For your info" is quieter too, but its card counts it ("{info}
for your info"). hage keeps its own rule that only open asks are waits.

## 4. The options

**(a) Merge fully. The Bot is the Assistant.** One extension, one session, one name. The Bot
extension takes in detection, the queue, notifications, prepared replies and acting. The Rail and
the Desk retire into the Bot view. The Task Assistant sessions go.

**(b) One front door, two roles.** The Bot session is the only voice. The Rail chat, the Desk chat
and the `assistant` address go to it. The Assistant's sessions retire. The Assistant's code stays a
separate extension that finds what waits on you in every session. A Bot-owned session gets no
question-tool text from it, and no loose end, result or banner in your queue. The Bot reads the
queue and redrafts replies. Open asks feed the Bot's "Needs you". Loose ends from your own sessions
sit in a quiet list, in the Bot view and in the Rail beside the fleet.

**(c) Keep both separate.** The Bot is a new door for the tasks it owns. The Assistant keeps its
sessions, its Rail chat and its address. The fixes for Bot workers (2.4, 2.5) are still needed
(inferred).

**(d) Drop the Assistant.** Only the Bot. Your own sessions get open asks only, as hage does with
the Assistant off (decided, `GLOSSARY.md` "Needs you lane").

| | (a) merge fully | (b) one door, two roles | (c) separate | (d) drop the Assistant |
|---|---|---|---|---|
| One front door | Yes | Yes | No. Two chats, the Rail's and the Bot's | Yes |
| Your own sessions keep loose ends | Yes, through the Bot | Yes | Yes | No. Loses the measured need (in #252, 51 of 160 turns wait in prose) |
| Built code kept as it is | Little. The queue, notify and acting move into a new extension | Most. Retire two session kinds, reroute the chat and the address | All | None |
| ADR 0006 and ADR 0010 | Wording changes ("the Assistant" names a new thing) | No change | No change | Acting goes, so ADR 0006 has no actor |
| Attribution | Mixed. "The Assistant, for the human" (an act) and the Bot's own prompts would carry one name | Clear. Acts stay "the Assistant, for the human"; Bot prompts are the Bot's (#757) | Clear | Clear |
| Risk of "one more thing to manage" | High. Every loose end of every session is in the Bot's conversation | Low, if the quiet list stays uncounted | Medium. The Rail stays a second home | Low |
| Names you learn | One | Two (the Bot, and the Assistant's queue and rules) | Two, with two chats | One |
| The Bot can ship before the change ends | No. The Assistant's parts must move first | Yes. The reroute follows the Bot view build | Yes | Yes |
| Migration size | Large | Small | None | Large, and it deletes built work |

Notes on the table (inferred unless cited):

- (a) puts an agent session's judgment and hage code's rule-bound acts under one name. ADR 0006
  allowed acts because they are bounded by your rule and recorded as yours by rule. The Bot acts as
  itself. One name for both makes the record harder to read.
- (a) and (d) delete or move work that is built and proven on real agents (#254 "Built" says
  "real-agent proof of the Stop hooks and the prepared-reply send paths").
- "One more thing to manage" is Grok Bot's test, which both earlier prototypes failed (designed,
  "Why the first two prototypes missed").
- (c) breaks "the only thing that talks to you about work" (designed, "The model in one picture")
  and both products' one door (product).
- (b) needs one new idea, a **Bot-owned session**, that the Assistant reads. The Bot design already
  needs it to fold workers and to give Drive "for the sessions it started" (designed, decision 6).

## 5. Recommendation

Option (b). The owner decides in #774.

- **Why.** It gives one front door, as the design and both products do. It keeps the measured value
  of loose ends for your own sessions. It changes no ADR. It keeps the built and proven code. It
  lets the Bot ship in the design's order of work, with the reroute at step 4 (the Bot view).
- **The main tradeoff.** You keep two names behind one door, the Bot and the Assistant's queue and
  rules. The Assistant's code must learn which sessions the Bot owns. A full merge would give one
  name, at the cost of a large move, an ADR wording change and mixed attribution.
- **What precedent settles, so the grilling need not ask.** The Bot session cannot act on an ask or
  write an acting rule (ADR 0006). The design proposes that the Rail chat goes to the Bot
  (designed). The grilling can confirm it in one line. Acting stays in hage code (ADR 0006, #29).
  Only open asks make a wait (`GLOSSARY.md` "Attention", "Waits on you").

## 6. Migration for the Assistant map (#254)

Every sub-issue of #254 is closed (measured, `gh api repos/maxxhuang/hage/issues/254/sub_issues`).
The open tickets on the effort `hage-assistant` are #254 itself, #521, #546 and #366 (measured, `gh
issue list --label effort:hage-assistant`). Under option (b):

| Ticket or item | Today | Under (b) |
|---|---|---|
| #254 (the map) | Open. Its Destination is built | Add a Decisions line that says the front door moves to the Bot (#769). Move the "Not yet specified" items below, then close the map |
| #521, socket clients and human-only writes | Open, needs triage | Keep. Mark it as a step before the Bot gets Drive (#769 decision 6), because a client with no caller facts counts as the human |
| #546, a chat reply missing when `turn.ended` has no final text | Open bug in `Chat.turn_ended` | Move to #769. The Bot conversation takes the Rail chat, so the same path must not drop a turn |
| #366, Haiku 5.5 still thinks | Open, ready for agent | Keep on #254. Detection cost only |
| #766, the Assistant making schedules | Open, on #644 | Reword to the Bot, which sets check-backs through the scheduler (designed, "Order of work" step 6) |
| #765 and #777, how a run or a task reaches you | Open | Both reuse the notifier of #497. Link them |
| "How the Assistant learns from what the human ignores or dismisses" | #254 Not yet specified | Move to #769 "Learning" |
| "A digest over many sessions" | #254 Not yet specified | Move to #769, as the Bot's "since you were away" opening (#777, #778) |
| "Wider acting powers" | #254 Not yet specified | Keep with ADR 0006. Link #769 open question 4 |
| "The cost and privacy limits of a model that reads every turn's final text" | #254 Not yet specified | Keep on #254 |
| "Loose ends from session state" (background work) | #254 Not yet specified | Keep on #254 |

New Build inputs for #769 (proposed, not filed):

- A **Bot-owned session** fact that the Assistant reads. Such a session gets no question-tool
  standing text, and no loose end, result or banner in your queue (drop it, or wake the Bot). In the
  Bot view, its Running row folds into the task line.
- The Bot session takes the global scope of `hage assistant queue`, `record` and `draft`. Detection
  skips the Bot session's turns.
- `assistant` routes to the Bot session (or a new reserved name, if the owner picks one).
- The Rail chat and the Desk chat go to the Bot session. `hage-assistant` and the Task Assistant
  sessions retire (archived, and dropped from the Assistant's list `as/`).
- The Bot view shows open asks in "Needs you" and your own sessions' loose ends in a quiet,
  uncounted list.
- The notifier takes the Bot's events.

## 7. Questions the front-door grilling (#774) must still ask

These are new decisions, which no precedent covers.

1. **The name.** Is the one door "the Bot" or "the Assistant"? OpenBot calls its default "Personal
   Assistant"; OpenMausBot "Chief of Staff". Under (b), what do you call the queue and the rules
   when the Assistant has no voice?
2. **Your own sessions in the Bot view.** Do loose ends of sessions you run yourself show in the Bot
   conversation? As a quiet fold, as the Bot's "since you were away" line, or only in the Rail
   beside the fleet?
3. **Bot workers' loose ends.** Drop them (the Bot reads the report), or hand them to the Bot as a
   wake?
4. **The question-tool text for workers.** Off, so that workers ask the Bot? Or on, so that a
   worker's decision becomes your ask?
5. **Acting rules on workers.** Does your acting rule with the scope "all sessions" act on a Bot
   worker, or does the Bot's person-only list win? Are the Bot's "action rules" a launch mode only,
   so that ADR 0006 holds?
6. **The Bot and the queue.** Does the Bot read the queue across your own sessions and redraft
   replies? May it speak about them unasked, for example at its opening?
7. **The Task Assistant sessions.** Retire all of them, or keep them for Tasks that no Bot owns?
8. **Counts.** The Rail header, the strip and **Assistant · N** count items that do not block. Do
   they change to count only open asks, or go in the Bot view only?
9. **The Rail and the Desk.** Does the Rail stay in the fleet view for your own sessions? Does the
   Desk page stay, or does its opening move into the Bot conversation and the page go?
10. **The address.** Keep `assistant` as the Bot's address, or reserve a new name? What happens to
    schedules and held messages that name `assistant`?
11. **When.** The Assistant keeps working until the Bot view is built. Does the chat switch at the
    design's step 4, or earlier?
12. **"Needs you", three times.** hage has a "Needs you" header list (asks, problems, notices), a
    "Needs you lane", and the Bot design adds a "Needs you" status and strip. One meaning, or a new
    word?

## 8. Not checked, and unsure

- **Sender kind of an Assistant session's own message.** The #257 answer says messages "from an
  Assistant session ... are stamped kind `assistant`". In `agent-messages/daemon.py` I found
  `_session_sender`, which stamps every session caller as kind `session`; only the extension sends
  as kind `assistant` (`public_send`). I did not find a special path for Assistant sessions. Not
  run.
- **How much the Task Assistant sessions are used.** Not measured. The live store was not read, by
  rule.
- **What "hage enforces them" means for the Bot's action rules.** The design note does not say. I
  read it two ways in 2.11.
- **The cost of a Bot turn at each turn end.** Not measured. The claim that it costs far more than
  one Haiku call is inferred from #362 (about 1,900 tokens and 5.5 s per Haiku call).
- **The Bot view's quiet list.** No prototype shows loose ends next to the Bot. The coordinator
  prototype has none (measured, 2.7).
- **The products' own assistants.** I read only the two request-journey notes, not the products'
  source. Their quotes are the notes' quotes.

## Sources

- Issues (read with `gh` on 2026-11-29): #254 (body, sub-issues), #257 (answer), #521, #546, #366,
  #765, #766, #769, #774, #777, #566, #567 (title and state), #29 (the "gate, not a policy engine"
  passage). The results of #252, #262, #263, #361, #362 and #415 are cited as the #254 map's
  "Decisions so far" gives them; I did not reread those tickets.
- Code on `main` at 1f44bb4c: `app/src/hage/extensions/assistant/` (`daemon.py`, `sessions.py`,
  `chat.py`, `looseends.py`, `detect.py`, `queue.py`, `notify.py`, `send.py`, `acts.py`,
  `acting.py`, `rules.py`, `running.py`, `page.js`, `rail.js`, `desk.js`, `desk-model.js`,
  `extension.json`); `app/src/hage/extensions/agent-messages/daemon.py`;
  `app/src/hage/extensions/session-node/page.js`; `app/src/hage/extensions/lanes/page.js`;
  `app/src/hage/extensions/scheduler/page/detail.js`; `app/src/hage/web/static/fleet.js`;
  `app/src/hage/extension_api.py`; `app/src/hage/extension_host.py`; `app/src/hage/daemon.py`;
  `app/src/hage/grants.py`; `app/src/hage/store.py`; `app/README.md` (the `assistant` entry).
- Commits: f200fdf, 3fa05725, aa3e6d72, cc3394c, a8882fa (all on `main`), 3c92a2ff (the branch
  `prototype/coordinator-bot`).
- Rules: `GLOSSARY.md` ("Assistant", "Assistant session", "Rail", "Agent message", "Status",
  "Attention", "Needs you", "Waits on you", "Needs you lane", "Task", "Ask", "Loose end", "Result to
  review", "Queue", "Promotion rule", "Acting rule", "Act", "Prepared reply"); ADR 0002, ADR 0006,
  ADR 0010, ADR 0013.
- Bot design and research (at 9cd5460e): `docs/research/hage-coordinator-bot.md`,
  `docs/research/coordinator-bot-prior-art.md` section 6, `docs/research/bot-memory-and-learning.md`
  section 9, `docs/research/openbot-request-journey.md` sections 1, 2, 5, 10, 11,
  `docs/research/openmausbot-request-journey.md` sections 1 and 9.
