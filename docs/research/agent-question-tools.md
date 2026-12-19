# Each agent's question tool, and how to tell each agent to use it

> Research for ticket [#259](https://github.com/maxxhuang/hage/issues/259), part of map
> [#254](https://github.com/maxxhuang/hage/issues/254) (Hage Assistant: "fix at the source too").
> Done on this machine on 2026-10-20 against claude 2.1.285, claude-agent-acp 0.89.1,
> agy 1.4.2, omp 17.4.0, pi 1.1.0 and pi-acp (as installed). hage code is cited at `07b3fce`.

Each fact has a tag:

- **[M]** measured here (the probe is given).
- **[S]** read from source: the installed package or binary (`strings`), or the official docs.
- **[I]** inferred from [M] and [S] facts. Not measured.

Terms: an **Ask** and its kind **Question**, and a **Loose end**, are as in `GLOSSARY.md`. A
question that an agent asks through its question tool is an Ask; the same question in prose is
a loose end. [#252](https://github.com/maxxhuang/hage/issues/252) measured 51 of 160 claude turns
that wait on the human in prose, and 0 that use a structured ask.

## Summary

| | claude | agy | omp | pi |
|---|---|---|---|---|
| Question tool | `AskUserQuestion` | `ask_question` | `ask` | none built in (examples `question`, `questionnaire`) |
| Free-text answer | yes ("Other") | yes (write-in, always added) | yes ("Other (type your own)", always added) | example-defined |
| hage turns it into an Ask | **answerable**, from the `PermissionRequest` hook (terminal sessions) | **observe only** (hook `PreToolUse`) | **observe only** (hage's extension, `tool_execution_start`) | no |
| In sessions hage creates | **disabled**: claude-agent-acp removes the tool, because hage's ACP client does not advertise form elicitation | headless stream-json: the tool is auto-skipped ([I], measured for `-p`) | **not registered**: `omp acp` has no UI, so no `ask` tool | no tool; pi-acp maps `ui.select` / `ui.confirm` to `session/request_permission` |
| Print mode (`-p`) | tool call fails: "AskUserQuestion is disabled for this session" [M] | auto-answered "User Skipped" in 0.19 s [M, #96] | tool not registered (`--tools ask` is refused) [M] | extensions get a no-op UI: `select` → undefined |
| Standing instruction, hage-controlled | ACP `_meta.systemPrompt: {append}`; CLI `--append-system-prompt` | first prompt; `AGENTS.md` / `GEMINI.md` / `.agents/rules/` (agent's own files) | `--append-system-prompt`; extension `before_agent_start`; tool `promptGuidelines` | `--append-system-prompt`; extension `before_agent_start`; tool `promptSnippet` / `promptGuidelines` |
| Instruction holds (claude, 2 decision turns) | 1 of 2 called the tool; 0 of 2 without it [M] | not tried | not tried | not tried |

**The common root.** hage's ACP client advertises no `elicitation` capability
(`acp_client.py:36`). claude-agent-acp then disables `AskUserQuestion`, and omp's ACP extension
UI returns nothing. One hage change, form elicitation in the ACP client mapped to a Question
ask, opens both.

**The main finding.** A standing instruction alone does not turn prose questions into Asks
for the sessions hage creates. In each agent the tool is absent, disabled or auto-skipped when
no human UI is attached, and that is exactly hage's driven path (ACP or stream-json). Only
sessions that run in a terminal (a Herdr pane or the user's own terminal) can show the tool
today, and only claude's is answerable from hage. So each agent needs a hage change (a UI path
for the tool) **before** an instruction pays off; the instruction is the cheap second half.

## claude

### The tool

- `AskUserQuestion` takes 1-4 `questions`; each has `question`, `header` (max 12 characters),
  2-4 `options[{label, description, preview?}]` and `multiSelect`. Question texts must be unique
  [S: binary strings `questions:…min(1).max(4)`, `options:…min(2).max(4)`;
  https://code.claude.com/docs/en/agent-sdk/user-input]. The reply can also carry `annotations`
  and a free-text `response` [S: binary]. The answer goes back as `answers: {questionText: answer}` in
  the tool input [S: `app/src/hage/adapters/claude_hook.py:288-289`; claude-agent-acp
  `dist/elicitation.js:61-111,182-256`].
- Subagents never get the tool, even when their `tools` list names it [S:
  https://code.claude.com/docs/en/sub-agents; agent-sdk/user-input "Limitations"]. An
  instruction can only move the main agent's questions.
- In `-p`, the tool is offered only with a permission host (an SDK `canUseTool`,
  `--permission-prompt-tool`); `--permission-prompts none` removes it [S:
  https://code.claude.com/docs/en/hooks, /headless; binary `TY()`]. With `stream-json` input as
  the host, the CLI sends a `control_request` `can_use_tool` for it [S: binary].
- Hooks: `PreToolUse` can answer it with `permissionDecision: "allow"` plus `updatedInput`
  holding `questions` and `answers`, or `defer` it [S: /hooks]. `PermissionRequest` also takes
  `updatedInput` for a tool that needs user interaction ("Hook satisfied user interaction …
  via updatedInput") [S: binary only]; hage uses this one. Setting `askUserQuestionTimeout`
  (`60s`, `5m`, `10m`) closes an unanswered question [S: /tools-reference].
- In a terminal, the CLI shows its own dialog. The `PermissionRequest` hook fires for it, and a
  hook reply `{"behavior":"allow","updatedInput":{…,"answers":{…}}}` answers it [S: hage
  `claude_hook.py:52,88-117,203-229,288-301`; `claude.py:336-348`].

### What hage does

- Terminal sessions: hage's `PermissionRequest` hook makes an answerable **Question** ask with an
  `answer` option (`questions` with `choices`, `multiSelect`) and a "No, decline to answer"
  option that takes feedback [S: `claude_hook.py:352-353,391-407`; `daemon.py:330-353`;
  `cli.py:420-425` (`hage answer <ask> 1=Blue`)].
- Created sessions (ACP, `claude-agent-acp`): hage's ACP client sends
  `CLIENT_CAPABILITIES = ClientCapabilities()`, with no `elicitation` [S:
  `adapters/acp_client.py:36`; `claude.py:580`]. claude-agent-acp then sets
  `disallowedTools: ["AskUserQuestion"]` [S: claude-agent-acp `dist/acp-agent.js:7226-7236`]:

  > AskUserQuestion surfaces as a `permission_ask_user_question` dialog that we render as a form
  > elicitation. Without form-elicitation support there is no way to present it over ACP, so
  > keep it disabled in that case.

  With `elicitation.form` advertised, claude-agent-acp sends the questions as an ACP form
  elicitation (`elicitation/create`) and folds the reply into `updatedInput` [S:
  `acp-agent.js:6444-6452,6603-6625`; `elicitation.js:94-256`]. hage's ACP gate takes only an
  `option_id` today, so it has no path for `answers` [S: `acp_client.py:67-100`;
  `daemon.py:960`].

### Print mode

Probe [M] (`claude -p --model sonnet --setting-sources project --strict-mcp-config --tools
AskUserQuestion,Read,Edit --output-format stream-json`, throwaway temp dir, no user settings or
hooks): the model called `AskUserQuestion`; the tool result was

> `<tool_use_error>Error: No such tool available: AskUserQuestion. AskUserQuestion is disabled
> for this session, in subagents as well as here.</tool_use_error>`

The model then asked the same questions in prose, and the turn ended `success`.

### A standing instruction

- Ways in: CLI `--append-system-prompt[-file]` (on resume, new text takes effect only after a
  compaction, or with `--system-prompt-snapshot off` [S: /cli-reference]) (terminal sessions hage starts:
  `claude.py:284-293`); ACP `session/new` `_meta.systemPrompt` as a string (replaces) or an
  object `{append: "…"}` (kept on the `claude_code` preset) [S: `acp-agent.js:7185-7205`];
  `CLAUDE.md` (the user's own file; hage does not write it); a `SessionStart` hook's
  `additionalContext` (hage installs claude hooks already) [S: /hooks, /memory].
- hage uses none of them today. The only spawn-time text is the handoff seed on the first
  prompt [S: `daemon.py:2405,2509-2518,2711-2730`].
- Probes [M], same flags as above, the instruction appended with `--append-system-prompt`:

  > When you need a decision or an approval from the user (which option to pick, whether to
  > commit, push, merge, delete, or go on), do not ask it in prose at the end of your reply.
  > Call the AskUserQuestion tool with clear options instead. Only use prose for plain
  > information.

  | Prompt | Without the instruction | With the instruction |
  |---|---|---|
  | "SQLite or Postgres? … decide with me" | 4 questions in prose | called `AskUserQuestion` (1 question, 4 options); after the `-p` error, prose |
  | "Add a CLI … argparse or click? … tell me if I should delete the old print line" | chose, ended with an offer in prose | chose argparse, ended "Tell me what arguments you actually want" in prose (a loose end) |
  | "Add greet(); do not commit or push" | no question | no question |

  So the instruction moved 1 of 2 decision turns to the tool, and none without it. The model
  decided small choices itself and still left an offer in prose. A few turns only; not a rate.
- Note [M]: in that call `questions` came as a JSON **string**, not an array. The tool was
  disabled, so its schema may not have been in force [I]; check the shape again where the tool
  is live.

## agy

- Tool `ask_question` [S: binary strings; M: `docs/research/agy-approvals.md` §5]:
  `questions[{question, options (≥ 2), is_multi_select}]`. The UI always adds a write-in. Tool
  text: "renders an interactive modal … Submit/Skip buttons. Execution is blocked until the user
  responds." Subagents do not get the tool [S].
- hage: **observe only** (`QUESTION_TOOL = "ask_question"`, `adapters/agy_hook.py:133-135,
  158-160,216-221`): the ask says "agy waits for an answer in its terminal"; `PostToolUse`,
  `PostInvocation` or `Stop` end it [S]. The hook payload does not carry the answer, and no hook
  reply can answer it [M: `agy-approvals.md:41-42,176-183`].
- `-p`: auto-answered "User Skipped" in 0.19 s; log line "Auto-answering ask_question at step %d
  with skipped=true" [M: `agy-approvals.md:185-187`; S]. hage drives created agy sessions with
  `--input-format stream-json --output-format stream-json` and no TTY
  (`adapters/agy.py:281-293`), so the same auto-skip is likely there [I]. agy has no ACP.
- A second client can answer: "Question at step %d was resolved by another client" (Remote
  Control) [S]. Not measured.
- Standing instruction: no system-prompt flag [M: `agy --help`]. Rules: `AGENTS.md`,
  `GEMINI.md`, `.agents/rules/*.md` (frontmatter `trigger: always_on`), global
  `~/.gemini/config/` and `~/.gemini/GEMINI.md|AGENTS.md`; 24,000 bytes per file, 20,000 tokens
  for all always-on rules [S]. A custom agent (`.agents/agents/`, `--agent`) has a
  `system_prompt` field [S]; whether it applies to the main agent is not checked. hage's own
  route is the first prompt (`-i` in a pane; the first stream-json message when driven).

## omp

- Tool `ask` [S: `@oh-my-pi/pi-coding-agent` `src/tools/ask.ts:56-80,773`]: `questions[{id,
  question, header?, options[{label, description?, preview?}], multi?, recommended?}]`; always
  adds "Other (type your own)". Setting `ask.timeout` (seconds) auto-picks the recommended or
  first option when it runs out [S: `ask.ts:176-181,870-875`].
- Registered only with a UI: `AskTool.createIf` returns null when `hasUI` is false;
  `hasUI = isInteractive || mode === "rpc-ui"` [S: `ask.ts:832-833`; `src/main.ts:1578`]. So no
  `ask` in `-p`, `json`, `rpc` or **`acp`** ("without enabling AskTool",
  `main.ts:411-419`) [S]. Probe [M]: `omp -p --tools read,edit,ask` fails with "Unknown tool in
  --tools: ask"; the list of valid tools has no `ask`.
- In `acp` mode, extension UI calls (`select`, `confirm`, `input`, `editor`) go to ACP
  `unstable_createElicitation`, but only if the client advertises `elicitation.form`; else
  `select` returns undefined and `confirm` false [S: `src/modes/acp/acp-agent.ts:273-300,
  386-410,2320-2325`]. hage advertises no elicitation, so today an extension `ui.select` in a
  created omp session gets nothing [I].
- hage: **observe only**. `hage_extension.ts` forwards `tool_execution_start` / `_end` for
  `ask` only, with `ctx.hasUI` [S: `adapters/hage_extension.ts:12,122,142-169`];
  `omp_hook.py:38-61,94-99` makes "omp waits for an answer in its terminal" and records the
  result when the tool ends. hage creates omp with `omp acp` (`omp.py:375-385`), where `ask`
  does not exist.
- Changed in 18.22.2 (measured 2026-12-18, #932): `omp acp` offers `ask`, and the model picked
  it over hage's `ask_user` in 3 of 7 runs. hage now turns it off in a session it starts
  (`omp_ask_off.yml`, `ask.enabled: false`) [M].
- Standing instruction: `--system-prompt`, `--append-system-prompt=<text|file>`
  (`src/cli/flag-tables.ts:166-169`); `.omp/SYSTEM.md` / `APPEND_SYSTEM.md` (used only with no
  CLI flag, `main.ts:858-881`); `AGENTS.md` (walk up); `CLAUDE.md`; rules with
  `alwaysApply: true`; extension `before_agent_start` can return `systemPrompt: string[]`
  (`src/extensibility/extensions/types.ts:726-731,1112-1115`); a tool's `promptGuidelines`
  (`types.ts:666`) [S].

## pi

- No built-in question tool (built-ins: bash, edit, find, grep, ls, read, write, powershell)
  [S: `@earendil-works/pi-coding-agent` `dist/core/tools/`]. Examples only:
  `examples/extensions/question.ts` (`question`) and `questionnaire.ts` (`questionnaire`). Both
  use `ctx.ui.custom(...)` and return "Error: UI not available" when `ctx.mode !== "tui"`
  [S: `question.ts:53-55,73`; `questionnaire.ts:94,110`].
- Headless: in print/json, `select` → undefined, `confirm` → false, `input` → undefined
  [S: `dist/core/extensions/runner.js:132-136`]. In `rpc`, `select` / `confirm` / `input` /
  `editor` go out as `extension_ui_request`; `custom()` returns undefined
  [S: `docs/rpc-extension-ui.md:14-89`].
- pi-acp runs `pi --mode rpc`; `select` becomes `session/request_permission` with one option per
  choice, `confirm` becomes yes/no; `input` / `editor` are cancelled ("not supported in ACP
  yet") [S: `pi-acp/dist/index.js:131,1301-1349`].
- hage: no question Ask. `pi_hook.py:21-28` handles only `session_start`; `pi_gate.ts` uses
  `ctx.ui.confirm` for permissions, which pi-acp turns into `session/request_permission`
  (`pi.py:87,103-117,366-377`) [S].
- Standing instruction: `--system-prompt`, `--append-system-prompt <text|file>`
  (`docs/cli.md:224-231`); `~/.pi/agent/AGENTS.md`, `SYSTEM.md`, `APPEND_SYSTEM.md`;
  `.pi/APPEND_SYSTEM.md` (needs project trust); extension `before_agent_start`; a tool's
  `promptSnippet` and `promptGuidelines` (`dist/core/extensions/types.d.ts:456-458,1101-1105`)
  [S].

## Recommendation

One instruction text for all agents, delivered by hage at spawn (not by editing the user's
`CLAUDE.md` / `AGENTS.md`), and only where the tool can reach a human through hage:

> When you need a decision or an approval from the user (which option to pick, whether to
> commit, push, merge, delete, or go on), do not ask it in prose at the end of your reply. Call
> `<tool>` with clear options instead. Only use prose for plain information.

| Agent | First make the tool reach hage | Then deliver the instruction |
|---|---|---|
| claude | Advertise `elicitation.form` in hage's ACP client and answer `elicitation/create` as a Question ask with `answers` (claude-agent-acp then enables `AskUserQuestion`). Terminal sessions already work. | ACP `session/new` `_meta.systemPrompt: {append: …}`; panes `--append-system-prompt` |
| omp | Advertise `elicitation.form` (the same change as claude) and give hage's extension a question tool that calls `ctx.ui.select` / `input`; omp's ACP sends it as `elicitation/create`. Or drive omp so its own `ask` registers (`rpc-ui`) | hage's extension: `before_agent_start` appends the text, or the tool's `promptGuidelines`; panes `--append-system-prompt` |
| pi | Register a `question` tool in hage's extension that calls `ctx.ui.select` (not `custom`): under pi-acp it becomes `session/request_permission` with one option per choice, which hage's gate already answers. Free text is lost (`input` is cancelled). | the tool's `promptSnippet` / `promptGuidelines`; or `--append-system-prompt` in the pi-acp wrapper (`pi.py:375`) |
| agy | No route for created sessions: stream-json auto-skips `ask_question` [I]. Terminal sessions show it, observe only. Revisit if Remote Control ("resolved by another client") can be driven. | first prompt for driven sessions; do not edit the user's rules files |

Until a tool path exists, an instruction makes things worse in created sessions: claude calls a
disabled tool and then asks in prose anyway; agy's question is skipped with no human answer.
Keep the Assistant's loose-end reading (#252) as the fallback in all cases: the probe shows the
instruction moves some, not all, questions.

## Open

- Rate of hold over many turns and models (2 decision turns is not a rate).
- Whether claude-agent-acp's `_meta.systemPrompt` is applied again on `session/resume` / `load`.
- agy driven stream-json: measure the auto-skip; check Remote Control as an answer route.
- omp: measure an extension question tool over ACP with `elicitation.form` advertised.
