# Fleet page

`hage web` serves the fleet: sessions grouped by task, in the **Constellation**, the **Lanes** (`/?view=lanes.lanes`) or the **Ledger** (`/?view=ledger.ledger`) view, with filters for span and state. A click opens a session panel. The page reads the asks every 2 s. A windowed Constellation reads every row every 10 min and gets the changed rows between those reads by `sessions.changed` hints; the other views read every row every 2 s. The page drives sessions with the same socket methods as the CLI.

## Sub-features

- `fleet-render`: the page loads with the header counts and a node for each session.
- `fleet-api`: `/api/rpc` accepts only the run's token and only forwarded methods (and `ext.*`
  methods, which hage web wraps in `extensions.fromWeb` itself; a direct `extensions.fromWeb` call gets 403
  with `{"detail":"extensions.fromWeb is not forwarded by hage web"}`).
- `fleet-drive`: a `session.new` and `session.prompt` sent through the page's API show up in
  the CLI.
- `fleet-ext`: an extension's page half loads from `/ext/<id>/…`.
- `fleet-unattributed`: an idle codex managed daemon does not add an unmatched process warning.
- `fleet-conversation-input`: typed and pasted text reaches the right Toad view exactly once:
  held while the view loads (nothing sent on a connecting socket), put in Toad's prompt unsent
  when it is ready, kept across eviction and a lost socket, never sent by itself.
- `fleet-conversation-recent`: while a Toad view starts (cold, evicted, reconnected), the slot
  shows the session's recent assistant text (bounded, laid out as Toad will show it; the status
  line labels it as not the whole conversation, or says there is none or that the read failed); Toad replaces it when it takes input, and a
  late read never shows on another session.
- `fleet-card`: each session node is card G (#569): the title, the **Now** and **Needs** label
  chips, and the footer model · repo · ticket · branch · name with the state on the right, in the
  Constellation and in each Ledger row; the Settings tab **Session node** shows **Title order**,
  **Trail**, **Full ≈ text**, **+ Plan progress**, **+ Last time you wrote**, **Children**,
  **Lean**, **+ PR / CI** and **+ Files touched**.
  The title (#617) is the line: the Description, else the ≈ Subject, else the agent's
  title, else the first message, else the folder. A different ≈ Session ask (`sessionAsk` with
  `from: "sessionAsk"` on the `session.list` row) is the second line, at the title's size in the Request ink;
  **Title order** (Title first, the default, or ≈ Session ask first) sets the order.
  vh rows have no Session ask, so prove the two lines with a static harness of
  `app/src/hage/extensions/session-node/page.js` + `app/src/hage/web/static/style.css` (the core page is
  `web/static/fleet.js`; there is no `web/static/page.js`).
- `fleet-closed` (#331, replaced by the Palette in #706; see `search.md`): Archived, Forgotten and On disk are
  now the Palette's place filters (**State**). **Resume** and **Archive** stay in the session panel, and
  **Undo close «name»** is the header status **Closed «name» · Undo** for 10 s.
- `fleet-missing`: a child whose parent was forgotten hangs under a dashed ghost (`g.ghost` in
  the Constellation, `.lghost` in the Lanes, `tr.ghost` "forgotten parent" in the Ledger); a
  session whose task was deleted has the dashed flag "was in <task> · task deleted" in the Ledger.
- `fleet-card-recall` (#575): the footer has the session's branch (`gpt-fake · billing-api ·
  feat/retry · retry`) and a chip "you wrote 2m ago"; with **+ Last time you wrote** off, no chip.
- `fleet-card-plus`: with **+ Files touched** on, a card shows `N files · <last>` from the writes
  in its transcript; with **+ PR / CI** on, `PR <n> · CI ✓|✗|…` from `gh pr view` of the branch
  in its folder (#577). Off, no chip and no gh call.
- `fleet-lanes`: (#639: **Card details** Full or Plain) the **View** toggle reads Constellation, Lanes, Ledger (#570). Lanes has its own
  toolbar (#634): **Lanes by** (Loose end, Task), **Lane set** (9, 7, 5), **Two kinds**,
  **Families**, **Group order** (off by task), **Empty lanes**, **Message wires** (Show, Hide; see
  `agent-messages.md`), each kept in localStorage
  `hage.lanes.*`. By loose end: a lane per kind (Asks, Decisions and approvals, Errors and
  interruptions, Actions for you, Offers, Results to review, Running, Idle, Done; empty ones
  hidden; each with one line under its title that says what it holds), a boxed group per task
  (the task's dot, name, repo; Unassigned has a grey dot), a family as one block in the lane of
  its most urgent member. By task: a lane per task, a group per kind. Each card is card G as in
  the Constellation (Lean keeps the state word); "also in …" and "in this lane for its child ↓"
  sit outside the card. A group header has a grip, a chevron, its dot, name, repo and count (#635):
  the chevron or the name collapses it (Collapsed shows: kind chips, a count or names), the grip
  drags it within its lane; **Collapse all**, **Expand all**, **Drag and collapse** (This lane,
  Every lane) and **New group** are on the toolbar; the order and folds are kept in
  `hage.lanes.order.<by>` and `hage.lanes.collapsed.<by>`, and a reload shows them. **Layout**
  (#636, `hage.lanes.layout`): Columns, **Swimlanes** (a row per lane, groups side by side, a
  collapsed group a narrow strip, a drag left or right) and **Matrix** (a column per lane, a row
  per group across them; Lanes by swaps the axes; drag and collapse move or fold the whole row,
  kept as Every lane's `*`, and the Drag and collapse menu is off). Every layout draws card G.
  The artifacts chip (#655): by task, a task lane with artifacts has a paperclip chip (kept count,
  bold `+N` new) directly left of ⊟/⊞, after ✎ and +, in all three layouts; none on Unassigned or
  a task with no artifacts. By loose end, a task group header has it before its count. A press
  opens the task's Artifacts window and starts no drag.
- `fleet-ledger-details` (#608, #835): the Ledger's **Card details** menu (Plain, the default, or Full)
  sets each row's card. A Plain row fits a 742 px section at 1280 px with the Assistant docked: the
  table headers and the state cell wrap, the task picker clips, and the working directory clips with
  an ellipsis, each with its full text as a hover title. A Full row draws no badges in its state cell
  and no subagent rows under it, since its node draws both.
- `fleet-ledger-panel-fit` (#630): Anchored, in Inset glass, the panel in a Ledger row is never wider
  than the visible part of its section, so its × stays in view and can be clicked. At 1100 px with the
  Rail open the table scrolls sideways, and the panel scrolls with it. At 1400 px and wider it is as
  wide as the row.
- `fleet-conversation-switch`: a pick of another session in an open Conversation panel keeps the
  panel on Conversation, at its size, with no second opening; only the picked Toad shows.
- `fleet-corner-anchor` (#1217, #1225-#1231): extension marks in a node's corner open as a row on hover, with a pin seat, cards and `press`; they stay one of each (no duplicates) after `hage extensions off`, `on` and `reload` of their extension.
- `fleet-steady` (#832): a press makes a click in every region of hage web (the header, the session
  panel, Ledger, Lanes, Constellation, Schedules); a redraw that comes during a press waits for its
  release, and a cancelled Constellation drag holds nothing.
- `fleet-panel-steady` (#828): the session panel keeps its parts across a redraw while the session and the
  place stay (Anchored, Docked, Floating, the sheet; each layout), and the Anchored panel under a Ledger row
  stays too. Its tabs, bar buttons and panel buttons stay under the pointer, and an ask's buttons answer the ask
  that is open when pressed.
- `fleet-panel-beside-rail` (#895): with the Assistant rail open, the session panel and its
  resize stay left of the rail in every layout and window size: no panel button is under the rail
  or off the window ("Panel beside the rail" below).
- `fleet-lanes-family-lines` (#934): in Lanes, each family line leaves the parent's rail, turns a
  square corner and ends at the child's plate; a ghost's dashed line ends at its root's plate
  ("Measure the lines" below).
- `fleet-lanes-card-look` (#629): in Lanes, a lane card fills its column and lies flat: an opaque
  `var(--card)` with a thin `var(--rule)` edge, no blur, no lifted shadow ("Lanes card look" below).
  A Swimlanes group of node-less cards keeps a node card's width (#1002).
- `fleet-panes-clear` (#1133, #955, #953, #1196): Three panes keeps the list and the inspector clear
  of the rail and the sidebar. The list is 320 px beside the rail; at 900 px or less it stops at the
  rail (the inspector is a bottom sheet); below 1100 px the inspector keeps at least 240 px. No
  script covers it.
- `fleet-subagent-tab-jobs` (#916): with **Subagent nodes** Tab, the subagent Tab of a session
  that runs background jobs hangs from the bottom of the job rail: it covers no job pill and no
  `+N more` line, with one job and with six, in the Constellation, Lanes and the Ledger. The Rail
  stacks under the job rail, and Beads are bottom-left corner marks on the face's bottom border ("Subagent Tab under the
  job rail" below).
- `fleet-missed-hints` (#733): every row change reaches the page by a hint. After any fleet-page
  check, run `"$VH" hage doctor`: a `missed-hints` row (titled `Row changes reach the fleet page at
  once`) that is not `ok` (a field came only by the
  page's full read, or a hint read failed) fails the check, whatever the screenshots show.

## How to get to it (user POV)

- Run `hage web` and open the printed URL. It is `http://127.0.0.1:8765` by default, and
  `vh` uses a free port.
- The **View** toggle, or the URL: `/` (Constellation), `/?view=lanes.lanes`, `/?view=ledger.ledger`.
- **Search ⌘K** in the header row opens the Palette over any view (see `search.md`); **Esc** clears its search
  first, and with no search it closes the window.

## Driving it with vh

Preconditions: the baseline in `README.md`.

- **Render.** `"$VH" shot fleet-empty / 6000`. Open the PNG. It shows the `hage` header,
  **New session**, and the **View** toggle (Constellation, Lanes, Ledger).
- **Token.** Run `source "$HV_ROOT/instance.env"`. Then `curl -s -o /dev/null -w '%{http_code}'
  -H 'Content-Type: application/json' -d '{"method":"session.list"}'
  "http://127.0.0.1:$PORT/api/rpc"` gives `403` without the token. `"$VH" rpc session.list '{}'`
  gives `{"result":…}`.
- **Drive through the page API.** `"$VH" record fl-new "$VH" rpc session.new "{\"agent\":\"codex\",\"cwd\":\"$HV_ROOT/work\",\"name\":\"fl-demo\"}"`.
  The reply has `"sessionId":"s_…"` and `"name":"fl-demo"`. Then `"$VH" rpc session.prompt
  '{"sessionId":"<id>","text":"echo:from web"}'` replies `"sent":"started"`. The page does not
  wait for the turn. After about 2 s, `"$VH" hage watch <id> --no-follow` shows
  `▶ (web) echo:from web` and `from web`.
- **See it.** `"$VH" shot fl-fleet / 6000`. The `fl-demo` node is on the page.
- **Change hints (#728).** Open the page, then `"$VH" rpc session.name '{"sessionId":"<id>","name":"<new>"}'`.
  The node shows the new name within about a second, long before the 10-minute full read. The stream
  `curl -sN -H "X-Hage-Token: $TOKEN" "http://127.0.0.1:$PORT/api/events"` carries
  `sessions.changed {ids:["<id>"],"all":false}` for it. A sweep sends `all: true` once a minute, so
  judge a change by its time against the sweeps. In the page, `fleet.list.sessions` and `ui.polledAt`
  show the row and the last read (`page_steps.mjs` reads).
- **Missed hints (#733).** A world change (remove a session's work folder: `resumable` goes false)
  reaches the page at the next sweep by a hint, with no full read. `"$VH" hage doctor` must show
  `missed-hints` ok; a `broken` row is a failure. After the page's 10-minute full read, a
  `broken` row names each field that came only by that read, and `$HV_ROOT/h/daemon.log` (`$EVIDENCE/logs/daemon.log` after `down`) has a `missed hint: <id> <field>` line for each.
  To run the page's full read sooner, a `page_steps.mjs` step `read:full:poll().then(() => 1)` calls
  it; only a read after an earlier full read on the same stream checks.
- **Steady seed.** Make two codex sessions and a schedule for the steady checks below:
  `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name demo-a`, the same with `--name demo-b`,
  prompt each `echo:hi`, and add the schedule `nightly` as in `scheduler.md` (`sc-add`, with
  `--prompt demo-a`). `page_steady.mjs` finds its targets by the text `codex` and the row `nightly`.
- **Press steady (#832).** With the codex sessions `demo-a` and `demo-b` and the schedule `nightly`
  (**Steady seed**), from the skill folder run `node scripts/page_steady.mjs "$PORT"
  "$HV_ROOT/chrome-steady-<region>" <region>` for each of `header panel ledger lanes constellation
  schedules`, with `HOVER_MS=0`. Each target reads `"presses":"20/20"`. Without the press hold, the
  header and the panel lose presses (`19/20`, `15/20`).
- **Panel steady (#828).** With the same instance and the codex session `demo-a` picked in the Constellation,
  run `node scripts/page_steady.mjs "$PORT" "$HV_ROOT/chrome-steady-panel" panel` with the default hover (20 s).
  Each tab reads `"replaced":0,"changed":0,"ancestorsMoved":0` and `"presses":"20/20"`. Before #828 each tab
  read `"replaced":10`. An ask's **Allow once** button still answers the ask: make an ask (`session.new` with
  `"mode":"default"`, prompt `ask`), pick it, press the first answer button, and the ask leaves the list.
- **Header steady (#827).** With the codex sessions `demo-a` and `demo-b` (**Steady seed**),
  run `node scripts/page_steady.mjs "$PORT" "$HV_ROOT/chrome-steady-header" header` with the default
  `HOVER_MS` (20000). Each target reads `"replaced":0,"changed":0,"ancestorsMoved":0` and
  `"presses":"20/20"`. Before #827, `Settings` and `last day` read `replaced` 9 or 10: the Constellation
  size slider (default 1.1, min 1.15) made the whole header redraw on each poll. Check it again in
  Three panes and Focus + sheet (`PUT /api/settings` with `{"layout":"panes"}`, the page token), and
  with a pending ask in the badge (`waitsBar` `badge`) and the strip.
- **Settings in sight.** `node scripts/settings_open.mjs "$PORT" "$HV_ROOT/chrome-settings-open"
  > "$EVIDENCE/settings-open.jsonl"`. It pads the page's `session.list` to 1100 rows (copies of the
  instance's first session), opens each view at 400 px scrolled, and presses Settings 3 times. Every
  view reads `"ok":true` on each press, the open panel at `"top"` 164 to 192. Before the fix Lanes,
  Ledger and Artifacts read `"ok":false` with the panel's top near -1080: the browser's scroll
  anchoring kept the view still and put the panel above the window. Check it again in Three panes and
  Focus + sheet (`PUT /api/settings` with `{"layout":"panes"}`).
- **Panel beside the rail (#895).** With the codex session `demo-a` (prompted `echo:hi`) and the
  Assistant rail open, run `node scripts/rail_panel_clear.mjs "$PORT" "$HV_ROOT/chrome-rail-panel"
  "$EVIDENCE" rail-panel`. At 1440x900 and 1920x1080, in glass Anchored, Floating and Docked, Three
  panes and Focus + sheet, it presses the session node with real mouse events and lists each panel
  button in sight whose left or right edge is under the rail or off the window. At 1440 it also drags
  the Anchored and Floating panel's west resize grip 30 px and 100 px right and 100 px left. It does
  the same after a drag of the rail edge 200 px to the left (`--xside-w` 690px), then shoots Anchored and Floating
  with the rail collapsed, the Ledger row panel and Lanes. Every case reads `covered []` and it exits
  0. Before #895, 1440 Anchored and Floating read ×, Close session… and Stop session… (panel x 8 to
  988, rail from 950), glass Docked read its left buttons at x -26, and with the wider rail Three panes
  read its left buttons too. With only the CSS cap, a 30 px west-grip drag of the Anchored panel put ×
  and Stop session… under the rail: the drag's room came from the window, not the room left of the rail.
- **Constellation hold (#829).** `node scripts/page_steady.mjs "$PORT" "$HV_ROOT/chrome-steady-constellation"
  constellation` with the default `HOVER_MS=20000` and the hover setting `card`: the plate under the pointer
  reads `"replaced":0,"changed":0,"ancestorsMoved":0`, and the presses `20/20`. With the default `panel` hover the
  panel opens over the plate and its own redraw replaces the node under the pointer (the panel's check, not this
  one). Set the setting with `PUT /api/settings` (`{"hover":"card"}`), and back to `panel` after.
- **Lanes still (#831).** With the Lanes sessions of the Lanes entry below, `node scripts/page_steady.mjs "$PORT"
  "$HV_ROOT/chrome-steady-lanes" lanes` (default `HOVER_MS=20000`): the card under the pointer reads
  `"replaced":0,"changed":0,"ancestorsMoved":0`, and the presses `20/20`. A "you wrote Nm ago" chip on the
  card can count one `replaced` when its minute ticks: the chip's text really changed. Turn the chip off with
  `"$VH" rpc settings.set '{"extensions":{"session-node":{"youWrote":false}}}'` for a clean read.
- **Ledger still (#830).** With `demo-a` and `demo-b` (**Steady seed**), run `node
  scripts/page_steady.mjs "$PORT" "$HV_ROOT/chrome-steady-ledger" ledger` with the default hover
  (20 s). The row under the pointer reads `"replaced":0,"ancestorsMoved":0` and `"presses":"20/20"`.
  On the code before #830 the same run reads `"replaced":10` (the row was built again on each
  2 s poll). A change of text (a rename) still reaches the row: its name moves in the row.
- **Ledger details and fit (#608, #835).** With `demo-a` and `demo-b` (**Steady seed**; make
  `demo-b` wait on you with `ask`), at 1280x860 and the Assistant docked (its Rail open:
  `assistant.railCollapsed` is `false`), shoot the Ledger in every layout (`PUT /api/settings`
  `{"layout":"glass"|"panes"|"focus"}`; glass is the default) and each Card details value (set
  `localStorage` `hage.ledger.details` to `plain` or `full` before the load). Read that every
  `.ext-ledger th` has `white-space: normal`, and in Plain that `.ext-ledger` has no horizontal
  overflow (`scrollWidth <= clientWidth`). Full may scroll sideways. Open each shot: the headers
  wrap and no cell is cut without its hover title.
- **Ledger panel fit (#630).** With `demo-a` (**Steady seed**: a codex session with one `echo:hi`
  turn), glass, the Panel Anchored and the Rail open at its default width, run `"$VH" record
  ledger-fit sh .agents/skills/verify/scripts/ledger_panel_fit.sh` from the worktree root. At 1100,
  1400 and 1440 px it reads the x range of the panel and of its × against the section, and hit-tests
  the ×. The last line is `PASS`. On the code before #630 it prints `FAIL w1100` (panel 54 to 745
  in a section of 24 to 586). Repeat with `hage.ledger.details` `full` at 1280 px, and after a drag
  of the Rail's `.ai-grip` to a wider Rail: the panel follows the section's new width.
- **Colours.** Make an ask (`session.new` with `"mode":"default"`, then prompt `ask`). `shot` the
  page: the waiting node, its curve and the **Needs you** badge are the ask crimson (`#B5123A`).
  `curl -s -X PUT -H "X-Hage-Token: $TOKEN" -H 'Content-Type: application/json' -d
  '{"theme":"dark"}' "http://127.0.0.1:$PORT/api/settings"`, then `shot` again: `#FF375F`.
- **Card G.** Make `billing-api` and `docs-site` folders under `$HV_ROOT/work`, a codex session
  in each (`hage new --agent codex --cwd … --name retry --description "Add retries…"`, and
  `--name docs --mode default`). Prompt `retry` with `echo:<text>` and `docs` with `ask` (in the
  background). `shot` `/` and `/?view=ledger.ledger`: each card is about 345 px wide with no stripe;
  `retry` shows its description, a violet **Now** chip with its last words in quotes and the
  footer `gpt-fake · billing-api · retry` (the fake codex reports the model `gpt-fake`); `docs` shows a crimson **Needs** chip with the ask. Open
  Settings → **Session node**: the rows **Title order**, **Trail**, **Full ≈ text**,
  **+ Plan progress**, **+ Last time you wrote**, **Children**, **Lean**, **+ PR / CI** and
  **+ Files touched**. Set Lean with
  `"$VH" rpc settings.set '{"extensions":{"session-node":{"lean":true}}}'` and `shot` again: no
  **Now** label, no `running` state, no codex icon only when codex is the default agent.
- **Branch and last time you wrote (#575).** Before `hage new`, make the folder look like a
  repository on a branch: `W="$HV_ROOT/work/billing-api"; mkdir -p "$W/.git"; printf 'ref: refs/heads/feat/retry\n' >
  "$W/.git/HEAD"` (the fake codex then writes `session_meta.git.branch`). Prompt
  `skill:human:tdd` (a human `$tdd` record in the rollout). After the next sweep (up to about 60 s;
  the rollout binds then), `session.list` gives `branch: "feat/retry"` and `youWroteAt` the
  prompt's time. `shot /`: footer `gpt-fake · billing-api · feat/retry · retry`, chip `you wrote 2m ago`;
  `"$VH" rpc settings.set '{"extensions":{"session-node":{"youWrote":false}}}'` and `shot` again: no
  chip, a shorter card. A bare `{"youWrote": false}` is refused with "nothing to set".
- **+ chips.** Never call the real gh: start with `"$VH" up --env HAGE_GH=<fake>`, where the
  fake is a script that prints `{"number":431,"state":"OPEN","isDraft":false,"url":"u",
  "statusCheckRollup":[{"__typename":"StatusContext","state":"SUCCESS"}]}` for `pr view feat/x`
  and exits 1 for any other branch. Make `$HV_ROOT/work/repo` a git repo on branch `feat/x`
  (`git init -b feat/x`) and a codex session there. Set `"$VH" rpc settings.set
  '{"extensions":{"session-node":{"pr":true,"files":true}}}'`, wait 35 s (the PR tick is 30 s):
  `session.list` has `ext["session-node"].pr` (`number` 431, `ci` `pass`) and `shot /` shows a
  green `PR 431 · CI ✓` chip above the footer. **+ Files touched** cannot be driven with the
  fakes: a fake codex rollout has no file writes, and `vh` refuses a look-back of an adopted session;
  `test_session_node_chips.py` drives it through a running daemon.
- **Lanes.** Make a task (`hage task new "Billing retries" --name billing`) and codex sessions:
  `retry` (task billing, prompt `slow`: Running), `lead` (task billing, prompt `echo:<text>`,
  then `hage stop lead`: a result), its child `review` (`--parent lead --start blank --mode
  default`, prompt `ask`), unassigned `docs` (`--mode default`, `ask`), `pick` (`echo:… Want me
  to push it and open a PR?`: an offer), `build` (`fail`: an error) and `push` (task billing).
  For a session with two kinds, install the feeder extension of `tests/test_assistant.py`
  (`FEEDER`, api 44) in `$HV_ROOT/h/extensions/feeder/`, run `"$VH" hage extensions reload`, and
  `"$VH" hage ext feeder feed '{"sessionId":"<push>","turnId":"t_two","at":<now-5>,"late":false,
  "items":[{"kind":"decision","quote":"…"},{"kind":"offer","quote":"…"}],"reason":"r","found":"regex"}'`.
  Then from the skill folder `node scripts/lanes_toolbar_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>"
  "$EVIDENCE" lanes`: it reads the lanes at the defaults, then after **In each kind** (`push` in
  Decisions and Offers, each with "also in …"), **Task** (a lane per task, Group order off),
  **Asks with decisions (7)** (its first lane Decisions and approvals holds the asks),
  **Needs you (5)** + **Show** + **Each session alone** (`lead` alone in Results to review, an
  empty "Idle and done 0"), and after a reload (the same choices, from `hage.lanes.*`). Set
  `settings.set {"extensions":{"session-node":{"lean":true}}}` and run it again with
  `only-default`: an exited card in the Lanes still says `exited-clean`.
- **Corner anchor (#1217).** Codex sessions `lead`, children `review` (`--parent lead --start blank`) and
  `forky` (`--start seed`, after `lead` has had a reply), and `pick2` (`echo:… Want me to push it and
  open a PR?`: an eraser bead). To fill a corner, put a local extension (`api` 143, a page half that
  registers `hage.session.corner` with `{corner: "top-left", order: 5, …}` and twelve marks `gA`..`gL` for a session with a `parentId`, and
  sets `window.__pressed` in `press`) in `$HV_ROOT/h/extensions/cornerdemo/`, run `"$VH" hage
  extensions reload`, and `"$VH" restart-web` after a change to the page scripts. From the skill
  folder `node scripts/corner_anchor_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" ca`: real mouse
  events over the review node's top-left corner (the row opens on hover with the first mark at the
  same spot, a far mark's card, the pin seat at the end of the open row (its card, a press pins it past a move away, a second press unpins it, Esc and a press outside close it; the backing pill's rim still pins), a lone mark stays drawn under a hover, a rest of 5 s keeps the row open, a press on a mark runs its `press` and drags nothing), the eraser's card and press, the
  start mark's card with the parent's name, then Lanes and the Ledger at Card details Full.
  The press on the eraser wipes that session's loose end for good: give each run its own offer session
  and name it in `PICK=<name>` (default `pick2`). `PART=drag node scripts/corner_anchor_shots.mjs "$PORT"
  "<fresh chrome dir>" "$EVIDENCE" drag` pins the row with a press on its pill, then presses on the
  `PICK` node and drags it: the corner unpins and the plate moves by the drag. Use a fresh Chrome
  profile for each run: a plate preview panel that a hover opened covers the corner.
  `node scripts/corner_anchor_toggle.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" <state>` counts
  the marks after `hage extensions off session-node`, `on` and `reload`: none while off, one of
  each (no duplicates) after.
- **Lanes Card details (#639).** Codex sessions `lead`, its child `review` (`--parent lead --start
  blank`, prompt `ask`), `slow` running, and `pick` (`echo:… Want me to push it and open a PR?`:
  an offer, so its card has an eraser bead). From the skill folder `node
  scripts/lanes_details_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" details`: the default
  is **Card details** Full (`details-full.png`: the bead on `pick`, the start mark on the
  child's top-left corner), a real mouse press on the bead (`details-bead-hover.png` shows its hover card) wipes
  the loose end and picks no card (`after-bead-press`: no `.picked`, no bead), **Plain** drops
  them (`details-plain.png`), and a reload keeps `hage.lanes.details`.
- **Subagent Tab under the job rail (#916).** A codex session in a folder with `git init`,
  prompted `echo:hi`. Give it a running subagent: append to its rollout
  (`$HV_ROOT/home/.codex/sessions/**/rollout-*-<agentSessionId>.jsonl`) the two records that codex
  writes when it spawns one: a `response_item` with `payload` `{"type": "function_call", "name":
  "spawn_agent", "call_id": "call-<child>", "arguments": "{\"task_name\": \"probe\",
  \"agent_type\": \"explorer\"}"}`, and an `event_msg` with `payload` `{"type": "item_completed",
  "thread_id": "<agentSessionId>", "item": {"type": "SubAgentActivity", "kind": "started", "id":
  "call-<child>", "agent_thread_id": "<child uuid>", "agent_path": "/root/probe"}}`. With no child
  rollout, the subagent reads `running` in `"$VH" rpc session.list '{"subagents":true}'`. Start
  the jobs with one prompt each, `job:4201:<label>` (in zsh, write `${i}` before a `:`, as `$i:a`
  is a path modifier); `"$VH" hage jobs <id>` lists them. Save `PUT /api/settings`
  `{"subagentNodes":"tab","subagentsTree":"recent"}` with the token. With
  `scripts/page_steps.mjs`, open `/`, `/?view=lanes.lanes` and `/?view=ledger.ledger` (set
  `hage.ledger.details` to `full` first) and `read:` the client boxes of
  `.xedge.ext-subagents[data-sid="<id>"] path.tab` and of
  `.xedge.ext-background-jobs[data-sid="<id>"]` `rect.jpill, rect.jn-hit`. With one job and with
  six (four pills and `+2 more`), no Tab box meets a pill box, and `document.elementFromPoint`
  inside the Tab gives the Tab. Save `rail`, then `beads`, and read again: the first Rail pill
  starts below the last job pill, and the beads sit at the bottom-left corner of the face (`.xcorner[data-corner="bottom-left"]`), straddling the border: their lower edge reaches the top of the first job pill, not into its text.
  On the code before #916, the Tab box meets the first job pill.
- **Subagent beads on the corner (#1220).** Two codex sessions, `big` and `small`, each prompted `echo:hi`, then
  `python3 .agents/skills/verify/scripts/codex_subagents.py <rollout> <agentSessionId> running,done,...` (twenty states for `big`,
  three for `small`; the states are `running`, `done`, `stopped`). Save `{"subagentNodes":"beads","subagentsTree":"all"}`. With `VH`
  and `HV_ROOT` exported, `VIEW=constellation|lanes|ledger node .agents/skills/verify/scripts/subagent_beads_shots.mjs "$PORT"
  "$HV_ROOT/chrome-<n>" "$EVIDENCE" <prefix>` reads the corner of each and shoots it with real mouse input: `small` has three seats and
  no `+N`; `big` shows eight seats and `+12`, running ones first; the pointer on it opens all twenty and the pin seat; a bead's hover card;
  a press on the last bead opens the panel at Activity with that row lit and the bead outlined. `STYLE=rail` or `tab` (saved first) reads
  the edge's boxes instead, to compare with another build.
- **An open corner row over the page (#1220).** The row of a corner that overflows is drawn in one SVG on `body` (`svg.xrows`), not in its
  node, so no view clips it or paints a later node over it. Start the instance with the fixture extension, `eval "$("$VH" up --ext
  "$(git rev-parse --show-toplevel)/.agents/skills/verify/scripts/corner_wrap_ext")"`, then `export VH HV_ROOT; source "$HV_ROOT/instance.env"` and `bash .agents/skills/verify/scripts/corner_wrap_setup.sh`:
  codex sessions `a20`, `a65`, `a110`, `asmall` (subagent beads at the bottom left), `w65` (65 marks at the top left and a loose end, so the
  clear bead sits at the top right) and `b45` (45 bottom marks and a badge strip). `bash .agents/skills/verify/scripts/corner_wrap_all.sh "$PORT"
  "$EVIDENCE/corner"` runs `corner_wrap_shots.mjs` in a fresh Chrome profile for the Constellation, the Ledger and the Lanes (Columns,
  Swimlanes, Matrix) in Inset glass, Three panes and Focus + sheet, and in the dark theme, and writes `report.json` (totals first) and a shot of each
  open row, cropped to the whole row plus a margin. With real mouse input, per target: the pointer on the collapsed corner opens the row in the layer,
  `hiddenSeats` is 0 (every seat is the top element at its own centre), `sameMatrixAsNode` is true, and `pastClip` says how far the row reaches past the box
  that clips its node. A press on the pin seat keeps the row open past a move away, a scroll of the nearest scroller, a resize of the window and (in the
  Constellation) a change of the Size range move the row with its node, Esc closes it; a press on a mark and then the pointer moving into the panel close it; a
  press on the top-left row where the clear bead sits pins the row and clears nothing; the collapsed bottom beads sit above the badge strip
  (`strip.<name>.seatOverBadge` false); and in the Ledger the last row of a section opens with every line in the window and no blank room under
  the section while it is closed. `shapes` gives the contrast of each state shape against its seat in the theme. One run: `VIEW=lanes LANES=matrix LAYOUT=glass
  THEME=dark node scripts/corner_wrap_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" <prefix>`.
- **Lanes card look (#629).** The sessions of the Lanes entry, plus eight codex sessions in task
  `billing` with prompt `slow`, so Running holds a long lane. From the skill folder `node
  scripts/lanes_card_look.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" look`: in Columns,
  Swimlanes and Matrix, light and dark, each lane card in Columns and a probe ghost fill their box
  (1 px); in every layout each card has `backdrop-filter: none`, no shadow with an offset or blur,
  the background of `var(--card)` and a 12 px radius; and a probe ghost and a probe card with no
  session node, each with a long text line, do not widen their group or Matrix cell. It writes
  `look.json` and `look-columns-light.png` / `look-columns-dark.png`, and exits 1 on any miss.
- **Lanes lineage.** Create a parent with two children and give the first child a child of its
  own. Compare Constellation's Stack with Columns, Swimlanes and Matrix in Lanes, with Families
  set to One block and Children expanded. The parent's rail reaches the second child past the
  first child's subtree. The grandchild connects to the first child on its own rail. Narrow the
  window and check that the group still contains all cards as the lane scrolls sideways.
  Measure the lines: codex `papa`, its children `kid1`, `kid2` (also `--mode default`), `kid3`
  (`--parent papa --start blank`, in that order), `grand` (`--parent kid1 --start blank`) and
  `grand2` (`--parent kid2 --start blank`); for a ghost run `gone` with three children `orph1` to
  `orph3`, then `hage stop gone` and `hage forget gone`, and `orphkid` (`--parent orph3 --start
  blank --mode default`); then `hage prompt kid2 ask` and `hage prompt orphkid ask`, so a later
  child and a ghost's grandchild have an open ask. From the skill folder `node
  scripts/lanes_family_lines.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" lines >
  "$EVIDENCE/lines.json"`. In Columns, Swimlanes and Matrix, each at Full and at Plain, it checks
  each pair against the child's and the parent's `rect.plate`: the elbow leaves the rail at the
  parent plate's left + 13 × 12.5/11 px, has a square corner, and ends at the child plate's left
  edge, at its middle; the first child's elbow starts at the parent plate's bottom edge and a later
  child's at the bottom of the sibling block above it, so a 2 px elbow never paints over the rail;
  the rail starts at the parent plate's bottom edge with no gap down to the last child's elbow. A
  ghost's dashed elbow leaves the rail at the ghost's left + 13 × 12.5/11 px, has a square corner,
  and ends at its root's plate, at its middle, with no gap and no overlap of dashed pieces from the
  ghost's bottom. It allows 1 px, prints one JSON and exits 1 on any miss. Each combination is a
  miss unless it measured a family elbow, a later child's 2 px elbow and a ghost run. It measures
  plates, not card boxes: the plate sits inside the card's padding and strip room, so a line can
  meet the box and still miss the plate, which is how these lines broke before. It writes
  `lines-<layout>-<details>-junction.png`, `-later.png` and `-ghost.png` at 4×: the first junction
  of a family, the later child with a 2 px elbow, and the first junction of a ghost run. Run it
  once as built (the `under` of each rail row reads 11: no strip room), then give every node strip
  room and run it again: a page-only extension in `$HV_ROOT/h/extensions/roomy/` (`"api": 25`)
  whose `hage.session.edge("room", {measure: (s, ctx) => 24 * ctx.sc, draw: () => null})`, then
  `"$VH" hage extensions reload` (`under` reads 38.3 in Full, 11 in Plain).
- **Lanes groups (collapse and drag).** With two tasks and an unassigned session running (codex,
  prompt `slow`), the Running lane has three groups. From the skill folder `node
  scripts/lanes_groups_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" groups run unassigned
  <task id>` (a new profile folder each run; the task id from `"$VH" rpc session.list`): it clicks
  the chevron of the task's group (collapsed, a `running N` chip), then drags Unassigned by its
  grip onto the top half of that group with real mouse events (`Input.setInterceptDrags`, then
  `Input.dispatchDragEvent`), and reloads. `groups.json` has each step: the order after the drag
  and after the reload starts with `unassigned`, the group stays collapsed, and
  `hage.lanes.order.kind` / `hage.lanes.collapsed.kind` hold them.
- **Lanes move (lanes and cards).** A task with two running sessions (codex, `slow`), an
  unassigned running session and an ended session of the task (`echo:ok`, then `hage stop`). From
  the skill folder `node scripts/lanes_move_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE"
  move <task id> <task name>`: it sets Show to everything, drags the Done header onto the left
  half of Running (Done first, `hage.lanes.laneorder.kind`), drags the task's second card above
  its first (`hage.lanes.cards.kind`), drops the unassigned card in the task's group (the ask,
  **Assign**, then **Undo**; `move.json` `taskAfterAssign` is the task id and `taskAfterUndo`
  null, read from `session.list`), drops a running card in Done (refused: "Its loose end decides
  this lane"; a spawned card dropped in another task is refused with "A spawned session follows
  its root's task", `lanes/page.js:170`, not driven), presses Running's **⊟** twice, and reloads (the lane and card orders stay).
- **Lanes layouts.** As for Lanes groups, plus an ended session in each task (codex, `echo:ok`,
  then `hage stop`), so Running and Done both show. From the skill folder `node
  scripts/lanes_layout_shots.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" layout run unassigned
  <task id>`: it sets Show to everything, presses **Swimlanes** (a row per lane, groups side by
  side), collapses the task's group (a 44 px strip) and opens it by its name, drags Unassigned by
  its grip onto the left half of the task's group, then presses **Matrix** (columns `run`,
  `done`; a row per task and Unassigned; the scope menu off), collapses the task's row (a count in
  each cell, `*|<task>` kept), drags the Unassigned row onto its top half, presses **Task** (the
  columns are the tasks, the rows Running and Done) and reloads (Matrix and Task kept).
  `layout.json` has each step and the drop marks; the shots are `layout-*.png`.
- **Closed seed.** Seed with the CLI: a live session; one `hage archive`d; two stopped
  and `hage forget`ed; a parent `papa` with two children (`hage new --parent papa --start blank`),
  then `hage stop papa` and `hage forget papa`; a session under a task, then `hage task rm` of the
  task. For On disk, write more than 50 codex rollouts under `$HV_ROOT/home/.codex/sessions/<y>/<m>/<d>/`
  (`session_meta` with `id` and `cwd`, a user `response_item`, an `event_msg` `task_complete`) and
  set an old mtime, so the sweep does not adopt them. `"$VH" rpc session.inventory '{}'` answers
  `no inventory: request an explicit scan first` until a scan is asked for. The closed sessions are in
  the Palette: drive Archived, Forgotten and On disk, **Restore**, **Resume…** and
  **Closed «name» · Undo** as `search.md` says (Driving it with vh, **Palette**). Drive the page from the
  skill folder with `node scripts/page_steps.mjs "$PORT" "$HV_ROOT/chrome" "$EVIDENCE" <prefix>
  <step>…` (steps `nav:`, `click:<css>|<text>`, `press:<css>|<text>` (real mouse events), `type:<css>:<text>`, `read:<name>:<js>`, `shot:`,
  `wait:`, `key:`, `chord:`, `size:`). The Close dialog's button is `[role=alertdialog] button.stop`;
  the header buttons are `button.xstatus`. Check each action with `session.list` /
  `session.forgotten` and the count of lines in `$HV_ROOT/fake-codex.jsonl` (no new line: nothing
  resumed).
- **Missing nodes.** With the Closed seed, read `g.ghost` and `path.lin.ghost` at `/`, `.lghost` at
  `/?view=lanes.lanes`, and `tr.ghost` and `.flag.ghost` at `/?view=ledger.ledger`. The Ledger
  flag sits in a column right of the 1440 px window: read it, a shot may not show it.
  In the Lanes, give a forgotten parent three children: each child's `.fam` is in the
  `.lghostrun` after the `.lghost`, and the `::before` and `::after` boxes of those `.fam`s
  leave no gap from the ghost's bottom to the last elbow. Forget the first two: the one left
  keeps its elbow, live and after a reload.
  (#668) Forget the first child of a forgotten parent and load `/` again: the ghost moves to the
  next child, and its `g.ghost rect.plate` box crosses no `g.leafg` box. With two children, a
  pointer drag of either child's plate changes the `d` of the `path.lin.ghost[data-kid]` to the
  other child during the move.
- **Orbit: no child over a ghost (#718).** Set the Orbit lineage style in the page's settings,
  forget the first child of a forgotten parent, and load `/`. No `g.leafg` plate box of an
  orbiting child covers a `g.ghost rect.plate` box, its own root's or another root's (read both
  with `getBoundingClientRect`; a shot may not show it). A child with a saved spot over a ghost
  takes a new spot on that load.
- **Extension page half.** `curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/ext/ledger/page.js"`
  prints `200`.
- **Idle codex daemon.** Record `unattributed.codex` from `"$VH" rpc session.list '{}'`.
  Start an isolated native process named `codex` with arguments `app-server --managed-daemon`.
  Give it an open scratch `thread-writer-locks/<id>.lock` and no rollout. After a process sweep,
  `unattributed.codex` has the same count. Stop the scratch process after the check.

- **Conversation switch.** Needs `toad` (or `uvx`) on `PATH`. Make three codex sessions and prompt
  each `echo:TOKEN-SW<n>-line line line`. Put the build to compare in a folder:
  `git show <base>:app/src/hage/web/static/panel-motion.js > "$HV_ROOT/baseline/panel-motion.js"`,
  the same for `conversation.js`. Then, from the skill folder,
  `BASELINE_DIR="$HV_ROOT/baseline" node scripts/conversation_switch.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE" <sidA>:TOKEN-SW1 <sidB>:TOKEN-SW2 <sidC>:TOKEN-SW3`
  (a new profile folder each run: a drag in an earlier run keeps its size). It prints one JSON
  line for each switch and writes `switch.json`. `visibleMs` is the time to one unparked Toad at
  opacity >= 0.8 whose buffer shows the session's token; `minOpacity` 1 and `scaled` 0 mean no
  opening spring; `leaks` 0 means the view left never showed; `sizes` has one value when the
  frame kept its size. It runs five interleaved rounds of normal and reduced motion, five of
  branch and baseline (`compare`), each placement, a resized and a narrow panel, then a cold
  pick and typed text. Check the typed text in `$HV_ROOT/fake-codex.jsonl` (`turn/start` on the
  third session's `agentSessionId`). Open `switch-80ms-*.png`.

- **Conversation input.** Needs `toad` on `PATH`. Before Toad first starts, write
  `{"shell": {"allow_commands": "ls"}}` to `$HV_ROOT/h/toad/config/toad/toad.json`: the fake
  codex's `echo:` prompts start with `echo`, which Toad otherwise takes as a shell command. Make
  five codex sessions and prompt each `echo:READY-<n> line`. Then, from the skill folder,
  `node scripts/conversation_input.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE/<dir>" "$HV_ROOT/fake-codex.jsonl" <sidA> … <sidE>`
  (about 2 minutes). It types with real key events and a browser paste event: into a cold
  view while it loads, multi-line, a retained view, a rapid switch, an evicted view, a view
  whose socket ends, and a paste after ready. Each check reads the fake codex request log
  (`turn/start` on the session's thread, exactly once, on no other session); the live reply
  comes from the journal. It ends with no `InvalidStateError` in the page; `input.json` keeps
  every step and page error, and a failed check adds Toad's screen and the raw stdin.
  `BASELINE=1` blocks `toad-view.js` and runs the cold step only, to show the old fault (a
  focus sent on a connecting socket, typed text never received). Open `cold-held.png` (the
  status line counts held characters) and `evicted-draft-back.png` (the prompt has its text
  back).

- **Conversation recent text.** Needs `toad` on `PATH` and the Toad config of **Conversation
  input** (the prompts start with `echo:`). Make eight codex sessions: cold, large, empty,
  failing, late, other, e1, e2. Prompt cold `echo:COLDTOK-<sid> final words`, large
  `echo:LARGE-START <about 45,000 characters> LARGETOK-END`, late `echo:LATETOK reply`, other
  `echo:OTHERTOK reply`, and the rest except empty with any `echo:` text. Then, from the skill folder,
  `node scripts/conversation_recent.mjs "$PORT" "$HV_ROOT/chrome-<n>" "$EVIDENCE/<dir>" "$HV_ROOT/fake-codex.jsonl" <cold>:COLDTOK-<cold> <large>:LARGETOK <empty> <failing> <late>:LATETOK <other>:OTHERTOK <e1> <e2>`
  (about 1 minute). It fails the read of the failing session in the network and answers the
  late one 1.5 s late. Each step prints `previewMs` (open to visible recent text), `pageLoadedMs`
  (Toad's page) and `readyMs` (Toad shown and taking input) apart, and checks that the frame
  stays covered until ready. A typed `echo:` prompt must reach the fake codex log once
  (`receiptMs`). The rapid switch lists `leaks`: any recent text drawn for a session that is not
  picked. `recent.json` keeps every step. Open `cold-recent.png` and `large-recent.png`.

## Gotchas

- A foreign node, if one shows, is never yours: never drive it.
- Click-level UI (dialogs, keyboard, drag) needs a CDP script under `scripts/` (`*.mjs`, run with
  `node`, headless Chrome); otherwise a `shot` shows the state, and `rpc` sends the call that the
  click would send. Say so when a change is only about a click path.
- The Conversation switch script reads Toad's screen buffer: a panel too short to show the token
  line never counts as visible. A focus sent while a cold view's socket connects is now
  held until it opens (#560), so the run logs no `InvalidStateError`.
- The ≈ Session ask needs a model and a human turn: the fake codex writes a rollout but no user
  message, and `vh` sets `HAGE_INFERENCE=off`, so `sessionAsk` is null and the card title is the folder. Its logic is
  proven by `tests/test_session_ask.py` and `tests/js/session-node.test.js`.
- A Session ask in vh: start with `"$VH" up --env HAGE_INFERENCE=on`, then copy
  `scripts/fake_claude_session_ask.py` to `$HV_ROOT/bin/claude` (after `up`: each `up` makes a new
  `$HV_ROOT`), give the session a folder with
  `.git/HEAD` (the fake codex then writes `session_meta`), prompt it once, append the human turn
  with `scripts/codex_user_turn.py` (as in `session-ask.md`), run `"$VH" hage discover`, then
  `"$VH" hage activity <name>` until the turn shows its ask. `session.list` then has its `sessionAsk`.
- `vh` refuses an adopted session (`origin: "foreign"`) in `hage` and `rpc`: drive it only in the
  page, and do not run `hage activity` on it.
- The subagent Tab adds no height to its node, so it hangs out below the node's box, with or
  without jobs: in the Ledger it reaches into the top of the next row, and a badge strip under the
  node (a held agent message's `✉1`) draws over it (`elementFromPoint` gives `rect.xstrip-bg`).
  This is not a #916 failure.
- `session.prompt` takes `text`, not `prompt`. A wrong key gives `KeyError: 'text'`.
