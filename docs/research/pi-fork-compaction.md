# How pi forks and compacts a session, and an agent-neutral handoff

Read on 2026-10-10 for [#143](https://github.com/maxxhuang/hage/issues/143) (part of #127). The question:
how does pi fork and compact a session, and what form of a parent's context can hage give to a child of
**any** agent?

**Source.** pi is `@earendil-works/pi-coding-agent` in the monorepo
<https://github.com/earendil-works/pi> (`github.com/badlogic/pi-mono` redirects there). Read at commit
[`42a3497`](https://github.com/earendil-works/pi/tree/42a3497d03ad17e308a2299fa824727894f2c0ec)
(2026-10-09), package version 1.1.0. The installed pi on this machine is 0.80.3, so the source is newer
than the binary hage observes. All paths below are under `packages/coding-agent/`.

Docs read: <https://pi.dev/docs/latest/sessions> and <https://pi.dev/docs/latest/compaction>. They are the
same text as `docs/sessions.md` and `docs/compaction.md` in the repo at that commit.

## 1. How pi forks a session

A pi session file is a JSONL **tree**: a `session` header, then entries with `id` and `parentId`. A
*leaf* pointer selects the active branch. The model receives only the root-to-leaf path
([`sessions.md`](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/docs/sessions.md), [`session-manager.ts` `getTree`](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/session-manager.ts#L1529)).

pi has three ways to branch:

| Action | What it does in code | Result |
|---|---|---|
| `/tree` | `branch(id)` moves the leaf; `branchWithSummary()` also appends a `branch_summary` entry ([L1579–L1626](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/session-manager.ts#L1579)) | Same file, new branch |
| `/fork` (pick a user message) | `fork(entryId, {position: "before"})`: the new leaf is the **parent** of that user message, and the message text goes back into the editor ([`agent-session-runtime.ts` L262](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/agent-session-runtime.ts#L262)) | New file |
| `/clone` | `fork(leafId, {position: "at"})` ([`interactive-mode.ts` L5538](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/modes/interactive/interactive-mode.ts#L5538)) | New file, copy of the current branch |
| `--fork <path\|id>` | `SessionManager.forkFrom()` ([L1815](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/session-manager.ts#L1815)), via [`main.ts` L348](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/main.ts#L348) | New file, copy of **all** entries (every branch) |

The mechanism is a **file copy, with no model call**:

- `createBranchedSession(leafId)` ([L1632](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/session-manager.ts#L1632)) takes the root-to-leaf path,
  drops `label` entries and re-chains `parentId`, then writes a new file
  `<timestamp>_<uuidv7>.jsonl` with a new header. The header has
  `parentSession: <source file path>`. Entries keep their original `id`s.
- `forkFrom()` writes a new header (new id, new `cwd`, `parentSession`) and appends every non-header entry
  of the source verbatim. It can fork into another project directory.
- If the fork point is before the first entry, pi makes an empty session that has only `parentSession`.
- pi refuses to fork a session that is not on disk yet ("Send a message before cloning or forking it").
- An extension can cancel a fork with the `session_before_fork` event ([L150](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/agent-session-runtime.ts#L150)).

**Consequence:** a fork inherits the parent's **compacted** state as it is. A `compaction` entry on the copied
path is copied too, so the child's context is the same summary plus the same kept messages. pi does not
summarize at fork time. The fork works only from pi to pi: it copies pi's own record format.

`parentSession` is the same idea as hage's **Lineage**: a record in the child that names its parent. In
the local files, no pi or omp header has it (0 of the last 300 pi files, 0 of 206 omp files), so nobody
here forks with pi or omp yet.

## 2. How pi compacts a session

**Trigger** ([`compaction.md`](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/docs/compaction.md)): automatic when
`contextTokens > contextWindow − reserveTokens` (default `reserveTokens` 16384), on a provider overflow
error, or by hand with `/compact [instructions]`.

**Steps** ([`compaction.ts`](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/compaction/compaction.ts)):

1. `findCutPoint()` ([L446](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/compaction/compaction.ts#L446)) walks back from the newest message and
   adds token estimates until `keepRecentTokens` (default 20000). It cuts at a user, assistant, bash or custom
   message, never at a tool result. If one user turn is larger than the budget, the cut goes inside that turn
   and pi writes two summaries (history, and the turn prefix) and joins them.
2. The messages before the cut are converted to plain text by `serializeConversation()`
   ([`utils.ts` L114](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/compaction/utils.ts#L114)):
   ```
   [User]: …
   [Assistant thinking]: …
   [Assistant]: …
   [Assistant tool calls]: read(path="foo.ts"); bash(command="…")
   [Tool result]: …   (cut to 2000 characters, TOOL_RESULT_MAX_CHARS, L94)
   ```
   The text form is on purpose: it stops the summarizer from "continuing" the conversation.
3. `generateSummaryWithUsage()` ([L696](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/compaction/compaction.ts#L696)) sends one user message:
   `<conversation>…</conversation>`, then `<previous-summary>…</previous-summary>` if an earlier compaction
   exists, then a fixed prompt ([`SUMMARIZATION_PROMPT` L507](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/compaction/compaction.ts#L507)). The
   system prompt says "Do NOT continue the conversation… ONLY output the structured summary"
   ([`utils.ts` L161](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/compaction/utils.ts#L161)). The output limit is `0.8 × reserveTokens`. A tool
   call in the reply is an error. The summary is **iterative**: each compaction updates the previous one.
4. The summary has fixed sections: Goal, Constraints & Preferences, Progress (Done / In Progress / Blocked),
   Key Decisions, Next Steps, Critical Context, then `<read-files>` and `<modified-files>` lists that pi
   collects from tool calls and carries from compaction to compaction.
5. pi **appends** a `compaction` entry: `summary`, `firstKeptEntryId`, `tokensBefore`, `details`
   (`readFiles`, `modifiedFiles`). Old entries stay in the file.

**How the next request is built** (`buildContextEntries()` [L476](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/session-manager.ts#L476),
`sessionEntryToContextMessages()` [L439](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/session-manager.ts#L439)): the latest compaction on the
path, then the entries from `firstKeptEntryId`, then everything after the compaction. The summary goes to the
model as a **user message** ([`messages.ts` L11–L24, `convertToLlm`](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/messages.ts#L11)):

```
The conversation history before this point was compacted into the following summary:

<summary>
…
</summary>
```

A `branch_summary` is wrapped the same way ("The following is a summary of a branch that this conversation
came back from"). An extension can replace the summary (`session_before_compact`) with its own text and model.

**The point for hage:** at the model boundary, pi's compacted context is just **text in a user message**
plus a tail of normal messages. Nothing in it depends on the provider or on pi.

## 3. What form of the parent's context is agent-neutral

A **native fork** (the child continues the parent's real message list) is not agent-neutral. Message
formats, tool names, tool-call ids and thinking signatures are different per agent and per provider, and
no agent here takes a foreign history. [session-fork.md](session-fork.md) has which agents can fork their own
sessions.

The neutral form is the one pi already uses inside itself: **text**. Two shapes:

| Form | What it is | Good | Bad |
|---|---|---|---|
| **A. Serialized transcript** | pi's `[User]: / [Assistant]: / [Assistant tool calls]: / [Tool result]:` lines, tool results cut to N characters, newest first up to a budget | No model call; exact words; cheap | Large: omp's median session is 22 MB (see `transcripts.py`). Needs a budget, so old work drops out |
| **B. Structured summary** | pi's sections (Goal … Critical Context + file lists) | Small, steady size; written for "another LLM will continue the work" | Needs a model call; loses detail; can be wrong |
| **C. A + B (pi's own shape)** | Latest summary, then the recent tail as text | The same thing pi's model sees after a compaction | Most work to build |

**Recommendation: C, and use the agent's own summary when one exists.** Every agent here already writes one
when it compacts, so hage can often build C with **no model call**: the latest native summary, then form A
for the records after it. When there is no native summary and the transcript is over budget, hage needs a
summary from somewhere (see open questions).

### Can it be read from each agent's session file?

Yes for all four, and hage's readers already do most of it. `transcripts.py` maps every agent's records to
one ACP-shaped vocabulary (`user_message_chunk` with `provenance`, `agent_message_chunk`,
`agent_thought_chunk`, `tool_call`, `tool_call_update`, `compaction` with the summary text). Form A is a
small printer over that list.

| | claude | omp | pi | agy |
|---|---|---|---|---|
| Reader (`app/src/hage/adapters/transcripts.py`) | `claude_updates` | `omp_updates` | `omp_updates` (same records) | `agy_updates` |
| Native summary on disk | `user` record with `isCompactSummary` after a `system`/`compact_boundary`; 7 in the last 400 local files | `compaction.summary` (+ `shortSummary`, `firstKeptEntryId`); 70 in 206 files | `compaction.summary` + `firstKeptEntryId` + `details` file lists; 2 in the last 300 files | `CHECKPOINT.content`; 521 in 196 files (the checklist measured 517 of 519 that open with "have been truncated") |
| Tool result text on disk | yes, `tool_result.content` (8661 blocks in 400 files) | yes, `toolResult` message content | yes, same | yes, `GENERIC.content`; agy already cuts some fields (`truncated_fields`) |
| Branches in one file | `uuid`/`parentUuid`; a `parentUuid` repeats in 124 of 400 files (cause not checked: rewind, edit, or parallel records) | `id`/`parentId`; 1 of 206 files branches; 39 `branch_summary` records | `id`/`parentId`; 0 of 300 files branch | none seen: a flat step list |

**What hage's readers miss today**, for this use:

1. **Tool result text.** The normalizers keep only the status of a result (`completed`/`failed`), not its text
   (only the agy `-p` stream keeps `rawOutput`). Form A needs the text, cut to N characters.
2. **The active branch.** The readers go through the file in byte order. On a pi or omp file with `/tree`
   branches, or a claude file with a rewind, that mixes dead branches into the transcript. A handoff must walk
   `parentId` (claude: `parentUuid`) back from the leaf, as pi's `buildSessionPath` does.
3. **The compaction boundary.** A handoff must start at the **latest** summary and drop what it replaced. For
   pi and omp, the messages from `firstKeptEntryId` up to the compaction entry are still in context and must be
   kept, as `buildContextEntries()` does.
4. **The read budget.** `read_delta` stops at 2 MB and marks the read `truncated`. A handoff reads from the end
   (as `read_tail` does) or from the latest compaction, not from byte 0.
5. **Provenance.** Already there, and useful: drop `injected` text (hook output, expanded skill bodies) and keep
   `human`/`steering` text, so the child gets what the user asked for, not harness noise.

### Can it be given to the child?

- **First prompt: yes, for every agent.** It is the one channel all four have, and the only one over ACP
  (`session/new` has no system-prompt field). Wrap it as pi does, so the child reads it as background and not
  as a request: e.g. `The conversation in the parent session was handed over as follows: <summary>…</summary>`,
  then the user's own first prompt.
- **A file, named in the first prompt.** Write the handoff to a file and tell the child to read it. This keeps
  the prompt small and lets the child search a long transcript with its own tools. Agent-neutral, because every
  agent here can read a file.
- **System prompt: some agents.** `--append-system-prompt` exists in `claude --help`, `omp --help` and pi's
  `args.ts` (pi and omp also accept a file path). Not found in `agy --help`. Works only for a CLI launch, not
  over ACP.
- **A native session file: pi and omp only, not tried.** pi reads plain JSONL (`--session <path>`, `/import`
  copies a JSONL file, [`agent-session-runtime.ts` L359](https://github.com/earendil-works/pi/blob/42a3497d03ad17e308a2299fa824727894f2c0ec/packages/coding-agent/src/core/agent-session-runtime.ts#L359)). hage could
  write a pi file whose first entry is a `compaction` entry that holds the handoff summary; pi would then show it
  to the model exactly as its own summary. Not tested; claude's format is not documented, so do not do this for
  claude.

## Open questions (for the prototype, #148)

- **Who writes a summary when the parent has none?** hage has no model of its own. Options: ask the parent
  agent (it must be idle and controllable; pi is not), ask the child to summarize the handoff file as its
  first job, or give form A only and accept the budget cut.
- **Budget.** pi keeps 20000 recent tokens and cuts tool results to 2000 characters. Start there; measure.
- **agy `CHECKPOINT`.** 521 in 196 files is many. Check that its `content` is a full summary and not only a
  truncation notice before a handoff uses it as one.
- **Claude branches.** Find why a `parentUuid` repeats in 124 of 400 files before hage walks the claude tree.
- **Thinking text.** pi puts `[Assistant thinking]` into its summarizer input. For a handoff to another agent,
  leaving it out is probably better (size, and it is another model's reasoning). Decide in the prototype.

## How this was checked

- pi: source read at the commit above; both pi.dev pages fetched on 2026-10-10.
- Local files: a count script over the newest 300 pi, 206 omp, 400 claude and 196 agy session files on this
  machine (record types and keys only, no content).
- CLI flags: `claude --help`, `omp --help` (omp 17.4.0), `agy --help`.
- hage: `app/src/hage/adapters/transcripts.py`, `pi.py`, `base.py` at `216b12d`.
