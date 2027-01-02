# Agent messages

A session sends another session a message with `hage message send <to> <text>`. In hage web the
built-in `agent-messages` extension draws a wire from the sender's node to the recipient's, with a
count bead. A press on the bead opens a card with the pair's messages.

## Sub-features

- `am-help`: `hage message help` (and `-h`, `--help`) prints the usage from the extension's folder with no daemon: under a new `--home` it exits 0 and creates no home (#1261).
- `am-send`: `hage message send` as a session prints the new message id.
- `am-wire`: the Constellation has one wire for the pair, with the count on its bead.
- `am-wire-lanes`: the Lanes view has the same wire over the cards, from the sender's first card to
  the recipient's, with the count; a card scrolled out of view or in a collapsed group has none, and
  the toolbar's Message wires: Hide hides them.
- `am-card-scroll`: the card (`.am-card`) is the only scroller; the popover and the message bodies do not scroll.
- `am-card-size`: A− and A+ in the card's head change `--am-size` (13px at first) and keep it in
  `localStorage` `hage.agent-messages.cardSize`.
- `am-card-fold`: a message longer than 4 lines shows 4 lines and More; More shows it whole and becomes Less.
- `am-card-resize`: the card resizes from its corner; the size and the scroll stay across the poll's redraws.
- `am-terminal-standing` (#531): a session hage did not start gets the agent-messages standing
  text through hage's hook (claude and agy `SessionStart`, omp and pi `hage.ts`, cursor
  `sessionStart` with `additional_context`, in `~/.cursor/hooks.json`; OpenCode through hage's
  plugin `hage_plugin.ts`).
- `am-held-prompt` (#923): claude-agent-acp holds a driven claude's prompt open while a background
  subagent of the turn runs. After the turn's cost `usage_update`, a message goes into that prompt
  at once (`delivered`), not `held (in a turn)` until the subagent ends.
- `am-background-subagent` (#936): after a claude session's prompted turn ends, the steps of its
  background subagent open no turn. The row stays `turn: idle`, the prompted turn's Result stays
  (`attention: unseen-result`), and a message to it is `delivered` at once with `why` null. After
  the Result is seen, the node and the Lanes card glow mint (Job), and the card is in Idle. The
  hand-back is a normal `from=agent` turn (lime only).
- `am-clear-held` (#937): `hage message withdraw <id>` as the sender and `hage message discard <id>`
  as the recipient each stop a held message, also one that wants no reply; the resumed recipient
  gets only the messages still held.
- `am-tab`: the session panel's **Messages** tab (setting `messagesTab`, on by default) lists the
  messages to and from the session, with the refused sends. Not driven by a script.
- `am-refuse`: the panel switch **Do not accept agent messages** refuses a send to that session
  with the reason. Not driven by a script.
- `am-turn-marks`: an Activity turn shows `✉ agent message from …` (the turn a message started) or
  `sent N: …` (the messages the turn sent). Not driven by a script.
- `am-deliver`: hage web has **Deliver now** (**Try again** on a failed one) and **Discard** on a
  message that is not delivered. Not driven by a script.
- `am-idle-compaction` (#1289, #1295): a claude turn that the adapter starts for its own idle
  `/compact` ends when the compaction reports, so a message to the session is `delivered`, not
  `held (in a turn)`.
- `am-reply`: `hage message reply <id>` answers a message; `--reply-wanted` (on `send` and `reply`)
  asks for an answer; `send` also takes `--wake`. Not driven by a script.

## How to get to it (user POV)

- CLI: `hage message send <to> <text>` from inside a session.
- Page: the Constellation; press the bead of a wire. Or the Lanes view: `"$VH" shot am-wire-lanes "/?view=lanes.lanes" 6000`.

## Driving it with vh

Preconditions: the baseline in `README.md`.

- Make two codex sessions: `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name am-from`, then the
  same with `--name am-to`. For `am-wire-lanes`, first run `"$VH" hage task new "wire demo"` and give
  `am-to` also `--task wire-demo`.
- Send as `am-from`: take its `agentSessionId` from `"$VH" rpc session.list '{"tempCwd":"show"}'`
  and append `CODEX_THREAD_ID=<that id>` to `$HV_ROOT/extra.env` (as in `assistant.md`). Then
  `"$VH" record am-send "$VH" hage message send am-to "echo:short one"`. Send 3 or more, one of 10 or more lines.
- Drive the card: `. "$HV_ROOT/instance.env"; timeout 120 node .agents/skills/verify/scripts/agent_messages_card_shots.mjs "$PORT" "$(mktemp -d)" "$EVIDENCE"`.
  It prints the scroll, size, fold and resize facts as JSON and writes `card-1-open.png` to `card-4-resized.png`.
  Use a fresh instance (the baseline: no other sessions). On a crowded fleet the first wire bead
  can sit under the header, and the click hits **New** (a bead at y=90 on 16 sessions: no popover).
- `am-wire-lanes`: the recipient must be in a task before you set `CODEX_THREAD_ID` (`--task` as in
  the first step, or `"$VH" hage assign am-to wire-demo` as the human). Send to it, then `. "$HV_ROOT/instance.env"; timeout 180 node .agents/skills/verify/scripts/lanes_wires_shots.mjs "$PORT" "$(mktemp -d)" "$EVIDENCE" lw`.
  In Swimlanes it shoots 1600 px (a wire), 1000 px (a card out of its row: no wire), the row scrolled the
  other way, and Message wires: Hide, and writes `lw-report.json` with each card's middle and its row's edges.
  `hage new` prints the `agentSessionId` line on stderr.

- `am-terminal-standing`: `"$VH" hage hook install --agent <agent>` for claude, agy, omp and pi
  (the instance's scratch `HOME` gets the entries; under `record`, write `"$VH" hage`, never a
  bare `hage`). Run the installed `SessionStart` command from
  `$HV_ROOT/home/.claude/settings.json` (and from the `hage …` group of
  `$HV_ROOT/home/.gemini/config/hooks.json`) with `sh -c`, the agent's stdin JSON
  (`session_id` / `conversationId`) and `env -i PATH=… HOME=$HV_ROOT/home`: it prints the reply
  with the text. With `HAGE_STARTED=1` the claude one prints nothing. For omp and pi, load
  `$HV_ROOT/home/.<agent>/agent/extensions/hage-*.ts` with `bun app/tests/fake_omp_host.ts` and
  send one `before_agent_start` line; bun does not exit, as the extension keeps its daemon
  connection, so put `timeout 10` before it. Put `/usr/bin` first in `PATH` once, so the shim
  also runs on macOS's own `python3` (3.9). `"$VH" hage doctor` shows "Standing text in <agent>
  sessions hage did not start" as ok. A real agent in the scratch `HOME` is not logged in
  (claude 2.1.311: "Not logged in"), so the model side is not proven there.

- `am-held-prompt` (real claude, fake codex sender; about 4 min and a few cents of haiku): plain
  `"$VH" up`, then link the keychain as for real agy (`SKILL.md` Gotchas) so the driven claude
  signs in; `unlink` it before `down`. `"$VH" hage new --agent claude --cwd "$HV_ROOT/work" --name
  am-to --mode bypassPermissions --model haiku`, and `am-from` on codex as above. Prompt `am-to`:
  `Use the Agent tool with run_in_background set to true. The subagent must run this one Bash
  command in the foreground, with the Bash timeout parameter 240000: python3 -c "import time;
  time.sleep(170)" and then reply done. Do not wait for the subagent. End your turn right after you
  start it, with one short line.` `hage prompt` waits for the held prompt, so put `timeout 25`
  before it; the turn goes on. The held state: `$HV_ROOT/h/journals/<id>.ndjson` has a
  `usage_update` with `cost` and no `turn_ended`, and the `session.list` row has `turn: running`.
  Then send as `am-from` and read `"$VH" hage message show <id> --json`: `delivery: delivered`,
  `deliveredAt` within 1 s of `sentAt`, and the journal has the message as a `user_message_chunk`
  and a reply with its own cost update before the subagent's end. `turn_ended` comes 3 to 5 s
  after the subagent ends. On b3bc6f7 (before the fix) the same walk reads `held (in a turn)` and
  is delivered only after that `turn_ended` (2026-12-18, claude-agent-acp 0.89.1, claude 2.1.311).
- `am-background-subagent` (fake claude, fake codex sender; about 4 min, no model calls): after
  `"$VH" up`, put a `claude-agent-acp` wrapper in `$HV_ROOT/bin` that runs `python3
  <worktree>/app/tests/fake_claude_acp.py --steering --log=$HV_ROOT/fake-claude.jsonl`, `mkdir -p
  "$HV_ROOT/work"`, and make `sender` on codex and `helper` on claude, both with `--cwd
  "$HV_ROOT/work"`. `timeout 25 "$VH" hage prompt helper helper` (the fake's `helper` verb: a
  background `Agent` call and its subagent in the transcript, then one subagent `tool_call` every
  3 s). After 8 s the `session.list` row reads `turn: idle`, `attention: unseen-result`, and
  `subagents` has `Survey the repo`, `state: running`, `background: true`. Read the glow from the
  DOM, not the pixels: `[data-glow]` on the bloom, with the session id from the nearest
  `[data-key]` (Constellation) or `[data-session]` (Lanes card). It reads `result`. Open the panel
  from the Lanes card (a `scripts/page_steps.mjs` step `press:.lcard|helper`; the footer reads `idle · waits for a prompt`); then
  both views read `job` and the card's `.fam` has `data-lane="idle"`. As `sender` (append
  `CODEX_THREAD_ID`, see Gotchas), `"$VH" hage message send helper …`, then `"$VH" hage message show <id>
  --json`: `delivered`, `why` null, `deliveredAt` 7 ms after `sentAt` (2026-12-20). The message's
  short turn makes a new Result, so both views read `result` again until it is seen. `touch
  "$HV_ROOT/home/helper-release"`: the journal has `turn_started from=agent` at the
  `usage_update`, and both views read only `running`. Before the fix (the prototype on
  `dce0f95`, 2026-12-18) the first subagent step opened a `from=agent` turn: the row read `turn:
  running`, the Result left, and the message was `held (in a turn)` until the hand-back ended.
  With `$HV_ROOT/home/helper-quiet` also there at the release, the subagent ends with no
  hand-back: Lanes drops the mint at its next 2 s poll, and an open Constellation at the daemon's
  next sweep (60 s at most), whose hint names the row.
- `am-idle-compaction` (fake claude, fake codex sender; about 1 min, no model calls): the
  `claude-agent-acp` wrapper as in `am-background-subagent`, without `--steering`; `sender` on
  codex and `lead` on claude. `timeout 25 "$VH" hage prompt lead "idle compaction"` (the fake's
  verb: 0.3 s after the turn's end, the adapter's own idle `/compact`, with no `usage_update` that
  has a cost). After 3 s the journal has `turn_started from=agent`, the `Compact conversation`
  calls, and `turn_ended stopReason=end_turn` right after the `tool_call_update` with
  `rawOutput.trigger: "idle"`; the row reads `turn: idle`. As `sender`, `"$VH" hage message send lead
  "status?"`, then `"$VH" hage message show <id> --json`: `delivered`, `why` null, `deliveredAt` 5 ms
  after `sentAt`. On 02bf4c0 (before the fix, same fake) the row reads `turn: running`, no
  `turn_ended` comes, and the message stays `held (in a turn)` (2027-01-02, #1289). The verb
  `failed idle compaction` sends the failed report instead (`status: "failed"`,
  `rawOutput.error` `Error during compaction: ...`, no trigger): the same results, with `turn_ended` right after that report
  (#1295). The verb `background compaction` starts claude's own run 0.3 s after the prompt's
  end, with a failed automatic compaction (the bare error) and a tool call after it: one
  `turn_started from=agent` and no `turn_ended`, the row reads `turn: running`, and the
  message stays `held (in a turn)` (#1301). The verb `failed own run` sends a run of claude's own
  that fails with no model reply: the same results as `failed idle compaction`, with `turn_ended`
  after its error text. On 7058d8a (before the fix) no `turn_ended` comes (2027-01-02).
- `am-clear-held`: `am-to` needs one turn first (`"$VH" hage prompt am-to "echo:first turn"`), else
  its resume fails with `codex saved no conversation`. `"$VH" hage stop am-to`, then send three
  messages as `am-from`. As `am-from`, `withdraw` the first (`<id> withdrawn`; `discard` is refused:
  `only the recipient of <id> discards it`). Change the `CODEX_THREAD_ID` line to `am-to`'s id and
  `discard` the second (`<id> discarded`). As the human, `"$VH" rpc session.resume
  '{"sessionId":"<am-to s_ id>"}'`. `"$VH" hage message ls` then reads `failed (withdrawn before
  delivery)  reply withdrawn`, `discarded` and `delivered`, and `"$VH" hage watch am-to --no-follow`
  shows only the third as a turn. A `withdraw` of the delivered third as `am-from` exits 1 with
  `<id> is delivered and wants no reply: there is nothing to withdraw`.

## Gotchas

- The scroll check after a resize proves something only when the card overflows at that size; the
  script sets 700×250px first.
- With `CODEX_THREAD_ID` in `extra.env`, the CLI is that agent session. `"$VH" hage assign am-to …`
  then exits 1 with `hage assign changes only your own session`.
- A card dragged larger than the room under it runs past the window's edge: hage places a popover
  only at open.
