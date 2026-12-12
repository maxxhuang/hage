# Research: context, memory, learning and skills in bot services, and what hage can take

Date: 2026-11-27. Related: the notes store (#163, parked), the Assistant (#254), skill uses (#443),
the scheduler (#644), recall (#566).

**Question.** A new kind of product, the always-on "bot", keeps one conversation with a person for
weeks. The owner asked six things. (1) How does one bot conversation live across many context
windows? (2) What memory is under it: per conversation, global, both, or something else? (3) Does
the bot learn from the person over time, and how does learning relate to memory? (4) Does learning
add, enhance and remove skills? Who does each step, and with what guards? (5) What can hage learn
from these products, for example a new UX or a new way to work with the person? (6) How can the
owner's `task-management` skill (personal, not in this repo), maybe enhanced, join this for a
better UX? The owner named OpenMausBot and OpenBot as starting points and asked for other strong
products and frameworks too. The appendix covers each one. A follow-up asked whether hage already
lays enough foundation to build bots; section 7 answers it. Section 8 links the deep dives into
OpenMausBot and OpenBot, and lists what they add or correct. After two prototypes, the owner asked
for a different model: a coordinator bot above sessions that the person talks to, and that owns the
work. Section 9 summarises that redesign. It replaces the composition of section 7.2, and it links
the design note `docs/research/hage-coordinator-bot.md` and the prior-art note
`docs/research/coordinator-bot-prior-art.md`. Before the build plan, the owner asked how OpenBot
and OpenMausBot serve a request as the person sees it. Section 9.8 summarises the two notes that
answer it, `docs/research/openbot-request-journey.md` and
`docs/research/openmausbot-request-journey.md`.

Evidence tags:

- **documented**: a vendor doc, help page, blog, paper or repo doc says so.
- **read-in-source**: read in the public repo. The repo and file are given.
- **unverified**: seen only in a search snippet or a third-party page, or not checked.

All sources were read on 2026-11-26/27. Five part reports fed this note: the commercial bots,
OpenMausBot, OpenBot, open frameworks and research, and hage today. Thirteen claims were opened
again for this note; see "Checked claims". Source keys such as `[X4]` map to URLs in "Sources".
`MB` is OpenMausBot (https://github.com/milind-soni/OpenMausBot, commit `9d271c6b9`) and `OB` is
OpenBot (https://github.com/CopilotKit/OpenBot, commit `8b185ee1`); their paths are repo-relative.

## Summary

| Product | Context across windows | Memory scopes | Who writes memory | Learning | Skills: add / enhance / remove | Notable UX |
|---|---|---|---|---|---|---|
| **Grok Bot** (xAI) | One thread per Bot. Keeps "preferences, facts, summaries", not every message. Reset keeps memory. Mechanism not documented. | Per Bot. A few facts (name, time zone) for all Bots. Team memory. | The Bot, "It doesn't ask first". | Memory and skills. Team lessons go to an approval queue. | User saves in chat, or a 10-min demo makes a draft / user refines / not documented | No memory screen: you ask "What do you remember about me?". Routines on events. |
| **dots** (OpenAI) | One main thread. Each task gets its own conversation. Parallel background agents. | Per-dot notes, plus ChatGPT account memory (both ways). | The dot. | Notes on preferences. No direct training on the notes. | ChatGPT Skills, made by the user / user / user | You cannot view or edit one dot memory. Activity View. Idle read-only research. |
| **Claude Duet** (Anthropic) | One ongoing thread plus channels. Searches past chats. Compaction not documented. | Claude account memory, shared by channels. | Duet ("save notes about your preferences"). | Notes. Product-level tuning of check-ins. | Inherits account skills / not documented / not documented | Morning brief. Checks apps every few hours. Tasks tab: "only you can mark a task as completed". |
| **ChatGPT** | "Context window full" offers a new chat with a summary. API compaction. | Global per user. Per project. | Model; background "dreaming" curates. | Memory. Training is a separate opt-out. | User via chat, editor, upload; Codex Record & Replay | Memory page. "Sources" icon per answer. |
| **Claude.ai, Code, API, Tag** | Auto-summary. Code: auto-compact, then re-inject of CLAUDE.md, memory and skill bodies. | Account and per project. Code: per repo. Tag: per channel. | Model. Code writes typed notes. | Memory and skills. Tag: a weekly PR routine. | skill-creator by chat; Code `/verify` edits itself; Tag opens PRs, a human merges | "Saved 2 memories". Topic list to edit. |
| **Grok Build** (xAI) | Not checked. | Workspace and global notes. | Capture after every turn; `/dream` merges. | Memory consolidation. | Grok Skills: user, or "save what you learned" | Read-only `/memory` browser. |
| **OpenMausBot** | Engine compacts; own "fold" as backstop. Warm summary while idle. Bounded rebuild (24,000 bytes). | Thread notes; bot core notes and topics; global "About me"; team. | Bot tool; capture after 2 min quiet; nightly tidy; dream. | Memory upkeep (on), skill review (off by default). | `/learn`, review, Skill Burger / review edits in place / never automatic | Journal with Undo. Daily brief with typed "Needs you" (the Today page UI was removed on 2026-10-22). |
| **OpenBot** (CopilotKit) | Whole thread each run. Clears old tool results; `recall_earlier_results`. No shared summary. | Per person. A Bot-formed fact is recalled only by that Bot. | Person (reaches all Bots); Bot tool (`unreviewed`, that Bot only); app sources, by hand since 1.2.0. | Daily offline "Automatic Learning" over finished threads. | Proposals add / update / remove with evidence; human approves | Point of contact; task threads off by default since 1.1.2. "Needs you" card. |
| **Hermes Agent** | Compress at 50%: prune tool output, then a structured summary, updated in place. | Per profile: `MEMORY.md` 2,200 + `USER.md` 1,375 chars. FTS5 over sessions. | Model; background review every 10 user turns. | One review writes memory and skills. | `skill_manage` / `patch` / curator: stale 14 d, archive 30 d | `/journey` timeline. Optional write approval. |
| **OpenClaw** | Compaction at 85%, audited. Silent memory flush before it. | Per agent: `USER.md`, `MEMORY.md`, daily notes. | Model; flush; nightly dreaming. | Dreaming and Skill Workshop. | Review after 10 iterations / patch, "skill diet" / archive at 30 d unused | `DREAMS.md` diary. `auto` (default) or `propose` mode. |
| **Letta Code** | Recursive summary. Dreaming on compaction. | Per agent, a git repo of Markdown. | Agent; dreaming subagents in worktrees. | "Learning in token space". | `/skill` from a trajectory / – / no prune found | `/doctor` memory audit. |
| **Codex memories** | Not checked. | Per machine. Off by default. | Background only: per-session extract, then one global merge. | `MEMORY.md`, summary, `skills/`. | Merge agent updates `skills/` / same / unused memories leave the window | `/memories` per chat. |
| **mem0, Zep** | Not harnesses. | User / agent / run; graph per user. | Library call; ingest pipeline. | Memory only. | None | – |
| **hage today** | Manages no window. Reads compaction records. Seeds a child with summary plus tail. | No memory store. Inferred lines per session. Assistant record. Notes parked. | – | None. The Assistant record is not read. | Records skill uses only | Queue, Rail, Desk, Needs you, ⌘K search. |

**Main result.** No product trains a model for one user. "Learning" is text. Facts go to a
small, budgeted memory that loads at each start. Procedures go to skills that load on demand. A
large searchable history sits under both. Products differ in who may write and in the gate before
a write. The commercial bots let the model write memory without asking, and two of them give no
per-item view. The strongest open designs run a background review at a session boundary or at
night, check each lesson against a quote, and keep a journal with undo. Skills are the risky half:
LLM-written skills added +0.0 points in Ratchet, while curated skills added about 16 points. So
hage should let a nightly review **propose** facts, lessons and skill edits as drafts with
evidence, and let the human accept them in one queue. hage has the body of a bot (a runtime, a
clock, a gate, delegation, recall) but not its mind (a small memory, a learning loop, skill upkeep),
and it reaches only one machine (section 7). The redesign of section 9 puts all of this under one
coordinator bot. The person talks to the bot about tasks. The bot delegates to sessions that stay
folded away, keeps a task record that is its memory across windows, and asks the person only by a
stated policy. Section 9.8 follows one request through OpenBot and OpenMausBot from the person's
seat. The map #769 now tracks the work on the coordinator Bot.

## 1. Context across many windows

**Answer.** No product fits one long conversation into one window. Each keeps the whole
transcript in its own store and changes only what it sends to the model. OpenMausBot: "A fold
only changes what the engine session holds" (documented, MB `docs/verification/context-compaction.md`).
OpenBot: "Only what is SENT is cut; the stored thread stays whole" (read-in-source, OB
`agent-langgraph-ts/src/context-room.ts`). Claude.ai keeps the full history "even after
summarization" [A6]. Five methods do the cutting. Most products use three or more of them.

### 1.1 The five methods

| Method | What it does | Strongest examples | Cost and risk |
|---|---|---|---|
| 1. Summary of old turns (compaction) | Replace older turns with a summary. Keep a recent tail word for word. | Claude Code auto-compact [A11]. Claude API compaction: on demand, at a threshold, in the background [A9]. Hermes: a summary with Goal, Progress, Decisions, Next Steps, updated in place at each re-compression [H4]. OpenClaw "safeguard" mode audits the summary for pending asks and exact identifiers, and retries [OC3]. OpenMausBot fold: keep the last two exchanges, summarise the rest in under 500 words, 20 s timeout, else an excerpt (read-in-source, MB `server/compaction-summary.ts`). | One model call. The summary drops detail. A full rewrite can collapse (section 3.4). |
| 2. Clear old tool output only | Replace old tool results with a short note. Keep the words of the conversation. | Claude API context editing: clear the oldest tool results past 100,000 input tokens [A8]. OpenBot: same rule run locally for other providers, a note that names the `call_id`, and a `recall_earlier_results` tool; a retry ladder keeps 3, then 1, then 0 results (read-in-source, OB `agent-langgraph-ts/src/context-room.ts`). Deep Agents move a tool result over 20,000 tokens to a file [DA2]. | No model call. It needs a recall tool. |
| 3. Bounded rebuild from the store | Start a new engine session from a bounded replay. | OpenMausBot: rebuild after a rewind, an engine switch or a lost session, from at most 24,000 bytes, plus up to 20 one-line tool calls (read-in-source, MB `server/context-rebuild.ts`). OpenBot Claude SDK adapter: always keep the person's first and latest message, "the request a long task is being carried out under" (read-in-source, OB `agent-claude-sdk/src/replay.py`). | Breaks the prompt cache. Loses tool results. |
| 4. Split the work into new windows | A task or a sub-job gets its own conversation. Only a result comes back. | dots: "Each task has its own conversation" [O4]. OpenBot: a point-of-contact Bot sends work to task threads and subagents (read-in-source, OB `shared/orchestration.ts`); since 1.1.2 task threads are off by default (documented, OB `CHANGELOG.md`). OpenMausBot `start_thread` and `coordinate_bots` (read-in-source, MB `server/drivers/agents-catalog.ts`). Grok Bot: "A Bot with one job builds up memory for that job" [X5]. Claude Code subagents [A11]. | The parent must brief the child well. |
| 5. Carry state outside the window | Save what a summary would lose, and load it again after. | OpenClaw runs a silent "memory flush" turn before compaction [OC1]. MemGPT warns at about 70% of the window [L8]. The Claude API warns the model before it clears context [A8]. Claude Code re-injects CLAUDE.md, memory, skill descriptions and the plan after compaction; invoked skill bodies come back, capped at 5,000 tokens each and 25,000 in total [A11]. OpenMausBot lists the newest line from each other conversation of the last 48 h, at most 10 lines (read-in-source, MB `server/recent-work.ts`). | Needs a memory layer (section 2). |

### 1.2 Timing: summarise while the person is idle

OpenMausBot measured a slow first answer on a team trial. Each first answer slower than 35 s was
Claude Code compacting about 162,000 tokens at the start of the person's turn. Those answers took
35 to 58 s (documented, MB `docs/verification/context-compaction.md`). Their fix is the **warm
summary** (read-in-source, MB `server/warm-summary.ts`):

- After a turn ends with 100,000 or more tokens of context, schedule a summary in the idle gap,
  while the prompt cache is still warm. The default wait is 3 min; near the window limit, 10 s or
  1 s. If the person types first, the summary is dropped. Retry every 2 min; stop after 50 min
  (the cache life).
- The person's last two messages go to the new session word for word.

The only proof uses a fake engine. In the test fixture, the next reply took about 6.2 s without
the warm summary and about 0.3 s with it; the fake's 6 s compaction stands in for the real 35 to
58 s. There is no live-model measurement (documented, same file).

### 1.3 Cache discipline

- Hermes loads memory as a **frozen snapshot** at session start. A write during the session shows
  only in the next session, to keep the prompt-cache prefix (documented [H1]).
- OpenMausBot splits the system prompt into a stable half and a volatile half (memory, recent
  work, trigger-matched skill bodies), so a change to the volatile half does not relaunch the
  engine. The skill index is in the stable half. Recall goes into the user message (read-in-source,
  MB `server/system-prompt.ts`, `server/recall.ts`). On Claude Code the volatile half goes in the
  user message as a `<system-reminder>`, only when it changed, and in full again after a compaction
  (read-in-source, MB `server/drivers/prompt-split.ts`).
- OpenBot does not use provider-side compaction: the summary block "would have to be carried in
  the stored thread, which does not keep it, so every step would summarise again"
  (read-in-source, OB `agent-langgraph-ts/src/context-room.ts`).

### 1.4 What the commercial bots say

Grok Bot, dots and Duet each keep one main thread. None documents how it compacts that thread
(documented gaps [X4][O4][A2]). They describe methods 4 and 5 instead. A Grok Bot holds a role
"without replaying every prior message" [X4]. A past chat that a dot finds is "task context, not
memory" [O4]. Duet searches past Duet chats and Claude chats outside projects [A2].

### 1.5 hage today

hage manages no agent's window. Each agent compacts itself. hage reads no token usage and shows
no fill level. It sees each compaction record (claude `compact_boundary`, omp `compaction`).
Toad views replay from the latest compaction. A seeded child gets the latest compaction summary
plus the turns after it, with a 20,000-token budget in prompt mode (`app/README.md` "Lineage";
`docs/research/pi-fork-compaction.md`). So hage has method 4 (forks, seeded children) and a part of
method 5 (the handoff). It has no layer that carries task knowledge across a compaction or into a
new session.

## 2. Memory: scopes and writers

**Answer.** Both, and a third scope between them. Every product has a large searchable
**history** and a small **notes** layer that loads at each start. The notes layer has scopes. The
main scope is the **role**: the bot, the project, the channel or the repo. A thin **person** layer
(name, time zone, preferences) crosses all roles. A **conversation** scope exists in a few
products only.

### 2.1 Two tiers, with budgets

| Product | Always loaded | Budget | Searched on demand |
|---|---|---|---|
| Hermes | `MEMORY.md` (agent notes), `USER.md` (user profile) | 2,200 and 1,375 chars; an over-limit write fails and lists the current entries | All sessions in SQLite FTS5; raw messages, no model [H1] |
| Claude Code | First part of `MEMORY.md` per repo | 200 lines or 25 KB; topic files load on demand | Transcripts [A10] |
| OpenMausBot | Bot `MEMORY.md`; topic index; global About me | 200 lines or 24,000 bytes; 40 topics or 2,000 chars of index; overflow moves the oldest dated lines to an archive | `session_search` over chats, notes, logs (read-in-source, MB `server/workspace.ts`) |
| OpenClaw | `USER.md`, `MEMORY.md`, today's and yesterday's daily note | Not stated | Hybrid vector and keyword `memory_search` [OC1] |
| Codex | `memory_summary.md` | Not stated | `MEMORY.md`, rollout summaries [CX1][CX2] |
| Grok Bot, dots | "Notes", "not a complete transcript" | Not documented | Past chats [X4][O4] |

### 2.2 Scopes

| Scope | What it holds | Examples |
|---|---|---|
| Conversation | Notes for one thread | OpenMausBot per-conversation notes, 100 lines or 12 KB (read-in-source, MB `server/thread-notes.ts`). hage's handoff file. |
| Role: bot, agent, project, channel, repo | What this role knows and does | Grok Bot per Bot [X5]. Claude.ai and ChatGPT per project [A5][O6]. Claude Code per repo [A10]. Claude Tag per channel [A13]. Hermes per profile [H1]. Letta per agent [L1]. |
| Person (global) | Facts about the person that every role needs | OpenMausBot About me. OpenBot facts the person writes, "shared with all your Bots" (documented, OB `docs/how-openbot-works.md`). ChatGPT saved memories [O6]. |
| Team | Shared facts, behind a gate | Grok Bot team memory; a Team Bot "doesn't save personal facts about you for the team" [X7]. Claude Tag workspace notes [A13]. |
| Machine | Everything on one computer | Codex `~/.codex/memories` [CX1]. |

Two design rules state the split well. Grok Bot: "Tools and Skills live at the account level."
"Memory and Routines belong to the Bot because they reflect what that particular role knows and
does over time" [X2]. OpenBot: "Facts you add are shared with all your Bots. Facts a Bot picks up
while working stay with that Bot" (documented, OB `docs/how-openbot-works.md`).

### 2.3 Who writes, and when

| Writer and moment | Examples | Note |
|---|---|---|
| The model, during the turn | All harnesses. Grok Bot: "A Bot decides on its own when something is worth keeping. It doesn't ask first" [X4]. | Adds latency. A weak model can say "saved" without the tool call [H1]. |
| Capture after a quiet gap | OpenMausBot capture after 2 min quiet or 6 turns (read-in-source, MB `server/memory-upkeep.ts`). Grok Build capture after every turn [X10]. Codex waits until a chat is idle [CX1]. | No latency for the person. |
| Before compaction | OpenClaw flush [OC1]. MemGPT pressure warning [L8]. Claude API warning [A8]. | Saves what the summary loses. |
| Periodic background review | Hermes every 10 user turns (read-in-source, `hermes_cli/config_defaults.py` `nudge_interval: 10` [H5]). OpenClaw every 10 model iterations [OC6]. Letta every N steps [L2]. | A fork of the same conversation, warm cache. |
| Nightly or idle consolidation across sessions | ChatGPT "dreaming" [O7]. OpenClaw dreaming at 03:00 [OC2]. OpenMausBot dream. Codex Phase 2 [CX2]. | Finds what "only shows across" chats. |
| The person | `/remember`; memory pages; OpenBot "Remember a fact"; import from other assistants [X4][A5]. | Always trusted. |
| Sync from apps | OpenBot memory sources: imported facts wait for review (read-in-source, OB `api/openapi/memory.yaml`). Until 1.2.0 each connected app was a source, and its pages flooded the review queue; 1.2.0 deleted the unreviewed imports and made sources manual (documented, OB `CHANGELOG.md`). Duet keeps what it learned from an app after you disconnect it [A4]. | Needs a review state. |

### 2.4 Guards on memory writes

- **Quote check.** OpenMausBot keeps a preference or fact about the person only when the person's
  own words state it. Code checks the quote against the chat. A question or a "suppose" is never a
  fact. A candidate with a numeric confidence below 0.6 is dropped; a candidate with no confidence
  value is kept. At most 8 candidates go through each pass (read-in-source, MB
  `server/memory-capture.ts` `statedInConversation()`, `MIN_CONFIDENCE`, `MAX_CANDIDATES`).
- **Review state.** OpenBot marks a Bot-formed fact `unreviewed`: "no Bot recalls it until the
  person accepts it". Only the Bot that formed it recalls it (read-in-source, OB
  `api/openapi/memory.yaml`).
- **Budget as a forcing function.** Hermes fails an over-limit write and lists the current
  entries, so the model must merge (documented [H1]).
- **Dated entries, no silent overwrite.** OpenMausBot writes one dated line with its source. A
  changed fact is struck through and marked "superseded". A line with `until` stops loading after
  that date (documented, MB `docs/memory.md`). Zep marks an old fact invalid and keeps it [Z1].
- **Journal outside the agent's reach.** OpenMausBot logs every change with Undo, "outside the
  bot's workspace on purpose: ... a record the bot could edit would not be a record" (documented,
  MB `docs/memory.md`). Its `forget` also blocks re-learning (read-in-source, MB
  `server/memory-forget.ts`).
- **Facts, not orders.** OpenMausBot writes facts "never as an instruction to yourself", and never
  records claims from other bots, webhooks or files (read-in-source, MB `server/workspace.ts`).
  OpenBot injects memory as "quoted records under a line that says they are data, not
  instructions" (documented, OB `docs/coworkers.md`). Hermes scans entries for prompt injection
  and invisible Unicode [H1].
- **The weak end.** Grok Bot has "no memory screen for a personal Bot" [X4]. With dots, "You
  currently cannot view, delete, or directly modify individual dot memories" [O3]. Claude.ai and
  ChatGPT have list pages [A5][O6].

### 2.5 Retrieval

- Keyword search is enough to start. OpenMausBot and Hermes use SQLite FTS5 and no embeddings
  (read-in-source, MB `server/recall.ts`; documented [H1]). OpenClaw adds vectors [OC1]. OpenBot
  uses embeddings and falls back to keywords (documented, OB `README.md`).
- OpenMausBot recalls before each turn: up to 4 notes and 4 passages from other chats, at most
  6,000 chars, in a fence that says a command inside is not an instruction (read-in-source, MB
  `server/recall.ts`).
- Claude.ai shows chat search "as a tool call in the conversation" [A5]. ChatGPT shows a "Sources"
  icon with the memories an answer used [O5]. Both make recall visible.

## 3. Learning, and how it relates to memory and skills

**Answer.** Yes, every product learns, but not by model training. Learning is text that the bot
or a background job writes, and the person can read most of it. Letta says it outright: "learning
in token space" [L9]. OpenBot: "Learning does not change the model itself" [CK1].

### 3.1 Four routes, and what is not per user

| Route | Store | Examples |
|---|---|---|
| Facts go to memory | Notes, profile | All products. |
| Procedures go to skills | `SKILL.md` folders | Hermes, OpenClaw, OpenMausBot, OpenBot, Codex, Claude Tag. |
| Instruction edits | System prompt, persona file | OpenMausBot `propose_profile` for `SOUL.md`. Letta system-prompt learning [L9]. LangMem "procedural memory" is prompt optimisation (read-in-source [LM2]). |
| Harness changes | Tool code | Letta "mods" [L9]. |
| Not per user | Model weights, product tuning | ChatGPT "Improve the model for everyone" is a separate setting [O6]. Anthropic tunes Duet's check-in judgment from tester feedback [A1]. OpenAI: "We don't train directly on proactive background research or its notes" [O3]. |

### 3.2 The relationship, stated

Learning is the process. Memory and skills are its two stores.

```
finished sessions --> review --> drafts (with evidence) --> gate --> memory: small, always loaded
                                                                 --> skills: large, on demand
                                                                 --> repo docs, AGENTS.md
                         every write: journal + undo; every item: budget + decay
```

- **One review routes each lesson.** Hermes, OpenClaw and Codex run one background job that writes
  both stores (documented [H1][OC6][CX2]). OpenClaw's rule: procedures are skills, facts about the
  user go to memory, codebase knowledge goes to that repo's docs or `AGENTS.md` [OC6]. Codex: keep
  required rules in `AGENTS.md` and treat memories as "a recall layer" [CX1].
- **The products say it in one line.** OpenMausBot: "Memory says who the person is; skills say how
  to do this kind of work for them" (read-in-source, MB `server/skill-review.ts`). OpenBot pairs
  them under "Learns": "What does it know about me?" and "What does it know how to do?"
  (documented, OB `docs/how-openbot-works.md`). Claude Tag: API usage and runbooks go to the
  skills repo; a channel's preferred format and one-off decisions go to channel memory [A14].
- **The difference is load policy and evidence bar.** Memory is small and always loaded; a fact
  needs a quote. A skill is large and loads on demand; a procedure needs a test (section 4.3).
- **Both need the same four controls**: a gate before a write, a budget, a journal with undo, and
  forgetting.
- **The loop has stages.** A survey of 124 papers names eight: evidence, proposal, verification and
  admission, storage, retrieval, maintenance, distillation, governance (documented [R7]). Products
  are strong at proposal and storage, and weak at verification and maintenance. The exceptions are
  OpenMausBot's quote checks, skill-creator's runs with and without the skill [AS2], the Hermes
  curator [H3] and OpenBot's evidence links (read-in-source, OB `shared/learning.ts`).

### 3.3 Background consolidation ("dreaming") is now common

- **ChatGPT**: "a method for ChatGPT to automatically curate memories in the background by
  referencing chat history" (documented [O7]). **Grok Build**: capture after every turn, then
  `/dream` merges notes into topic files (documented [X10]).
- **OpenClaw**: nightly. Light and REM phases stage and theme signals and write nothing. The deep
  phase ranks candidates against score gates, then a tool-free call picks additions, merges and
  supersessions. Only interactive sessions feed it. A pre-image is saved before each rewrite
  (documented [OC2]).
- **OpenMausBot dream**: one call reads up to 20 recent chats. It may return 6 learned facts, 5
  updates to outdated notes and 3 "ideas" (an automation or a skill the person would want). Each
  learned fact needs at least two chats and one exact quote from the person in each. Every number,
  path and URL in it must appear in those quotes. Ideas go into the daily brief, not into memory
  (read-in-source, MB `server/memory-dream.ts`, `server/memory-fact-checks.ts`).
- **Codex** extracts per session, then merges under one lock (appendix A.9). **Letta** dreams in
  git worktrees, so the main agent is not blocked [L1].
- **Anthropic** names four layers: transcripts, memory notes, memory representations such as
  wikis, and injected context. Dreaming lets the model "organize its memory, correct mistakes, and
  maintain representations". Compaction is not memory (documented [AM1]).

### 3.4 Failure modes that sources measured or named

- **Context collapse.** In ACE, one full rewrite shrank a context from 18,282 tokens to 122, and
  accuracy fell from 66.7 to 57.1 (percent of tasks solved on the paper's benchmark). ACE writes
  small deltas instead, and counts each bullet as helpful or harmful (documented [R4]).
- **Memory rot.** Memories "become generic and lossy after repeated refinements" (documented [L7]).
- **Fixed rules on what to record.** A forced "record only failures" rule cut the gain that memory
  gave the stronger models: by 0.234 for Opus 5 and 0.150 for Opus 4.7, against 0.020 for Sonnet
  4.6, on the post's own score scale. Advice: "tell Claude what memory is for, but not how to use
  it" (documented [AM1]).
- **A claimed save that did not happen.** Weak tool callers can confirm a save "without the tool
  call" (documented [H1]).
- **Stale facts.** "Memories can go out of date" (documented [X5]).
- **No boundary, no learning.** Hermes tells users to run `/new` at natural boundaries. One chat
  can be one session for weeks, and then the review loop never fires (documented [H1]).

## 4. Skill lifecycle: add, enhance, remove

**Answer.** Yes in the open frameworks, weakly in the commercial bots. Adding is common.
Enhancing is common. Removing is rare and weakly documented. The model may draft; the strongest
designs put a human or a measured test before a skill goes live.

### 4.1 Who does each step

| Product | Add | Enhance | Remove | Gate |
|---|---|---|---|---|
| Grok Bot | User in chat; "Teach a task" demo, "The learned skill is a draft" [X6] | User | Not documented | User. Team: owner or Manager approves [X7]. |
| ChatGPT, dots | User via skill-creator [O10] | User | User | User only. |
| Duet | Inherits account skills [A2] | Not documented | Not documented | – |
| Claude Code | User; `/verify` "writes what worked" [A12] | `/verify` edits "only when it steered a run wrong" | User | None for that self-edit. |
| Claude Tag | Claude opens a PR when asked, or by routine [A14] | PR | PR | A human merges. "Claude won't open skill PRs unprompted." |
| OpenMausBot | Import arrives off; bot `skill_manage create`, `/learn`, Skill Burger; review `create` | Review edits in place, at most 3 changes; bot edits a named skill only when asked | Person, or an explicit bot call. Review: "Never delete or rename a skill." | One chat line with Details and Undo per change (read-in-source, MB `server/skill-review.ts`, `server/skills.ts`). |
| OpenBot | Person; Bot `save_skill` on a card; a Learning proposal | Learning `update`; a replace by slug keeps no old version | Learning `remove`; the person deletes (`deleteSkill`) | Human approves. The personal edition auto-approves by default, every 15 min and about 10 s after the first start, and audits each approval as the deployment, not the person (documented, OB `docs/automatic-learning.md`, `CHANGELOG.md` 0.3.4). |
| Hermes | Agent `skill_manage`; background review; `/learn` [H2] | `patch` preferred | Agent delete; curator: stale 14 d, archive 30 d [H3] | Optional write approval with a diff; lock; content scan; ledger; rollback. |
| OpenClaw | In a turn; review after 10 iterations; `/learn` [OC6] | Patch; daily "skill diet" for one skill over 12 KB | Archive after 30 d unused | `auto` (default) or `propose` drafts; undo per review; a critical scan finding refuses the write. |
| Letta Code | `/skill` from a trajectory, with skill-creator [L5] | – | – | None documented. |
| Codex | Phase 2 merge agent writes `skills/` [CX2] | Same | Memories outside `max_unused_days` leave the window | Git diff against the last baseline; no network; local write only. |
| skill-creator | Human or agent [AS2] | Rewrite after a with/without eval, the old version as baseline | The spec has no version or retire field [AS1] | A human reviews the eval results. |

### 4.2 Guards, by step

| Step | Triggers seen | Guards seen |
|---|---|---|
| Add | After hard multi-step work; a background review; `/learn`; a demo | Content scan; size limit (OpenClaw 40,000 bytes by default); linter; write approval or drafts; with/without eval. |
| Enhance | A skill that misled the agent; a review; LLM merge | Targeted patch, not a rewrite; versions; undo; lock; a rule-by-rule check after any shrink (OpenClaw diet). |
| Remove | 30 days unused (Hermes, OpenClaw); usage rank (Codex); measured contribution (Ratchet) | Archive, not delete; pin; skip skills that a cron job uses; purge only by an explicit command; ledger. |

### 4.3 What the evidence says

- **SkillsBench** (v4, 2026-06-14). It runs 87 tasks in 8 domains with deterministic checks, on 18
  model and harness setups, with and without skills. Curated skills raised the average pass rate
  from 33.9% to 50.5%, which is +16.6 points. Focused skills with at most three modules beat large
  bundles (documented [R5]). The first version (v1, 2026-02-13, 86 tasks, 7 setups) also says:
  "Self-generated Skills provide no benefit on average." The current abstract no longer states
  that result (documented [R5v1]).
- **Ratchet** (v3, 2026-08-07). LLM-written skills were worth +0.0 points of pass rate against a
  no-skill control. Human-written skills were worth +16.2 points. Without maintenance, a library
  "enters library drift, growing until injecting a skill scores worse than injecting nothing".
  Ratchet evicts each skill by its measured contribution and caps the library width. A judge that
  scores failures as passes too often (at or above a rate that the paper derives) "retires
  nothing, at any sample size" (documented [R6]).
- **Letta Skill Learning** (vendor-reported). A skill written from a trajectory raised the
  Terminal-Bench 2.0 pass rate by 9 points, which is 21.1% of the baseline rate. With verifier
  feedback the relative gain was 36.8% (documented [L5]). The gain came with a check signal.
- **Voyager** stores skills as executable code that it checks by "self-verification" in Minecraft
  (documented [R1]).
- **Conclusion.** A self-written skill helps only when a real check stands behind it: a test, an
  eval with and without the skill, or a human. Without one, it adds nothing on average, and the
  library drifts. Removal needs a measured signal, because a lenient judge never removes anything.

## 5. Lessons for hage

The ideas are ranked by value for one person who runs many coding-agent sessions, and by fit with
decided hage rules. Each names its prior art, where it plugs into hage, and the hage rules it
meets. Three are new interaction models (marked). A command marked *(proposed)* does not exist yet.

### 5.1 Ranked ideas

**1. Lesson drafts: a nightly review proposes, the human accepts (new interaction model).**

- *Idea.* A schedule starts a review session at night. Phase 1 reads each session that finished a
  turn that day, in parallel. It extracts candidate facts, lessons, skill patches and rule
  suggestions, each with exact quotes and links to its source turns. Phase 2 runs under one lock.
  It drops duplicates of what the human already accepted, and routes each candidate: a fact about
  the owner, a lesson for a task, a repo fact for that repo's `AGENTS.md`, a skill patch, an
  archive proposal for an unused skill. The output is **drafts**, not writes. Each draft shows the
  text or diff, the evidence and the route, with Accept, Edit or Reject. An Accept writes and makes
  an undo row. A draft that nobody answers expires.
- *Prior art.* Codex Phase 1 and Phase 2 [CX2]. OpenBot proposals with evidence and human review.
  OpenMausBot's dream with quote checks. OpenClaw `propose` mode and `/learn drafts` [OC6]. The
  Claude Tag Friday routine: "review what you got wrong ... and open one PR" [A14]. Hermes write
  approval [H1].
- *Plugs into.* Schedules (#644): ADR 0010 lets hage act on a clock with no human, and a session
  that a schedule spawned can never create schedules. The Assistant's Queue and Desk show the
  drafts, as a tier after Results to review. The parked notes store (#163) keeps accepted facts and
  lessons. Skill uses (#443), the Assistant record and `search.db` give the evidence.
- *Hage rules.* #163 says hage stores "never its own inferences: a stored inference goes stale and
  then reads as fact". A draft is an inference. So keep it only as a Queue item, labelled
  inferred, as a loose end is, with an expiry. Store only what the human accepts, as the human's
  text, with its quote and source turn. The quote and the turn are immutable input, so the evidence
  is a cached derivation that the glossary allows. Skill files and `AGENTS.md` are human-owned and
  outside hage. hage must not write them itself; an Accept puts the patch on a branch of the
  skill's own repo for the human to merge, as Claude Tag does. The review sends session text to a
  model, so concern 14 applies: a switch, a bounded window, off by default.

**2. The day frame: a morning brief and an evening digest (new interaction model).**

- *Idea.* One card per day, built with no model from the store. It shows what finished (Results
  to review, turn end lines), what needs you (asks, then loose ends by tier), what was learned
  (drafts from idea 1), and per task the newest notes. Each "needs you" row has a kind and one
  next action: answer, resume, sign in again, review. It shows at the first open of the day and
  after a long time away. The evening digest is the same card for "since this morning".
- *Prior art.* The Duet morning brief and check-ins: "You can tell it what you want to hear about
  and how often" [A1][A3]. The OpenMausBot daily brief, "rendered with no AI", shown on the first
  open of the day and after 3 h away, with typed "Needs you" kinds and one next action each. The
  `shared/today.ts` read model feeds the brief; the Today page UI was removed on 2026-10-22
  (read-in-source, MB `server/host/brief.ts`, `shared/today.ts`, commit `b7fe18b04`). The OpenBot task
  `next` field, "Read the draft and send it." (read-in-source, OB `api/openapi/conversations.yaml`).
  The dots Activity View [O2]. ChatGPT moved Pulse, its overnight feed, into scheduled tasks [O5].
- *Plugs into.* #254 lists "A digest over many sessions ('what happened while I was away')" as not
  yet specified; this specifies it. The Trail's Next rules already pick one next action per
  session. The Desk and the notifications carry it.
- *Hage rules.* "hage never decides that a task is done" (ADR 0013). The brief reports evidence
  ("agent reports the tests pass", "branch merged") and never says "done". Activity lines keep their inferred mark.
  The brief is a view over the Queue, not a new kind of ask. OpenMausBot's `DESIGN.md` forbids
  "'needs you' summaries above the sidebar list"; hage already chose one ranked Queue.

**3. Pinned notes: small, accepted, loaded at each start.**

- *Idea.* Accepted facts and lessons live as notes per task and global, with the #163 authors
  (`human`, `agent:<session>`, `hage`). A memory extension puts a short pinned set into standing
  text at each start and resume. A seeded child gets its task's notes in the handoff. Over the
  budget, hage refuses a new pin and lists the current pins, so the human merges them. All notes
  stay searchable.
- *Prior art.* The Hermes frozen snapshot with character limits and an overflow error [H1]. Claude
  Code's 200-line `MEMORY.md` load [A10]. OpenMausBot's dated lines with source, strike-through
  and `until`. OpenBot's "data, not instructions" fence. Always-present text beats a skill: in
  Vercel's eval on Next.js 16 tasks, a skill passed 53% of tasks and was not invoked in 56% of runs,
  while an 8 KB `AGENTS.md` index passed 100% (`docs/research/teaching-a-cli-to-agents.md`).
- *Plugs into.* Standing text (at most 500 chars per extension, 4,096 joined, on all five agents'
  routes; concern 28). The `handoff` seed. The #163 store. `hage search` for the rest.
- *Hage rules.* 500 chars is small: pin a pointer and the top lines. "No agent keeps a note that a
  human or a second agent owns" (`docs/research/agent-notes.md`): do not copy claude auto memory or
  omp memory into notes; link them. A note is a person's or a named agent's words, never a hage
  inference.

**4. Skill outcomes, and a janitor that proposes.**

- *Idea.* Join each skill use to its turn's outcome: the loose-end kind, an error, a Result to
  review, the human's edit of a prepared reply, a rerun of the same request. Show per skill across
  all sessions: uses, last use, and the share of turns that ended in an error or a correction. The
  janitor proposes "stale" at 14 days unused and "archive" at 30, as drafts for idea 1. Pinned
  skills and skills that a schedule uses are skipped. A skill patch gets a with/without check
  before Accept.
- *Prior art.* The Hermes curator [H3]. The OpenClaw 30-day archive [OC6]. Codex ranks memories by
  `usage_count` [CX2]. Ratchet evicts by measured contribution [R6]. skill-creator runs the old
  version as the baseline [AS2]. ACE counts helpful and harmful per bullet [R4].
- *Plugs into.* `session.skills` (#443), a global `hage skills` view, the Assistant record, and the
  habit of a before and after accuracy check (`just ask-accuracy`).
- *Hage rules.* hage "shows skill uses; it does not start skills". The janitor only proposes. A use
  count is not quality: show the outcome join as a signal, not a score. Concern 26 (skills for
  every harness) applies to any patch.

**5. A point-of-contact session that hands work to task sessions (new interaction model).**

*Update 2026-11-28.* Section 9 grows this idea into the main design: a coordinator bot that owns
each task, with a task record, assignments, evidence and a clarification policy. The text below is
the first form of the idea.

- *Idea.* The human talks to one session: `hage-assistant`, or a task's Assistant session. It
  turns a request into task sessions. Each is a seeded child with a typed brief (the task, the
  bounds, what a good answer looks like) and the task's pinned notes. A child reports back by agent
  message. The parent lists its children with each child's own last report, attributed, and one
  line of next action for the human. "Also do X" makes a new child, not a follow-up.
- *Prior art.* OpenBot `delegate` and task threads with `status` and `next`; a "steer echo" quotes
  what the person typed into a child under its card in the parent; each prompt rule names the
  measured failure it fixes (read-in-source, OB `shared/orchestration.ts`). OpenMausBot's Chief of
  Staff, and `coordinate_bots` with `done_when`. dots per-task conversations [O4]. The Grok Bot
  primary Bot "coordinates your other Bots" [X5].
- *Plugs into.* Assistant sessions, which "can do what any session can". `hage new --parent`
  seeded children. Agent messages with `--reply-wanted`. Lineage on the fleet page.
- *Hage rules.* A spawn needs the Drive level, which starts off: the human turns it on, or confirms
  each spawn. Asks stay the human's (ADR 0006). OpenMausBot sends a child's question to the
  requesting bot, but only at Full access and never for sign-in, payment or secrets (section 8.1);
  hage must not. A child's `ready_for_review` is the agent's claim: show it
  attributed, never as completion.

**6. Carry task knowledge over a compaction.** After a compaction, give the session its task's
pinned notes again through the agent's own route. Where the agent has a pre-compaction hook, ask it
first to save notable findings as notes. Keep the agent's own compaction summary as a per-session
snapshot. *Prior art:* the OpenClaw flush [OC1], the MemGPT warning [L8], Claude Code's re-inject
[A11], and the owner's own claude hook that prints a handoff again after a compaction. *Plugs
into:* compaction records, `hage hook install`, the `handoff` seed. *Hage rules:* one writer at a
time (ADR 0002), so never prompt a session that a terminal drives. A flush costs a model call.
Routes differ per agent (concern 1). A summary of an immutable prefix is an allowed cached
derivation.

**7. Cross-session recall for agents.** Give an agent the newest end line of each sibling session
of its task in the last 48 h, and a time-scoped search (a `--since` filter on `hage search`,
*(proposed)*). Recalled text goes in as quoted data. *Prior art:* the OpenMausBot recent-work brief
and `session_search` with `since`; Hermes `session_search` returns raw messages [H1]; a dot treats
a found chat as task context, not memory [O4]. *Plugs into:* `search.db`, `hage read` (16 KiB for
an agent), Trail end lines. *Hage rules:* Activity lines keep their inferred mark; the default
scope is the task's own sessions.

**8. Rules learned from the Assistant record.** Read the record for repeated edits of prepared
replies and repeated dismissals of one kind. Propose a promotion rule, a never-act rule or a
reply-style note, as a draft for idea 1. The base rate is known: Haiku drafts were 25% sent as is,
42% edited and 33% thrown away (#415). *Prior art:* EAIA updates its preferences after each accept,
edit or ignore (`docs/research/assistant-prior-art.md` §3.2); Grok Bot team lessons go to an
approval queue [X7]. *Plugs into:* `ext.assistant.record`; the #254 item "How the Assistant learns
from what the human ignores or dismisses". *Hage rules:* only the human writes or turns on an
acting rule (ADR 0006, concern 24), so a proposal is text that the human adopts. Measure drafts
before and after.

**9. Warm compaction for idle driven sessions (low rank).** Compact a large driven session in the
idle gap after a turn (section 1.2). *Plugs into:* claude `/compact` on a fork, codex
`thread/compact/start`. *Hage rules:* hage reads no token usage today, and a compaction is a turn
that hage would start with no human. The only proof uses a fake engine. Park it until a live
measurement exists.

### 5.2 What the evidence says does not work

- **Unguarded self-written skills.** +0.0 points in Ratchet, and no benefit on average in
  SkillsBench v1 (section 4.3). Letta's gain came with a verifier. Rule for hage: no skill write
  without a test or a human.
- **A lenient judge for removal.** It retires nothing (Ratchet). Use usage and outcome signals.
- **Full rewrites of memory.** Context collapse in ACE. Use small patches and a rule-by-rule check
  after any shrink.
- **Fixed rules on what to record.** They cut the gain for stronger models (Anthropic). State the
  purpose of memory instead.
- **A prompt that pushes the reviewer to write.** OpenMausBot's review prompt says "Be ACTIVE: most
  conversations with real work in them produce at least one skill change". With the evidence
  above, a higher write rate is a risk, not a gain (inferred).
- **Memory with no view.** Grok Bot and dots give no per-item view [X4][O3]. hage's rule that the
  human sees every agent message points the other way: show every memory item and its source.
- **One endless session.** The review loop needs boundaries (Hermes). hage sessions run for up to
  15 days, so hage should review at turn ends and idle gaps, not only at session ends.
- **Unproven: auto-accept for one person.** The OpenBot personal edition approves learned skills
  automatically by default. No source measures whether this is safe.

## 6. The task-management skill

### 6.1 What it does now

The owner's `task-management` skill (personal, not in this repo) keeps a **tree folder**,
`./.task-management/`, in the directory where a session starts. `current` names the task that this
directory works on. `task-map.md` lists every task, nested, each with a `description` (routing
text), an optional `goal` and a one-line `status` that the agent overwrites. `lessons.md` holds
dated granularity lessons. Each task has a details file with timestamped `## Updates` and
`## Resources`. The agent does five steps per request: Map, Create (only for work with its own
result, and only after it asks the owner), Mark, Record (notable things only), and Report (end the
reply with `Task: <slug path> — updated | no change: <reason> | created`).

A hook runs for claude and codex. At session start it prints the current task and the whole
`task-map.md`. At each prompt it prints the current task. At Stop it blocks a reply once if the
reply has no `Task:` line. One live tree held 1 workstream and 11 child tasks after about one day:
a 36-line map, 285 lines of details, no `lessons.md` yet (part report E).

### 6.2 Weak points as memory and learning

| Weak point | Effect | Prior-art fix |
|---|---|---|
| The hook never injects `lessons.md`. Only the model reads it, if it obeys step 1. | Lessons are often not loaded. | Pinned, always-loaded layer (Hermes, Claude Code). |
| The whole `task-map.md` loads at each start. No search, no ranking. | Cost grows with each task: 12 tasks in one day. | Load an index slice; search the rest (OpenMausBot topic index). |
| No archive, no cap. Details files only grow. | The map rots. | Budget plus archive (OpenMausBot `makeRoom()`; Hermes curator). |
| `status` is a snapshot that only the agent updates. Nothing checks it against git, PRs or hage. | A stale status reads as fact. | Dated, attributed entries; `until` (OpenMausBot); derive at read time. |
| `lessons.md` holds only granularity lessons, with no expiry or review. | Process lessons and tool gotchas have no home. | Route each lesson by kind (OpenClaw rule). |
| One `current` file per directory. | Two sessions in one directory overwrite each other. | A per-session scope (hage already places each session in one task). |
| No session id in any entry. | No link from an update to the turn that made it. | Provenance per entry (OpenMausBot source line; Hermes ledger). |
| One start directory. A removed worktree takes its tree with it. | Lost history; no view across repos. | A store that the daemon owns (hage). |
| claude and codex only. | omp, pi and agy get no reminder. | Standing text on all five routes (hage). |
| The Stop check matches a regex. "no change: <reason>" passes with no record. Each block costs one more model call. | Shallow enforcement; extra cost. | Check the files, not the prose; review at night instead (idea 1). |

### 6.3 Where it clashes with hage's task model

- **A task is not a working directory** in hage (one measured session reported six cwds). The tree
  lives in one directory (GLOSSARY.md "Task").
- **hage never decides that a task is done**, and hage stores no claim about mutable state ("Cached
  derivation"). The skill's `status` line is such a claim, written by an agent. The glossary allows
  a task status only as "prose, not an enum" ("Status"). A dated, attributed status note is closer
  to that rule than an overwritten field.
- **The app infers no goals** (ADR 0008). The skill's `goal` is fine only while the human writes it.
- **hage tasks are flat**: no parent. The skill's tasks are a tree.
- **The `Task:` line is the agent's last words.** hage quotes the last words and reads the final
  8,000 chars for loose ends. The Stop block adds a continuation that hage then reads as a second
  turn end (inferred, not measured; #524 path).
- **Overlap.** Both group work under a human-approved unit with a description. Both keep resources:
  hage artifacts against `## Resources`. Neither reads the other.

### 6.4 Track (a): changes to the skill alone

1. **Inject the lessons.** The session hook prints `lessons.md` (capped, newest first) beside the
   current task.
2. **Load a slice, not the map.** The session hook prints the current task, its parent and its
   siblings, one line each, and a count of the rest. The model reads the full map only to route a
   new request.
3. **Key `current` per session.** Write `current.<session id>` from the hook event's session id, or
   from `HAGE_SESSION_ID` when hage drives the session. Keep `current` as the default for a new one.
4. **Stamp each entry** with the session id and the agent.
5. **Date the status.** Write `status: <date> <text>`, so that an old status reads as old. Better:
   let `status` point to the newest update entry.
6. **Widen the lessons.** Give each lesson a kind (`granularity`, `process`, `tool`) and a source
   (date, session). A procedure lesson becomes a proposed edit to a skill; a repo fact becomes a
   proposed line in that repo's `AGENTS.md`. The owner applies both.
7. **Archive.** Move a task whose last update is older than 30 days to `archive.md`, and keep one
   line for it in the map.
8. **Check files, not prose.** At Stop, compare the tree's modification times with the turn start.
   Drop the `Task:` line and the block. If the turn changed the work but wrote nothing, print a
   note on the next prompt instead. This saves a model call and keeps hage's quote clean.
9. **Review weekly.** Add a `review` step that a schedule can fire. It reads the week's updates and
   proposes lessons to add, merge or expire. The owner accepts each one.

### 6.5 Track (b): a hage-native version

hage owns the task, the notes and the lessons. The skill becomes a thin client of the `hage` CLI
and keeps only the routing judgment (task or step, which task). `hage note` comes from the #163
design; it and `--notes` are *(proposed)*.

| Skill element | hage-native home | Rule check |
|---|---|---|
| Tree folder per directory | The daemon store; one task across repos and worktrees | Fits "a task is not a working directory". |
| `current` | The session's own task placement (`hage whoami`) | No race: each session has one task. |
| Workstream (top-level task) | A hage task | Fits. |
| Child task | A child hage task, or a session with a Description | hage tasks have no parent: an open question for the owner. |
| Create, after asking | The agent asks with its question tool (an Ask); on yes it makes the task at the Organise level | Fits: the human decides; Organise allows "make a task". |
| `description` | `hage task set --description` | Human words, stored verbatim. |
| `goal` | A human-written note of kind `goal` | Fits while a human writes it; the app infers none. |
| `status` | Not stored. Derived at read time from the task's sessions: Trail, Next, Session asks, branch, PR | Fits "hage never decides that a task is done". An agent may add a dated `status` note, attributed. |
| Updates | `hage note add --task <key> --kind decision\|finding\|blocker\|todo` | #163 authors: `agent:<session>`, with time and turn. |
| Resources | Artifacts that the extractor finds; the human keeps them | Only the human sets "kept". |
| `lessons.md` | Lesson notes, task or global, from the human or accepted from a draft (idea 1) | Stored only on accept. |
| Session-start print | Standing text from a task-memory extension: task key, description, top pinned lessons, a pointer to `hage task show --notes` | 500 chars per extension. |
| Report line and Stop block | Dropped. hage reads every turn already; notes carry the session id. | Removes the quote and loose-end side effects. |
| claude and codex only | All five agents | Concerns 1 and 28. |

### 6.6 A day with the combined design

This walk-through uses track (b) and ideas 1, 2, 3 and 5.

1. **07:30, the brief.** The owner opens hage web. The day card shows: 1 ask (a push approval in
   the `parser-lib` task), 2 decisions, 3 Results to review, and 4 drafts from the night. Per task
   it shows the newest note, for example "finding: round 5 is 3% slower on large inputs
   (agent:7f2c, yesterday 18:10)".
2. **07:40, the drafts.** The owner accepts a lesson ("a benchmark rerun is an update, not a new
   task"). The owner edits a fact ("prefers one PR per fix") and accepts it. The owner rejects a
   skill patch, because its with/without check showed no gain. An archive proposal for a skill
   unused for 34 days is accepted. Each Accept shows an Undo.
3. **08:00, one request.** In the `parser-lib` Assistant session the owner writes: "Run benchmark
   round 6, and fix the flaky timeout test." The session asks with its question tool: "Two task
   sessions, seeded with the task notes? Round 6 as an update of `benchmark`, the flaky test as a
   new child task?" The owner picks yes.
4. **08:05, the sessions start.** Each child's standing text carries the task key, the description,
   the three pinned lessons and the pointer to the task's notes. The seed carries the brief and the
   newest notes.
5. **During the day.** A child finds the cause of the flaky test and writes a `finding` note:
   "timeout is the CI clock, not the parser". The other child asks to push with its question tool.
   An acting rule that the owner wrote answers it, and the answer shows in "Done as you". A third
   question has no rule, so it waits in the Queue and notifies.
6. **14:00, a compaction.** One child compacts. Its agent's own route gives it the task's pins
   again. hage keeps the compaction summary as a snapshot of that session.
7. **18:00, the digest.** The evening card lists what finished since 08:00 as evidence ("agent
   reports the timeout test passes 50 of 50 runs"; "PR opened"). It never says "done". The owner
   reviews and closes one session.
8. **02:00, the review.** A schedule spawns the review session at the Read level, with note drafts
   only. It cannot create schedules or answer asks. Phase 1 reads the day's turns, the Assistant
   record and the skill uses. Phase 2 merges and writes drafts: a lesson with two quotes, a patch
   for the owner's benchmark skill with a with/without check plan, and a never-act rule suggestion
   after three dismissals of one kind. They wait for the next brief.

## 7. Foundation check: can hage host a bot?

The owner asked a follow-up: does hage already lay enough foundation to build bots? This section
compares the parts that the products in this note share with what hage ships on 2026-11-28. The
hage sources are `app/README.md`, the CLI help and the issue states, read on that date.

**Answer.** In part. hage has most of the **body** of a bot: a runtime, a clock, a gate,
delegation and recall. It does not have the **mind**: a small memory, a learning loop and skill
upkeep. Its **reach** is one machine.

### 7.1 Part by part

| Part of a bot | Prior art | hage today | State |
|---|---|---|---|
| A worker that runs while the person is away | Grok Bot, dots and Duet each run on their own cloud computer or VM [X5][O1][A1] | The daemon and driven sessions on five agents; resume (`app/README.md` "Use", "Durability") | Shipped. One machine only. |
| Work that starts with no human | Routines on a schedule or on app events [X6]; scheduled tasks [O5]; check-ins every few hours [A1] | The scheduler: a prompt, a spawn, an agent message or a command, once, on an interval or on a cron (`app/README.md` "Scheduler"). ADR 0010. | Shipped, CLI only. The map (#644) is open. Nothing fires while the daemon is down. |
| A gate before the bot acts for the person | Approval queues and drafts (section 4.1) | Asks, the Queue and the Desk. Only the human answers an ask. Acting rules (ADR 0006). Agent access levels (`app/README.md` "Agent access"). | Shipped. Stronger than the commercial bots. |
| A front session that hands work out | OpenBot point of contact; dots per-task conversations [O4]; the Grok Bot primary Bot [X5] | `hage new --parent` (a seeded child), `hage message send --reply-wanted`, lineage | Shipped. A spawn by an agent needs the Drive level. |
| A large history, searched on demand (tier 2) | FTS5 recall in Hermes and OpenMausBot (section 2.5) | `search.db` and `hage search`. The recall card is open (#566). | Shipped. |
| A small memory, loaded at each start (tier 1) | `MEMORY.md` with a budget (section 2.1) | Standing text: at most 500 chars per extension and 4,096 joined, at create, fork and resume (`app/README.md` "hage extensions"). No store for the content: the notes store (#163) closed as parked. | The channel is shipped. The store is missing. |
| State carried over a compaction | The OpenClaw flush; the Claude Code re-inject (section 1.1, method 5) | hage reads each compaction record. It does not send standing text again after a compaction. It reads no token use (section 1.5). | Missing. |
| A learning review that writes drafts | Codex two phases, OpenBot proposals, the OpenMausBot dream (section 3.3) | A schedule can spawn a review session. The Assistant record (`ext.assistant.record`) logs sent, edited and dismissed replies, but nothing reads it. There is no draft object and no undo log for memory. | Missing. A decision blocks it (#163: no stored inferences). |
| Skill upkeep: add, enhance, remove | The Hermes curator; the OpenClaw Skill Workshop (section 4.1) | Skill-use readers for five agents (#443). No outcome, no proposal, no archive. Skill files are human-owned and outside hage. | Read side only. |
| A brief or a digest | The Duet morning brief [A1]; the OpenMausBot daily brief (section 5.1, idea 2) | The Desk, the Queue and macOS banners (`app/README.md` "Built-in extensions", `assistant`) | Missing. #254 lists the digest as not yet specified. |
| Triggers on events | Grok Bot routines on app events [X6] | Extension handlers get `turn.ended`, `ask.opened`, `ask.closed` and other events (`app/README.md` "hage extensions"). A schedule fires only on a clock. | API level only. No user-facing "when X, do Y". |
| Channels off the machine | Slack, X and phone apps [X1][X3]; Slack, Teams and text messages [O1][O2]; Duet channels [A2] | `hage web` binds `127.0.0.1` only and needs a per-run token (`app/README.md` "The browser view"). The CLI. | Missing. It needs its own security design. |
| A role with its own identity and memory | One Bot per role; "Memory and Routines belong to the Bot" [X2][X5] | A task, its Task Assistant session (`<task key>-assistant`) and the global `hage-assistant` | The parts are shipped. No memory per role. |

### 7.2 A bot as a composition (proposal, replaced)

*Replaced on 2026-11-28 by section 9.* Two prototypes built on this proposal kept sessions as the
main object on the screen, so the person still dispatched the work. The owner asked for a layer
above sessions instead. The text below is kept as the record of the first proposal.

A hage bot does not need a new object. It can be four parts that exist or are planned:

- a **task**: the role, and its description in the human's words;
- its **Task Assistant session**: the thread that the person talks to;
- the task's **pinned notes**: tier 1 memory (needs #163, idea 3);
- the task's **schedules**: the clock for the brief, the review and any routine.

The global `hage-assistant` is then the person's primary bot, as the Grok Bot primary Bot
"coordinates your other Bots" [X5]. Of the four parts, only the notes are missing. This meets
"a task is not a working directory" and "hage never decides that a task is done": the bot reports
evidence and never marks work done. This is a proposal, not a decided design.

### 7.3 Order of work

1. **A decision first.** May a draft that a model made exist as a Queue item with an expiry (open
   question 2)? The learning loop (ideas 1, 4 and 8) depends on the answer.
2. **The notes store and a memory extension** (ideas 3 and 6). Result: a bot that remembers.
3. **A nightly review schedule that writes drafts** (idea 1). Result: a bot that learns, behind
   the human gate.
4. **The day card** (idea 2), then **a channel off the machine** (open question 10). The channel
   needs a security design, because `hage web` holds less than the socket on purpose.

The coordinator design has its own order of work (section 9.6). Its first steps are the two
attribution fixes (#757, #758) and the task record. The memory and learning steps above join it
later, as the Bot's memory between tasks.

## 8. Deep dives

Two products got a second, deeper read of their design and code. Each deep dive has its own note.
This section lists only what the deep dives add to this note or correct in it. The corrections are
also made in place above. A third read of each product followed one request from the person's
seat; section 9.8 covers it.

### 8.1 OpenMausBot

Deep dive: [`openmausbot-memory-and-learning.md`](openmausbot-memory-and-learning.md) (MB at
`9d271c6b9`, read 2026-11-28). Paths are MB repo-relative.

**Corrections to this note.**

- The skill index is in the stable half of the system prompt, not the volatile half. Only the
  skill bodies that a trigger matches are volatile (read-in-source, `server/system-prompt.ts`).
- The Today page UI no longer exists. Commit `b7fe18b04` (2026-10-22), "the brief replaces the Today
  page", deleted `src/components/TodayPage.tsx`. The `shared/today.ts` read model now feeds the
  daily brief.
- Capture keeps a candidate that has no `confidence` field. It drops only a numeric confidence
  below 0.6 (read-in-source, `server/memory-capture.ts` `parseCandidates()`).

**Context.**

- OpenMausBot sends memory again after every compaction. It writes no prompt-split receipt after a
  compaction, so the next turn sends the whole prompt (read-in-source,
  `server/drivers/prompt-split.ts` `commitPromptSplitReceipt()`). This is prior art for idea 6.
- For Claude Code the launched system prompt is the stable half only. The volatile half goes in the
  user message as a `<system-reminder>` that "replaces any earlier copy", and only when it changed
  (read-in-source, `server/drivers/prompt-split.ts` `withVolatileNote()`).
- OpenMausBot sets Claude Code's compaction point itself: `--autocompact 200000` by default, and
  1,000,000 for the 1M model (read-in-source, `server/drivers/claude.ts` `autoCompactWindow()`).
- It turns off Claude Code's own auto memory for bot turns (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`).
  Per-thread folders split those notes and broke the cache for each new thread (read-in-source,
  `server/drivers/claude-own-memory.ts`).
- The fold summary has two parts: at most 2,600 bytes of model text marked "may be incomplete", and
  a 3,200-byte excerpt of the newest messages. The prompt says "Attribute assistant claims and tool
  reports; do not turn them into verified facts" (read-in-source, `server/compaction-summary.ts`).
- The bounded rebuild stops at 40 messages as well as at 24,000 bytes (read-in-source,
  `server/context-rebuild.ts` `selectReplay()`).
- Only the Claude driver makes a native warm summary (a fork plus `/compact`). Other engines,
  Codex included, get the harness fold while idle, at 85% of their fold point (read-in-source,
  `server/host/warm-summary-host.ts` `HARNESS_IDLE_FRACTION`).
- A keep-warm ping, off by default, pings an idle Claude Code session 50 min after its last
  request. It runs for subscription logins only, and it stops when a ping writes more than 10% of
  what it reads (read-in-source, `server/cache-keepwarm.ts`).

**Memory and upkeep.**

- Capture, tidy, dream and skill review all write at once, with Undo. None of them makes a draft
  (read-in-source, `server/memory-upkeep.ts`, `server/skill-review.ts`).
- Background model steps use `claude-haiku-5-5` on Claude Code by default. On Codex they use one
  isolated `codex exec`: a read-only sandbox, ephemeral, with the user's config ignored. The older
  plan's "Codex not supported" is out of date (read-in-source, `server/drivers/claude.ts`
  `generateReview()`, `server/drivers/codex-background-text.ts`).
- The dream needs a confidence of 0.7 or more for each learned fact. An outdated line needs only one
  chat that states the change. Ideas stay 24 h for the brief (read-in-source,
  `server/memory-dream.ts` `DREAM_MIN_CONFIDENCE`, `server/memory-upkeep.ts` `IDEAS_FOR_MS`).
- Memory Undo writes the whole earlier file back with no check for later edits, so it also removes
  later edits of that file. Skill Undo refuses when a newer write exists (read-in-source,
  `server/memory-journal.ts` `revertMemoryChange()`, `server/skills.ts` `undoSkillWrite()`).
- A fixed regex keeps health and diet lines in `MEMORY.md` and never offers them to organize: "not
  the model's choice" (read-in-source, `server/memory-entries.ts` `ALWAYS_CORE`,
  `server/memory-organize.ts` `PERSON_RULE`).
- Thread notes are not journaled and not recalled. Upkeep and the dream never read them
  (documented, `docs/memory.md` "A conversation's own notes").

**Skills.**

- The skill-review guards are in code, not only in the prompt. It may update only a learned skill
  whose full text it was shown, with the same name, and the sha256 of the text it read must still
  match. Its answer schema has no delete (read-in-source, `server/skill-review.ts`
  `parseSkillReview()`, `applyPending()`). Its prompt still says "Be ACTIVE" (section 5.2).

**Delegation, asks and proactive work.**

- No approval level answers a question for the person, Full access included: the ask tools are
  checked before the Full access branch (read-in-source, `server/auto-approve.ts` `ASKS_A_PERSON`).
- A child's question goes to the bot that asked for the work only at Full access, and only in work
  that the person or the person's routine started. Sign-in, payment, secrets and "which of your
  accounts" always go to the person (read-in-source, `server/runtime/questions.ts`
  `requesterDecides`, `personOnly()`). This corrects the wording of idea 5: OpenMausBot sends a
  child's question to the requesting bot only in that narrow case.
- Hand-offs have hard limits: a depth of 4 from the root, one wake for the parent when all children
  are done, and work that waits on the person fails after 72 h (read-in-source,
  `server/runtime/types.ts`; documented, `docs/runtime-contract.md`).
- `wait_until` runs no model (24 h default, 168 h at most). When it fires, it posts a line and a
  notification, and it starts a turn only with a `follow_up` (read-in-source,
  `packages/phone-protocol/src/waits.ts`, `server/drivers/agents-wait-tools.ts`).
- Routines run code checks first and start no AI turn when nothing is new. Only the newest missed
  run catches up, within 12 h (read-in-source, `server/host/routine-checks.ts`,
  `server/routine-catch-up.ts` `CATCH_UP_MS`).
- A doc and the code disagree. The QA doc says "no hidden heartbeat", but "Keep an eye on my day"
  is made with no button, and the dream is a nightly model call with no switch of its own
  (documented, `docs/notification-and-proactivity-qa.md`; read-in-source,
  `server/host/default-watch.ts`).
- All 20 root `*-preview.html` pages are test benches for shipped components. The build takes only
  `index.html` and `rail.html` (read-in-source, `vite.config.ts` `rollupOptions.input`).

**Evals.**

- The eval rule is "evaluate the harness, never the models". CI never sets `OMB_EVAL_LIVE`, so CI
  measures no model step (documented, `evals/README.md`; read-in-source, `.github/workflows/ci.yml`).
- The dream eval says that "a pasted instruction passes every fact check, so only the model stands
  between it and memory". A quote check proves that the words were said, not that they are safe
  (read-in-source, `evals/dream/score.test.ts`).
- The skill bench has arms with and without the skill, but both arms are scripted. So it shows that
  a skill reaches the prompt, not that the skill helps (documented, `evals/README.md` "Skill bench").
- The only live numbers for memory are a few hand replays on `claude-haiku-4-5` in a plan, for
  example capture answered 4 of 4 (documented, `docs/plans/2026-09-25-memory-layer.md`).

**What this adds for hage.**

- Idea 6 (carry task knowledge over a compaction): OpenMausBot does it. It sends the memory again in
  full after a compaction, and otherwise only when it changed. hage can use the same rule for
  pinned notes on each agent's route.
- Idea 1 (lesson drafts): OpenMausBot writes at once with Undo, and its own eval shows that a quote
  check does not stop a pasted instruction. This supports hage's choice of drafts that the human
  accepts. Where hage keeps an Undo, copy skill Undo (refuse when a newer write exists), not memory
  Undo.
- Two memories in one session: OpenMausBot turns off Claude Code's auto memory in bot turns. If hage
  pins notes, claude's own auto memory runs beside them. hage must not write that memory (section
  5.1, idea 3), so the choice is open question 11.
- Idea 5 and ADR 0006 agree with OpenMausBot's code: no level answers for the person, and
  sign-in, payment and secrets always go to the person.
- The nightly review (idea 1) can copy the routine guard: run a code check first, and start no model
  turn when no session ended a turn since the last review.
- Measurement: OpenMausBot proves its harness with fakes and has almost no live numbers for memory.
  hage's verify skill also uses fakes. A memory feature in hage needs a live before and after check.

### 8.2 OpenBot

Deep dive: [`openbot-memory-and-learning.md`](openbot-memory-and-learning.md) (OB at `8b185ee1`,
read 2026-11-28). The server and CopilotKit Intelligence are closed, so a claim about them rests on
docs or API specs only. Paths are OB repo-relative.

**Corrections to this note.**

- The repo does not state "02:00 UTC" or "15 threads". Only the vendor page does [CK1]. A run waits
  for the next daily check after the threshold is reached.
- App sync into memory is no longer automatic. Until 1.2.0 each connected app became a memory
  source, and its pages flooded the review queue. 1.2.0 deleted the unreviewed imports and switched
  the sources off (documented, `CHANGELOG.md` 1.2.0).
- A fact that the person asks a Bot to remember reaches all Bots. Only a fact that a Bot notices by
  itself stays with that Bot, `unreviewed` (documented, `CHANGELOG.md` 1.2.0).
- The ADK rolling summary is not stored. It ends with an in-memory session after 20 min idle
  (read-in-source, `agent-adk/src/main.py`).
- The person can delete an authored skill, and a replace by slug keeps no old version
  (read-in-source, `api/openapi/skills.yaml`).

**Context.**

- Every tool call ends an OpenBot run, so each step of a long task is its own run. A summary that is
  not stored would be made again at every step. This is the reason that provider compaction is out
  (read-in-source, `agent-langgraph-ts/src/run.ts`, `context-room.ts`).
- Clearing runs only when it frees at least 20,000 tokens, "because clearing breaks the provider's
  prompt cache" (read-in-source, `context-room.ts` `CLEAR_AT_LEAST_TOKENS`).
- Characters per token differ by engine and by content. The code measures 2.3 on LangGraph TS and
  1.5 on the Claude SDK replay; prose is 2.6, ids 1.7, CSV 1.2 and base64 1.05. At an estimate of
  2.5, a CSV thread went past 200,000 tokens (read-in-source, `context-room.ts`,
  `agent-claude-sdk/src/replay.py`). A fixed estimate per character is not safe for a budget.
- The Claude SDK replay cuts tool results first and drops messages last. When it dropped the oldest
  messages first, it lost the person's request: "the Bot said it could no longer see the task"
  (read-in-source, `replay.py` `fit_to_budget`).
- Before the retry stage was kept per thread, a 300-step turn had its first request refused in 293
  of the 300 steps (read-in-source, `agent-langgraph-ts/src/run.ts`, comment above `stages`).
- Instruction rows go into one system message at the top, "so the prompt is a stable cache prefix".
  Memory rows stay in the conversation as data (read-in-source, `agent-langgraph-ts/src/history.ts`).
- Each goal run is built from its recorded progress and success criteria, so its state carries
  across runs with no summary (read-in-source, `shared/responsibility-turn.ts`).

**Memory and learning.**

- OpenBot keeps provenance, review state and the forming Bot in its own row, because Intelligence
  stores only content, kind and scope. It filters the ranked recall by those fields (documented,
  `docs/architecture.md` "Personal memory").
- A forgotten imported fact stays forgotten when its source syncs again (read-in-source,
  `api/openapi/memory.yaml` `deleteMemory`).
- Learning evidence cites message ids, roles and text for each Insight. A run moves through the
  states queued, freezing, batching, reducing and finalizing (read-in-source, `shared/learning.ts`).
- The personal edition forces every Bot into Learning, and auto-approves about 10 s after the first
  start and then every 15 min. It audits each approval as the deployment, not as the person
  (documented, `CHANGELOG.md` 0.3.4, `docs/personal-edition.md`).
- "A loaded snapshot alone does not prove the model used a skill: inspect its skill tool calls
  too" (documented, `docs/automatic-learning.md`). This applies to idea 4: a skill use is a load,
  not proof of use.
- `save_skill` runs in the browser as the signed-in person, because a server tool "would have to
  carry an actor into a run that does not always have one". The four authoring tools go only to a
  Bot that holds `skill-creator`, to keep tool lists short (read-in-source,
  `app/src/lib/copilot/skill-tools.tsx`).

**Orchestration and routines.**

- Only the person sets a task to `resolved` (`resolveTask`). It stays 7 days, and a new turn opens
  it again. The Bot can reach only `ready_for_review` (read-in-source,
  `api/openapi/conversations.yaml`).
- There are two `next` fields. `Task.next` is one line for the person. `DelegateResult.next` tells
  the model what to do, "so it neither waits nor does the work itself" (read-in-source,
  `api/openapi/conversations.yaml`, `shared/orchestration.ts`).
- Each delegation prompt rule names the failure it fixes. One report rule, "one paragraph of at
  most four sentences, no list", cut Claude's reports from 166–252 words to 81–114 words in a replay
  (read-in-source, `shared/orchestration.ts`, comment above `BRIEF_FRAME`).
- A subagent that reaches an approval stops: "Nothing was done and nobody was asked". It hands the
  decision back to the parent, and the parent asks the person (read-in-source, `shared/subagent.ts`
  `SubagentResult`).
- Routine guards: a 15-minute floor that "a sentence cannot talk its way past", at most 20 enabled
  routines per person, one message at the first failure, off after 10 failures in a row, and missed
  windows skipped (documented, `docs/routines.md`).
- One data model ships under four skins: OpenBot, OpenDuet, OpenDots and OpenFuse. All four draw the
  same task, approval and question rows (read-in-source, `app/src/skins/registry.ts`).
- `management-agent/` uses no model: it is a heartbeat and signed upgrade commands, with no automatic
  rollback (read-in-source, `management-agent/package.json`, `src/agent.ts`).

**What this adds for hage.**

- Idea 5 (point of contact): OpenBot's split matches hage's rules. A child may claim
  `ready_for_review`; only the human resolves. A child stops at an approval and hands it back; the
  human answers. hage can copy both rules and the two `next` fields.
- Idea 1 (lesson drafts): the 1.2.0 flood shows that an automatic import fills a review queue fast.
  Cap the drafts per night, and add no automatic source.
- Idea 4 (skill outcomes): a skill load is not a skill use. Join the outcome to the agent's skill
  tool calls, not to the load alone.
- Seeded handoff: hage counts one token per 4 characters (`cost = len(line) // 4 + 1`, read-in-source,
  `app/src/hage/extensions/handoff/daemon.py` `build()`). At OpenBot's measured 1.05 to 2.6
  characters per token, that count is too low by a factor of about 1.5 (prose) to 4 (base64). So a
  20,000-token prompt budget can send far more real tokens. hage has not measured its own rate for
  each agent and content kind (inferred; not measured).
- The scheduler: hage already pauses a schedule after 5 failed runs in a row. OpenBot's floor
  between runs and its message at the first failure are two more guards to compare.

## 9. The coordinator redesign (2026-11-28)

Full design: `docs/research/hage-coordinator-bot.md`. Prior art with all citations:
`docs/research/coordinator-bot-prior-art.md`, with the explainer
`docs/explainers/coordinator-bot-prior-art.html`. Prototype:
`docs/research/bot-prototypes/hage-coordinator.html` (on the throwaway branch `prototype/coordinator-bot`,
https://github.com/maxxhuang/hage/blob/prototype/coordinator-bot/docs/research/bot-prototypes/hage-coordinator.html).
It is the prototype for #778, which is held while the owner tries it. Work: the wayfinder map #769,
"Coordinator Bot: one Bot that owns your tasks" (https://github.com/maxxhuang/hage/issues/769).

### 9.1 The owner's model

The person talks to one bot about requests and requirements. The bot delegates each part to a
worker: a session that it starts, or a specialist bot for work that comes back. It tracks each
task's status and progress, moves the work toward the goal, and asks the person only when
something is unclear.

The first release has no specialists (decided at the charting of map #769). When the Bot may
propose one is not yet specified.

### 9.2 Why section 7.2 missed

Section 7.2 and both prototypes assumed that "a hage bot is made from the objects that hage has now
(a task, its Task Assistant session, pinned notes and schedules), and the person still sees
sessions." The bot became an add-on to the fleet, the Rail and the Desk, and the person still
dispatched the work. Grok Bot's designers dropped dashboards and assignment boards for the same
reason: "each one gave the user more coordination work" (https://x.ai/news/designing-grok-bot).

### 9.3 The design in brief

- **The Bot** is the one front door. It is an agent session that hage runs, with Drive for its own
  workers only. It is not hage code, because hage code that decides the next step would break "a
  gate, not a policy engine" (#29) and the clock-only trigger of ADR 0010. The research
  `docs/research/assistant-and-bot.md` (#771) recommends one front door with two roles. The Bot
  session is the only voice. The global Assistant session and the Assistant session of each task
  retire. The grilling #774 decides.
- **A task** is the unit the person and the Bot talk about. The hage Task gets a record: the ask in
  the person's words, a brief with done-when that the person accepts, action rules, a plan, a
  progress log, two "next" lines (one for the person, one for the Bot), assignments and questions.
- **An assignment** is one part handed to a worker, with a brief, done-when, an A2A state, the
  worker's short report, and the evidence that hage saw (commands and exit codes, files, commits,
  pushes). What each agent's records show as evidence is in `docs/research/agent-evidence.md`
  (#770). It recommends that hage takes a base commit when an assignment starts and runs its own
  git check against it. The grilling #772 decides.
- **Status** is computed at read time from attributed events. The Bot can reach "ready for you to
  check". Only the person closes or drops a task.
- **Workers** are folded. Each assignment is one line, and "Open session" is the last click.
- **The Bot view.** The owner decided on 2026-11-30 not to adopt AG-UI now. The Bot view reads
  hage's own messages, shaped like AG-UI 1.0's, and questions stay hage cards
  (`docs/research/ag-ui-and-the-bot.md`).
- **Clarification** follows a stated policy: one intake batch of at most 3 questions with options
  and a default; mid-run asks only for a goal, a constraint, an irreversible act or a person-only
  matter; worker questions go to the Bot first.

### 9.4 The research it rests on

- Coding tools already ship this shape: Claude Code Projects calls its project conversation the
  "coordinator" and its threads "the workers"; Cursor Projects' coordinator "doesn't write code
  itself"; Factory Workstreams has "The lead session you talk to". Workers are one click down, not
  hidden, and a worker's approval stays in that worker.
- One owner of the conversation, workers as tools that return results: the manager pattern in the
  OpenAI Agents SDK, the LangGraph supervisor, Google ADK task mode.
- State in records, not in one context: the Magentic-One Task Ledger (removing the ledgers cost 31%
  on GAIA, https://arxiv.org/html/2411.04468); OpenBot goal runs built from stored fields; the
  progress file of Anthropic's long-running harness.
- Done needs evidence and a person: OpenBot's person-only `resolved`; OpenMausBot's wake with
  harness evidence; dots warns that a completed run does not prove the result.
- Ask early, once, and little: a separate under-specification check reached 69.4% against 61.2%
  (https://arxiv.org/html/2603.26233); a goal answer at 10% of the run is worth almost the full
  facts, at 70% nothing (https://arxiv.org/html/2605.07937).
- One generalist for the writes: over 260 configurations the mean multi-agent gain was -0.3%, and
  every multi-agent setup was worse on SWE-bench Verified (https://arxiv.org/html/2512.08296).

### 9.5 How the earlier findings fit inside the coordinator

- **Context across windows (section 1).** The Bot uses method 3, the bounded rebuild. Each wake is
  built from the task record, not from the whole chat, so its session can compact or be replaced
  with no loss. The record is the truth, and the Bot's context is a cache.
- **Memory (section 2).** The task record is the per-task memory tier. What the Bot keeps between
  tasks, such as your preferences and facts about a repository, is not yet specified on map #769.
  The parked notes store (#163) and pinned notes (idea 3) are candidates.
- **Learning and skills (sections 3 and 4).** The nightly review (idea 1) would read finished tasks
  and their assignments, and propose notes, skill patches and specialist profiles. Map #769 lists
  learning as not yet specified. A specialist needs the person's click, for the same reason as a
  self-written skill: the evidence says neither helps without a check.
- **The task-management skill (section 6).** The task record makes track (b) concrete. The skill's
  `goal` maps to the accepted brief, `status` to the computed status, and updates to the progress
  log. The skill becomes a thin client that reads and writes the task record.

### 9.6 Order of work

1. Fix the attribution of an agent's Drive acts (#757, #758).
2. The task record and assignments, with commands that the Bot uses to write them.
3. The Bot seat: one session, the wake rules, the bounded rebuild, Drive for its own workers.
4. The Bot view in hage web: the conversation, task cards, the task list, folded work.
5. Clarification, measured on labelled real requests.
6. Stalls, limits and check-backs, through the scheduler (#644).
7. After the first release, specialists, then the learning review of section 5.

### 9.7 Decisions for the owner

The design note lists seven. The owner approved the first three on 2026-11-28, and ADR 0013
records them. Two of them change decided rules, and GLOSSARY.md and ADR 0008 now carry both
changes. GLOSSARY.md "A task has no completion state" became "hage never decides that a task is
done", and the human closes a task. ADR 0008 now adds "a goal that the human states, or accepts in
a brief, is the human's words and is stored as such". Both keep the reason behind the rule: hage
itself never claims that work is done, and hage never infers a goal.

### 9.8 The request from the person's seat (2026-11-29)

Two notes follow one request through each product, from the first word to the close, with the
screen text quoted from the code: [`openbot-request-journey.md`](openbot-request-journey.md) and
[`openmausbot-request-journey.md`](openmausbot-request-journey.md). Explainers:
`docs/explainers/openbot-request-journey.html` and `docs/explainers/openmausbot-request-journey.html`.
The design note takes the result in its section "Your seat". A claim marked **(h)** came from a
helper read that the journey note did not open again.

- **Neither product has an intake step.** The person types in one box, picks nothing first, and the
  work starts at once. OpenMausBot at Full access tells every bot "do not stop to ask" and to "say
  in one line what you chose". OpenBot asks only when two readings lead to different work. hage
  keeps its intake check and brief for a large task, because the clarification evidence supports
  them, and takes the one-line default.
- **Both moved work back into the conversation.** OpenBot turned per-request task threads off in
  1.1.2 and removed the Agents pages by 1.2.0. OpenMausBot made a hand-off line "a record, not an
  announcement". This supports "a small request stays one line".
- **Both made waits louder and the rest quieter.** A wait never folds (OpenBot), and an open card
  "holds back 'finished'" (OpenMausBot). Hand-off lines, quiet runs and finds count as nothing.
- **Both let the person talk to a busy bot.** OpenBot queues the message with "Send now";
  OpenMausBot steers by default, and its Stop ends every teammate on the request ("Stop means
  stop").
- **Neither shows proof beside "done".** OpenBot's card says "Done" on the Bot's word, though only
  the person marks a task done. OpenMausBot ends a goal on the lead bot's own "Completed", and its
  receipt is off by default. Its second-AI check is also off by default **(h)**. hage keeps "Ready for you to check" with the
  evidence on by default (ADR 0013).
- **Away differs.** OpenBot pushes 45 s after an unread finish and has no digest. OpenMausBot has
  an Inbox and a daily brief, and reminds about an unanswered question at 24 h and closes the
  delegated work at 72 h. hage has not decided how the Bot reaches the person when hage web is
  closed. The grilling #777 decides it.

## Open questions for the owner

1. Restart the parked notes store (#163) as the home for accepted facts and lessons, or build a
   separate memory extension?
2. May a draft that a model extracted exist at all, as a Queue item with an expiry, given #163's
   rule against stored inferences?
3. How does an accepted skill patch land: a patch file that you apply, a branch and PR in the
   skill's repo, or a direct write by hage after Accept?
4. Should hage tasks get a parent, so that the skill's tree maps one to one? Or does a child task
   become a session with a Description?
5. May an agent write a dated, attributed status note on a task, or is any agent-written status out?
6. The nightly review: which model, what budget per night, which sessions (all, driven only, per
   task), and off by default?
7. Drafts: a tier in the Queue (Rail, Desk), or a separate page? Do they ever notify?
8. Skill changes for one person: always a human Accept, or an auto-accept for patches that pass a
   with/without check?
9. Do track (a) first, as a quick fix of the personal skill, or go straight to track (b)?
10. Which channel off the machine comes first: a phone browser through a tunnel, a chat app
    (Telegram, Slack), or none for now?
11. In a claude session that hage drives and gives pinned notes, should hage turn off claude's own
    auto memory (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`), as OpenMausBot does for bot turns, or let the
    two run side by side?
12. The coordinator redesign: the seven decisions and nine open questions in
    `docs/research/hage-coordinator-bot.md`. The owner approved decisions 1 to 3, and ADR 0013
    records them (section 9.7). The map #769 records the decisions made after that.

## Checked claims

Thirteen claims were opened again in their primary source. 7 were confirmed as written, 6 were
corrected or narrowed, and none failed to open.

1. **Ratchet** numbers, library drift, eviction by contribution: confirmed (v3, 2026-08-07).
   Corrected: "a lenient judge retires nothing" is now the abstract's own condition (a false-pass
   rate at or above a derived threshold).
2. **SkillsBench** 33.9% to 50.5%, focused skills beat bundles: confirmed (v4). Corrected: "no
   benefit on average" for self-generated skills is in v1 only, with no number; part report D's
   "about −1.3 points" is dropped.
3. **Codex** two-phase pipeline (root-session trigger, parallel Phase 1, one Phase 2 lock, git
   diff, merge agent with no approvals and no network): confirmed. Corrected: Phase 2 ignores, not
   deletes, old memories; the README does not say that read-path citations feed `usage_count`, so
   that link is left out.
4. **dots** memory view, deletion, two-way memory, training: confirmed [O3].
5. **Grok Bot** writes without asking, no memory screen, a reset keeps memory: confirmed [X4].
6. **Duet** carry-over, one thread, shared channel memory, "only you can mark a task as
   completed", no documented compaction: confirmed [A2].
7. **Claude Tag** skill PRs, human merge, never unprompted, the Friday routine: confirmed [A14].
8. **OpenMausBot** quote checks, dream quotes, warm-summary timings, skill-review limits: confirmed
   in source. Narrowed: the quote rule covers preferences and facts only; decisions and outcomes may
   rest on the bot's words; skill review is off by default.
9. **OpenBot** proposals, team review, personal-edition auto-approve, `unreviewed` memory:
   confirmed in source.
10. **Hermes curator** idle trigger, 14 and 30 days, ledger, rollback: confirmed. Corrected: the
    page also names 90 days once; the ledger is compacted past 5 MB; only a consolidation pass takes
    a snapshot; the curator manages only agent-created skills.
11. **Hermes memory** limits, frozen snapshot, write approval off, review every 10 user turns, 16
    review iterations: confirmed (docs and source [H5]).
12. **OpenClaw Skill Workshop** review cadence, drafts, undo, scan, archive, diet: confirmed.
    Corrected: the default mode is `auto`, not `propose`; 40,000 bytes is a default that a setting
    changes.
13. **Anthropic memory post** layers, dreaming, the record-rule result: confirmed with its numbers
    [AM1].

## Appendix: per product

Each subsection keeps the tag and source key of each claim. Facts that the main sections give in
full are named here by section only.

### A.1 Grok Bot (xAI)

- Beta from 2026-08-11: "persistent agents with their own identity, memory, runtime, and tools", on
  one shared cloud computer (documented [X1][X2][X5]). It keeps "stable preferences, role context,
  and summaries of prior work" [X3]; a reset keeps memory, files, routines and settings [X4].
- Memory per Bot, with name and time zone shared; "a dated log of its work"; secrets in a Vault; no
  memory screen; deleting a Bot deletes its memory (documented [X4][X5]).
- A Team Bot lesson waits for an owner or Manager [X7]. One account skill library; "Teach a task"
  records up to 10 min and makes a draft; no documented edit, version or delete [X6]. Training
  follows "the applicable Cursor account and privacy settings" [X3]. Routines on a schedule or on
  app events, up to 50 per Bot [X6].

### A.2 dots (OpenAI)

- Launched 2026-09-29 with its own cloud computer and browser [O1]. One main thread; each task its
  own conversation; a found chat is task context (documented [O4]).
- Own notes, "not a complete transcript" [O4]; two-way with ChatGPT memory; no per-item view; only
  deleting the dot deletes them; no direct training on its notes [O3].
- "Local skills require a computer connected to your dot" [O2]; ChatGPT Skills are user-made [O10].
  Idle read-only research, check-ins, Activity View [O1][O2][O4].

### A.3 Claude Duet (Anthropic)

- Research preview from 2026-10-21 with its own virtual machine and browser [A1][A2]. "One ongoing
  thread"; channels "share the same memory"; it searches Duet chats and Claude chats outside
  projects; compaction not documented [A2][A3].
- It carries account memory, skills and connectors, and "adds to your memory" [A2][A5]; "save notes
  about your preferences, so over time it becomes more tuned to you" [A3]; product-level check-in
  tuning [A1].
- Morning brief; checks apps every few hours; a Tasks tab; asks before it sends, pays, signs or
  deletes (documented [A1][A2][A3][A4]).

### A.4 ChatGPT, Grok Build, Grok Skills, Gemini

- ChatGPT: "Context window full" offers a new chat with a summary that "may leave out details"
  [O9]; API compaction [O11]; saved and project-only memory [O6]; background "dreaming" [O7]; a
  "Sources" icon; Pulse was sunset into scheduled tasks on 2026-06-17 [O5]; user-made skills [O10].
- Grok Build (2026-09-16): topic files and a `MEMORY.md` index per scope; "Capture runs on every
  completed turn"; `/dream`; a read-only `/memory` browser [X10]. Grok Skills: "ask Grok to save
  what it has learned from a conversation as a skill" [X9]. grok.com memory: unverified (HTTP 403).
- Gemini: "Gemini can learn from your chats"; ask "Did you use any info from past chats?" [G1].

### A.5 Claude.ai, Claude API, Claude Code, Claude Tag (Anthropic)

- Claude.ai: memory topics written as you chat; account and per-project memory; a topic list; chat
  search "appears as a tool call" [A5]; a summary near the limit, full history kept [A6].
- API: a client-side memory tool with "ASSUME INTERRUPTION" [A7]; context editing past 100,000
  input tokens, with a warning first [A8]; compaction modes [A9].
- Claude Code: auto memory per repo with types `user`, `feedback`, `project`, `reference`; the first
  200 lines or 25 KB load [A10]; re-inject after compaction [A11]; `/verify` edits its own
  `SKILL.md` [A12].
- Claude Tag: "memory belongs to the channel, not to you"; a weekly prune routine [A13]; skill PRs
  that a human merges, never unprompted [A14]. "The components of agent memory": sections 3.3 and
  3.4 [AM1].

### A.6 OpenMausBot (MB)

- An open-source chat app in which each contact is a bot on Claude Code, Codex, Grok CLI, an ACP
  agent or an API model; one local server owns every agent process (documented, `README.md`). It is
  the closest product to hage. Context: section 1. Memory: section 2.
- Memory upkeep is on by default: capture, organize, About me, a nightly tidy (at most a fifth of
  entries per pass), and the dream, which runs only on the owner bot, at most once a night
  (read-in-source, `server/memory-upkeep.ts`, `server/memory-tidy.ts`, `server/memory-dream.ts`).
- Skills: an index of at most 30 skills and 4,000 bytes per turn (`server/skills.ts`); review in
  section 4.1; Skill Burger saves a run as `SKILL.md` plus a `workflow.json` that replays without
  the model (`shared/skill-burger/`). UX: "No new asks" and "No count badges" (`DESIGN.md`); one
  inbox; the daily brief, fed by the `shared/today.ts` read model (the Today page UI was removed on
  2026-10-22); steer, queue or restart (`shared/follow-up.ts`). Deep dive: section 8.1.
- A doc and the code disagree: `server/team-memory.ts` says "nothing enters shared prompts
  unreviewed", but `server/team-memory-requests.ts` also accepts at once, with Undo.

### A.7 OpenBot (OB, CopilotKit)

- A self-hosted workspace in which "Memory and Skills" are the "learns" pair (documented,
  `docs/how-openbot-works.md`). The server and CopilotKit Intelligence are not in the repo, so
  claims about them are documented only. Context: section 1.1; one ADK adapter keeps a rolling
  summary after 100,000 tokens, but only in an in-memory session. That session ends after 20 min
  idle, and the next turn starts again from the whole thread (read-in-source, `agent-adk/src/main.py`).
- Memory is about the person only, with review states and per-Bot recall
  (`api/openapi/memory.yaml`), and a Memory page with provenance, pause, edit, confirm and forget
  (`app/src/components/memory/memories.tsx`). The personal edition has no memory.
- Learning runs daily; Insights link to source threads (documented, `docs/automatic-learning.md`;
  read-in-source, `shared/learning.ts`). Only the vendor page gives "02:00 UTC" and "15 eligible
  threads"; the repo states neither. The threshold applies to the first run and to each run after a
  success. A run does not start when the count is reached; it waits for the next daily check
  (documented [CK1]). Deep dive: section 8.2. "Skills
  are instructions, not capabilities" (`README.md`). `save_skill` waits on a card: "Nothing is
  written until the person presses the button" (`app/src/lib/copilot/skill-tools.tsx`).
- UX: point of contact (`shared/orchestration.ts`); "Allow for this conversation"
  (`docs/approvals.md`); a mid-turn queue (`app/src/components/channels/composer/queue.ts`); an
  initiator on each audit row and a "Nobody watching" filter (`docs/architecture.md`).

### A.8 Hermes Agent, OpenClaw, Letta

- Hermes: compress at 50%, a gateway pass at 85% [H4]; frozen snapshot; `add`, `patch`, `remove`
  (the old `replace` wiped multi-fact entries); `/journey` to edit or delete what it learned [H1];
  a review fork with at most 16 iterations and no terminal (read-in-source [H5]); "lessons, not
  logs"; project skills load only after `hermes skills trust` [H2]; curator [H3].
- OpenClaw: "The model only remembers what gets saved to disk; there is no hidden state";
  "action-sensitive memories" record when it is safe to act; import from Codex, Claude Code and
  Hermes [OC1]; dreaming [OC2]; the heartbeat became cron jobs [OC4]; Skill Workshop [OC6]; the
  ClawHub registry with versions, scans and moderators [OC5][OC7].
- Letta: MemGPT paging with a warning at about 70% [L8]; MemFS, a git repo of Markdown in which
  every edit is a commit [L1]; dreaming by step count or on compaction [L2][L3]; "learning in token
  space" [L9]; "overgeneralization and memory rot" [L7]; Skill Learning [L5].

### A.9 Codex memories, mem0, Zep, LangMem, Deep Agents, Agent Skills

- Codex: off by default; per machine; waits until a chat is idle; `/memories` per chat [CX1]. It
  starts when a root session starts that is not ephemeral or a sub-agent. Phase 1 extracts per
  rollout in parallel and redacts secrets. Phase 2 takes one global lock, ranks by `usage_count`
  first, ignores memories outside `max_unused_days`, diffs against the last baseline, and runs a
  merge agent "with no approvals, no network, and local write access only" over outputs "such as"
  `MEMORY.md`, `memory_summary.md` and `skills/` (documented, repo doc [CX2]).
- mem0 2026: "Single-pass ADD-only extraction ... Memories accumulate; nothing is overwritten". Its
  memory scores (LoCoMo 71.4 to 92.5, LongMemEval 67.8 to 94.4) hold for the managed platform only
  (read-in-source [M1]; paper [M2]). Zep invalidates a contradicted edge and keeps it [Z1]. Honcho
  models the user for Hermes and OpenClaw [HO1].
- LangMem: procedural memory is prompt optimisation [LM1][LM2]. Deep Agents: org memory is read-only
  "to prevent prompt injection via shared state"; last write wins [DA1][DA2]. Agent Skills: no
  version or retire field [AS1]; skill-creator tests with and without the skill [AS2].

### A.10 Research

- Reflexion keeps verbal reflections and solved 91% of HumanEval coding problems on the first try
  [R2]. Generative Agents turn memories into "higher-level reflections" [R3]. Voyager found 3.3
  times more unique Minecraft items than earlier agents [R1]. ACE, SkillsBench, Ratchet: sections
  3.4 and 4.3 [R4][R5][R6]. The survey: section 3.2 [R7]. EvoSkill, SkillEvolBench and Skill
  Self-Play: seen in search only (unverified).

## Not checked

- No product was run. OpenMausBot and OpenBot were read, not built. The live-model quality of their
  summaries, capture, dream and review is unmeasured; OpenMausBot proves these with fake engines.
- OpenBot's server and CopilotKit Intelligence are closed. Memory selection, skill narrowing and
  the Learning prompts are documented only.
- How Grok Bot, dots and Duet compact one long thread. grok.com memory docs (HTTP 403). Duet's
  training policy. Gemini's memory summary page.
- Hermes `skills.creation_nudge_interval`. Codex compaction and the Phase 1 and Phase 2 prompts.
  mem0's open-source code path. Full texts beyond the SkillsBench and Ratchet abstracts.
- The hage-side effects of the `Task:` line (#524 path) are inferred, not measured. No benchmark of
  memory quality across coding sessions was found.

## Sources

Part reports A to E (2026-11-27; working files, not in this repo). Repos: MB,
https://github.com/milind-soni/OpenMausBot at `9d271c6b9`; OB, https://github.com/CopilotKit/OpenBot
at `8b185ee1`. hage: `GLOSSARY.md`; `docs/adr/0001`, `0002`, `0006`, `0008`, `0010`;
`docs/agents/cross-cutting-concerns.md`; `docs/research/assistant-prior-art.md`, `agent-notes.md`,
`pi-fork-compaction.md`, `teaching-a-cli-to-agents.md`; `app/README.md`; issues #163, #254, #415,
#443, #524, #644.

xAI:
- [X1] https://x.ai/news/introducing-grok-bot
- [X2] https://x.ai/news/designing-grok-bot
- [X3] https://docs.x.ai/grok-bot/faq
- [X4] https://docs.x.ai/grok-bot/bots
- [X5] https://docs.x.ai/grok-bot/how-grok-bot-works
- [X6] https://docs.x.ai/grok-bot/skills-routines-and-automations
- [X7] https://docs.x.ai/grok-bot/team-bots
- [X8] https://docs.x.ai/grok-bot/get-started
- [X9] https://x.ai/news/grok-skills
- [X10] https://x.ai/news/grok-build-memory

OpenAI:
- [O1] https://openai.com/index/introducing-dots/
- [O2] https://help.openai.com/en/articles/20001530-getting-started-with-your-dot
- [O3] https://help.openai.com/en/articles/20001529-dots-privacy-security-and-safety-faqs
- [O4] https://learn.chatgpt.com/docs/dots/tasks-and-memory
- [O5] https://help.openai.com/en/articles/6825453-chatgpt-release-notes
- [O6] https://help.openai.com/en/articles/8590148-memory-faq
- [O7] https://openai.com/index/chatgpt-memory-dreaming/
- [O9] https://help.openai.com/en/articles/20001639-why-does-chatgpt-say-context-window-full-or-chat-memory-full
- [O10] https://help.openai.com/en/articles/20001066-skills-in-chatgpt
- [O11] https://developers.openai.com/api/docs/guides/compaction
- [CX1] https://developers.openai.com/codex/memories
- [CX2] https://github.com/openai/codex/blob/main/codex-rs/memories/README.md

Anthropic:
- [A1] https://claude.com/blog/claude-duet
- [A2] https://support.claude.com/en/articles/17631495-get-started-with-claude-duet
- [A3] https://academy.claude.com/tutorials/use-claude-duet
- [A4] https://claude.com/resources/articles/claude-duet-safety-privacy-and-security
- [A5] https://support.claude.com/en/articles/11817273-use-claude-s-chat-search-and-memory-to-build-on-previous-context
- [A6] https://support.claude.com/en/articles/11647753-how-do-usage-and-length-limits-work
- [A7] https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool
- [A8] https://platform.claude.com/docs/en/build-with-claude/context-editing
- [A9] https://platform.claude.com/docs/en/build-with-claude/compaction
- [A10] https://code.claude.com/docs/en/memory
- [A11] https://code.claude.com/docs/en/context-window
- [A12] https://code.claude.com/docs/en/skills
- [A13] https://claude.com/docs/claude-tag/users/memory
- [A14] https://claude.com/docs/claude-tag/admins/skills-repo
- [AM1] https://www.anthropic.com/engineering/components-of-agent-memory

Google and CopilotKit:
- [G1] https://support.google.com/gemini/answer/16598469
- [CK1] https://docs.copilotkit.ai/learning
- [CK2] https://docs.copilotkit.ai/intelligence/learned-skills

Hermes Agent:
- [H1] https://hermes-agent.nousresearch.com/docs/user-guide/features/memory
- [H2] https://hermes-agent.nousresearch.com/docs/user-guide/features/skills
- [H3] https://hermes-agent.nousresearch.com/docs/user-guide/features/curator
- [H4] https://hermes-agent.nousresearch.com/docs/developer-guide/context-compression-and-caching
- [H5] https://github.com/NousResearch/hermes-agent (`agent/background_review.py`,
  `hermes_cli/config_defaults.py`)

OpenClaw:
- [OC1] https://docs.openclaw.ai/concepts/memory
- [OC2] https://docs.openclaw.ai/concepts/dreaming
- [OC3] https://docs.openclaw.ai/concepts/compaction
- [OC4] https://docs.openclaw.ai/gateway/heartbeat
- [OC5] https://docs.openclaw.ai/tools/skills
- [OC6] https://docs.openclaw.ai/tools/skill-workshop
- [OC7] https://docs.openclaw.ai/tools/clawhub

Letta:
- [L1] https://docs.letta.com/concepts/memfs
- [L2] https://docs.letta.com/configuration/memory
- [L3] https://docs.letta.com/agent-sdk/memory
- [L5] https://www.letta.com/blog/skill-learning
- [L7] https://www.letta.com/blog/towards-agents-that-learn/
- [L8] https://arxiv.org/abs/2310.08560 (MemGPT)
- [L9] https://docs.letta.com/llms.txt

mem0, Zep, Honcho, LangChain:
- [M1] https://github.com/mem0ai/mem0/blob/main/README.md
- [M2] https://arxiv.org/abs/2504.19413
- [Z1] https://arxiv.org/abs/2501.13956
- [HO1] https://honcho.dev/docs/
- [LM1] https://langchain-ai.github.io/langmem/concepts/conceptual_guide/
- [LM2] https://github.com/langchain-ai/langmem/blob/main/src/langmem/prompts/optimization.py
- [DA1] https://docs.langchain.com/oss/python/deepagents/memory
- [DA2] https://docs.langchain.com/oss/python/deepagents/context-engineering

Skills and research:
- [AS1] https://agentskills.io/specification
- [AS2] https://github.com/anthropics/skills/blob/main/skills/skill-creator/SKILL.md
- [R1] https://arxiv.org/abs/2305.16291 (Voyager)
- [R2] https://arxiv.org/abs/2303.11366 (Reflexion)
- [R3] https://arxiv.org/abs/2304.03442 (Generative Agents)
- [R4] https://arxiv.org/abs/2510.04618 (ACE)
- [R5] https://arxiv.org/abs/2602.12670 (SkillsBench, v4)
- [R5v1] https://arxiv.org/abs/2602.12670v1 (SkillsBench, v1)
- [R6] https://arxiv.org/abs/2605.22148 (Ratchet)
- [R7] https://arxiv.org/abs/2607.10113 (Dynamic Agent Skills survey)
