# Design: a coordinator bot above hage sessions

Date: 2026-11-28; updated 2026-11-29 with the request-journey research ("Your seat") and with
pointers to the research results #770 and #771; updated 2026-11-30 with the AG-UI research and the
decision not to adopt AG-UI now. Status: proposal. Decisions 1, 2 and 3 are decided
(ADR 0013, 2026-11-28); the home screen and decisions 4 to 7 are open. Nothing here is built. The
wayfinder map #769 ("Coordinator Bot: one Bot that owns your tasks") holds the design and build
work. At its charting the owner decided one Bot for each hage home and no specialists in the first
release.

Related: the broad research note `docs/research/bot-memory-and-learning.md`, the deep dives
`docs/research/openmausbot-memory-and-learning.md` and `docs/research/openbot-memory-and-learning.md`,
the two notes that follow one request from the person's seat
(`docs/research/openbot-request-journey.md`, `docs/research/openmausbot-request-journey.md`; see
"Your seat"), the prior-art note `docs/research/coordinator-bot-prior-art.md`, two research
results that grilling tickets still decide (`docs/research/assistant-and-bot.md`, #771, and
`docs/research/agent-evidence.md`, #770), the AG-UI research `docs/research/ag-ui-and-the-bot.md`, and
the prototype
`docs/research/bot-prototypes/hage-coordinator.html` (on the throwaway branch `prototype/coordinator-bot`). hage issues: the Assistant (#254), the notes
store (#163, parked), skill uses (#443), the scheduler (#644), Sessions use hage (#397), and the two
attribution defects found for this design (#757, #758).

## The owner's model

You talk to one bot about what you want: the request and its requirements. The bot owns the work
from there.

- It sends each part of the work to a worker. A worker is a session that the bot starts, or a
  specialist bot that does one kind of work again and again.
- It tracks each task's status and progress, and it moves the work toward the goal without being
  pushed.
- It asks you when something is unclear, and only then.

You do not pick sessions, prompt sessions or read sessions to learn where the work stands. Sessions
still exist. They are the bot's tools, in the way that a browser tab is a tool of a person who
does research.

## Why the first two prototypes missed

Both earlier prototypes (`hage-bot-loop.html`, `hage-bot-ui.html`) failed the same test. Their
shared premise was this sentence: "a hage bot is made from the objects that hage has now (a task,
its Task Assistant session, pinned notes and schedules), and the person still sees sessions."

Under that premise the bot was an add-on. The bot stayed beside the sessions. One variant of
`hage-bot-ui.html` kept the fleet and the Rail as the home. The others put a bot for each task in a
contact list, or one item at a time in a triage deck. Each one added drafts, pins and a day card.
The person still dispatched the work. Grok Bot's designers name this failure. They tried "dashboards, assignment boards, and explicit handoff
controls" and dropped them, because "each one gave the user more coordination work". Their test
is: "Did this help someone delegate, or did it give them one more thing to manage?"
(https://x.ai/news/designing-grok-bot).

This design starts from the other end. The bot is the front door. The task is the unit that you
and the bot talk about. Sessions sit below the task, folded away.

## The model in one picture

```
 you ──talk──▶ the Bot ◀──────────────── wakes: your message, a worker report,
                 │                                a worker question, a clock, a stall
                 │ owns
                 ▼
               task  (brief in your words, done-when you accepted, plan,
                 │    progress log, open questions, action rules)
                 │ hands parts to
                 ▼
            assignment  (a brief, done-when, state, the worker's report,
                 │       the evidence hage saw)
                 │ runs in
                 ▼
             worker session  (folded: "Show work" opens it)
```

Four words carry the model.

- **The Bot.** The coordinator. There is one for each hage home, and it is the only thing that
  talks to you about work. It is an agent session that hage runs, not hage code (see
  "The Bot is an agent session").
- **Task.** What you asked for. It holds a brief, a plan, a progress log, open questions and the
  action rules you agreed. The hage Task gets these fields; this design adds no new grouping word
  (see decision 1).
- **Assignment.** One part of a task that the Bot handed to a worker, with its own brief,
  done-when, state, report and evidence.
- **Worker.** The session that does an assignment. A **specialist** is a named worker profile for
  one kind of work (for example a reviewer of hage web changes). It has an agent, a model,
  standing instructions, skills and a repository scope.

## What the research says

The full evidence with sources is in `docs/research/coordinator-bot-prior-art.md`. These findings
shaped the design.

0. **Coding tools already ship this shape.** Claude Code Projects calls the project conversation
   the "coordinator" and its threads "the workers" (https://code.claude.com/docs/en/claude-projects.md).
   Cursor Projects says "The coordinator doesn't write code itself but directs other agents that
   do", and only the coordinator changes task status (https://cursor.com/blog/projects,
   https://cursor.com/docs/release-notes). Factory Workstreams calls its orchestrator "The lead
   session you talk to" (https://docs.factory.com/workstreams/overview.md). Devin has managed
   sessions. In all of them the coordinator chat is the main screen, and the sessions are one click
   down, not hidden.
1. **One owner of the conversation; workers return results.** Every framework that keeps one
   owner of the conversation turns workers into tools that return a result. Handoffs give the
   person a chat with a worker, which is the design that missed (OpenAI Agents SDK manager pattern;
   LangGraph supervisor; Google ADK task mode).
2. **State lives in records, not in one long context.** Magentic-One keeps a Task Ledger (facts,
   guesses, plan) that is the only state to survive a re-plan; taking the ledgers out cost 31% on
   GAIA (https://arxiv.org/html/2411.04468). Anthropic's long-running harness keeps a progress
   file and a feature list whose pass flags change only after an end-to-end test
   (https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents). OpenBot
   builds each goal run from stored fields (instruction, success criteria, progress line) with no
   summary (`shared/responsibility-turn.ts`).
3. **The coordinator asks five questions at each step.** Is the request satisfied? Is the team in a
   loop? Is progress being made? Who goes next? What is the instruction? Each answer carries its
   reason first. A stall counter goes up 1 on a bad step and down 1 on a good step, and at 3 (the
   autogen default) it forces a re-plan (Magentic-One source).
4. **Done needs evidence, and a person.** The second most common Magentic-One error is to mark a
   task complete with no check. Claude Code's `/goal` decides completion with "a fresh model rather
   than the one doing the work" (https://code.claude.com/docs/en/goal.md). OpenAI's Codex guide says
   "A Goal should not be marked complete because the model believes it is probably done"
   (https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex). In OpenBot the bot can reach `ready_for_review` and no further;
   only the person sets `resolved`, and a new turn reopens it. dots tells its users that "a
   completed run doesn't by itself confirm that the requested result was achieved"
   (https://learn.chatgpt.com/docs/dots/tasks-and-memory).
5. **The server's evidence goes beside the worker's words.** OpenMausBot wakes the parent once,
   with all child reports and the evidence the harness saw, and tells it that a report "is @bot's
   own account, not verification ... check claims against what was observed"
   (`server/runtime/`, `composeReport`).
6. **Ask early, ask once, ask little.** A separate "is this under-specified?" check before work
   reached 69.4% against 61.2% for one agent that decides mid-task
   (https://arxiv.org/html/2603.26233). A goal answer at 10% of the run is worth 0.78 against an
   oracle of 0.80; at 70% it adds nothing (https://arxiv.org/html/2605.07937). A prompt to ask
   more cut one agent's pass rate on clear problems from 65.6% to 27.5%
   (https://arxiv.org/html/2406.00215v3). In Magentic-UI a simulated user was asked in only 4% to
   10% of tasks, and completion rose from 30.3% to between 42.6% and 51.9%
   (https://arxiv.org/html/2507.22358).
7. **One generalist does the writes; specialists are rare.** Over 260 configurations the mean gain
   from multi-agent systems was -0.3%, and every multi-agent setup was worse on SWE-bench Verified
   (-2.1% to -14.9%) (https://arxiv.org/html/2512.08296). Grok Bot gives a job its own Bot only
   "when the same kind of request keeps coming back with its own sources, rules or schedule"
   (https://docs.x.ai/grok-bot/how-grok-bot-works). AG2's Captain Agent makes a new agent only
   when its library has no match (https://arxiv.org/html/2405.19425).
8. **A worker's approval stays with that worker.** Claude Code Projects: "When a thread needs your
   approval, the prompt is inside that thread ... Telling Claude in the project conversation to go
   ahead doesn't reach it." Manus: "The main task cannot approve actions for another task." Cursor
   labels a message from another coordinator as "untrusted input to weigh". This matches hage's
   ADR 0006, so the Bot shows a worker's approval to you and never answers it.
9. **Fold the workers, do not hide them.** OpenBot draws each task as a card in the conversation
   and folds subagents into one line. OpenMausBot shows a thread that a bot opened only while it
   works, waits on the person or has an unread reply. Both let the person open the worker on
   demand. hage has a rule that the person sees every agent message, so folding is the only
   choice; dropping is not.
10. **A warning about ceremony.** OpenBot 1.1.0 put a one-line plan, a task card and a thread on
   each handed-off request. The 1.1.2 entry names a defect as the trigger: "since 1.1.0 every Bot,
   the General and Personal Assistants included, handed requests in a person's own conversation to
   task threads even with Hand work to agents off". 1.1.2 did not only fix the switch. It turned
   task threads off for every Bot: "every Bot does the work in the conversation" (`CHANGELOG.md`
   1.1.2, `OPENBOT_TASK_THREADS`). 1.1.3 hid the Agents pages, and 1.2.0 removed them: "A person has
   Bots and picks their model". The changelog gives no measured complaint. The likely lesson
   (inferred from the four releases) is that a task card and thread for every request is too much.
   OpenMausBot moved the same way: a hand-off became "a record, not an announcement" (commit
   `9894cccea`). So in this design a small request stays one line in the conversation, with no task
   card, even when a worker does it.

## The task record

The task record is the Bot's memory of a piece of work. It is also what hage web draws. Every
entry has a time and an author: you, the Bot (`agent:<session>`), a worker, or hage (observed
evidence only).

| Field | What it holds | Written by |
|---|---|---|
| Ask | Your request, as you wrote it, with a link to the message | hage, from your message |
| Brief | Done-when items and scope, as the Bot proposed them | the Bot |
| Accepted | Your OK of the brief, or of the brief as you edited it | you |
| Action rules | What workers may do without asking (edit and test in a worktree) and what always asks you (push, merge, delete, release). Factory calls this list "Decisions you want to make yourself" | you, at the OK; hage enforces them |
| Plan | Short steps, each with its worker | the Bot; rewritten on a re-plan, old versions kept |
| Progress log | One line for each event that moved the work: "Builder finished step 2; tests ran green (observed)" | the Bot and hage |
| Next (for you) | One line: what happens next, or what the Bot waits for | the Bot |
| Next (for the Bot) | The instruction for its next wake, so that it neither waits nor does the work itself | the Bot |
| Assignments | One row for each part handed to a worker (below) | the Bot and hage |
| Questions | Each question to you, its options, its default and your answer | the Bot and you |

An **assignment** has a brief (objective, output format, background, boundaries, done-when), a
state, the worker's report (one paragraph of at most four sentences, which OpenBot measured to cut
reports from 166-252 words to 81-114), and the evidence that hage saw in the worker's records:
commands that ran and their exit codes, files changed, commits, pushes.

### Status: computed from events, set by the actor who owns it

The status is never stored as a current claim. hage computes it at read time from the events in
the record and from live facts, so it keeps the cached-derivation rule.

| Status you see | Comes from | Who can cause it |
|---|---|---|
| Shaping | A brief that is drafted and not accepted | the Bot |
| Waiting for your OK | A brief that the Bot sent to you (large tasks only) | the Bot |
| Working | An accepted brief and at least one live assignment or Bot turn | computed |
| Needs you | An open question or approval on this task | computed from open asks and questions |
| Stuck | The Bot gave up after its limits and asked you how to go on | the Bot |
| Ready for you to check | The Bot's claim, with done-when beside the evidence | the Bot |
| Closed | Your act. A new message on the task reopens it | you only |
| Dropped | Your act | you only |

"Needs you" lies over the others. A task can be working on one part while one question waits.

Assignments use the A2A words, because they are the nearest standard
(https://a2a-protocol.org): `queued`, `working`, `input-required`, `completed` (the worker's claim),
`failed`, `canceled`. A terminal assignment never restarts. Rework is a new assignment.

## The Bot's loop

The Bot does not run all the time. hage wakes it, and each wake is one turn.

**What wakes it.**

- A message from you.
- A worker's report. Reports that land close together make one wake, and an acknowledgement
  makes none (OpenMausBot's rule).
- A worker's question to the Bot.
- A check-back time that the Bot set (the scheduler, #644). Idle check-ins back off, as in Claude
  Code: 30 minutes, then 1 hour, then every 2 hours, at most three in a row.
- A stall: an assignment with no progress past its limit.

**What it reads when it wakes.** Not the whole chat. hage builds the turn from the task record:
the trigger, your ask, the accepted brief, the plan, the last progress lines, open questions and
"next (for the Bot)". It adds the last few lines of your conversation. This is the "bounded
rebuild" of the broad research note, and it is why the Bot's own session can compact, or be
replaced, at any time with no loss. The record is the truth. The Bot's context is a cache.

**How it decides.** The five Magentic-One questions, each with its reason first: Is the done-when
met, by the evidence? Are we in a loop? Is progress being made? Who goes next? What is the
instruction or the question?

**What it may do.**

| Act | Through | Limit |
|---|---|---|
| Start a worker for an assignment | the core session API, filed under the task | the task's budget; workers only in hage, never in a terminal (one writer) |
| Send a worker more work or a fix | a prompt that names the Bot as sender and carries the hop (#757) | a stall count; a cap on re-plans |
| Answer a worker's question | an agent message, which "gives no permission" | only from the brief, the record, or the repository |
| Ask you | the question tool, which makes a Queue Ask today | one batch at intake; mid-run only for goal, constraint, irreversible or person-only questions |
| Write progress, plan, next | `hage` commands that write the task record as `agent:<session>` | append-only; old plans kept |
| Say "ready for you to check" | a record event with the done-when beside the evidence | never "done" |
| Propose a specialist | a one-line card with **Make it** and **Not now** | only after the same kind of work came back (decision 5) |

**Limits that stop a runaway.** A stall count of +1 for a step with no progress and -1 for a step
with progress, with a re-plan at 3. At most 2 re-plans, then the task goes to Stuck and the Bot
asks you, with what it tried. A budget per task that you can see and change (turns and hours). A
laptop sleep is not a stall: stall clocks use monotonic time. After a restart hage reruns a cut
turn once, and never after an outward act such as a push.

## Workers and specialists

**Default: one generalist worker does all the writes of a task.** The research is clear for
coding work (finding 7). The Bot splits work across workers only where parts do not share files,
or to get a fresh context.

**A fresh worker for a check.** A review, or a re-check of "ready", goes to a new worker with a
clean context and only the brief, the diff and the evidence. This is the "separate skeptical
evaluator" of Anthropic's harness, and it is the one split that the evidence supports for code.

**Specialists, when work comes back.** A specialist is a saved worker profile: a name, one line
that says what it handles, the agent and model, standing instructions, skills, and a repository
scope. The Bot picks a worker from these one-line descriptions, as every LLM router does. The Bot
proposes a new specialist only when the same kind of work came back (Grok Bot's rule) and no
existing profile matches (Captain Agent's rule). A specialist's instructions steer future work, so
in this design you accept it with one click (decision 5). The first release has no specialists. One
generalist worker does the writes (map #769).

## When the Bot asks you

This policy comes from the clarification evidence (finding 6) and from hage's own rules.

**At intake, before any worker starts.**

1. The Bot runs an explicit check: "is this request under-specified?" It lists the readings of
   the request. It asks only if two readings lead to different work.
2. It sends one batch of at most 3 questions, in this order: goal, constraints, inputs. Each
   question has 2 to 4 options, one marked default, and says what happens with no answer.
3. A large task (several parts, or an outward act) gets the brief for your OK: your ask, the
   done-when, the plan outline and the action rules. A small request starts at once, states its
   assumptions in one line, and stays one line in the conversation, with no task card. It still
   gets a record, so you can open it from that line.

**While the work runs.**

4. The Bot asks at once only for a goal question, a hard constraint, an irreversible act, or
   something only you have.
5. For anything else it picks the default, says so in the progress log, and reports it at the
   next checkpoint.
6. It never asks what a read-only check can find: the repository, the logs, the record, an earlier
   answer.
7. A question parks only the part it blocks. Other parts go on.
8. It never asks the same thing twice. Your answers go into the record.
9. Each question says what happens with no answer. A question that blocks nothing outward takes
   its default after the time it names, and the Bot reports that at the next checkpoint. A
   person-only question waits for you.
10. An open ask is never inside a fold. It sits above every other status of its task until you
    answer it, and no bulk action ("mark all read") clears it. Both products fixed this after a
    failure (see "Your seat").
11. Each default that the Bot picks gets one line: what it picked, and what to say for the other
    choice. The Bot first does the work that does not depend on your answer.
12. A question that waits on you shows a reminder with the time left. A person-only question never
    closes by clock.

**Always yours (person-only).** Credentials, sign-in, payment and secrets (OpenMausBot's
`personOnly()` list). For hage, also: a push, a merge, a delete, a release, a message that leaves
the machine, and anything the action rules mark "ask me".

**Questions from workers.** A worker that the Bot started asks the Bot, not you. Its brief says so
and gives the command (`hage message --reply-wanted`). It ends a blocked report with `NEEDS INPUT:`
and a `Default:` (OpenMausBot's format). The Bot answers from the brief, the record or the
repository. If it cannot, or the question is person-only, the Bot asks you and says which worker
asked and why. When the Bot answers a worker's prose question, the assignment line shows "Picked
by the Bot: <answer>", so you can see it and replace it (OpenMausBot's "Picked by {name}:"). A
worker's structured ask (a permission ask, or its question tool) is still yours under ADR 0006.
The Bot shows it in your conversation and on the task row, with the full target of the act and a
recommended option, and you can answer it there. The Bot does not answer it.

## What you see

The Bot conversation is the home. The fleet views stay for the times you want them.

- **The conversation.** You write to the Bot. Each large task shows as a card in the conversation,
  and the card updates in place: status, the "next (for you)" line, and the open question if there
  is one. A small request stays one line that updates in place.
- **The task list.** One row for each task, with its status and its "next (for you)" line. "Needs
  you" and "Ready for you to check" are at the top. There is no count badge (OpenMausBot's
  "calm by default" rule).
- **The task page.** The ask in your words, the done-when you accepted, the plan, the progress
  log, the questions and answers, and the work.
- **The first second.** Your message shows at once, with a "Thinking" line that hage draws
  before the Bot session answers. The Bot is an agent session and can take seconds to wake, and
  silence reads as failure (OpenBot).
- **The work, folded.** Each assignment is one line: "Reviewer checked the diff. 2 issues. Fixed
  by Builder." A hand-off reads as three quiet lines: sent (with its done-when), back, and "the
  Bot is reviewing the report". These lines never count as unread. The line uses plain words (up
  next, working, needs you, done by its own account, stopped), not the A2A state names. A click
  opens the worker's report and the evidence. **Open session** is the last click, for when you
  want to look inside.
- **You told it.** If you type in a worker session, the assignment line quotes your words, and
  the Bot reads them at its next wake (OpenBot's "You told it:").
- **A busy Bot.** What you type while the Bot works waits as your own message, marked queued, with
  **Send now** and **Remove**. The queue lives in the daemon, so it survives a reload. Queued
  messages reach the Bot as one wake. **Stop** on a task stops its workers too ("Stop means stop",
  OpenMausBot).
- **The budget.** A working task card shows its spend against its budget, for example "turn 4 of
  12", and **Stop**.
- **Ready for you to check.** The done-when items in one column and the evidence in the next,
  shown by default, never behind a setting. One line says who checked, in how many rounds, and
  what is still open, or "Not checked:" with the reason. hage gives no verdict. You press
  **Close** or **Ask for changes**.

**Where the evidence comes from (research result, not decided).** `docs/research/agent-evidence.md`
(#770) recommends that the lines for commits, pushes and changed files come from hage's own git
check, against a base commit that hage records when the assignment starts, because claude's own
git record misses a quiet `git commit -q`. It also recommends that hage stores each evidence line
when it sees it, because claude deletes its transcripts after 30 days by default. The grilling
ticket #772 decides.

## Your seat: what OpenBot and OpenMausBot show

Two notes follow one request through each product from the person's side, with the screen text
quoted from the code: `docs/research/openbot-request-journey.md` and
`docs/research/openmausbot-request-journey.md` (explainers: `docs/explainers/openbot-request-journey.html`,
`docs/explainers/openmausbot-request-journey.html`). This section keeps what changes the design.
A claim marked **(h)** came from a helper read that the journey note did not open again.

| Step | OpenBot | OpenMausBot | This design |
|---|---|---|---|
| Front door | One box, "Ask anything". Nothing to pick first | A chat with one default bot, "Message {name}" | One Bot for each home. Nothing to pick first |
| First seconds | The conversation opens at once, then a "Thinking" line | The bot starts at once | Your message and a "Thinking" line at once |
| Size of the ask | The Bot decides | A switch, "Work until done", makes the text a goal | The Bot decides (open question 9) |
| Intake | No brief. Ask only when readings lead to different work | No brief. At Full access, "do not stop to ask"; say each default in one line | One batch of at most 3 questions; a brief for a large task |
| Hand-off | Folded subagent rows. Task threads off by default since 1.1.2 | "Sent to {bot}", "{bot} replied", "Resumed with {who} results, reviewing" | One folded line for each assignment |
| A question | A drawer above the box. It never times out | A card and an Inbox row. Reminder at 24 h, closed at 72 h | A "Needs you" strip above the composer, and a reminder with the time left (rule 12) |
| Busy | "Queued" with "Send now" and "Remove"; one follow-up turn | Steer by default; Queue or Restart turn. "Stop means stop" | Queue in the daemon; Stop reaches the workers |
| Progress | Status by precedence. "{n} things need you" counts only what blocks | Goal card with "Turn {turn} of {max}" and Stop. No count badges | Computed status. No count badge |
| Result | The report under the card. The card says "Done" | "Worked for {elapsed}". Receipt off by default. "Check before done" off by default **(h)** | "Ready for you to check" with evidence, on by default |
| Closing | Only the person presses "Mark done". A new turn reopens | No close step in a 1:1 chat. A goal ends on the bot's own "Completed"; a bot closes threads it opened | Only you close (ADR 0013) |
| Away | Push 45 s after an unread finish. No digest | Inbox, a rail "needs you" mark, the daily "Your brief" | Not decided (open question 7) |

**Where both products agree.** Two products with different users reached these, so this design
takes them.

1. **Work stays in the conversation.** Over four releases, OpenBot turned the task
   thread for each request off by default (1.1.2) and removed the Agents pages (1.2.0)
   (finding 10). OpenMausBot made a hand-off line "a record, not an announcement", with
   "No unread mark ... no dock or tab badge, no Inbox count" (commit `9894cccea`).
2. **The first second shows something.** Before 0.3.0, OpenBot's Send "did nothing visible for
   seconds", and "a Bot that is thinking is indistinguishable from a Bot that failed silently"
   (`channels/chat-transcript.tsx`).
3. **A wait is never folded.** OpenBot found an approval folded into "Worked for 5s" with nothing
   to answer, so waits never fold (`turn-work.ts`). OpenMausBot found that a bot that asked for a
   sign-in "ended its turn and nothing told the person", so an open card now "holds back
   'finished'" (commit `d28c36336`).
4. **Count only what blocks you, or count nothing.** OpenBot's badge counts only what blocks a Bot,
   after a board "said "18 waiting" beside a badge of 16". OpenMausBot's `DESIGN.md` allows "No
   count badges", only a status mark on the row.
5. **You can talk to a busy Bot, and Stop stops everything.** Both keep what you type while the
   Bot works. OpenMausBot fixed a Stop that left a teammate "mid-turn" working on a stopped request
   (commit `ba0039a09`).
6. **One set of status words.** OpenBot fixed a board that read "Failed" beside a card that read
   "Couldn't finish". OpenMausBot gave each work thread one status: "Up next, <Bot> working, Needs
   you / Needs <name>, Done or Stopped" (commit `c01144826`).
7. **You may type into a worker.** OpenBot quotes it under the card ("You told it: …").
   OpenMausBot's worker thread is a row that you can open and type in.

**Where they split, and what this design picks.**

- **Closing.** OpenBot lets only the person mark a task done, but its card says "Done" when the Bot
  finishes. OpenMausBot ends a goal on the lead bot's own "Completed" and lets a bot close the
  threads that it opened. This design copies neither word (ADR 0013).
- **An unanswered question.** OpenBot has no timeout and no reminder. OpenMausBot reminds at 24 h
  and closes delegated work at 72 h: "Still waiting on your answer: {question} This work closes in
  {days} days if nobody answers." This design takes the reminder with the time left (rule 12), and
  never closes a person-only question by clock.
- **Questions from workers.** OpenMausBot at Full access sends a worker's question to the bot that
  asked for the work, and a Chief can answer a question card "for the person". OpenBot lets the
  person answer a worker's ask from its row. This design takes the visible "Picked by" line for a
  prose question only. The Bot never answers a structured ask (ADR 0006).
- **Proof of work.** OpenMausBot hides its receipt by default, because "the mascot already shows
  that work is happening". Its second-AI "Check before done" is also off by default **(h)**. This
  design shows the evidence and the checker's line on every "Ready" by default. A calm screen must not hide what
  you check against.
- **Asking at intake.** Neither product has an intake check or a brief. This design keeps both for
  a large task, because the clarification evidence supports them (finding 6). It takes
  OpenMausBot's "say in one line what you chose" and OpenBot's "Which one they mean is theirs to
  say" (rule 11).
- **Away.** OpenBot pushes 45 s after an unread finish. OpenMausBot has an Inbox and a daily brief
  that took the place of a Today page (commit `b7fe18b04`). Open question 7.

**The friction pattern.** The fixes in both products move two ways at once. What needs the person
gets louder and harder to miss. What does not need the person gets quieter. Both also took away
screens that the person had to visit or learn: OpenMausBot's Today page and the Team Board name,
and OpenBot's Agents pages. A Bot view in hage should start with the fewest screens and add one
only when the person cannot do the job without it.

## How this keeps hage's rules

The research on hage's rules (32 rules, with code paths) found that a coordinator built as an
agent session breaks few of them, and a coordinator built as hage code breaks core premises such
as "a gate, not a policy engine" (#29) and the clock-only trigger of ADR 0010. Four rules must not
bend, and this design keeps all four: only the person answers an ask (or an acting rule that the
person wrote, for a Question ask; ADR 0006), hage never claims work is done, hage stores no
inference as a fact, and the person sees every agent message. An agent session never answers an
ask (ADR 0006), and the Bot is an agent session.

These are the decisions for the owner. Each keeps the reason behind the rule it touches. The
owner approved decisions 1, 2 and 3 on 2026-11-28, and `docs/adr/0013-the-human-closes-a-task-and-a-stated-goal-is-the-humans-words.md`
records them. GLOSSARY.md and ADR 0008 point to it. Decisions 4 to 7 are open. Grilling tickets on
map #769 decide the open parts: #772 (the task record), #773 (Drive for started sessions), #774
(the front door), #775 (wake), #776 (asks) and #777 (notices when hage web is closed). The
home-screen prototype ticket #778 is held while the owner tries the prototype.

1. **The task is the hage Task, with a brief.** The owner's own word is "task", and dots, OpenBot
   and A2A use it too. A separate word above Task (for example "errand") would make you learn two
   grouping words. A task that the Bot does not own (one filed by a rule for your terminal work)
   has no brief and works as it does today. The cost is that "task status, prose, not an enum"
   changes for Bot tasks (decision 2).
2. **The person closes a task. hage never does.** GLOSSARY.md says "A task has no completion
   state", because "A false completion is the one error that would stop someone from looking".
   Under this design hage still never decides that work is done. The Bot can say "ready for you to
   check", as its own attributed claim with the evidence beside it. Only you can close. "Ready" is
   an invitation to look, so the reason behind the rule holds. ADR 0013 accepted this, and
   GLOSSARY.md now says: "The human closes a task. A coordinator Bot that owns a task may say that
   it is ready for the human to check, as its own attributed claim with the evidence beside it, and
   only the human sets it closed or dropped."
3. **The goal is your words, not an inference.** ADR 0008 rejected "a model-written goal" because
   "nothing on disk evidences a goal". Here the goal is on disk: your message, and your OK of the
   brief. The Bot's restatement is shown as the Bot's message and is never stored as yours. ADR
   0013 accepted this, and ADR 0008 now says that "a goal that the human states, or accepts in a
   brief, is the human's words and is stored as such."
4. **Worker questions go to the Bot as agent messages; structured asks stay yours.** ADR 0006
   does not change. A worker's prose question is not an Ask. The Bot answers it as an agent
   message, which "gives no permission". A permission ask, or a worker's question tool, still waits
   for you, or for an acting rule that you wrote.
5. **A new specialist needs your click.** OpenMausBot and Grok Bot let the Bot create one with
   Undo. A specialist's instructions steer every later piece of that work, and the evidence says
   specialists rarely help code work, so the bar stays high.
6. **The Bot is an agent session, with Drive for its own workers only.** Drive today is one switch
   for all agent sessions (`grants.py` `SWITCHES`). The Bot needs to start and prompt its workers,
   and no other session needs that. This needs the per-session grant that #397 has not specified:
   "may drive the sessions it started". Workers get no Drive.
7. **Attribution first.** A Drive prompt from an agent records no sender and starts at hop 0
   (#757). `hage new --task --description` from an agent files the session as placed by the human
   (#758). Both must be fixed before a Bot drives workers, or the record would show the Bot's work
   as yours.

## The Bot is an agent session

The Bot could be hage code that calls a model at each step, or an agent session that hage runs.
This design picks the agent session.

| | Agent session | hage code with model calls |
|---|---|---|
| Rules it breaks | few: per-session Drive, attribution | "a gate, not a policy engine" (#29), "never its own inferences" (#163), clock-only triggers (ADR 0010) |
| Who decides the next step | the agent, attributed; hage stays the gate | hage itself |
| Tools | the agent's own: read code, run tests, `hage` commands | only what hage code exposes |
| Context | the record, rebuilt at each wake | the record, rebuilt at each call |
| Fits the Assistant today | yes: `hage-assistant` is already an agent session that you chat with | no |

The agent session wins. hage stays what it is: the gate that records, limits and shows. The Bot
is a client of hage like any session with Drive, with a narrower grant and a task record to write.

## Where it lives in hage

- **An extension** (working name `bot`). It owns the task record fields, assignments, specialist
  profiles and the wake rules. It renders the Bot view in hage web. It uses the core session API
  to create workers (`hage.session.create`) and prompts them with honest sender and hop.
- **The Bot session.** One driven claude or codex session per hage home (the first release runs it
  on claude, because codex has a question tool only in Plan mode, #263), made and resumed by the
  extension. It takes the place of `hage-assistant` as the front door; the Rail chat goes to it.
  Whether the Assistant's loose-end queue becomes the Bot's "needs you" list, or stays beside it,
  is open question 1.
- **Commands for the Bot.** A short set that writes the record: `hage task brief`,
  `hage task plan`, `hage task progress`, `hage task ready`, `hage assign <task> --to <worker>
  --brief ... --done-when ...`. Each write is attributed to the calling session.
- **Evidence.** hage already reads each agent's records for tool calls, files and turn ends. The
  extension turns them into the evidence lines of an assignment. hage reports what it saw and
  never judges the work.
- **The wire to the Bot view (decided 2026-11-30: not AG-UI now).** `docs/research/ag-ui-and-the-bot.md`
  finds that AG-UI 1.0 could carry the Bot view, as the wire between hage and hage web. Asks, the task
  list, the queue and Stop would stay in hage's own API, because an open AG-UI interrupt ties every
  new input to a resume. OpenBot met the same blocking. The owner decided not to adopt AG-UI now. The
  Bot view reads hage's own messages, shaped like AG-UI's (a turn's start and end, streamed text,
  tool calls, a change to a card), so a later switch needs only a translator. Questions stay hage
  cards. Look again when the Bot should appear on a screen that hage does not build, or when AG-UI
  standardizes attach and resumable streams.

## Order of work

Each step ends in a check.

1. Fix #757 and #758. Check: a Drive prompt from session A shows A as the sender of the worker's
   turn, and the hop limit stops an A to B loop.
2. The task record and assignments, with the commands. Check: a scripted Bot makes a task, gets
   your OK, assigns a worker, and the worker's report and evidence land in the record.
3. The Bot seat: one session, the wake rules, the bounded rebuild, Drive for its own workers.
   Check: the Bot's session is replaced mid-task and the next wake goes on from the record.
4. The Bot view in hage web: the conversation, task cards, the task list, folded work.
   Check: the owner runs one real task end to end with no fleet view open.
5. Clarification. Check: on a labelled set of real requests (the method of #252), the intake check
   asks on the under-specified ones and stays quiet on the clear ones.
6. Stalls, limits and check-backs, through the scheduler. Check: a stuck worker leads to one
   retry, then to Stuck with a question.
7. Specialists. Check: the Bot proposes a reviewer only after review work comes back.
8. Later: learning (the nightly review of the broad research note) feeds the Bot's notes and
   proposes specialist and skill changes.

## What the prototype must settle

The prototype `docs/research/bot-prototypes/hage-coordinator.html` runs one scripted scenario
through three home screens, behind one switcher. Sessions show only behind **Show work**.

- **A, Conversation.** The chat with the Bot is the home. Task cards sit in the chat and update in
  place. A thin side list shows tasks.
- **B, Task board.** The task list is the home, grouped by status. The Bot's chat is docked at the
  bottom. A card opens the task page.
- **C, Briefing.** The Bot speaks first: what moved, what needs you, what is ready. Each item opens
  its task. You reply to an item, not to a chat.

The decision: which home makes you feel that you delegate, with the least to manage. The owner
holds this decision until they have used the prototype for a while. A **Show the
record** switch shows the task record and the status that hage computes from it, so the owner can
check the model under each screen.

**What it shows.** The model is an event log with a reducer, and every screen folds its view from
the same events. A node check plays the whole scenario: the dark-mode task goes from Shaping
through Waiting for your OK, Working and Needs you to Ready, then Closed by you; the small rename
stays one line and closes; the lag task stalls, re-plans once and ends Stuck with a question. The
check also plays each branch from the end (a trace file, one more hour, drop it, a note that reopens
a closed task, ask for changes) and refuses to restart a finished assignment.

**First review.** The builder and an independent visual reviewer ranked the homes the same way:
A first, C second, B last. In A the Bot is the main object, and tasks are a quiet side list. C has
the clearest "since you were away" opening, but a reply box on each item splits the talk into many
threads. It fits best as the Bot's first message in A when you come back. B makes tasks the main
object and gives the Bot one line. It repeats the old failure, with tasks where the sessions were.
The review also found that in A an urgent ask could scroll off the top, so A now pins every open
ask in a "Needs you" strip above the composer.

**What it does not show.** Editing the brief, the per-task budget, merging reports that land
together into one wake, stall clocks across a laptop sleep, a worker's permission ask with a
recommended option, a question that takes its default when time runs out, Undo for a new
specialist, and old plan versions beyond a note. The request-journey research adds four more that
it does not show: the "Thinking" line in the first second, messages queued while the Bot works,
the "you told it" line under an assignment, and notices when you are away.

## Open questions

1. Does the Assistant's loose-end queue become the Bot's "needs you" list, or stay a separate
   feature for sessions that you run yourself? A research result exists, and a grilling ticket
   still decides. `docs/research/assistant-and-bot.md` (#771) recommends one front door with two
   roles. The Bot session takes the place of `hage-assistant`, the Rail chat and the `assistant`
   address go to it, and the Task Assistant sessions retire. The Assistant's code (loose ends, the
   queue, notifications, prepared replies and acting rules) stays for the sessions that you run
   yourself, and no ADR changes. The grilling ticket #774 decides.
2. One Bot for each hage home, or one for each repository? The charting of map #769 decided one Bot
   for each hage home. Each task carries its own repository.
3. May the Bot start work on a small task with no OK at all? This design says yes, with its
   assumptions stated in one line, and the action rules still in force.
4. Where does a worker's permission ask go when you are away? Today it waits. A per-task action
   rule ("edits and tests in the worktree: go") could cover most of them before work starts.
5. How large is the budget of a task by default, and who sees its spend?
6. What does the Bot keep between tasks (your preferences, repository facts)? This joins the
   notes store (#163, parked for a later effort) and the learning work of the broad research note.
7. How does the Bot reach you when hage web is closed? OpenBot pushes 45 s after an unread finish;
   OpenMausBot has an Inbox and a daily brief. A first rule could be one notice for a new open ask
   and one for a "ready" that you have not opened.
8. When you type in a worker session, does it steer only that worker, or does the Bot also act on
   it at its next wake? This design quotes it on the assignment line and gives it to the Bot.
   Neither product's effect on the coordinator was traced.
9. Should a "work until done" switch in the composer mark a large task, in place of the Bot's own
   judgment? OpenMausBot uses one; OpenBot leaves it to the Bot.

## Sources

- Prior art with all citations: `docs/research/coordinator-bot-prior-art.md`.
- The request from the person's seat: `docs/research/openbot-request-journey.md` and
  `docs/research/openmausbot-request-journey.md`.
- Research results that grilling tickets still decide: `docs/research/assistant-and-bot.md` (#771,
  for #774) and `docs/research/agent-evidence.md` (#770, for #772).
- The wire to the Bot view: `docs/research/ag-ui-and-the-bot.md` (AG-UI; decided 2026-11-30, not
  now).
- hage rules and seats: `GLOSSARY.md` ("Task", "Status", "Overseer", "Assistant", "Ask"),
  `docs/adr/0002`, `0006`, `0008`, `0010`; `app/src/hage/grants.py`; `app/src/hage/daemon.py`
  (`_rpc_session_prompt`, `_start_turn`, `_new_session`, `_place_spawn`).
- Key external sources: Grok Bot design (https://x.ai/news/designing-grok-bot) and docs
  (https://docs.x.ai/grok-bot/how-grok-bot-works); dots (https://learn.chatgpt.com/docs/dots);
  Magentic-One (https://arxiv.org/html/2411.04468); Magentic-UI
  (https://arxiv.org/html/2507.22358); Anthropic multi-agent research
  (https://www.anthropic.com/engineering/multi-agent-research-system) and long-running harness
  (https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents); A2A
  (https://a2a-protocol.org); multi-agent scaling (https://arxiv.org/html/2512.08296);
  clarification (https://arxiv.org/html/2603.26233, https://arxiv.org/html/2605.07937,
  https://arxiv.org/html/2406.00215v3); Captain Agent (https://arxiv.org/html/2405.19425).
- OpenBot (commit `8b185ee1`) and OpenMausBot (commit `9d271c6b9`), repo-relative paths as cited.
