# A true steer for omp

Question (#152, feeds #145): can hage send a **true steer** to an omp session: add a message to
the running turn, with no new turn and no cancel? Over ACP, omp 17.4 has none: a mid-turn
`session/prompt` cancels the running turn. Two routes:

1. the hage omp extension: `pi.sendUserMessage(text, {deliverAs: "steer"})` over the socket it
   already holds to the daemon;
2. `omp --mode rpc` (`steer`, `follow_up`) in place of ACP.

Measured 2026-10-11 on omp 17.4.0 (`omp acp`, model from the user's config, `openai-codex`).
Sources: `~/.bun/install/global/node_modules/@oh-my-pi/pi-coding-agent/src/` (paths below are
relative to it) and pi 0.80.3 docs (`/opt/homebrew/lib/node_modules/@earendil-works/pi-coding-agent/docs/`).

Tags: **[O]** observed in a run below · **[R]** read in a primary source (path given) ·
**[I]** inferred.

---

## Answer

**Route 1: yes.** An extension loads under `omp acp`, and its `pi.sendUserMessage(text,
{deliverAs: "steer"})` lands in the running ACP turn: one `session/prompt`, one
`stopReason: end_turn`, no cancel. The steer joins after the `toolResult` of the tool batch in
progress, and the model acts on it [O]. **hage should take this route** and keep ACP.

**Route 2: possible, but not worth it.** `omp --mode rpc` has `steer` and `follow_up` commands
[R], but hage would lose the ACP permission gate (`session/request_permission`), the
`session/update` stream that the omp driver and the bridge already read, multi-session per
process, and `session/load` / `resume` by id. hage would need a second omp driver for one feature.

## 1. The extension route, measured

Setup [O]: a probe extension (`-e steer-probe.ts`, with `--no-extensions` so the user's real
`hage.ts` did not load and did not touch the live daemon) listens on a Unix socket and calls
`pi.sendUserMessage(msg.text, {deliverAs})`. A raw JSON-RPC client starts `omp acp
--approval-mode=yolo`, sends `session/new`, then a prompt: *"Use the bash tool to run exactly
`sleep 10; echo slept`, then reply with one short sentence with its output."* 1.5 s after the
first `tool_call` update, it sends *"Also: end your final answer with the word PINEAPPLE."*
through the socket. Three runs, one session each.

| Run | When sent | What the extension saw | What the ACP client saw | Result |
|---|---|---|---|---|
| `steer` | during `sleep 10` | `session_start` with **`hasUI: true`**, `sessionId` = the ACP `sessionId`; after `tool_execution_end`: `turn_end`, `turn_start`, `message_end role:user steering:true` (the steer), then the model's turns, one `agent_end` | one `session/prompt` response, `stopReason: end_turn` at 26 s; final text "The output was `slept`. PINEAPPLE" | **true steer** [O] |
| `followUp` | during `sleep 10` | the model finishes ("The output was `slept`."), then `message_end role:user` (no `steering` flag), more model turns, one `agent_end` | one `session/prompt` response, `end_turn` at 41 s; streamed text ends "PINEAPPLE" | **queued at the end of the same ACP turn** [O] |
| `idle` | 4.5 s after the prompt response | `agent_start`, the steer (`steering: true`), a full run with an edit tool call, "…PINEAPPLE", `agent_end` | **nothing**: no `session/update`, no response; update count unchanged over 25 s | **a hidden run** [O] |

Facts from the runs:

- The extension loads under `omp acp` and its context has `hasUI: true` [O]. Source: ACP mode
  calls `extensionRunner.initialize(…, uiContext, "rpc")` with an ACP elicitation UI context
  (`modes/acp/acp-agent.ts:2320-2424`), and `hasUI()` is `uiContext !== noOpUIContext`
  (`extensibility/extensions/runner.ts:879-881`) [R]. So `hage_extension.ts`'s
  `if (ctx?.hasUI !== true) return false` lets it connect under ACP too.
- Discovery of `~/.omp/agent/extensions/` is the same in every mode; only `--no-extensions` or a
  trusted-extension list turns it off (`main.ts:1180-1191`) [R]. hage's `omp acp` argv
  (`adapters/omp.py` `_argv`) passes neither, so an installed `hage.ts` already loads in every
  omp that hage starts and holds a socket to the daemon [I from R; not run, to keep the live
  daemon clean].
- The extension's `sessionId` equals the ACP `sessionId` [O], so the daemon can match the held
  connection to the session it drives.
- ACP sends **no `user_message_chunk`** for the steer, nor for the prompt [O: 0 in all runs].
  hage must show the steer itself (it knows the text); the transcript marks it
  `"steering":true,"attribution":"user"` [O], which the turn scan already reads.
- A steer sent while omp is idle starts a run outside any `session/prompt`. ACP forwards session
  events only through the subscription that `prompt()` opens (`acp-agent.ts:731-733`) [R], so
  the client sees nothing [O]. The run is written to the transcript.

Mechanism [R]: `sendUserMessage(…, {deliverAs: "steer"})` → `#queueUserMessage(…, "steer")` →
`agent.steer({role: "user", steering: true, attribution: "user"})`, then
`#scheduleIdleQueueDrain()` (`session/agent-session.ts:6372-6403`, `6008-6046`). The agent loop
takes the steering queue after each tool batch. ACP wires the extension's `sendUserMessage` to
`record.session.sendUserMessage` (`acp-agent.ts:2352-2354`). The mid-turn `session/prompt`
cancel is `acp-agent.ts:682-703` (`#beginCancelCleanup`).

### What hage must do (for #158)

- Send a steer down the held extension connection only while hage's ACP turn runs. The
  connection today is one-way (the extension writes, the daemon only replies). It needs a
  daemon → extension message (for example `session.steer {text}`) that the extension answers.
- In the extension: check `ctx.isIdle()` first. If idle, reply "idle" and do not send; the
  daemon then sends a normal `session/prompt`. If busy, `pi.sendUserMessage(text, {deliverAs:
  "steer"})` and reply "queued".
- A small race stays: "a steer/follow-up can land after the agent loop's final queue poll"; then
  `#drainStrandedQueuedMessages` runs it when the session settles (`agent-session.ts:745-751`)
  [R], as a run that ACP does not show (the `idle` run above) [O]. The extension can see it (`agent_start` with
  no ACP prompt) and report it, so hage can mark the steer "ran after the turn" and reload the
  transcript.
- The extension must be installed (`hage hook install --agent omp`). Without it, Send during a
  turn stays "interrupts the turn, then sends". hage could also pass `-e <its file>` on its own
  `omp acp` argv, but then an installed `hage.ts` loads twice [I].
- An ACP Interrupt still works (`session/cancel`). A user steer that has not landed when the
  turn is aborted stays in omp's queue: abort leaves "any queued steer/follow-up" in place and
  skips the stranded drain, and "an explicit prompt flushes it" (`agent-session.ts:6687-6690`,
  `751-765`) [R]. So it joins the next `session/prompt`. hage should say so on the steer
  ("sent with your next prompt") or keep the text and let the person send it again [I].

## 2. The RPC route, read from source

`omp --mode rpc` is JSONL over stdio, one session per process [R `modes/rpc/rpc-mode.ts`].
Commands include `prompt` (with `streamingBehavior: "steer" | "followUp"`), `steer`,
`follow_up`, `abort`, `abort_and_prompt`, `new_session {parentSession}`, `switch_session
{sessionPath}`, `branch {entryId}` (`modes/rpc/rpc-types.ts:30-93`). `steer` calls
`session.steer` → the same `#queueUserMessage(…, "steer")` (`rpc-mode.ts:1041-1049`). Every
session event goes out raw (`rpc-mode.ts:953-955`), so an idle steer would be visible there.

What hage would lose by leaving ACP:

| | ACP (now) | RPC |
|---|---|---|
| Permission gate | `session/request_permission` with the tool call and allow/reject options; the gate wraps tools only when an ACP bridge is present (`session/session-tools.ts:613-660`) | no ACP gate. omp's tier gate asks through `uiContext.select(<formatted prompt>, ["Approve","Deny"])` (`extensibility/extensions/wrapper.ts:306-338`), which RPC sends as `extension_ui_request` `select`: free text, no structured tool call, no allow-always. And `--approval-mode=always-ask|write` turns on the tier gate that denies bash, write and eval (see `adapters/omp.py` `_argv`) |
| Stream | `session/update` (`agent_message_chunk`, `tool_call`, …), shared with claude and pi drivers | omp's own `AgentSessionEvent`s; a new mapper |
| Sessions | many per process; `session/load`, `resume`, `fork`, `list`, `close` (`agentCapabilities.sessionCapabilities`) [O] | one per process; resume by `--resume`/`switch_session` path |
| Fork | hage forks omp by file copy (`omp_fork_copy`), not over ACP | same; `branch`/`new_session {parentSession}` also exist |
| Steer | through the extension (above) | `steer` command |

So RPC buys only the steer, which the extension already gives over ACP.

## 3. Foreign live omp and pi sessions (for #160)

The same extension runs inside every omp TUI and every pi TUI that has it installed, and holds a
socket to the daemon (`adapters/hage_extension.ts`). In the omp TUI, the extension's
`sendUserMessage` calls the same `session.sendUserMessage` (`modes/controllers/extension-ui-controller.ts:1195-1199`)
[R], so a message from hage goes through the TUI's own process: it is **one writer**, not a
second one, and the TUI shows it. pi documents the same API: `deliverAs: "steer"` during
streaming, and "when not streaming, the message is sent immediately and triggers a new turn"
(pi `docs/extensions.md:1376-1400`) [R]. Not measured on a live TUI.

What this means [I]:

- Driving a live foreign omp or pi session through the extension does not break "hand over,
  never share" (ADR 0002): the TUI's process stays the only writer. It is a third option next to
  **Take over** and **Fork into hage**: **Send to its terminal**.
- hage gets no ACP stream from it. It must read the turn from the extension's events or from the
  transcript, and it has no ACP gate there (omp's own dialog still decides; hage observes).
- An idle send starts a turn the person at the terminal sees. A steer during a turn joins it.
- Only with the extension installed; pi with it only for liveness today (`pi_hook.py`).

## Cleaned up

- Processes: three `omp acp` processes started by the probe (pids 98824 and two later runs);
  each exited on stdin EOF (exit 0). No daemon was started.
- Session files: the folder `~/.omp/agent/sessions/--private-var-folders-…-hage152-work--/`
  with the three transcripts and their side folders (session ids `01a12b16-…`, `01a12b17-…`,
  `01a12b18-…`). omp's own indexes (`agent.db`, `history.db`) were not edited.
- Scratch: `$TMPDIR/hage152/` (scripts, logs, the work dir with its `KNOWLEDGE.md` that the
  model wrote under the user's global instructions).
