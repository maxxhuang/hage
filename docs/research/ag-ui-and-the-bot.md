# Research: can AG-UI carry the coordinator Bot?

> Date: 2026-11-30. Map [#769](https://github.com/maxxhuang/hage/issues/769) (Coordinator Bot). The owner asked
> whether AG-UI (the Agent-User Interaction protocol) can be used in the hage Bot. This note builds on the AG-UI
> note of 2026-11-28, "AG-UI and the hage UX" (`docs/research/ag-ui.md`, with its report
> `docs/explainers/ag-ui.html`). That note read the spec, docs and SDK of `ag-ui-protocol/ag-ui` at commit `ed94ca4a` (spec 1.0, frozen
> on 2026-09-17, and the 1.1 draft), CopilotKit at `c17ce2d4`, and the registry. This note also uses a reply from
> the session that wrote it (2026-11-30, its judgment for the Bot, not checked in code), the OpenBot repo at
> `8b185ee1`, hage at `5b729a5a`, and the Bot design `docs/research/hage-coordinator-bot.md`. Nothing of hage was
> built or measured. A throwaway prototype simulates the events (section 10), and the AG-UI 1.0 schema was read for
> it. The owner decided on 2026-11-30 not to adopt AG-UI now (section 8).

Each fact has a tag:

- **[D]** documented: a spec or docs page. An AG-UI path `docs/...` is in `ag-ui-protocol/ag-ui` at `ed94ca4a`,
  taken from the AG-UI note.
- **[S]** read in source: a repo path at the commit above. A hage path is in this repo at `5b729a5a`. An OpenBot
  path is in the OpenBot repo at `8b185ee1`.
- **[R]** registry or release data, taken from the AG-UI note (read on 2026-11-28).
- **[I]** inferred: my judgment, or the judgment of the AG-UI note or of its session's reply.

## Summary

- **Decision (the owner, 2026-11-30): not now.** hage does not adopt AG-UI now. hage shapes its own Bot-view
  messages like AG-UI's (a turn's start and end, streamed text, tool calls, a change to a card), so that a later
  switch needs only a translator. Questions stay hage cards. Look again when the Bot should appear on a screen that
  hage does not build, or when AG-UI standardizes attach and resumable streams. The findings below led to it.
- **What the research found.** AG-UI could carry the Bot view, in one place only. It can be the
  wire between hage (the daemon, or the hage web bridge) and the Bot view in hage web. There would be one AG-UI
  thread for the Bot session and one for each worker. hage stays the only writer and the record [I].
- **Where it does not belong.** In the design (a proposal; its decision 6 is open), the Bot is an agent session that
  writes the task record with hage commands. So AG-UI does not belong between the Bot session and hage. It also
  does not carry asks, the task list, the queue or Stop. hage keeps these in its own API [I].
- **What fits.** These parts fit [D][I]:
  - one run for each Bot turn, with its outcome and its token usage. The turn count and the token totals must come
    from hage, because hage also opens runs of its own (section 10);
  - streamed text and reasoning (the "Thinking" line);
  - tool calls for the Bot's own hage commands;
  - `ACTIVITY_SNAPSHOT` and `ACTIVITY_DELTA` for cards that change in place (a task card, an assignment line,
    the plan);
  - `CUSTOM` for hage events that have no AG-UI type.
- **What does not fit.** Under AG-UI, any new input on a thread with an open interrupt must carry a `resume` for
  each interrupt, as resolved or cancelled. The concepts page calls this "Pending interrupts block new input" [D].
  So asks as interrupts would tie every message to the open asks. That breaks two rules of the design. A question
  parks only the part it blocks, and you can talk to a busy Bot [I]. OpenBot met the same blocking. A pending
  interrupt stopped the person's next message. Its server answers its approvals, and the browser drops those
  interrupts [S]. AG-UI state lives for one run, subagents live inside one run, and the protocol has no thread list
  and no attach [D]. It has no input during a run [D] and no cancel request [I]. A message has a role and an
  optional author `name`, but no field for the kind of sender [S].
- **hage's rules can hold.** These five steps keep them [I]:
  - asks stay in hage's ask store. Only the person answers them, except that the Assistant may answer a Question
    ask under an acting rule that the person wrote (ADR 0006);
  - hage computes a task's status at read time from attributed events and never stores it, and only the person
    closes a task (ADR 0013);
  - each line would carry its author in the standard `name` field and its kind of sender (person, Bot, worker or
    hage) in `metadata.hage`. For a Drive prompt, this needs #757 first;
  - the journal is the source of every replay;
  - there is no outside AG-UI endpoint for now.
- **The honest limit.** The Bot view does not need AG-UI. hage already streams ACP-shaped journal lines to the page
  [S]. AG-UI adds a defined run model, a usage format, activity messages patched by JSON Patch, schema fixtures for
  tests and a door to outside clients. The cost is a translator and a renderer with no build step. hage takes in no
  CopilotKit and no client library [I].
- **Why not now.** The gain is small. The screen looks the same, and most of the Bot's working parts (the task
  card, the assignment line, the question card, the queue) would be hage's own additions that only hage's page
  reads. The hard parts (asks, the task list, the queue, Stop, notices) stay hage's work either way, and the
  prototype found three more places where hage would have to work around AG-UI (section 10). No ticket for the wire
  is needed now. The asks grilling (#776) should still record that an ask is never an interrupt that blocks input.

## 1. The question

The design gives the person one conversation with the Bot. Task cards and folded workers sit in that conversation,
and the Bot asks the person only by policy (`docs/research/hage-coordinator-bot.md`, "The model in one picture",
"What you see", "When the Bot asks you"). The design does not say how the Bot view gets its updates. AG-UI is an open
protocol for exactly that. An agent streams events to a user interface. CopilotKit makes both AG-UI and OpenBot.
OpenBot's README says "From CopilotKit, creators of AG-UI" [S] `README.md`. So the question has three parts. What
does AG-UI give? Where could it sit in hage? Does it keep hage's rules?

## 2. What AG-UI gives

- **The model.** One request opens each exchange, and events flow back. "The protocol has no mid-run channel from
  the consumer, so the run does not wait: it ends" [D] `docs/spec/1.0/basic/patterns/interrupt-resume.mdx`. Each
  answer crosses a run boundary.
- **The spec.** Version 1.0 is frozen and normative. It has one JSON Schema with 31 event types in 8 families, and a
  1.1 draft [D][S] `docs/spec/1.0/index.mdx`, `spec/1.0/schema.json`. A producer MUST emit only what the schema
  defines. So hage must not invent event types. Its own kinds go in `CUSTOM` or in `metadata` [D][I].
- **The events.** These are the families that matter here [D]:

| Family | Events | What it means for the Bot |
|---|---|---|
| Runs | `RUN_STARTED`, `RUN_FINISHED` (outcome `success`, `interrupt` or `cancelled`, with `usage`), `RUN_ERROR` | One run is one Bot turn. `usage` gives its token use. Counting runs does not give the turn count, because hage opens runs of its own (section 10). |
| Text and reasoning | `TEXT_MESSAGE_*`, `REASONING_*` | The Bot's replies and its "Thinking" line. Roles are `developer`, `system`, `assistant` and `user`. A message and `TEXT_MESSAGE_START` may carry `name`, "An optional display name for the author" [S] `spec/1.0/schema.json`. |
| Tool calls | `TOOL_CALL_START`, `_ARGS`, `_END`, `_RESULT` | The Bot's own hage commands as tool cards. A call has no title or kind field. |
| State | `STATE_SNAPSHOT`, `STATE_DELTA`, `MESSAGES_SNAPSHOT` | State is scoped to one run and goes back on the next input. |
| Activity | `ACTIVITY_SNAPSHOT`, `ACTIVITY_DELTA` | A message with role `activity` that changes in place by JSON Patch, with an open `activityType`. |
| Subagents | `SUBAGENT_STARTED`, `_FINISHED`, `_ERROR` | Subagents inside one run. A separate run links back only by `parentRunId`. |
| Passthrough | `CUSTOM`, `RAW` | `CUSTOM {name, value}` is the open extension point. Every event also has `metadata`. |

- **Interrupts (stable in 1.0).** A run that needs outside input ends with outcome `interrupt`. The next input
  answers it with `resume`, and the list must cover every interrupt, as resolved or cancelled [D]
  `docs/spec/1.0/basic/patterns/interrupt-resume.mdx`. The concepts page says "Pending interrupts block new input"
  [D] `docs/concepts/interrupts.mdx` rule 4. The normative spec says only that the producer MAY reject an input that
  has no `resume` [D] `docs/spec/1.0/basic/patterns/interrupt-resume.mdx`.
- **Transports.** HTTP with SSE is required for an HTTP implementation. It has no resumption, and "a broken stream
  cannot be re-entered" [D] `docs/spec/1.0/basic/transports/http-sse.mdx`. Attach to a running thread has no
  standard wire. A pull request that adds `connect` for thread history is open (#2837 in the AG-UI repo) [R].
- **SDKs.** `@ag-ui/core` and `@ag-ui/client` 1.0.5 on npm, and `ag-ui-protocol` 1.0.0 on PyPI [R]. hage is Python.
  The page would not need a client library, because the events are plain JSON [I].

## 3. How a real bot product uses AG-UI: OpenBot

OpenBot is the CopilotKit bot product that the other notes of this effort study.

- **Packages.** The app depends on `@ag-ui/core` 1.0.2 and `@copilotkit/react-core` 1.88.0 [S] `app/package.json`.
  The agent uses `@ag-ui/client`, `@ag-ui/core` and `@ag-ui/encoder` 1.0.5 [S] `agent-langgraph-ts/package.json`.
  The extension has `@ag-ui/client`, `@ag-ui/core` and `@ag-ui/proto` 1.0.2 as dev dependencies [S]
  `extension/package.json`.
- **What it uses AG-UI for.** In `app/src` and `agent-langgraph-ts/src`, the event names in use are the run events,
  the text events, the tool-call events, `REASONING_ENCRYPTED_VALUE` and `MESSAGES_SNAPSHOT` [S] (a grep of the event
  names). Shared state is used little. There is one `STATE_SNAPSHOT` at query start in the Claude SDK adapter, only
  when state is set [S] `agent-claude-sdk/src/replay.py`, and `agent.state` in an approval snapshot [S]
  `app/src/lib/copilot/approval-context.ts` (line 130). Tasks and approvals live in the server's REST API, as note
  7.3 of `docs/research/openbot-memory-and-learning.md` reports (an absence found by grep).
- **Approvals are server-owned interrupts.** An approval, a question or a sign-in "carries what it waits on under
  `OPENBOT_WAITING_METADATA`. The person answers it on its card and the server carries the conversation on; nothing
  in this app resumes it" [S] `app/src/lib/copilot/server-owned-interrupts.ts`.
- **OpenBot met the blocking.** The same file says: "Its next run is refused before it leaves the browser ("Thread
  has 1 pending interrupt(s) not addressed by resume"), and the person's message went nowhere: found in a task's
  conversation, the first thing typed after Allow once." The fix, `releaseServerOwnedInterrupts`, drops those
  interrupts from the browser's agent so that "the person's next message is sent" [S]. The app calls it when the
  person sends the next message [S] `app/src/components/channels/channel-chat.tsx` (about line 1783).
- **The card comes from the server.** When a run ends with outcome `interrupt`, or on a question to the person, the
  app refetches its approvals list at once, so the card "draws ... now, not on the inbox's next poll" [S]
  `app/src/components/channels/channel-chat.tsx` (about lines 2338 to 2351).
- **Who started what lives outside AG-UI.** Each audit row has an `initiator_kind` (person, routine, handoff and
  others), and "A Bot cannot relabel its own run". Note 7.4 of `docs/research/openbot-memory-and-learning.md` reports
  this from OpenBot's `docs/architecture.md` [D].
- **The lesson [I].** OpenBot uses AG-UI for the conversation stream. It keeps what outlives a run (tasks,
  approvals, who started what) in its own server API. That is the split that hage would keep.

## 4. Where AG-UI could sit in hage

What hage has today:

- Every adapter turns its agent's records into ACP-shaped `session/update` items [S]
  `app/src/hage/adapters/transcripts.py`.
- hage web streams a session's journal to the page as NDJSON [S] `app/src/hage/web/__init__.py`
  (`follow_journal`, `GET /api/sessions/{session_id}/journal`, about line 917). An extension page gets it as
  `session.journal` [S] `app/src/hage/web/static/ext-host.js` (`followJournal`, about line 1763).
- `hage acp-proxy` already makes any ACP client a view of a driven session [S] `app/src/hage/acp_proxy.py`.
- One place holds every open ask and how it ended [S] `app/src/hage/asks.py`. `ask.answer` is `NEVER` for an agent
  caller [S] `app/src/hage/grants.py` (line 63), and "The human and hage web skip it" (line 2).

The options:

| Option | What hage builds | What it replaces | Verdict [I] |
|---|---|---|---|
| (a) The wire between hage and the Bot view | A translator from journal items to AG-UI events, a hage attach POST, the activity types `hage:task`, `hage:assignment` and `hage:plan`, `CUSTOM hage:ask_ended`, `metadata.hage.sender`, and a renderer with no build step in the Bot extension page | Nothing. The page would read AG-UI events in place of raw journal lines. | **Not now** (decided 2026-11-30). The research had found it the right place, if a wire is chosen at all. |
| (b) The wire between the Bot session and hage | An AG-UI producer inside the Bot session | The Bot's hage commands, which write the task record | **Reject, while decision 6 stands.** In the design, the Bot is an agent session that hage drives through its adapter, and it writes the record with hage commands (decision 6, still open). If decision 6 changes, look at (b) again. |
| (c) An adapter for outside AG-UI clients (CopilotKit front ends, a phone) | Auth, a custom attach, CopilotKit's own routes for CopilotKit clients | Nothing | **Defer.** Any client on hage web's token counts as the person and could answer an ask. |
| (d) No AG-UI | A renderer of the raw journal lines | Nothing | **Chosen for now** (decided 2026-11-30), with messages shaped like AG-UI's. It works, and it is the cheapest. |

## 5. Fit, need by need

| The Bot's need (design note) | AG-UI part | Fit | What is missing [I] |
|---|---|---|---|
| The Bot conversation, streamed | `TEXT_MESSAGE_*` | Good | Nothing |
| The "Thinking" line in the first second | `RUN_STARTED`, `REASONING_*` | Good | hage draws the line itself, before the agent writes |
| Three quiet hand-off lines | Tool calls for the Bot's hage commands, or `ACTIVITY_*` | Good | The "never counts as unread" rule is hage's, not AG-UI's |
| A task card, with status from attributed events | `ACTIVITY_SNAPSHOT`/`_DELTA`, `activityType: "hage:task"` | Good | hage would compute the card from attributed events when it is read. State (`STATE_*`) is a weak fit, because it lives for one run. |
| Assignments with A2A states | `ACTIVITY_*`, `activityType: "hage:assignment"` | Good | `SUBAGENT_*` is a weak fit. Workers are separate sessions across many Bot turns, so each worker gets its own thread. |
| A worker's report and evidence | `ACTIVITY_DELTA` on the assignment card | Good | #770 recommends evidence from hage's own checks (`docs/research/agent-evidence.md`), and #772 decides |
| Folded workers behind "Show work" | One AG-UI thread for each worker | Partial | `parentRunId` links runs, not threads. The link goes in the activity line. |
| Asks (Question, permission, plan approval) | Interrupts | **No fit** | An open interrupt ties every new input to a `resume`. Asks would stay activity cards, answered through hage. |
| An open ask never folds | None | Gap | The design's rule 10 would render an open ask above any fold (#776). AG-UI does not enforce it. |
| Stop that reaches workers | None | Gap | No cancel request. Stop would stay a hage call beside the stream. |
| The busy-Bot queue ("Send now", "Remove") | None | Gap | No input during a run. The design keeps the queue in the daemon. |
| "You told it" | A user message with `name` and `metadata.hage.sender` | Partial | `name` is a standard field. The kind of sender is hage's own metadata. |
| Notices when hage web is closed | None | Gap | No post-run channel. This is open question 7 of the design, and the grilling #777. |
| The task list | None | Gap | No thread list. hage's own API gives it. |
| Who said each line (person, Bot, worker, hage) | `name`, plus `metadata.hage.sender` | Partial | An outside client may show `name`, but it drops `metadata.hage`. A client that ignores `name` shows only the role. |

## 6. hage's rules

- **Only the person answers an ask, with one exception (ADR 0006).** The Assistant, for the person, may answer a
  Question ask under an acting rule that the person wrote. A permission ask and a plan approval are the person's
  only, and an agent session never answers an ask. If asks were AG-UI interrupts, any client that resumes them would
  answer as the person, because hage web skips the grant check [S] `app/src/hage/grants.py`. Keep asks in
  `asks.py`. Send the person's answers through `ask.answer`, and the acting-rule case through the narrow
  `hage.asks.answer` path that ADR 0006 names. Never give the Bot a resume path [I].
- **Only the person closes a task (ADR 0013).** hage computes the status of a Bot-owned task at read time from
  attributed events, and never stores it. The Bot may claim "ready for you to check", as its own attributed claim.
  Only the person closes or drops a task. Nothing of this is built yet. A wire would carry the computed status, and
  AG-UI is a wire, not a store [I].
- **Attribution.** An AG-UI message has a role and an optional author `name`, and its `metadata` may carry more
  [S] `spec/1.0/schema.json` (`BaseMessage`). A Drive prompt from the Bot in a worker's thread has role `user`.
  With `name` set to the Bot, a client that shows `name` sees the Bot. A client that shows only the role would read
  it as the person's words [I]. The open ticket #757 would
  record the sender and hop of a Drive prompt, and #758 would file a session that an agent creates as the agent's.
  Until #757 is done, a Drive prompt from an agent has no sender, so a translator could not fill
  `name` or `metadata.hage.sender` for it [I].
- **The daemon is the record.** SSE has no resumption, and a replay must be restated as snapshots [D]. Derive every
  replay from the journal. CopilotKit's runner keeps its own replay buffer for each thread [S] (CopilotKit
  `packages/runtime/src/v2/runtime/runner/in-memory.ts`, from the AG-UI note). That is a second record, so hage
  takes in no CopilotKit runtime [I].
- **No private data leaves the machine.** Option (a) stays between the local daemon and the local page. Option (c)
  would open a door, and it is deferred [I].

## 7. Cost and risk

- **Cost.** One translator (the AG-UI note maps every hage update to an AG-UI event) and one renderer with no build
  step [I]. The AG-UI note did not measure either.
- **Risk of the spec.** 1.0 is frozen, so the core events are stable [D]. Attach (#2837) and a WebSocket transport
  (#2085) are open pull requests, and the design of resumable streams is an open issue (#2105) [R]. hage needs none
  of them on its own page [I].
- **Risk of the libraries.** CopilotKit is large and fast-moving (`@copilotkit/core` 5.6 MB and
  `@copilotkit/react-core` 11.3 MB unpacked, version 1.90.x) [R], and hage web has no build step. So hage takes in no
  CopilotKit and no AG-UI client library [I].
- **What OpenBot shows.** A product built on AG-UI still ends a run on an interrupt for an approval. Its server
  answers the approval, and the browser drops that interrupt so that the next message is sent [S]. It keeps tasks
  and approvals in its own API [S]. hage would start from that split [I].

## 8. Decision (2026-11-30)

The research first recommended AG-UI as a candidate wire for the Bot view, to decide in the Bot view build. After the
prototype (section 10), the owner decided this:

1. **Do not adopt AG-UI now.** The Bot view reads hage's own messages (option d, the baseline).
2. **Shape those messages like AG-UI's.** A turn's start and end, streamed text, tool calls and a change to a card
   each map one to one onto an AG-UI 1.0 event. Then a later switch to AG-UI needs only a translator, with no
   redesign. This is a Build input on map #769.
3. **Questions stay hage cards** in every case, answered through hage. The asks grilling (#776) should record that an
   ask is never an AG-UI interrupt that blocks input.
4. **Take in no CopilotKit and no AG-UI client library,** and open no outside AG-UI endpoint.
5. **Look again** when the Bot should appear on a screen that hage does not build (a phone, Slack, a CopilotKit
   app), or when AG-UI standardizes attach and resumable streams (#2837 and #2105 in the AG-UI repo). Then settle the
   three points of section 10 first. The `hage:task` card carries the turn and token totals. The end of an ask is one
   `ACTIVITY_DELTA` on its card. On a replay, the activity messages go inside `MESSAGES_SNAPSHOT`.

## 9. Open questions, and what was not verified

- Does a long-lived activity message (a task card across many runs) survive `MESSAGES_SNAPSHOT` reconciliation in
  practice? The spec says that the snapshot keeps activity messages [D]. Nobody tested it [I].
- What do the translator and the renderer cost? Not measured.
- Will attach be standardized (AG-UI pull request #2837)? Open [R].
- Can a page read a session that hage does not drive (`session.read` with `peek`)? This matters for workers that hage
  did not start. It is an open question of the AG-UI note.
- The AG-UI session's reply about the Bot is its judgment from the two notes, not checked in code. This note checked
  the hage paths and the OpenBot code that it cites, at the commits above.
- The facts of the AG-UI note (`docs/research/ag-ui.md`) about the AG-UI spec were not read again at the source for
  this note, except the schema points in section 10.
- Checked after the prototype: a message in `MESSAGES_SNAPSHOT` may carry the sender, because `BaseMessage` has
  `name` and `metadata` in the 1.0 schema [S].

## 10. What the prototype showed

A throwaway logic prototype drives the recommended split and the interrupt variant through five walkthroughs. It is
`docs/research/bot-prototypes/hage-bot-ag-ui.html` on the branch `prototype/bot-ag-ui`. A plain-story demo of the
interrupt problem, `docs/research/bot-prototypes/hage-bot-ag-ui-story.html`, is on the same branch. The logic
prototype simulates the events and uses no AG-UI library. Its driver ran the five walkthroughs and 2,700 seeded random replay checks with 0 mismatches
between the live view and a view rebuilt from the record. Two faults put in on purpose gave 96 and 613 mismatches, so
the check can fail. These findings refine the note. They come from the simulation [I], and the schema points were read
in `spec/1.0/schema.json` at `ed94ca4a` [S].

- **The turn count.** AG-UI 1.0 has no events outside a run. So when the Bot is idle, hage must open runs of its own
  to carry worker progress, an answered ask or your close. In the happy path, the view saw 5 runs for 3 Bot turns.
  The turn count and the token totals must come from hage, for example as fields of the `hage:task` card.
- **Two more names.** The ask card needs its own activity type (the prototype uses `hage:ask`). The "queued" line in
  the composer needs a second source beside the stream, or a `CUSTOM hage:queue` event.
- **The end of an ask.** One `ACTIVITY_DELTA` on the ask card can carry the end of an ask, live and on a replay. Then
  `CUSTOM hage:ask_ended` is not needed.
- **Interrupts do more harm than section 6 says.** A pending interrupt parks the whole Bot thread, because AG-UI
  starts no run without an input. Stop withdraws the ask in hage, but the view keeps the stale interrupt and refuses
  every message until a reload, which is OpenBot's failure again. A reload must replay a finished run with outcome
  `interrupt` to bring the interrupt back, because `MESSAGES_SNAPSHOT` carries no interrupts.
- **A replay moves the cards.** Cards sent as `ACTIVITY_SNAPSHOT` after `MESSAGES_SNAPSHOT` land at the end of the
  conversation. The `Message` union includes `ActivityMessage` [S], so the activity messages can go inside
  `MESSAGES_SNAPSHOT` and keep their place.
- **The sender.** The sender survives a reload, because a message may carry `name` and `metadata` [S]. The first
  prompt from `hage assign` has the same role-`user` problem as a Drive prompt, so #757 should name it too.
- **Two smaller points.** `TOOL_CALL_RESULT` has no error field in 1.0 [S] (the 1.1 draft adds one), so a refused
  hage command is only text. The status words have no word for a task that you stopped (the prototype shows Stuck).
  The task record grilling (#772) should decide it.

## Sources

- The AG-UI note of 2026-11-28, "AG-UI and the hage UX" (`docs/research/ag-ui.md`, with its report
  `docs/explainers/ag-ui.html` and the simplified page `docs/explainers/simplified/ag-ui.html`), sections 2, 4, 5
  and 6. Its verdict, AG-UI 1.0 as the wire to a new native conversation view, came before the decision in section
  8. Its sources are `ag-ui-protocol/ag-ui` at `ed94ca4a`, CopilotKit at `c17ce2d4`, and npm and PyPI.
- A reply from the session that wrote it (2026-11-30), about the Bot.
- OpenBot at `8b185ee1`: `README.md`, `app/package.json`, `agent-langgraph-ts/package.json`,
  `extension/package.json`, `agent-claude-sdk/src/replay.py`, `app/src/lib/copilot/server-owned-interrupts.ts`,
  `app/src/lib/copilot/approval-context.ts`, `app/src/components/channels/channel-chat.tsx`.
- hage at `5b729a5a`: `app/src/hage/web/__init__.py`, `app/src/hage/web/static/ext-host.js`,
  `app/src/hage/adapters/transcripts.py`, `app/src/hage/acp_proxy.py`, `app/src/hage/asks.py`,
  `app/src/hage/grants.py`.
- The AG-UI 1.0 schema, `spec/1.0/schema.json` at `ed94ca4a` (read through `gh api` on 2026-11-30): `BaseMessage`,
  `Message`, `TextMessageStartEvent`, `ToolCallResultEvent`.
- The prototype `docs/research/bot-prototypes/hage-bot-ag-ui.html` and the plain-story demo
  `docs/research/bot-prototypes/hage-bot-ag-ui-story.html`, on the branch `prototype/bot-ag-ui`.
- This repo: `docs/research/hage-coordinator-bot.md`, `docs/research/openbot-memory-and-learning.md` (7.3, 7.4),
  `docs/research/agent-evidence.md`, `docs/research/assistant-and-bot.md`, ADR 0006, ADR 0013. Tickets #757, #758,
  #772, #776, #777 and #778 on map #769.
