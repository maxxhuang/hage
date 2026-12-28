# Glossary

Glossary for the managed-agent overseer. Terms only — no implementation.

## Managed agent

A watched agent. The primary unit is a **session**: one independently-launched
agent process with its own transcript on disk. Subagents are nested detail
*inside* a session, not peers of it. A **pane** is where a session is
displayed, not what it is.

## Overseer

The watcher. Reads managed agents and explains them. It never directs them.

## Assistant

Works for the **human**, across all sessions. Its subject is what the human must do next, not
what a session is doing: it finds **loose ends** and asks, keeps them in one ranked queue, tells
the human, and prepares a reply. Where the human has given it a rule, it acts as the human, and
only there. Not the **Overseer**, which explains sessions and never directs them.

There is one Assistant for each hage home, with one queue. It speaks through **Assistant
sessions**: one for each **task**, and one global one for all tasks and the sessions with no task.
_Avoid_: agent (a session's agent is a different thing).

## Assistant session

A session hage drives that speaks for the **Assistant**: the human's chat with it, and the agent
messages sent to the address `assistant`. It is scoped to one **task**, or global. It can do what
any session can, and it can also read the Assistant's queue and its record of items, only within
its scope. Its **session name** is fixed: `<task key>-assistant`, or `hage-assistant` for the
global one. A message to `assistant` goes to the Assistant session of the sender's task, else to
the global one. Its turns are never read for **loose ends**.
_Avoid_: assistant agent, Overseer session.

## Rail

The **Assistant**'s column at the right edge of hage web: its queue by tier, each item opening in
its row, then a seventh tier, **Running**, last, and the chat with the global **Assistant session**
at the bottom. Running shows the turns that run now in the sessions hage drives; it is information
only and not in the queue. The Rail collapses to a strip of kind icons with counts (queue items
only).
_Avoid_: sidebar (the Three panes layout has one on the left), panel (the session panel).

## Agent message

Text that one session, or the **Assistant**, sends to another session through hage. It has a
recorded **sender**, and the human sees every agent message. A session can send one because it
decides to; hage sends one for the Assistant (its code or an **Assistant session**) or a
trigger, and a message from the Assistant carries the name of the Assistant session of its scope. An agent message is not human-written,
so it is not steering by the human.

hage, not the sender, sets the **sender**: a session, the Assistant, or a trigger. The human is
never a sender. A message has exactly one **recipient**: a session hage knows, also one it does not
drive, or the Assistant. Never a trigger, and never the sender itself. A **reply** is an agent
message that names the message it answers; a thread is only that chain. The body is text.

A message can be **reply wanted**: it is **open** until the recipient's first reply makes it
**replied**, or the sender **withdraws** it (also when the recipient is forgotten). Sending never
waits for the reply, which comes later as an agent message of its own. A message that wants a reply
waits for an agent, not the human: it is not an **Ask**, and it does not change **Attention**. A
**hand-off** of work is not a kind of its own: it wants a reply or it does not.

hage **delivers** a message only into an idle session that it drives, or that is live outside hage
and has a **channel**: a way into the agent's own process that starts a turn there, or that puts
the message in the agent's own queue, where it starts its own turn after the turn that runs.
The message starts a turn. Until then it is **held**: while a turn runs, while the human has a
draft in the pane, while the session is live outside hage with no channel, or after it exited. A
held message never steers or interrupts a turn, and the human's own prompt goes first. One state
is idle although hage still waits on the prompt: the agent sent the end of its run, but its bridge
holds the prompt open (claude-agent-acp while a background subagent runs, #923). If the session
can steer, hage steers the message into that open prompt, where it starts the next run; a bridge
without `_session/steering` keeps the message held. Only if the human turns it on, a channel with
its own queue takes a message during a turn, to run after that turn. A channel that **only
queues** (claude) can check neither idle nor a draft, so hage uses it only when the human turns
the queue on, also for an idle session.

A **receipt** is what the agent says later about a message it took into its queue: that it holds
it for the human to allow, or that it ran it after all. When the agent **lets go** of a message
(it expired, the human denied it there, or the agent refused or dropped it), the message is held
again and is not tried again unless the human asks. A
message can ask to **wake** the recipient: if the sender may wake, hage resumes an exited session to
deliver it. A wake never takes over a session that is live in a terminal.

A session sends, replies to, withdraws and discards a message through hage, which finds the sending session
itself; a caller that is not a session (the human in a plain terminal) cannot send. Only the
recipient replies, and only the sender withdraws: an open message, or any held one, which is then
never delivered. The recipient can **discard** a held or failed message, as the human can. A delivered message has a header that names the
sender and says that the message is from an agent, not the user, so it gives no permission. The
address `assistant` names the Assistant; hage can have more than one Assistant later.

Any session can send to any session hage knows; only the Assistant and triggers may wake. Each
message carries a **hop**: one more than the hop of the turn that sent it. A turn the human or a
scheduled prompt starts has hop 0, and a turn an agent message starts (or a run it starts in a held
prompt) has that message's hop, so a
chain of agents answering each other stops at the **hop limit** (`maxHops`, a core setting: 10 by
default, in Settings → Agent access) until the human prompts. A Drive prompt from an agent session
names that session as the turn's sender, carries its hop plus one, and is refused at the same limit.
A held message
**expires** after a set time and is then never delivered. The human can **discard** a held or failed
message: it is then never delivered, and if it wants a reply, it is withdrawn. A send or reply that
the limits stop is a **refused send**: not a message (no recipient, no delivery, no reply state),
but hage keeps a record of it (the sender, the address as written, the reason, the sender's turn),
so the human sees it as a message is seen. An agent message never answers an Ask, never changes a
session's mode or model, and never stops, forks or takes over a session; that is true when the
Assistant sends it too.

A message stays while its sender or its recipient is still known; the side that is gone shows as a
forgotten session.
_Avoid_: inbox (one way to deliver a message, not the message); request (that is what the human
asked for in a turn).

## Message wire

What a view shows for the **agent messages** of one sender and one recipient: one wire from the
sender's session to the recipient's, with the count of the pair's messages, in the state of its
most urgent message. The Constellation and the Lanes show them. A wire joins two sessions the view
shows; when one of them is not shown (outside the window, folded, in a collapsed group, scrolled out
of view), the pair has no wire, and it never goes to an ancestor instead. The Assistant and triggers
have no wire.
_Avoid_: edge (a mark on a node's border).

## Standing text

Text that hage extensions give a session at its start: a session hage drives when hage creates,
forks or resumes it, and a session hage discovers when the agent starts it. hage puts it in the
agent's system prompt, through the agent's own route, which differs per agent and per kind of
start; an agent with no route gets none. It is not a prompt and starts no turn, and the human does
not write it. It changes only at the next start of the session (a discovered omp or pi session
asks for it again at each turn).
_Avoid_: system prompt (the agent's whole prompt, of which this is one part).

## Access level

The group that each hage operation belongs to when an agent session runs it: **Read** (look at
sessions, tasks and asks), **Talk** (send agent messages), **Organise** (name and place its own
session, make a task and edit its own task), **Drive** (start, prompt, resume, stop and cancel
other sessions) or **Never** (answer an ask, forget, archive, settings, extensions). Each operation
has exactly one level. Core declares its own; an extension declares each command verb and each
RPC method in its `extension.json`. An operation with no level is refused. The human turns each
level on or off for all agent sessions; Read, Talk and Organise start on, Drive starts off, and
Never has no switch. The daemon checks the level after it finds the caller, and refuses a level
that is off. The human, hage web and a caller that hage cannot identify are not checked.
_Avoid_: tier (that is a rank in the Assistant's **Queue**), permission (that is an **Ask** kind).

## Status

Deliberately two axes, which are not interchangeable:

- **Agent status** — the agent's own condition. Structured, and the only thing
  the overseer sorts or filters on.
- **Task status** — how the work stands. Prose, not an enum. For a task that a coordinator
  Bot owns, hage computes a status at read time from attributed events (ADR 0013); it is
  never stored.

## Liveness

A fact about the process: `alive | exited-clean | exited-crashed | unknown`.

Independent of everything else — a process can be `alive` while having been
silent for days, and a last-known activity does not imply the process is still
there. `unknown` is a first-class value, not a failure: only some agents report
how they exited, and claiming otherwise would be a fabrication.

## Interrupted session

A session whose process a daemon stop ended, while hage drove it. The mark records when, and
whether a turn was cut; it lasts until the session is resumed (by hage, or in a terminal
after the stop) or a person dismisses it. It also clears when the conversation was written
after the stop, outside hage. Not a
liveness: the row's liveness is `unknown`, and the mark says why.

## Attention

The **human's** relationship to an agent: `none | unseen-result |
blocked-on-you`.

Orthogonal to whether the agent is running — an agent can be actively working
*and* blocked awaiting approval. This is the axis the overseer ranks by, because
it is the only one that answers "which of these needs me".

`blocked-on-you` comes from the session's pending asks, which hage sees itself; it never comes
from a terminal host. A terminal host knows focus, but hage does not read it.

`unseen-result` comes from a **loose end** the human has not **seen**. A loose end never makes
`blocked-on-you`: hage infers it, and does not see it. A loose end is seen when the human opens it in
the **Queue**, or opens its session after the turn ended; a list row or a notification is not
enough. A seen loose end stays in the Queue, and Attention goes back to `none`. A **Result to
review** that the human has not seen also sets `unseen-result`.

## Needs you

The one list of what the page wants a person to see, in three kinds. Only an
[Ask](#ask) makes it urgent.

- **Ask** — as defined below. It ends only as an ask ends; a person cannot dismiss it.
- **Problem** — something hage found wrong that stays wrong until a person or a fix changes
  it: a hook that does not work, live processes matched to no session, interrupted sessions.
  A person can dismiss a problem; it comes back when its state changes.
- **Notice** — information that passes. It expires by itself or a person closes it.

_Avoid_: warning, alert (for a problem); inbox item (say which kind).

## Waits on you

A session waits on you when it has an open [Ask](#ask), and only then. Such a session has the
crimson card with no glow, counts in "N waiting", and shows its ask as the card's **Needs** line.
A **loose end** never makes a session wait on you: it glows, and it is the card's **Next**. The eraser bead on the card clears it.
_Avoid_: blocked (the attention `blocked-on-you` is the ask).

## Needs you lane

A session that [waits on you](#waits-on-you) (an open ask), or one whose top **loose end** in
the **Assistant's Queue** is of tier action or higher (decision, approval, error, interrupted,
action): the **red** kinds. The Lanes' lane set **Needs you (5)** has them in one **Needs you**
lane, asks first, then the loose ends by tier; the other lane sets split them into a lane per
kind, and an idle session with a running **background job** is in **Running**. A loose end there
keeps a normal plate with its kind's glow, and leaves when it leaves the
Queue (dismissed, a new turn starts, or the session is stopped). A parent's "needs you" roll-up follows the same rule.
Not [Needs you](#needs-you), the list in the header, which holds only asks, problems and notices.
An offer or a Result to review is in neither. Without the Assistant, only an open ask.

## Last activity

The timestamp of the most recent write by a session **or any of its descendants,
at any depth**. A parent's own transcript falls silent while its children work,
so the parent's timestamp alone understates it.

Adjectives like *working*, *stale*, or *stalled* are **computed from this
timestamp at the moment of reading**, never stored. A stored status can drift
away from the thing it describes; a timestamp cannot.

## Derived versus reported

**Derived** — established by the overseer from evidence (file writes, process
checks). **Reported** — what an agent or multiplexer says about itself.

Where the two disagree about activity, derived wins. Reported status is a hint,
retained only for surfacing the disagreement.

## Task

A unit of work **declared by a human**, and the level everything is grouped by.

The human writes a **description**; the app derives the **key** from it — a
deterministic slug, frozen at creation. Editing the description does not re-key the
task. Beneath the slug sits a stable internal id that never changes: the slug is the
handle, the id is the identity.

A task is **not a working directory**. A cwd drifts within a single session — one
measured session reported six of them — so a path cannot be a key at all. The enclosing
repository or worktree root survives only in two lesser roles: a **matching rule** for
filing discovered sessions, and a **default launch directory** for new ones.

A session's task is **nullable**. *Unassigned* is a view over sessions that have none,
never a task in its own right — a task whose description the app invented would be
indistinguishable from one a human wrote.

Membership is an app-owned assignment that can change at any time, and it records **who
placed it**: `human`, `rule` or `extension` (a hage extension that created the session in
the task, as the Assistant does). `human` and `rule` are not the same claim — one says *this is where
it belongs*, the other says *this is where nothing contradicted* — so a rule never
overrules a placement, and an archived task stops collecting. Where two rules are equally
specific the session stays unassigned, because picking one would be the app inventing a
placement.

Taking a session out of a task by hand is a placement too: the session is **kept out by
hand**, and no rule files it again. It ends only when a human places the session, or
releases it back to the rules.

## Archive, and forget

The two non-destructive ways a session leaves a view. Neither ever touches the agent's
own files, and no session is auto-retired — the app does not assert that work is done.

**Archive** hides a session from the default listing while it keeps updating and stays
queryable. **Forget** removes a session from the fleet and leaves a **tombstone** that
prevents automatic re-adoption and keeps its identity, label and filing for **Restore**.

**Restore** returns a forgotten session to the fleet under its original hage id, with its
saved metadata. It starts no agent process; **Resume** is a separate action.
Missing conversation files, folders or agents restrict Resume, never the recovery of the
saved record. A legacy tombstone can return only the metadata it retained.

**Closed** is the area for archived sessions, forgotten sessions and agent sessions found
on disk. Finding a session on disk does not add it to the fleet.
An **inventory** is an explicit, all-date, read-only scan of the registered agents' session
roots. Its pages do not adopt sessions; adoption is a separate action on a selected binding.

**Missing node** represents a saved parent session or task whose record is unavailable.
It preserves the visible relationship without restoring that session or recreating that task.
A missing task has no live assignment and is not recreated. A later manual placement takes
precedence over the saved filing or lineage.

**Close** is the two in one step: it **stops** the session if hage drives it, then **forgets** it. A
session hage does not drive, such as one running in a terminal, is never stopped by it; it keeps
running, and hage only forgets it. Close never deletes the agent's own files.

The tombstone identifies the forgotten session by its **binding**, the agent and its
session id, and retains its hage id. It keeps automatic discovery from undoing a person's
choice to forget the session.

A task is *not* a Jira ticket. One ticket fans out to several tasks, across
repositories.

The **branch** is a displayed attribute, not the identity. It can disagree with the
directory name, and when it does that is a fact about the work — the directory records
what the task *was*, the branch what it *became*. Neither is corrected against the other.

hage **never decides that a task is done**. The overseer reports evidence (last activity,
branch merged) and never asserts that work is done. A false completion is the one error
that would stop someone from looking. The human closes a task. A coordinator Bot that owns
a task may say that it is ready for the human to check, as its own attributed claim with
the evidence beside it, and only the human sets it closed or dropped
([ADR 0013](docs/adr/0013-the-human-closes-a-task-and-a-stated-goal-is-the-humans-words.md)).

## Drives

hage **drives** a session while the session's agent process is one hage runs and talks to. Only a
session hage drives can be prompted, steered, interrupted or stopped from hage. Driving is about now,
not birth: **origin** says where a session started (in hage, or **foreign**: outside it) and never
changes, while a foreign session that has exited can be resumed by hage and is then driven by it.

A conversation has **one writer at a time**. Two processes on one conversation never see each other's
turns and damage its record, so a session that is live in a terminal is not driven while it runs. hage
**hands it over** instead: **Take over** ends the terminal's process, waits for its exit and continues
the same conversation in hage; **Fork into hage** leaves the terminal alone and drives a new child
session (see **Lineage**). **Move to a terminal** ends the process (hage's own, or a terminal's) and
continues the same conversation in a new pane of a terminal host, which is then the one writer; for a session that a shared service writes (OpenCode's), nothing ends and the pane is a second view of it. A hand-over asks
before a **force end**. hage never resumes a conversation it sees running elsewhere.

A session hage starts **runs in** hage (hage runs the agent and drives it) or in a **pane** of a terminal host (the
agent's own terminal runs it, and that terminal is the one writer). A session that runs in a pane has
origin `created`, its task and its lineage, but hage does not drive it while the pane's process lives:
it is seen, its asks are shown, and it is focused, not prompted or stopped (an agent message can
still reach it through a channel). Origin never changes;
**runs in** changes when the session is handed over, also when hage resumes it after its pane's
process has ended.

A foreign session can be **live with no known terminal**: a process outside hage holds the
conversation and can still run work and ask, but no terminal is known to show it (codex's shared
daemon keeps a thread after its terminal closed). It is live, never exited, and it is not "in a
terminal": hage cannot focus it or take it over.

A **view** is a place where a person sees, and maybe uses, a session that hage drives: the web panel,
a watch in a terminal, or an ACP client through hage. A view is never a second agent process: many
views, one writer.

A session hage drives has a **journal**: what hage saw of it, in order, with a mark at each turn's
start and end. A view holds its own place in the journal (a **cursor**), so it can leave and come back,
across a daemon restart, without gaps. The journal is hage's record of the session; the transcript is
the agent's.

`hage read` reads the transcript from a **read cursor**. An agent session that reads has its own read
cursor for each session it reads (one for each reader and target); the human and a caller that hage
cannot identify share one for each target. An agent's read stops at its **read budget** (16 KiB of
transcript by default, also when hage reads the session from its journal) and says that more
remains.

A Toad view in hage web's Conversation tab is **loading**, **ready** (it takes input), **parked** (kept
out of sight), **failed** or **disposed**. hage web keeps a few **kept conversations** for all browser
tabs: parked views that come back with no replay, in the same tab or a new one. Closing a tab parks
its views; it does not dispose them. **Evicting** one disposes the view, never the session or its
agent. A **spare** is a started Toad view that is bound to no session yet; the next open of a session
with no kept conversation takes it. A **refilled view** is a view hage web starts before a click, after a
restart, for a session the person opened last; it has no browser until one takes it, and it is the first
kept view to end (#744). While a view loads it shows **recent text**: the last assistant
text on record, read only, never the whole conversation. A **cold open** is an open of a session
that has no kept conversation: it starts a Toad app and replays. A **latest-first replay** is a
cold open's replay in a Toad that hage starts: its last part comes first (the view is ready once it
shows), and the older history fills in above it. The **open trace** times each cold
open, one record per open, with the **reason** the view was cold.

The **page socket** is the one WebSocket each hage web page holds to hage web. It carries the page's
calls, the extension events and its journal follows, so none of them holds one of the browser's six
HTTP connections to hage web. It is not the daemon socket (ADR 0014).

## Terminal host

The app that holds a session's terminal: Herdr, iTerm, Terminal.app, or another. hage sends a person
to a session through its terminal host, and a session hage starts outside hage runs in one. Herdr is
one terminal host, not a part of hage. What hage can do there depends on the host: every host can
open a terminal and be focused on one, but only some can tell hage when an agent is ready.

## Pane

One place inside a terminal host where one terminal runs: a Herdr pane, an iTerm session, a
Terminal.app tab. A session is shown in a pane; the pane is not the session.

## Model catalog

The models, and the efforts of each model, that hage knows a coding agent offers, as the agent
last reported them. hage never writes a model catalog itself. A session's **config** is different:
it is the model and effort that hage stated for that one session, and it can name a model that is
not in the catalog.
_Avoid_: model inventory (an **inventory** is a scan of session roots), model list

## Reported model

The model, and the effort when the agent records one, that a coding agent last wrote in its own
records or hook payloads for one session. It is what the agent says ran, not what hage stated:
a session can have a reported model and no **config** (a pane or foreign session), a config and no
reported model yet, or both with different values. When hage shows one value, the reported model
wins.
_Avoid_: current model, running model (they hide which source said it)

## Shown value

The one model and effort that hage shows for a session, from its **config** and its **reported
model** by one rule (`hage/shown_model.py`): the reported model when it is known, else the
config, with a mark when they differ (`applying`, `next turn`, `stated`). `hage ls`, `hage config`
and hage web all show it; a fork's "Default" names the parent's.
_Avoid_: current model (it hides that the value can be stated, not yet run)

## Description

A human's own words about a unit of work: **stated, stored verbatim, and never
rewritten by the app**. Both a task and a session carry one; the rules are identical,
which is why they share the word.

A session's description is **nullable**, and a null one is never filled in by the app.
It falls back at read time to an inferred line, and that fallback is **live, never a
stored copy** — a stored one would freeze one sample of an unstable function and present
it as the human's words.

The app **never scores a description against anything it infers**. It does not report
that a session has drifted from its task's description, because that is a completion
claim. Showing the two side by side is the point; judging the gap is not.

## Session name

A short handle that a human can say and an agent can type, to address a session. It is not the
[Description](#description): a description is a sentence, a name is a handle. Beneath the name is
the session id: the name is the handle, the id is the identity, as for a [Task](#task).

A session has a name only when one is given; an inferred title or a first message is never a name.
The one exception is a **child**: it gets `<parent name>-child-<n>`, or `<parent id>-child-<n>` when
the parent has no name. A name belongs to one session at a time, among all the sessions hage knows,
archived ones too, and is not case-sensitive. `assistant` is never a session's name.

A name can change, unless it is **fixed**: a hage extension that creates a session can fix its
name (an **Assistant session**'s), and then no person or agent renames or clears it. The **former names** of a session stay its addresses and stay reserved for it,
so a message sent to an old name never reaches a different session; the human frees one explicitly.
Forget keeps current and former names reserved until the human releases them.
Only a name, a former name, a session id or a unique id prefix addresses a session.
hage can **advise** a name for a session that has none; advice is never a name until the human
takes it.
_Avoid_: title (an agent's [Reported title](#reported-title)), label.

## Own session

The session whose agent runs a command: the one that a `hage describe` or `hage name` with no
session acts on. hage finds it from the first agent process above the command; when that process
runs more than one session, what hage put in the agent's process picks one. A newest file, a
folder or a time never decides it. When two sessions could be it, there is none, and the command
fails.
_Avoid_: current session (a view's selection), my session.

## Agent session ref

How the overseer points at an agent's session material:
`{source, kind: "id" | "path" | "root", value}` — or **nothing at all**.

`null` is a real answer, not a failure: an agent whose process has died, or one
the multiplexer has no integration for, genuinely cannot be resolved. Callers
distinguish "has no session" from "not resolvable right now".

`kind` is not always a path. Subagents have no process of their own and are found
by walking a directory, so the useful answer is often a session **root**. A ref
that could only be a single file would rebuild the
parent-falls-silent-while-children-work blindness by construction.

## Member path

The read path of a session whose agent keeps every session in one store file (opencode):
`<store file>/<session id>`. No real file lies below a regular file, so it cannot clash with
one. Core stats the store through `store_file`. A cache keys a session on its own last activity
and the store's inode, since a write to any session changes the store's stat.
_Avoid_: transcript path (a member path names no transcript).

## Process handle

`{pid, argv, cwd, tty, shell_pid}` — what discovery hands an adapter instead of a
bare pane id.

Getting from a pane to a process is uniform across agents and belongs to
discovery. Getting from a process to its session material is irreducibly
per-agent and belongs to the adapter. Conflating the two is what makes a seam
promise more than its weakest agent can deliver.

## Process signature

What an agent declares so that discovery can find its live processes: the names it runs as
(its own executable, or the interpreter that runs it) and the file it holds open while a
session is live. Discovery asks the operating system once, for the union of every
registered agent's signature.

The signature belongs to the agent, not to discovery. A list kept in discovery is one that a
new agent forgets, and the agent then shows as never live, with no error.

## Subject

What a session **has been about**, inferred from its whole transcript and always
labelled as inferred. Produced by the `inferred` extension, as the row field
`ext.inferred.subject`.

**Timeless**, which is its value and its trap. A subject holds while the session's
current work moves on, so it is the only inferred line that survives a long session —
and it must never be allowed to imply that the work is ongoing. One measured example
read *"Flaky-test triage loop"* for a loop that had been cancelled.

Not a goal. It says what the session has been about, not what it is trying to achieve;
the app infers no goals, because a goal is the one inference nothing on disk evidences.
A [Session ask](#session-ask) restates the human's own words, and is not a goal either.
A goal that the human states, or accepts in a coordinator Bot's brief, is the human's words.
It is stored as such, and it is not an inference (ADR 0013).

Cheap signals do not produce it. A first prompt is boilerplate, and an agent's own
auto-generated title anchors near turn two and never moves — measured, both of them, and
they fail worst on the longest sessions. A subject is the only line that reads the
**middle** of a transcript.

A session in a [task](#task) gets the task's description first in the prompt, so the subject
names what the session does inside the task and does not repeat the task's own words. The
subject runs again when the task changes: its description is edited, or the session moves to
another task.

## Activity

What a session has **most recently been doing**, inferred from its recent turns and
always labelled as inferred.

Names a **window**, not a claim. That is what keeps it honest for a session whose
process is gone: an activity line describes turns that happened, and tense must never be
read as liveness. Contrast [Last activity](#last-activity), the timestamp — the same
fact at a coarser fidelity.

Volatile by construction: the same bytes do not give the same sentence twice, which is
why it is cached as a matter of correctness rather than of cost.

**Reports what the conversation says; it does not check the work.** A claim the turns
make is stated as theirs — *"agent reports the tests pass"* — because verifying the work
belongs to the agent's harness, not to hage. This is not the app asserting completion:
the claim is attributed, and the [Task](#task) still has no completion state. What an
activity line may not do is imply time the transcript cannot show, so a liveness tense
is dropped after the model, never edited.

## Activity history

The past [Activity](#activity) of one session: **one entry per turn**, read in time order, each
inferred and each carrying the records it was inferred from as its evidence. It belongs to
the session and goes when the session is forgotten. Contrast [Subject](#subject), which has
no history because it is meant not to change.

## Trail

The last steps of one session on its node: the end lines of its last few
[Turns](#turn) from the [Activity history](#activity-history), oldest first, with the current
step marked (the [Activity](#activity) while a turn runs, else the newest end line). It ends
with **Next**, or with the Needs line while the session waits on you.

**Next** is what comes after, chosen by rules, not inferred: the Assistant's top loose end
(with its kind) or Result to review, with its quote, else "your turn" when a turn ended, else the current item of the agent's
plan, else, on a session that ended, your next action (resume it, or archive it).

## Whole-session read

Inferring every [Activity history](#activity-history) entry of one session that has no text
yet, after the human has seen its **estimate** (model calls, API-equivalent cost, time) and
agreed. The cost can be unknown: the CLI did not price the model's last calls at list. It covers the entries counted when it starts; a session has at most one at a time,
and it can be stopped, keeping the text already inferred.

## Turn

One exchange in a session: it starts at a message **the human wrote**, at a **scheduled
prompt** (a clock fired it), or at an **agent message**, and runs until the agent finishes answering. A message the human
sends while the agent is still working is **steering**: it joins the turn in progress and does
not start a new one. An agent that cannot steer **queues** the message instead: it waits for
the turn to end and then starts the next turn. A **follow-up** (a notification or continuation caused by a turn's own
work, such as a **background job** or a background subagent finishing) joins the turn that
caused it, even after that turn ended. A background subagent's own steps are not a turn: they
start none, and only its hand-back is a follow-up. Tool results and compaction summaries are not human-written, whatever record type an
agent files them under.

## Schedule

A clock rule that hage keeps: it fires **once**, at an **interval**, or on a **cron**
expression, in its own timezone, and does one action: prompt a session, spawn a session, send an
agent message, or run a command. A recurring schedule may end at a date or after a number of
runs. It has a unique **name**, and one **owner**: a session, a task, or none (**global**). A
schedule is **paused** by the human, or by hage when its owner or target is gone; it is **done**
when a once-schedule has fired or a recurring one has reached its end, and stays until the human
deletes it. A session a schedule spawns is started by that schedule, not by its owner: it has no
parent unless it is a fork.

A **schedule session** is a session that a schedule starts for its prompt, so that the human
need not pick or start one before. It is **per run** (a new one for each run, closed when its
run ends) or **kept** (started at the first run and prompted again at each later run). A prompt
to a session that the human picked goes to an **existing session**, which the schedule never
starts, closes or changes.
_Avoid_: transient session, temp session (a temp session works in a temp folder).

A **fire time** is one time at which a schedule plans to fire. A **missed fire time** passed while
hage was not running or the machine slept. A schedule either skips its missed fire times or fires
one **catch-up run** for all of them. The **grace window** is how late a fire time may still start
a run; past it, the fire time is recorded as missed or skipped, never dropped.

A **run** is what one firing of a schedule did: it started, waited, was skipped or was missed,
and it has an outcome. Its trigger is the clock, a catch-up or **run now** (the human or an agent
fires it by hand). A run is **waiting**, **running** (waiting on you while an ask is open),
**succeeded**, **failed**, **cancelled**, **interrupted** (hage stopped under it), **skipped** or
**missed**. A run succeeds when its turn ends normally, its message is delivered or its command
exits 0; hage does not judge what the agent replied. The fires of an agent schedule show next to
runs, but they are not runs.

An **agent schedule** is one an agent keeps itself (a loop, a cron task, a wakeup, an
automation). hage shows it next to the schedules it keeps, but does not own it: it reads it from
the session's own record and does not pause, run or delete it. It can ask the agent to cancel one,
with a prompt to a live session hage drives (**cancel asked** until the agent's turn ends; the
schedule ends when its record shows the cancel). An agent schedule is **active**, **paused** (an
OpenCode automation that was paused: it keeps its row and does not fire, and it can still be asked
to cancel in a live session), **asleep** (its session is not live, and the agent brings it back if
the session is resumed) or **ended** (cancelled, expired, finished, or gone with its session). An
asleep OpenCode automation stays in OpenCode's store, where any OpenCode that uses the store fires
it.

A **scheduled prompt** is a prompt a clock fired, not the human: from a schedule or from an agent
schedule.
_Avoid_: trigger (an event, not a clock), job (a background job), loop (one agent's word), slot (for a fire time: a slot is a UI
mount point), execution and firing (for a run: a firing is the event, a run is what it did),
done (for a run: done is a schedule state; a run succeeded).

The **Schedules switch** is the human's global on and off for all schedules. Off skips every
fire time, and stops no run in progress.

The **daemon LaunchAgent** is the macOS job that `hage daemon install` loads, so launchd starts the
daemon at login and after a crash. A schedule fires only while the daemon runs.
_Avoid_: service (a systemd unit is the Linux equivalent, not hage's), autostart (the CLI's lazy start).

The **stopped on purpose** state is the daemon after `hage daemon stop`: the file `daemon.stopped` in the home
keeps every command from starting the daemon until `hage daemon start`. A command says so, and `hage web` shows it.
The web LaunchAgent is stopped on purpose after `hage web stop` (the file `web.stopped`, and a disabled job) until
`hage web start`; `hage doctor` does not call it broken.
_Avoid_: paused, disabled, down (a daemon that is down may still start on the next command).

The **web LaunchAgent** is the macOS job that `hage web install` loads, so launchd starts `hage web`
at login and after a crash. It is separate from the daemon LaunchAgent, with its own label.

## Request

What the human asked for in one [Turn](#turn), inferred from the human's messages in it
(steering included) and labelled as inferred; those messages are its evidence. A command or
skill the human invoked counts as typed, not as its expanded body; a turn started by a
scheduled prompt or an agent message reads that prompt or message. Follow-ups never feed it. Not
*Intent*, which was retired for having three meanings. Contrast [Session ask](#session-ask),
the same reading over the whole session.

## Session ask

What the human has asked for **across the whole session**, restated from the same messages a
[Request](#request) reads and labelled as inferred. Shown as the second line of the session node, in the Request ink, under its title
(your Description, else the [Subject](#subject)), when it differs from the title (ADR 0009).

Not a goal. It restates what the human wrote, which is on disk; it does not infer what the
session is trying to achieve, so the rule that the app infers no goals stands. Contrast
[Subject](#subject), which reads the agent's side too and says what the session has been about.

With no inferred text, the node has no second line. The row still carries the first Request that
names work, as `ask`. The fallback skips a Request that only points to a handoff, and a control
message. With no such Request, it carries the first handoff pointer. A turn that only points to a
handoff file or to earlier work leaves the Session ask empty until a turn names the work.

## Reported title

The name an **agent gives itself** — not a thing the app infers or the human writes.

[Reported](#derived-versus-reported), so it is a hint and never overrules a derived
line. It exists for only some agents and only some sessions, and it is read, never
written: the app does not name another program's work for it.

## Reduced fidelity

A session that hage reads from a **lossy copy** of its record, because the full record cannot be
read (cursor's store fails its format guard, so hage reads the transcript). It is derived at each
session list, never stored, and shown as "reduced fidelity" in `hage ls`, `hage read` and the web
session panel. A session whose record reads in full has none.

## Cached derivation

A stored result computed from agent material. Permitted only under one rule:

> You may cache a derivation over **immutable input**. You may not cache a
> derivation over **mutable state**.

A summary of a transcript prefix describes bytes that will never change, so it
is a record of the past and cannot go stale. A status is a claim about the
present, which is why a stored one rots.

The rule has force only while the immutability holds, and agent transcripts are
not purely append-only — one rewrites a fixed-width title slot in place, and files
may roll. So a cached derivation carries a prefix-integrity check.

**Compaction does not break the immutability**: measured on this fleet, both agents
*append* a compaction record and leave the earlier bytes untouched, so a cached prefix
survives one. A cached derivation is still discarded when the agent compacts, but that
is a **preference** — at that moment the agent's own summary is the better line — and not
a consequence of the rule. Stating it the other way invites a reader to believe the
integrity check catches a compaction, and therefore not to write the detector.

## Change hint

A `sessions.changed {ids, all}` event on the page's event stream: the daemon names the rows that
changed, and the page reads only those (`session.list {ids}`). Hints within 250 ms go out as one.
A sweep sends `all`. A row that a hint does not name is read again by the page's full read, once a
minute, which also picks up what has no event.

## Evidence provenance

Whether a statement about an agent is **quoted** from that agent's own recent
narration, or **inferred** from tool labels and file activity.

Carried beside every piece of prose, because the two fail differently: quoting is
wrong only if stale, while inference can be confidently, fluently wrong. A
summary that reads with equal confidence across both is lying about the weaker
one — and a confident wrong summary is worse than no summary, since it is the one
error that stops someone from looking.

The three sources of prose sit on this axis: a [Description](#description) is the
human's and needs no mark, a [Quote](#quote) is the agent's own words and needs a
timestamp rather than a label, and a [Subject](#subject) or an [Activity](#activity) is
inference and carries a visible mark.

Provenance is a two-value distinction, not a score. A numeric richness score was
tried and discarded: it ranked structured fields above a recent narrated message,
which is backwards.

## Quote

An agent's own narration, reproduced **verbatim**, with the timestamp of when it was
said.

The fallback beneath every inferred line, and the evidence behind it: a quote is wrong
only if stale, while an inference can be confidently, fluently wrong. It does not cover
the fleet — a fifth of sessions narrate nothing at all in a readable tail — so a design
that leans on it alone leaves those sessions blank.

## Ask

A question an agent stopped on, waiting for a human: a permission for one tool call, or the
agent's own question to the human. While an ask is open, the session's
[Attention](#attention) is `blocked-on-you`.

- **Permission** — an ask about one tool call. The human allows or denies it.
- **Question** — the agent's own question. The human answers it with one of the agent's
  choices or in their own words, or declines it. Never allowed or denied: allowing a
  Question answers nothing. In a session hage creates, the agent's question tool opens one
  (claude's `AskUserQuestion` as an ACP form elicitation; hage's own `ask_user` in omp and
  pi); the adapter fact `question_tool` names it.
- **Feedback** — text the human sends with a deny, which the agent reads (claude's "tell
  Claude what to change"). Taken only where the agent can read it.

Only the human answers or hands back an ask. hage refuses an answer or a hand-back from an agent
session (also from its subagents, as part of that session); a caller that hage cannot identify
counts as the human. One exception: an **Act** answers a **Question** ask for the human, under an
**Acting rule** the human wrote. A permission ask or a plan approval is always the human's.

An ask ends in one of these ways:

- **Answered** — a human answered it through hage.
- **Ended elsewhere** — the agent's own record shows the question ended without hage: at the
  agent's own dialog, by the agent's policy, or with no decision (`nobody`): the agent withdrew
  its request, ended the turn under it, or exited. hage knows that it ended, and did not decide it.
- **Cancelled** — hage declined to answer. Never a rejection of the tool, with one exception:
  in an OpenCode server hage drives, hage's plugin answers a cancelled fire ask with a reject,
  since no OpenCode dialog exists (#1189). Also an ask whose **Deadline** passed.
- **Unreachable** — hage lost its route to the question and does not know how it ended. The
  agent may still be waiting at its own dialog. Also every ask open when the daemon stops
  (`nobody`, `unknown`); a daemon that died is found at the next start.
  _Avoid_: lost (old rows only).

An open ask can be **Handed back**: hage stopped holding it, so the agent's own dialog decides
it. hage still shows it as waiting on you, cannot answer it, and ends it as **Ended elsewhere**
when the agent's record shows how it ended. Used where the agent shows its own dialog only after
hage lets go (a claude subagent, any codex ask), or where hage cannot read the Agent policy (agy: "Let agy
decide"), or where agy's own dialog opens for a call its policy gates (seen in agy's log,
#175). Where the dialog may not open at all (agy), hage shows a hand-back only when it sees
the dialog open. Never for a hook ask on a session hage drives, which shows no dialog of its own
(an OpenCode fire's ask, #1183).

**Agent policy** — the agent's own setting that decides whether a call needs the agent's own
dialog (agy's Tool Execution Policy, claude's `ask` rules), or who decides in its place (codex's
`approvals_reviewer = "auto_review"`: its reviewer decides, so hage makes no ask). A policy **gates** a call when an
allow from hage cannot run it; hage then offers only what has the same effect under that policy:
a deny, or a hand-back. A policy hage cannot read is unknown, and hage offers no allow.
_Avoid_: mode (hage's mode and agy's cycle mode are different things).

**Deadline** — how long hage holds a Permission where nobody else can answer it: the agent
shows no dialog of its own while hage holds it (a foreign agy or codex). When it passes, hage
declines to answer (**Cancelled**) and the agent's own policy (codex: its own dialog) decides. Set per agent; an open ask keeps the
deadline it opened with. Never a rejection of the tool, and never used where the agent's own
dialog can answer, where declining to answer stops the call (an app-created ACP session), or
where it runs the call (an agy that hage starts with `--dangerously-skip-permissions`).
_Avoid_: timeout, expiry (the agent's own hook timeout is a different thing, and denies).

**Result** — what hage saw happen to the call: `ran`, `not-run` or `unknown`. An observation,
never the human's intent: hage cannot tell a "No" from an interrupt, only that the tool did not
run.
_Avoid_: allowed / denied, when hage did not make the decision.

## Loose end

Something a turn leaves for the human that is **not an ask**: the agent waits in its own words, or
the human must do something that the agent cannot. It has one or more **items**, each of one kind:
a **decision** (the agent needs an answer from the human: a choice or a fact), an **approval**, an
**action** outside the agent, an **offer** the human can ignore, or a turn that ended in an
**error** or was **interrupted**. A loose end is inferred, and labelled as inferred; an agent's
question through its own question tool is an **Ask**, not a loose end. An offer is a full loose end
too: it sets `unseen-result`. A **promotion rule** can make an offer an approval.
_Avoid_: pending item, todo (a todo is a thing a person writes).

## Result to review

A turn that ended with finished work to read and no **loose end**: its final text reports work
(not an empty or a trivial reply such as "Done."). A turn with a loose end never also makes a
Result to review. It is a **Queue** item, in its own tier after offers. It sets `unseen-result`,
but it is not a loose end: it has no prepared reply and no **acting rule**. Its session glows silver, the Result glow (#622). It
leaves when the human opens its session, when a new turn starts in its session, or when the
human dismisses it; opening it in the Queue only marks it seen.
_Avoid_: done item, notification.

## Queue

The **Assistant's** one ranked list of what sessions wait on the human for: open **asks**,
**loose ends** and **Results to review**, one item for each. Ranked by tier (ask; decision or
approval; error or interrupted; action; offer; result to review), then oldest first. The **Rail**'s Running tier (running turns, and running **background jobs** of an idle session) is not in the queue. A loose end leaves when a new turn starts in its
session, when the human dismisses it, or when its session is forgotten, archived or stopped
(`session.stop`; the turn the stop cut leaves no loose end); an ask leaves only as an ask ends.
A session the Assistant saw running in its own terminal, that the sweeps then see stopped for 2
minutes, was closed there: all its items leave. Any other process exit does not remove an item. The Assistant's **record** keeps
each item's events (came, seen, superseded, dismissed, gone, closed, read) for 14 days, so the queue can
say why each item left. Not **Needs you**, which also holds problems and notices: an ask in both
is the same ask.
_Avoid_: inbox, feed.

## Promotion rule

A sentence the human writes that the **Assistant** applies when it reads a turn: an offer that
matches it is an approval. hage ships one, for an offer to make finished work take effect outside
the session (commit, push, merge, PR, deploy, release); the human can edit it or turn it off. Not
a rule to act as the human: a promotion rule changes only where an item ranks.

## Acting rule

A rule the human writes that lets the **Assistant** act as the human: for one kind of item
(approval, decision or promoted offer), in a scope (all sessions, a task or a session), when a
condition in plain words matches, send the human's own answer text, or pick one of a **Question**
ask's options by its label. A rule either acts or **never acts**; a never-act rule that matches
wins. Not a **Promotion rule**: a wrong promotion moves a row, a wrong act speaks as the human.
Only the human writes or turns on an acting rule.

## Act

What the **Assistant** sends as the human under an **Acting rule**: a prompt into a session, or
the answer to a **Question** ask. hage records it as from "the Assistant, for the human", never
from the human and never as an **Agent message**; it does not set the hop count back to 0. Acts
happen only while acting is on, and only up to a number of acts in a row in one session with no
human turn between them.
_Avoid_: auto-reply, auto-approve.

## Prepared reply

A reply that the **Assistant** drafts for a queue item, for the human to edit and send. The human
sends it, so it is the human's prompt, never an **Agent message** and never an act done as the
human. A **Question** ask has no prepared reply: the human answers it with the agent's options.
_Avoid_: suggested reply, auto-reply.

## Lineage

A session **spawned from** another session in hage has that session as its parent; the
relation is its **lineage**, and it nests to any depth. It is not the parent and children
of a session's subagents: a spawned session is a session in its own right, with its own
process and transcript.

Only a session that hage spawns gets a lineage. Its parent can be any session, a foreign
one too; lineage is never drawn between sessions that already exist. A spawned session
**can be a fork**, which starts from its parent's conversation; or it is **seeded**, a new
conversation whose first prompt carries a **handoff** of its parent's context as text (the
journal keeps the handoff as the first turn's `seed`); or it starts blank. Either way it is
spawned from its parent.

The **handoff line** is the first paragraph of a seeded child's handoff: where its context is
(the file, or the start of the text), not the context itself. It is the `handoffLine` of the
child's first `turn_started`, and the only part of the handoff that a view shows.

A lineage tree lives in **one task**: a spawned session has no task of its own and follows
its root's. The parent's liveness does not touch the lineage: an exited parent is still the
parent.

Lineage is a record, not an inference. **Forget** retains the recorded relationship;
an unavailable parent is a **missing node**, not a link to the grandparent.
**Restore** reconnects the relationship when both sessions are available, unless doing so
would undo a later manual placement.

## Subagent

A helper agent that a session starts inside itself, to do part of a turn. It has no
process of its own and is not a session: it is not opened, prompted or stopped on its own.
It belongs to its session's agent, and it is not a spawned child of that session (see
**Lineage**). hage can draw subagents under their session, but never as lineage.

A subagent's state is **running**, **done**, **failed**, **stopped**, or **ended** when its
agent does not record whether it worked.

A subagent can start subagents of its own. They still belong to the same session; their
**parent** is the subagent that started them, and their **depth** counts from the session's
own subagents (depth 1).
_Avoid_: child session, for a subagent.

## Background job

A shell command that a session runs on after its tool call returned, with a handle the agent
can use later to read or stop it. The agent decides, not hage: the model asks for it (claude
`run_in_background`, omp `bash` with `async: true`), or the agent's own wait limit moves a long command to the background.
There is no cross-agent standard. A background job is not a **subagent** (a background
subagent stays a subagent), and an ordinary tool call is not a job. A job that a subagent
starts is its session's job, named by that subagent, as the subagent is part of the session.
Its state is the subagent states: **running**, **done** (exit 0), **failed** (another exit
code), **stopped** (killed), or **ended** when nothing records its end and the session is not
alive. hage shows jobs; it
does not stop them. A job's kind is **bash** (a command) or **process**: a named process the
agent supervises (omp `hub op:"start"`), which can outlive the session, so its state comes from
the agent's own record of it.
_Avoid_: background task (claude's word, which covers subagents too), background terminal.

## Skill use

One time a session loads a skill. Its origin is **human** (a slash command, also one the agent
did not expand and the model then loaded), **model** (the model loads it on its own), or
**scheduled** (a scheduled prompt fired it). A model that reads the same skill many times in a
turn makes one skill use in that turn. It is read from the session's own record, so a session
from before hage looked shows its skill uses too. A skill that a subagent uses is a skill use of its session, named by
that subagent. hage shows skill uses; it does not start skills.
_Avoid_: skill call, for a use the human started.

**Skill bead** — a corner mark that highlights a skill the session used, when that skill matches
a **skill icon rule**. A skill that matches no rule has no bead.

**Skill icon rule** — a pattern for skill names and the icon a matching skill's bead shows. The
first rule that matches decides.

## Diagnosis

What this machine lets hage do, at one time: the state of every check and every feature.
The **doctor** (`hage doctor`) prints the diagnosis; it is not the diagnosis.
_Avoid_: check item, need.

**Check** — one look at one thing outside hage that hage needs: a binary, a file, a folder, an
OS feature, or a server that must answer. It records what it found (where, which version) and
has one state: `ok`, `missing`, `too old`, `untested` (newer than the range hage was built for),
`broken` (there, but it does not answer), `unknown` (it could not tell), or `not applicable` (not
on this OS). The fix belongs to the check, so one
fix is written once, however many features need it. A check is shared: one check can serve
many features.

**Feature** — something hage does for a person, in their words: "focus a session's pane",
"create pi sessions". It is **required** (without it hage cannot run) or **optional**, it
belongs to a **group** (core, one agent, Herdr, …), and it says what the person loses without
it. A feature is `available`, `unavailable`, `unknown` or `not applicable`, taken from its
requirements: one failed requirement makes it unavailable. It is `off` when the person switched
it off; that is a choice, not a problem. An agent's group counts only when that agent is used.
A feature of an agent that hage finds no trace of (no binary on `PATH`, no data folder) is
`not installed`: it is not a problem, and `hage doctor` prints one line for the agent.
Only a feature has a group; a check shared by several groups is still one check.
_Avoid_: capability (that is what one session or adapter allows; the diagnosis gates it).

**Requirement** — a feature's need for one check, or for one of several checks, with an
optional lowest version. A version is decided per requirement, not per check: one Herdr can
be new enough for one feature and too old for another.

**Verdict** — the diagnosis said in one line.

**Automatic fix** — the part of a check's fix that `hage setup` can do itself (`Fix.auto`): install
an adapter with npm, write hage's hook and skill, install Toad. One automatic fix has one key, so
several checks that share it run it once. It is **outside** when it changes the system outside
hage's folders (`npm install -g`, `brew install node`, the Homebrew installer,
`xcode-select --install`); `hage setup` asks before it runs one. A `hage doctor` row whose fix has
an automatic fix says `hage setup`.

**Setup** (`hage setup`) — runs the automatic fixes of the unmet checks, then prints `Set up:`
(what it did) and `Left for you:` (what only the person can do, or declined, or failed). The
installer runs it as its last step.

## Hage extension

A unit of hage behaviour that is added through hage's extension API, not written into hage's
core. A hage extension has one identity: one id, one manifest and one on/off switch. The id is
the slug of the feature that the extension gives, such as `session-node`. It has two halves,
and each half is optional, but one must be present: a **daemon half** and a **page half**. The
daemon is the only loader, and it lists a page half only when that extension's daemon half (if
it has one) has loaded.

hage's own features are hage extensions too (**built-in** extensions). A **local** extension is
one that the person or their agents put in hage's home. A local extension that has the same id
as a built-in one replaces all of it; the built-in one is then **shadowed**, and hage warns
about it. Extensions have full trust: an extension is code that the person or their agents
wrote, and hage does not run it in a sandbox.

**API level** — the version of hage's extension API, one whole number. Each addition to the API
raises it. An extension says the lowest level it needs, and it loads on any hage at that level
or higher.

**Public** — a method or event of an extension that other extensions can use. The rest of an
extension is its own, and its author can change it. An extension's **version** is a whole number
that rises with each addition to its public items, as the API level does.

**Needs** — the extensions that an extension cannot load without, each with the lowest version
it needs. If one is missing, the extension that needs it does not load.

**Mount point** — a named place in hage web where a page half can put its own UI, such as a
panel section or a view. hage decides where the places are; an extension only says what goes
there. A mount point is a **slot** or a **list**.

**Slot** — a mount point for one component, drawn by one extension, such as the **session node**.
Another extension does not replace it: it **wraps** it, and can still use the drawing it wraps.
Other extensions add **badges** and **lines** to a slot as data, and hage draws them at the
places the slot gives (or in a strip under it). Any extension can make a slot for the items of
its own data; a slot that others can wrap or add to is public. Core has no slot of its own: the
session node is the slot of the built-in `session-node` extension.

**List** — a mount point where many extensions each add an item, such as a panel section.

**Anchor** — a named place in a list where an item goes, such as the place after the session's
activity in the panel. hage owns the anchors and keeps each one at a fixed place, also when the
thing it is named after is not shown. An item goes after its anchor and never anchors to another
extension's item.

**Layer** — a mount point that is over the page, not in it: a **modal**, a **popover**, a **bar**
or a **float** (a box over a node). The extension opens and closes its layer; hage owns how a
layer closes (Escape, a press outside it) and where the focus goes. One modal is open at a time.

**Pressable badge** — a badge that does something when pressed, such as opening a layer. It is
pressable at each place hage draws it.

**Node edge** — marks an extension draws on the border of a session node, such as the subagent
marks. They take no space, unless the extension asks for space under the node.

**Corner anchor** — an **anchor** at one of the four corners of a session node's border. hage
places the **corner marks** there in one row along the border, from the corner inwards, and owns
their spacing, order and overflow.

**Corner mark** — one mark at a **corner anchor**, such as the **start mark** or a **skill bead**.
An extension gives it as data; it never places itself.
_Avoid_: corner badge.

**Start mark** — the corner mark that says how a spawned session began: a fork, seeded, or blank
(see **Lineage**).
_Avoid_: start badge.

**Extension host** — the part of hage that loads extensions and gives each one its own API
object. There is one in the daemon and one in the page. That object is an extension's only way
into hage: an extension does not use hage's other code, and hage's own features do not wrap
each other to add behaviour.

**Core event** — a change that hage's core tells extensions about: a session was found, ended
or forgotten; a turn started or ended; an ask was opened or closed; a sweep was done. An
extension can only observe a core event; it cannot change it or stop it.

**Extension state** — the data that an extension keeps for itself between restarts. Each
extension has its own, and it does not see the state of another extension.

**Extension reload** — loading all extensions again in the running daemon, after a change to
their files or to an on/off switch. The core and the sessions keep running; the page asks the
person to reload it. There is no reload of one extension.

**Load status** — what the last load did with an extension: **loaded**; **failed** (its own
code broke); **skipped** (hage did not run its code, because of something outside it: a needed
extension that failed or is off, a too-high API level, a needs cycle); **off** (the person
switched it off); **shadowed** (a built-in replaced by a local copy).
_Avoid_: state (that is **Extension state**, the data an extension keeps).

**Extension setting** — a choice that the person makes for one extension, shown in Settings
in that extension's own tab. The extension declares it and only reads it; its value stays when
the extension is off or removed. An extension can also read a few **core** settings, but it
cannot change them.

_Avoid_: plugin (Claude Code uses that word); plate (the code name of the session node).

## Agent extension

Code that hage installs **into a coding agent** so that hage can see the agent or control it,
such as the `hage.ts` file in omp, pi or OpenCode (OpenCode calls it a plugin). It extends the agent, not hage. It is not a
**hage extension**.

## Adapter extension

A **hage extension** that teaches hage one coding agent: how to find its sessions, read them,
start and drive them, and see its asks. Each agent that hage knows comes from one adapter
extension, built-in or local; hage's core names no agent. When an adapter extension is off, hage
does not see that agent, but it keeps what it knew about the agent's sessions. A change to an
adapter extension, or to its on/off switch, takes effect when the daemon starts again, not at an
**extension reload**.
_Avoid_: agent extension (that is the code hage installs into an agent).

**Agent form** — what an adapter extension says about its agent for the rest of hage: its icon,
glyph and brand colour, how its asks reach the person, and what hage can do with its sessions.
It is about the agent, not about one session.

## Artifact

A thing that a session's conversation **made or named**, which the human wants to find again
without scrolling back: a file, a URL, and later a finding. It is **derived** from the
conversation and never edited; a **note** is written. An artifact has a **kind** (how its value
locates it: a path, a link, or content held inline) and a **media type** (what it is). It
belongs to its session. Paths and URLs are always absolute, so artifacts of many sessions can be
shown together. An artifact is one **value** (its identity: a path, a URL, or a key) that one
extractor found in one session; the same value found again is the same artifact, seen once more.
An artifact may have a **title** (a real title, such as a Markdown file's first heading) and a
**context** (the words around it where it was first found); a context is never a title. A
**description** is one sentence that the model wrote about the artifact: an inference, not a
title and not a context. It is written for a kept artifact, or when the human asks.

An artifact has a **status**: **found** (an extractor found it, and the human has not decided),
**kept** or **dismissed**. Only the human sets these three, and can change them at any time. An
extractor may also store a new find as **hidden**: it is not offered, it says why in `how`, and
the human can list it and keep it. A hidden find is never a **mark**: only a kept or dismissed
artifact is what the human decided. An extractor that finds the same value again never changes a
status. A **kept** artifact **outlives a
forgotten session**, with a copy of that session's label; only an explicit delete removes it.
Found and dismissed artifacts go with the session. An archive changes none of them.

**Message feed** — how hage gives a session's messages to extensions: in **batches**, each from
one session, in order, with a cursor per extractor and session. A message reaches each
extractor once.

**Extractor** — what reads the message feed and finds artifacts. A hage extension can have
several. An extractor writes only its own artifacts.

**Gap** — a batch that an extractor failed on and skipped, so that later batches go on. A gap
is shown, and a **look-back** (reading a session again from its start) tries it again.

_Avoid_: harvest (the early name of the mechanism); plugin (see hage extension); approve or
approved for an artifact (an **ask** is approved; an artifact is kept).

## Install channel

How this copy of hage was installed, which decides how it is upgraded. **release**: a published
version from PyPI. **source**: a git checkout of hage, installed so that it runs the code in the
checkout. A copy that is neither (installed some other way) is **unmanaged**, and hage cannot
upgrade it. Each copy has one install channel; installing the other way changes it.
_Avoid_: channel alone (a **channel** is the way into an agent's process); edition; install kind.

## Update drain

The time before an update restarts hage. hage holds each new prompt, and waits until no turn runs
and no **ask** is open; then the update installs and restarts. The held prompts are sent after the
**interrupted sessions** resume. A soft restart waits for the drain to end; a hard restart
cuts the running turns at once.
_Avoid_: maintenance mode; pause; freeze.

## Rollback

The return of a release to its old version when the new hage does not answer with its version
within 30 s of an update's restart. The store backup comes back too when that start migrated the
store. A source install does not roll back: hage stays stopped, and the update prints the commands
to go back.
_Avoid_: revert; undo; downgrade.

## Update notice

A **notice** that a newer hage is available for this copy's **install channel**: a newer release
on PyPI, or new commits on the checkout's `main` upstream. It tells; it changes nothing. It is not
a version mismatch (a newer hage installed but not running yet), and when both are true, only
the mismatch shows.
_Avoid_: update banner; upgrade alert; nag.

## Version mismatch

The running hage is not the one installed on disk: an update has installed a new version, and
the daemon still runs the old code until it restarts. The daemon names both versions. It is a
**problem** in **Needs you** (it stays until a restart, or a person dismisses it), and the CLI
prints one line for it. It changes nothing by itself. When it is true, it replaces the **update
notice**.
_Avoid_: stale daemon; banner.

## Search hit

One result of a search. It is of one **kind** (a session, a task, a message or an artifact) and
shows in that kind's section. Hits of different kinds are never ranked against each other. A hit
says where its session is (live, archived, forgotten or on disk), and that place decides what the
human can do with it. A hit is a **text match** or a **meaning match**.

**Text match** — a hit found by the words of the query. A **contains** match is a substring of the
item, in any case. A **BM25** match holds the query's words, all of them, and ranks by BM25 over an
FTS5 `trigram` index. A query under three characters is contains only. A text match that holds the
whole query is tagged **exact**; one that holds all the words, but not the whole query, **all
words**.

**Meaning match** — a hit found by meaning alone, with no word of the query in it. It is tagged
**meaning**, with its similarity in percent. It needs a local embedder; with none, search gives text
matches only. Its similarity must reach the **meaning cut**: the setting Meaning match score, 50 %
by default (45 to 70 %).

**Meaning gate** — the rule for a query with fewer than three text hits over all kinds: up to five
meaning hits per kind, within 0.20 of the kind's best and above the kind's floor. Otherwise a
meaning hit must reach the meaning cut.

**Best match** — the default order of a kind's hits: **Exact words** (the exact text matches)
first, then **Related** (the other text matches and the meaning matches), closest topic first, by
the similarity of each hit's best chunk. **Most recent** is the other order: every hit of the kind,
newest activity first. Each kind shows one **page** of its order at a time.

**Search index** — what search reads instead of the sessions and artifacts themselves. It is
`search.db`, a file of its own in the hage home, and it is derived: hage builds it again from the
labels in `hage.db`, the conversations and the text of the artifact files. It can keep a conversation's text after the agent's own
file is gone, so a session stays findable; a forget that keeps no record removes it.

**Index set** — the on-disk sessions that the human picked to search by their content. Other
on-disk sessions are found by their label only.
_Avoid_: result (for one hit), semantic search (say meaning match).
