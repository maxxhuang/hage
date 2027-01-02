# Toad views

hage shows a driven session in Toad through `hage acp-proxy`: in hage web's Conversation tab
(textual-serve) and in Watch in Herdr (a terminal). Both start Toad with hage's patch
(`app/src/hage/web/toad_patch/sitecustomize.py`) on `PYTHONPATH`. With the patch, a closed tool
card builds its content only when it opens (#559), and Toad paints a replay that `acp-proxy`
marks (`_meta.hage.replay`) once per 0.25 s slice, not once per update (#561). The replayed
history does not change.

## Sub-features

- `toad-assistant-marks` (#658): current Assistant quotes show their category colour on the
  matching turn in web Toad before selection. An unmarked reply stays plain. Opening a Result
  keeps its mark until the next turn; late and removed items update an open or kept view.
  Selecting and copying the reply keeps its text.
- `toad-cards-closed`: after the replay, each tool card shows its title and status, and builds no
  content widget while it is closed.
- `toad-cards-open`: an opened card says `Loading details…` first, then shows all of the output.
- `toad-cards-input`: a prompt typed in that Toad reaches the agent once, with the exact text.
- `toad-handoff-replay` (#731): a seeded child's first turn shows its handoff line. An extension's
  or agent's turn is a completed card whose text starts with the line, placed before the turn's
  reply; a person's first prompt gets the line before it. A later turn shows neither.
- `toad-cards-web`: in the Conversation tab, a closed card shows no output; a click on its title
  shows it.
- `toad-click-focus` (#1027): a click on the input bar of the shown Toad gives it the keys, also
  after a press on a panel resize grip whose release never reaches the page (a right-button press,
  or a left drag that loses its pointer capture). A left drag with its release resizes the panel,
  and the size stays after a reload.
- `toad-replay-latest` (#746): a Toad that hage starts (web Conversation tab, Watch in Herdr)
  draws the replay's last part first and takes input when it shows (`#hage:ready`, the trace's
  `told`); the older history fills in above it in steps, with a **Loading older history…** line
  at the top until `fillDone`. A prompt typed meanwhile is sent once, and the final widgets equal
  a top-to-bottom replay's. Other ACP clients see the same order as before.
- `toad-replay-slices` (#561): a long replay grows on screen in steps and ends with no hold on
  Toad's repaints; live output, a dialog or an error paints at once; a replay with no end mark,
  an agent that ends halfway, a raised error, a stuck step (2 s) or a cancelled conversation
  never leaves the screen frozen.
- `toad-views-kept` (#563, #743): hage web keeps 5 views by default across all browser tabs
  (**Kept conversations**), the one on show included. A view you leave, or a tab you close,
  parks: its Toad keeps running, and a later tab that opens the session takes it back with no
  replay (`toad-views-reattach`). Past the count, the hidden view left longest ago ends; it does
  not reconnect by itself, and its server stops 30 s after its last view ends. Settings **Keep a
  hidden conversation** (`convKeepMinutes`, 1 to 240 minutes, empty by default) also ends a view
  left out of sight that long (trace reason `evicted-expiry`).
- `toad-views-reattach` (#743): `conversation_reattach.mjs` (see "Driving it with vh") proves the
  count across tabs, the reattach of a parked view with exact typed input once, and two tabs on
  one session. Its `reattach-run.json` lists each check; the screenshots show the redraw, and its
  `cleanup` lists the process groups (server, proxies, apps) before and after each open of
  A…F,A. `scripts/web_stop_check.sh` records the exact pids of the servers, proxies and apps,
  stops only the `hage web` pid (TERM), and reports which recorded pid is still alive (`stop-check/`).
  `scripts/toad_group_end_check.sh <session> view|webstop|sweep` (#982) pauses (SIGSTOP) a server's
  `toad` app, kills only its leader, ends the server one way, and exits 1 when a process of its group outlives it.
- `toad-views-pause` (#1000): a parked view and the spare outlive a pause of hage web or of a Toad
  server, as after a slow wake from sleep. `scripts/toad_stall_check.sh <web|toad|all> <seconds>
  <A,B,C>` parks a view of each session, pauses by exact pid (SIGSTOP) the hage web pid, the
  process group of each Toad server, or both, then resumes them (SIGCONT). After 40 s it checks that
  each server and a spare still run, and that a reopen of each session gets the same view url. It
  exits 1 on a lost view, on no spare, or when a Toad server that ran before the pause is gone.
  Use `web 40` (more than Toad's 15 s ping and 7.5 s pong wait) and `toad 50` (more than hage
  web's 20 s ping and 20 s pong wait). Give each run new sessions: the open waits for the replay
  end, which a kept view does not show again.
- `toad-views-refill` (#744): after a hage web restart (`vh restart-web`), the first tab's report
  refills the free kept slots with the sessions opened last, most recent first, one at a time, and
  never a used view or an agent start. `conversation_refill.mjs` (see "Driving it with vh") proves
  three A, B, C refilled and B taken with no replay and exact input once (`refill-run.json`). A
  refill waits until a click's Toad takes input, so it does not overlap that start. Interleaved
  pairs (refill round, then control round with an empty list) measure a click on a session not on
  the list: the refill click p50 is not slower than the control p50 beyond the run-to-run spread.
- `toad-views-pressure`: past the owned Toad memory limit (`HAGE_CONV_PRESSURE_MB`, else the
  Settings field **Memory for kept conversations**, else a tenth of RAM from 1 to 4 GiB;
  `memory_limit_mb` in `app/src/hage/web/retention.py`) of owned Toad RSS, hidden views of any
  browser tab end first; the view on show never ends. A tab that reports once a minute (hidden)
  still gets its ends, and a closed tab's views do not count as freed.
- `toad-views-recycle` (#747): a hidden view ends as `recycled` when its app and proxy reach
  `RECYCLE_RSS` (2x) of their first-paint memory, or the median of its last `PROBE_WINDOW` latency
  ratios is over `RECYCLE_LATENCY` (2x) (#779). Hidden views are probed in rounds: every
  `PROBE_EVERY` seconds a resize goes to each hidden view at once, and a view's ratio for a round
  is its latency over the median latency of the other views in that round (floor 100 ms). The
  spare is in no round, so a single hidden view is never recycled for latency. In `views.jsonl`,
  `base` and `current` are from the last round that gave the view a ratio, while the trigger is the
  median of its last three ratios. A view gets no ratio in a round where the median latency of
  the others is at least `RECYCLE_SLOW_ROUND` (2x) the quietest round median of the last 60
  rounds, so a load on the whole machine recycles no view for latency. The shown view is never
  recycled, and a draft survives.
  The next open is cold, with trace reason `recycled`. Recipe: `"$VH" up --env HAGE_TRACE_OPENS=1`, five codex
  sessions, one browser tab (Kept conversations default 5) that visits each session in turn;
  `views.jsonl` gives `appMb` and `probeMs` per view.
  `scripts/conversation_soak.mjs` drives the tab and the prompts for a long run.
- `toad-views-spare` (#745): a cold open of a session with no kept view takes hage web's spare
  Toad (trace `server: spare`, `view: spare`); the spare's bind writes the session's cwd, env and
  open id; a second tab on the same session gets its own view; `HAGE_CONV_SPARE=0` turns it off.
  Its gate (keep the spare only if it saves >= 0.4 s p50 on the small session): two instances, one with
  `HAGE_CONV_SPARE=0`; `conversation_trace.mjs` with the small session and a filler session, one
  call per open, a 35 s gap (the server's idle grace). A rapid switch is proven by
  `scripts/conversation_rapid.mjs` (see "Driving it with vh").
- `toad-open-trace` (#742): with `HAGE_TRACE_OPENS=1`, each Conversation open writes one record
  to `$HAGE_HOME/trace/opens.jsonl` with the marks of the page, hage web, the Toad app and the
  proxy, and the reason the view was cold; without it, no `trace/` folder appears. An open that
  takes no input in 90 s is sent with outcome `failed`; a late ready then sends a second `ready`
  record for the same open (#1186).
- `conversation-recent` (#562): the recent-text read asks `session.watch` for at most
  `RECENT_BYTES` (256 KB) and stops when the browser leaves the view first.
- `toad-load-look`: the recent text looks as Toad will show it, so the hard cut to Toad does not
  show. It takes the colours of the Toad theme in use (`ui.theme` in `$HAGE_HOME/toad/config/toad/toad.json`;
  default `dracula`; the table is `app/src/hage/toad_themes.json`, from the repo root's `scripts/toad-themes.py`).
  For a reply taller than the panel, set `CONV_H` (px) for
  `toad_load_look.mjs`; its `rowsDump` gives each Toad row's style `spans`. To prove another theme, write `{"ui": {"theme": "nord"}}` there before the session's first view.
  Same background (`#282a36` in dracula, also at the iframe's edges, with no native scrollbar), text and
  prompt-block colours, font (Roboto Mono, textual-serve's face, served by hage from `static/fonts/`, so it shows
  before the frame URL exists), size and cell (xterm.js's, at DPR 1 and 2), the prompt block and the reply at
  the same x and row, the same wrap points, the reply's Markdown in Toad's colours and cells (headings, bold,
  inline code, lists, quotes, fences, rules; colours from the repo root's `scripts/toad-themes.py` (`just toad-themes`), which draws
  Toad's Markdown widget headless in each theme; the H1 on the same cells; a fence's syntax colours per token, a
  labelled and an unlabelled fence alike (hage web picks the lexer as Textual's `highlight()` does,
  `hage/web/fences.py`); a table no box), and the status line on one line so the slot does not
  move. What still changes at the cut: Toad's input box, status bar, footer, scrollbar thumb and
  hage's `history above; live from here` mark. The web Toad shows no "connected" toast (#602):
  with the fix, no frame repaints after about 0.2 s; without it, a frame at about 0.5 s shows it.

## How to get to it (user POV)

- Page: pick a session that hage drives, open the panel's **Conversation** tab, and click a tool
  card's `▶` line.
- Terminal: **Watch in Herdr** with Settings → Terminal view **Toad**. Never from an instance
  (Herdr is the user's real terminal): the headless Toad below runs the same command and patch.

## Driving it with vh

Preconditions: the baseline in `README.md`, and `toad` on `PATH` (`vh` keeps your `PATH`).

- **Assistant mark.** Create a fake codex session and send `echo:Shall I run the tests?`.
  Open its Conversation tab after the Assistant detects the offer. Check the coloured reply and
  plain neighbouring text, then select and copy the reply. Repeat with the same quote in an
  earlier turn and check that only the current turn is marked.

- **A tool-heavy session.** `S=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name cards | tail -1)`,
  then `"$VH" hage prompt "$S" output:2000` a few times. The fake codex runs a command with 2000
  output lines and `OUTPUT_END`.
- **Headless Toad.** From the worktree root:
  `PYTHONPATH=app/src/hage/web/toad_patch "$(head -1 "$(command -v toad)" | cut -c3-)" .agents/skills/verify/scripts/toad_tool_cards.py "$S" "$EVIDENCE" "Exact input 559, with a comma"`.
  `toad-cards.json` has `builtWhileClosed: 0` and `loadingAtOpen: true` for each card,
  `openTail` ends in `line 2000\nOUTPUT_END`, and `receivedPrompt` is a list that holds the typed text. The
  fake codex's log (`$HV_ROOT/fake-codex.jsonl`) has that text in one `turn/start`. When the log lacks
  it, the script falls back to `hage watch`, and `receivedPrompt` is the string
  `"hage watch: the prompt once"`.
- **Refill after a restart.** Create sessions A, B, C, a refill click session and a control click
  session (`vh hage new` and one `vh hage prompt` each). Then `VH=<worktree>/.agents/skills/verify/scripts/vh HV_ROOT=... node
  .agents/skills/verify/scripts/conversation_refill.mjs <port> <chrome dir> <evidence dir>
  <h/trace/opens.jsonl> <fake-codex.jsonl> A,B,C <refill sid> <control sid> <pairs>`. The
  refill click session and the control click session are never on the list when clicked. It restarts hage web with
  `"$VH" restart-web` (the daemon and the sessions stay; the page loads again with the new token),
  and writes `refill-run.json`. Needs `HAGE_TRACE_OPENS=1` at `vh up`.
- **Conversation tab.** `node .agents/skills/verify/scripts/toad_web_cards.mjs "$PORT" "$S" <scratch chrome dir> "$EVIDENCE"`.
  `closed rows` has `▶ 🔧 exec_command ✔` and no `line …`; after the click, `open rows` has
  `line 2000` and `OUTPUT_END`. Look at `web-closed.png` and `web-open.png`.
- **Seeded child's replay (#731).** A codex parent with `echo:` prompt, then
  `"$VH" hage new --agent codex --parent <parent> --start seed --name <child>`. Send the child an
  agent message as the parent (`CODEX_THREAD_ID=<parent's agentSessionId>` in `$HV_ROOT/extra.env`,
  then `"$VH" hage message send <child> echo:…`; after it, remove only the `CODEX_THREAD_ID` line,
  since the file also holds the `vh up --env` values that `vh restart-web` reads again). Let its turn end, then
  `"$VH" hage watch <child> --no-follow` (the handoff line sits under the `▶ (extension)` turn) and
  replay it through `"$VH" hage acp-proxy <child>`: an ACP client sends `initialize`, then
  `session/load`, and reads the `session/update` notifications until the reply. The update list
  is what Toad reads. The extension turn is a `completed` tool card whose text starts with the
  handoff line, and the replay ends with `history above; live from here` (a trimmed replay ends with
  `the latest history above (hage acp-proxy --full-history shows all); live from here`, one from a
  compaction with `history from the latest compaction above (…); live from here`). A second, typed turn
  shows its text with no card and no handoff line.
  The fake codex answers only a prompt that starts with `echo:` or `say:`, and an agent message's prompt starts
  with the hage wrapper, so that turn gets no reply: check the card's place before the next typed
  turn and its reply instead.
- **Speed and content, without hage.** `uv run --directory app python tests/bench_toad_replay.py`
  times Toad with and without the patch on the same short and large histories (interleaved, 5
  samples). It prints the median and range, Toad's peak memory, and the tool calls whose fields
  differ. The negative control must name `call-7`. Builds `eager,lazy,batch` by default;
  `--slices 0.1,0.25,0.5` times `batch` per slice, and `--fixture UPDATES.json --cases ""` times a
  local capture (a JSON list of ACP updates; keep it out of the repo).
- **Replay slices and faults, without hage.** `tests/test_toad_replay_batch.py` runs a real Toad
  on a marked replay and on each fault (`HAGE_REPLAY_FAULT` in `tests/toad_cards.py`).
- **Browser A/B.** Two instances with the same history: one from this worktree, one from a
  worktree without the change (`git worktree add --detach <dir> <base>`). In each, one session
  with `"$VH" hage prompt "$S" output:300` 40 times. Alternate cold views:
  `node .agents/skills/verify/scripts/conversation_replay.mjs "$PORT" <chrome dir> "$EVIDENCE" "$HV_ROOT/fake-codex.jsonl" "$S" OUTPUT_END <label>`,
  waiting past the 30 s idle grace before the next view of the same instance. Each line of
  `replay.jsonl` has `visibleMs` (the last line in Toad's visible rows), `readyMs`, `inputOk`
  (one exact `turn/start` in the fake codex log) and page errors.

- **Kept views and memory.** Make 8 short sessions (`echo:` prompts) as `A`…`H`, then
  `node .agents/skills/verify/scripts/conversation_retention.mjs "$PORT" <scratch chrome dir> "$EVIDENCE" "$HV_ROOT/fake-codex.jsonl" A B C D E F G H`.
  It runs A, B, A, C, D, E, A (A comes back with `socketsMade: 0`), then F, G, H (B, C, D end), the
  idle grace, an exact prompt typed in the reloaded B (checked in the fake codex log), and a
  second browser tab on H (one server, two apps). `MODE=workload` measures views one by one:
  `FULL=1` starts each with Full history, `CARDS=1` opens each one's last tool card; make large
  sessions with eight `output:5000` turns, the last one an output. `MODE=pressure` needs
  `"$VH" up --env HAGE_CONV_PRESSURE_MB=600` and 5 sessions: fewer than 5 views stay. `MODE=tabs`
  needs `HAGE_CONV_PRESSURE_MB=450` and 3 sessions: the first tab's hidden view ends while its
  reports are held back 12 s and a second tab reports. `MODE=workload` logs `sawRecent` (recent
  text shown while the view loaded). Each step
  logs the bridge's memory (server, apps, proxies, from `POST /api/conversation/views`) and the
  browser's process RSS apart. `retention-<mode>.json` has all of it.
- **Open trace (#742).** `"$VH" up --env HAGE_TRACE_OPENS=1`. Make the sessions to time (for
  example small: 3 `echo:` turns; mid: 15 × `output:300` and `echo:`; large: 60 × `output:2000`
  and 100 × `output:5000`, no compaction), then
  `node .agents/skills/verify/scripts/conversation_trace.mjs "$PORT" <scratch chrome dir> "$EVIDENCE" "$HV_ROOT/h/trace/opens.jsonl" 5 20000 small=<sid> mid=<sid> large=<sid>`.
  It sets **Kept conversations** to 1, so each open in its one tab is cold. Each line of
  `trace-run.jsonl` names the open's record; each record in `$HV_ROOT/h/trace/opens.jsonl` must
  have `missing: []` (else a process lost its open id). `python -m hage.open_trace <opens.jsonl>`
  (the instance's `$PY`) prints p50 and max per step. `views.jsonl` has a memory and latency
  sample per shown view every 5 s.
- **Boot pick (#799).** `"$VH" up --env HAGE_TRACE_OPENS=1`, a store of about 1,000 rows (the #728
  bench rows, padded with `bench_session_list.build`), and one `echo:` session. In a new tab, call
  `openPanel(sid, null, 'conversation')` as soon as `typeof openPanel === 'function'`, which is
  before the fleet draws. Record the page's `performance.now()` at the call and at the
  `POST /api/conversation` fetch. Pick to POST should be under 100 ms p50 (n=5) on a quiet machine,
  and the record has `missing: []`, a `boot` step (click to `fleet`) and `listToPost` (`fleet` to
  `post`). Compare with a base checkout in an A/B run, interleaved, and record the load average.
- **Reload reason (#796).** `"$VH" up --env HAGE_TRACE_OPENS=1`, two `echo:` sessions never opened
  since hage web started (`hage new`, then `hage prompt`), `"$VH" restart-web` if they were opened
  before, then `node .agents/skills/verify/scripts/conversation_reload.mjs "$PORT" <chrome dir> "$EVIDENCE/reload" "$HV_ROOT/h/trace/opens.jsonl" A B`.
  Its `reload-check.json` says `ok: true`: the first open is `never-opened` with view `spare`, the
  reload with no kept view is `never-opened` (not `reload`) with view `spare`, and the reload with
  A's kept view is `reload` with `view: reattached`, and no replay marks missing. The lines also
  log `server` (`reused` on the reattach), but `ok` does not check it.
- **Load look.** One session with a multi-line `echo:` reply that ends in a token, then
  `node .agents/skills/verify/scripts/toad_load_look.mjs "$PORT" "$S" "$EVIDENCE/look" SWAPTOKEN-END 4000`,
  and again with `DPR=2` into another folder. It holds Toad's page (CDP stalls `textual.js`),
  measures the recent text, releases Toad and measures it ready. In `measure.json`, `summary`
  must show the same background, `RobotoMono-Regular` for the recent text (`pageFaces` one
  `loaded` face; `recent.pageFonts` has its same-origin URL), a line height equal
  to the Toad cell height, and `lastReplyLine.delta` `[0, 0]`. Look at `1-recent.png` against
  `2-toad.png` (crop to the slot). Baseline before the change (#562's panel, DPR 1): background
  `#0c181f` against `#282a36`, Menlo 12px/17.4px against a 9x21 cell, delta `[-11, 179.6]`.
- **Typed input.** `conversation_input.mjs` sets **Kept conversations** to 3 for its evicted
  step.
- **Rapid switch (#745).** `"$VH" up --env HAGE_TRACE_OPENS=1`, three `echo:` sessions A, B, C
  whose replies hold `SMALLTOKEN`, `MIDTOKEN` and `DDTOKEN`, then
  `node .agents/skills/verify/scripts/conversation_rapid.mjs "$PORT" <chrome dir> "$EVIDENCE/rapid" "$HV_ROOT/fake-codex.jsonl" "$HV_ROOT/h/trace/opens.jsonl" A B C`.
  It clicks A, B and C with no waits. It checks that A took the spare and B, C came up
  `server: new` with `missing: 0`, that each view shows only its own token, and that a typed
  `say:rapid-…` reaches each session once. It writes `input.json` (the same name as
  `conversation_input.mjs`: give each its own folder) and exits 1 when a check fails.
- **Click focus after a grip press (#1027).** One `echo:` session, then
  `node .agents/skills/verify/scripts/conversation_click_focus.mjs "$PORT" <chrome dir> "$EVIDENCE/click-focus" "$HV_ROOT/fake-codex.jsonl" <sid>`.
  It runs three scenarios, each in a fresh page with a control click first: `right` (a
  right-button press on a grip), `lost` (a left drag on a grip with no release; the next move has
  no buttons, so Chrome drops the capture) and `drag` (a left drag with its release). After each, a
  real CDP click on Toad's prompt row, `say:<tag>` and Enter must reach the session once in the
  fake codex log. `drag` also checks that `--conv-w` or `--conv-h` changed, that
  `body.conv-resizing` is gone, and that the size is the same after a reload. It exits 1 when a
  check fails; `click-focus.json` has each step. Without the fix, the after-press checks of
  `right` and `lost` fail: the click lands on `DIV.conv-slot` with the host's `pointer-events`
  `none`.
- **Reattach and count (#743).** `"$VH" up --env HAGE_TRACE_OPENS=1`, six `echo:` sessions `A`…`F`
  (`hage new`, then `hage prompt`), then
  `node .agents/skills/verify/scripts/conversation_reattach.mjs "$PORT" <chrome dir> "$EVIDENCE/reattach" "$HV_ROOT/h/trace/opens.jsonl" "$HV_ROOT/fake-codex.jsonl" A,B,C,D,E,F`.
  It opens A…F and A in one tab (count 5): the second A is a new view that ended the oldest hidden
  one (reason `evicted-count`). It closes the tab, opens C in a second tab (`view` `reattached`,
  no `replayRequest`, no `missing`), types `echo:reattach-743` and checks one `turn/start`. A third
  tab opens C too (a new view on the same server) and both tabs' prompts reach the agent once.
  Then `"$PY" -m hage.open_trace "$HV_ROOT/h/trace/opens.jsonl"`. Check that no `acp-proxy <id>`
  process is left for an ended view: `ps -A -o command= | grep -- "-m hage --home $HV_ROOT/h acp-proxy"`.
  Trace before and after: the same browser sequence as `conversation_trace.mjs` with `AGAIN=3`
  (three sessions, `1 2000`), on the base commit and on this branch.
- **Latest-first replay (#746).** Two instances from this worktree, both with
  `"$VH" up --env HAGE_TRACE_OPENS=1`. The "before" one also has `--env HAGE_TOAD_LATEST=` (empty):
  its Toad patch then keeps the replay in order, so the two differ only in that switch. Give
  each the same large session (60 × `output:2000`, 100 × `output:5000`, no compaction).
  Interleave cold opens of the two with `conversation_trace.mjs` (one round each, `gap 0`, and
  36 s between opens so each server ends its 30 s idle grace). The record of the "after" open has
  `fillDone`; the "before" one has none. Then, on the "after" instance,
  `node .agents/skills/verify/scripts/conversation_fill.mjs "$PORT" <chrome dir> "$EVIDENCE" "$HV_ROOT/fake-codex.jsonl" "$HV_ROOT/h/trace/opens.jsonl" 2 20000 large=<sid>`.
  It types a unique `say:` prompt and Enter as soon as Toad takes input. Each line of `fill-run.jsonl`
  must have `prompts: 1` (one `turn/start` with the text in the fake codex log), `duringFill: true`
  (`keyTaken` before `fillDone` in the record) and `replyRows: 2` (the prompt and its reply are drawn).

### Measurements behind the pressure trigger

`conversation_retention.mjs`, fake codex, Toad 0.6.20, macOS (2026-11, #563). RSS in MiB. These are
the reference values for `MODE=workload` and `MODE=pressure` in **Kept views and memory**.

| Workload | server | app | proxy |
| --- | --- | --- | --- |
| short view | 72 | 96 | 28 |
| large view (eight `output:5000`, Full history, last card open) | 72 | 123 | 28 |
| 60 live turns more on one view | | +45 | |

- Five kept short views: 976–982 MiB summed. Five large ones: about 1.1–1.2 GiB.
- `HAGE_CONV_PRESSURE_MB=600` with 5 views kept 3.
- The default limit (a tenth of RAM, from 1 to 4 GiB) is above the working set of five short
  views in one tab (about 980 MiB), so pressure does not undo the count. A second tab, an
  unpatched Toad or long use can go above it.

## Gotchas

- `vh restart-web` gives hage web a new token: a page loaded before it is dead until it loads
  again. It stops only the pid `vh up` recorded for hage web, and waits for it to end.
- An RSS sum counts shared pages once per process: it is a trigger, not the unique physical
  memory. Chrome's own process count drops after views end; read its RSS, not its count.


- Toad runs a prompt that starts with a shell word (`echo:…`) as a shell command, in Toad's
  project folder. Type `say:<text>` (the fake codex answers it, and Toad does not run it), and
  check the fake agent's log, not the screen.
- `#hage:ready` and the trace's `told` wait for the first replayed paint (#1166, #1185). Do not
  order `told` against `keyTaken`.
- Toad's own `tools.expand` setting `fail` or `success` closes an open card when an update
  changes its status. hage sets `never`. Use `never` to prove an update to an open card.
- `tests/test_toad_tool_details.py` compares the patched Toad with Toad without the patch, card by
  card. It skips when no `toad` is installed.
