# Moving a core feature onto hage extensions

The migration checklist: how to move one feature that is still in hage's core into a built-in
**hage extension**, and the list of the features that are still in core, with the extension points
each one needs. It is the input of the map
[Moving the remaining hage features onto hage extensions](https://github.com/maxxhuang/hage/issues/285).

Read [`adding-a-hage-extension.md`](adding-a-hage-extension.md) first: it says how to build any
extension. This doc adds what a **move** needs. The steps come from the moves that are done:
`inferred` (Activity and Subject, a daemon half, from
[Build: inferred as a built-in extension](https://github.com/maxxhuang/hage/issues/281)) and
`session-node` (the session node, a page half, from
[Build: session-node as a built-in extension](https://github.com/maxxhuang/hage/issues/283)) and
`prose` (row prose, a daemon half with a timer, from
[Build: row prose as a built-in extension](https://github.com/maxxhuang/hage/issues/289)) and
`subagents` (Subagents in the panel, a page half on `hage.core` and a panel anchor, from
[Build: core methods (P1) and panel anchors (P4) for a page half, with Subagents in the panel](https://github.com/maxxhuang/hage/issues/299)) and
`terminal-actions` (Terminal actions, a page half on P1, P2 and the `actions` anchor, from
[Build: a fuller session form (P2), with Terminal actions](https://github.com/maxxhuang/hage/issues/301)) and
`history` (Activity history in the panel, a page half that had a toggle inside a core row, from
[Build: Activity history in the panel as a built-in extension](https://github.com/maxxhuang/hage/issues/303)) and
`open-turn` (the open turn, a page half on `hage.core.follow` that kept a cursor, from
[Build: the open turn in the panel as a built-in extension](https://github.com/maxxhuang/hage/issues/307)) and
`filing` (Filing and Describe in the panel, a page half with an edit box, from
[Build: Filing and Describe in the panel as a built-in extension](https://github.com/maxxhuang/hage/issues/306)) and
`ledger` (the whole Ledger view, a `hage.view` on the P6 host points, from
[Build: the Ledger view as a built-in extension (P6)](https://github.com/maxxhuang/hage/issues/340)).

**Keep it current.** A move ticks its row in Part 2 and writes what it learned into Part 1, in the
same change. A new feature in core adds a row to Part 2.

## Part 1: the steps

### 1. Map the feature before you move it

- [ ] List every place in core that **reads or writes** the feature: daemon modules, `Store`
      tables and columns, `session.list` row fields, RPC methods (`_rpc_<name>`, and `FORWARDED`
      for hage web), CLI commands, page scripts, CSS, settings, `hage doctor` features.
- [ ] List what **other core code** reads from it. Each reader must change to read the
      extension's public output (`row.ext.<id>`, a public method, a slot), or the part it reads
      stays core. Example: `fleet.js` and `hage activity` now read `row.ext.inferred`.
- [ ] Find the parts that are **shared with a feature that stays**, and leave them in core until
      that feature moves too. Examples: the plate CSS (`rect.plate`, `text.l1/lq/l2/cut`,
      `.plate-*`) in `style.css` is shared with the Tray rows; the subagent marks on the node edge
      (now `hage.session.edge`, drawn by the host outside the drawer) and the start mark
      (`lineagePlate`, until the corner anchor, #1217) were other features, so they stayed outside
      the `session-node` drawer.
      The subagent mark shapes and `subagent-tree.js` are copied into `subagents` (#341), and
      core keeps its copies for the Tray marks and the legend until those points come (#343).
      `subagents/page.js` also has a copy of `fleet.js`'s `PH_BASE = 58` (the node's least
      height: the agent icon's column), where the rail starts; it stays a copy
      until #343. Keep the copies equal.
      `fleet.js` `START_ICON` is a copy of `session-node`'s start mark icon paths, for the legend's
      start keys, until the legend items move ([#1218](https://github.com/maxxhuang/hage/issues/1218)).
- [ ] A **focus or open state** that a core global held for the moved feature
      (`SubagentNodes.panelFocus`) becomes a host value (`ctx.open(sid, e, {subagent})` sets
      it, `ctx.focus` reads it), so no extension reads a core global for it. A layer's
      `ctx.focus` is the picked session's focus; the floating list lights that row with it.
- [ ] A **copy** that a view kept of another extension's drawing (the Ledger's subagent rows)
      goes back to its owner through a host point the view draws (`hage.session.rows`, drawn
      with `ctx.rows(sid)`, #342), so the drawing lives in one place.
- [ ] A **floating list** that core placed and followed by hand (`#subpop`) becomes a
      `popover` layer with a function anchor (`open(args, {anchor: () => el})`): the
      extension keeps the element of its latest draw, and the host places, follows and closes.
- [ ] Check **how fresh** core keeps it. A value core computes at each `session.list` is fresh
      at each 2 s poll; an extension that waits for core events is late by up to the 60 s sweep
      for a session hage does not drive. Keep it fresh with `hage.every` (Part 1 of the guide);
      `prose` stats each transcript every 2 s and reads only a changed one.
- [ ] Check the **daemon session form** (`_session_form`): a field computed from the feature
      (`name`, `said` from prose) now reads the extension's row fields, so its meaning holds.
- [ ] Check each needed point against the API (README "hage extensions"). A missing point is its
      own commit before the move (guide, step 7). Write the list of missing points into the
      ticket first.
- [ ] Check what the feature **reads**. The updates of `hage.transcripts.read`/`tail` are
      normalized: no tool result text, no parent links, no compaction marks. A feature that
      reads the agent's own format (the hand-off) uses `hage.transcripts.records`, and takes
      who wrote a message from its `said`, not from a copy of core's rules.

### 2. Build the extension beside the old code

- [ ] Make `app/src/hage/extensions/<id>/` and build the feature only on the `hage` object
      (guide, steps 2 to 4). Copy the logic; do not import it from the old module.
- [ ] Long work on the extension's own threads, stopped when `hage.model` (or the copy) is gone;
      row fields pushed under the lock that guards them.
- [ ] A page feature that needs a new fact about a session gets a **session form field**
      (`extSessionForm` in `ext-host.js`) or a draw **`ctx` item**. View state goes in `ctx`,
      because the form is cached per poll. A core view that links into the feature (a press on a
      subagent node lights a `subagents` row) gives it as a `ctx` item (`ctx.focus`).
- [ ] A panel feature that wrapped `facts` takes the **anchor** where it was (`at`), and reads
      core with `hage.core` (a name missing from `PAGE_CORE` is an API change). A helper core
      shares with a feature that stays (the marks, the age words) is copied, not imported.
      Example: `focusPane` stays in core for the ask block's Focus in Herdr and for Answer in
      terminal; `terminal-actions` has its own copy over `hage.core.call("terminal.focus")`.
- [ ] A panel feature with its own pressed state (core's `ui.ack`) keeps it in the mount, and
      draws its own element again; it does not call core's `render`. What core did to the panel
      after a press (Focus closed it after 1.2 s; Open polled at once) is gone unless the API has
      it: say so in the ticket.
- [ ] Look at the **Conversation tab**: it shows only the sections at `end` under the asks. A
      feature moved to `actions` or `activity` stays on the Activity tab, as it did in core.
- [ ] A control the feature put **inside a core row** (the History button in the `activity` row)
      cannot stay there: the extension gets its own row at the anchor, with its own control. That
      is a look change: check it with Max.
- [ ] What the wrap did to **core's own rows** stays core (`history.js` gave the `subject` and
      `activity` values their classes; `fact` in `fleet.js` does that now), and a CSS class that
      core used from the feature's file gets a core rule of its own (`conv-busy`).
- [ ] A core script that **reset the feature's cache** (`live.js` at a turn end) cannot reach it
      after the move: the extension takes its own signal (`history` reads again when the form's
      `state` changes, through `hage.on("sessions")`).
- [ ] A helper that a **core view still uses** stays core, and the extension has its own copy:
      `keptOut` stayed in `fleet.js` for the `task` fact when `filing` and `ledger` moved. A core
      helper over the lineage (`rootOf`, `Lineage.ledger`) becomes a walk over `ctx.sessions()` by
      `parentId`; a pure core helper only the moved feature used (`SubagentTree.ledger`) moves
      out with it, and its tests move to the extension's.
- [ ] Core's view state for the feature (`ui.describing`) goes, with each reset of it (`pick`,
      `unpick`, `dismiss`, Esc). The mount is per session and is dropped when the panel closes,
      so the reset comes free; Esc the extension takes itself (guide, "A box in the panel").
- [ ] A read that fails **waits** before it reads again (`SOON` in `history`): a redraw after a
      failed read must not start the next read at once.
- [ ] A feature that kept state in the tab's **storage** (`sessionStorage`) keeps it in its module
      instead, per session; say in the ticket what a page reload loses. `open-turn` keeps its
      journal cursor in a module map: a panel opened again goes on from it, and a reload starts
      at the latest turn (`lastTurn`), which shows the same open turn.
- [ ] A stream (`hage.core.follow`) is opened from the mount, and stopped in `dispose` (the host
      calls it when the panel closes). It does not reconnect: after `{end}` or `{error}` the
      next draw follows again from the cursor, after a wait (`open-turn`, 2 s). On a
      `bridge-gone` line it keeps the turn and says "the live stream broke; it reconnects", as
      `live.js` did; the next follow's first line clears it.
- [ ] A core script that **polled at once** (`live.js` called `poll()` on a turn or ask mark)
      cannot: there is no poll call for an extension. The row waits for the 2 s poll; say so in
      the ticket and the README. Core's `act` also gave a notice: `filing` says it with
      `hage.notice`.
- [ ] Sections at one anchor sort by `order`, then by extension id: a moved section that must stay
      before a built-in at the same anchor gives an `order` below 100 (`open-turn` is 50; `filing`
      is 10 and 20, before `terminal-actions`).
- [ ] If core calls the feature's drawer at a fixed place, the host gets a **fallback** for the
      off and failed cases (the bare node for the session node), so hage web stays usable.
- [ ] A **core view** that moves leaves core code that branched on its view key
      (`ui.view === "ledger"` in `drive.js` and `task-panel.js`). Make each a rule about views in
      general (only the Constellation has plates, so any other view puts the prompt box in the
      panel) or a host point the view calls (`ctx.panelHere`, `ctx.taskPanelHere`). Core that
      found the view's elements by its classes (`#root tr[data-key]`, `.sect[data-key]`) finds
      them by `data-session` and `data-task` in `.xview`.
- [ ] The **view key** changes from core's (`ledger`) to `<id>.<key>` (`ledger.ledger`): a saved
      or linked `view=ledger` falls back to the Constellation one time. Say so in the ticket.
- [ ] The feature's **CSS** moves, with each selector under `.ext-<id>`, the layout variants too
      (`:root[data-layout="glass"] .ext-ledger table.led`). A rule core shares (`td.sd .qt,
      text.lq`) is split; a core rule that named the view (`body[data-view="ledger"]`) becomes a
      rule for every view but the Constellation.

### 3. Remove it from core

- [ ] Delete the old module and its calls. Core must have **no special path** to the extension:
      no import of it, no branch on its id. Core reads only its public output.
- [ ] If core still **calls** the feature (spawn calls `ext.handoff.seed`): a `public`
      method, called with `Call("daemon")`. Check `extensions.meta(<id>)` for the off case and
      say it where the feature is offered (an `agent.list` reason, a refused RPC); a page that
      caches the offer reads it again when the form opens.
- [ ] RPC methods and CLI commands: keep their behaviour. A command can stay as a thin core
      command that reads the extension's output (`hage activity`), or become `hage ext <id> <method>`.
      Say which in the ticket.
- [ ] Tests of the old module move to the extension's tests; tests of core readers now read the
      extension's output.

### 4. Move its data

- [ ] A table of the feature becomes keys in `hage.state` (`extension_state` in `hage.db`): a
      migration in `store.py` **copies** the rows. **Do not drop the old table** in the same
      migration. hage has no releases: the drop is a later migration, in the last ticket of the
      map, with `DROP TABLE IF EXISTS` (for `inferred`: #297). Keep the copy migration first: a
      store older than the copy runs both and keeps its rows.
- [ ] Row fields are in memory only: the extension pushes the cached values again at its first
      `sweep.done`.

### 5. Move its settings

- [ ] A core setting can move into the extension (`settings` in `extension.json`, read with
      `hage.settings.get`) **only when no core code reads it**. Example: `subagentNodes` cannot
      move with a node feature, because the Ledger reads it too.
- [ ] A core setting that the extension only reads goes in the read-only `hage.settings.core`
      list (an API change, guide step 7). Add it to both lists (`CORE_SETTINGS` in
      `extension_host.py` and in `ext-host.js`; `test_extension_web.py` fails when they differ);
      a daemon setting (`historyCount` is `history.count`) is read from the daemon's settings, not
      from `web-settings.json`, so the page's `setting` (`ext-host.js`) maps it from its own copy.
- [ ] Keep a setting in core when its Settings tab holds others that must stay (`historyStyle`
      stays beside Entries and Read per turn, which the daemon reads).
- [ ] An option that stays in core and that the extension reads is not duplicated.
- [ ] A moved setting's stored values move **once**, at daemon start, from their core key to
      `extensions.<id>` (`_move_handoff_settings` in `daemon.py`); no fallback read. A value
      the person set in `extensions.<id>` wins. `settings.get/set` drop the old key, and the
      page drops its rows: hage draws the extension's tab.
- [ ] A setting's `says` is one fixed text; a core row that said something per value loses that.

### 6. Check, document, close

- [ ] Host tests still pass with `no_builtins`; the extension's own tests load the real built-in.
- [ ] `hage extensions off <id>`: the feature is gone, the rest of hage works, `hage doctor` shows
      its features as `off`. Then on again.
- [ ] Browser check for a page feature: it looks the same as before the move.
- [ ] `app/README.md`: the feature's own section now says it is a built-in extension and how to
      switch it off; move its text into "Built-in extensions" if it was elsewhere.
- [ ] Tick the feature in Part 2 below, and write any new trap into Part 1 and the guide.

## Part 2: the features still in core

Surveyed on 2026-10-23 (main 037f0b4); final verdicts from
[Final verdict for each feature still in core](https://github.com/maxxhuang/hage/issues/296).
Names are functions and files, not line numbers, so that the list stays true while the code moves.
**Verdict**: ✓ or _done_ (moved, with its ticket), **core** (it stays, for the reason given), or
**later** (it waits for points out of this map; the link names the line in the map's Out of scope).
The **later** rows and their points are the input of the follow-up maps.

### The missing points

Most features wait for the same few points. Each one is an API change (guide, step 7).

**Daemon** (now: events only notify; `_ExtensionCore` has no adapter, and of the store it only
reads sessions and artifacts and writes an artifact's `description`; an extension's own CLI
command is `hage <name>` by D8):

- **D1. Session actions**: prompt (with a sender), cancel, resume, stop, new, for an extension.
  ✓ The first slice, [D1: session actions for an extension](https://github.com/maxxhuang/hage/issues/347)
  (API level 11): `hage.sessions.prompt(id, text, *, sender, hop, ifIdle, wake)`, `stop` and
  `turn`; core keeps the one-writer rule and the atomic idle check (refusals `busy`, `ask`,
  `queued`, `not-driven`). Level 14: `wakeNote` (the conversation's "woken by …" note at the
  resume, `woken` on the journal's `turn_started`) and `stop(id, ifIdle=True)` (the idle
  check and the stop in one step). Not built yet: cancel, new, and resume without a prompt.
- **D2. An ask gate**: a chain that can decide or hold an ask, and `asks.answer`. A core event that
  changes what core does is a design decision (it is not notify-only).
- **D3. Store writes and list hooks**: set a session's task, archive; a `session.list` filter
  (hide a row) and grouping.
- **D4. An adapter registry**: register an agent adapter from an extension, with its hook
  installer, ACP client and doctor checks; per-agent facts on the session for other extensions
  and for hage web.
- **D5. A turns read**: `hage.turns`, the turn index and the history cost means.
- **D6. Bridge routes**: an extension's own route in hage web (now only `/ext/<id>/<path>` files
  and `web=True` methods).
- **D7. A model provider**: an extension that gives `hage.model`.
- **D8. CLI commands** for an extension (`hage <command>`, not only `hage ext <id> <method>`), with a
  caller that core stamps: ✓ built (API level 12) by
  [D8: top-level extension commands with a stamped caller](https://github.com/maxxhuang/hage/issues/348):
  `"commands": {"<name>": "<method>"}`, the method gets `CommandCall` (`argv`, `caller`) and
  returns `CommandResult` (`text`, `exit`); the caller from the adapter's `session_env`, else
  the parent-pid walk (the session's `pid`); a clash fails the load. Level 14: stdin, only
  when the method asks (`CommandResult.stdin`, then `CommandCall.stdin`), with a 2 s wait for
  an open, empty stdin.
- **D9. More events**: per tool call, `session.archived`, `described`, `assigned`, `moved`.
- **D10. Standing text**: ✓ built (API level 13,
  [#349](https://github.com/maxxhuang/hage/issues/349)): a public method `standing(session,
  agent)`; core joins the texts at create, fork and resume and puts them through the agent's
  `standing_route` (claude system-prompt append; omp/pi `before_agent_start`; agy none).
  Sessions hage did not start ([#531](https://github.com/maxxhuang/hage/issues/531)): **core**
  `hook.standing` gives the same joined text to the agent's hook (claude and agy
  `SessionStart`, omp/pi `hage.ts`); the route sits beside `hook.*`, and a session hage does not
  know yet gets a session form with `id` None (no API level change).

**Page** (now: the mount points of README "The page half"):

- **P1. Core methods from a page half**: ✓ built (API level 2): `hage.core.call`/`.follow` over
  `PAGE_CORE` (`web/__init__.py`), with the methods the panel moves need, the routes
  `terminal.focus/open/watch` and the stream `session.journal`. Other core methods and
  `/api/conversation` are still out of reach; a move adds a name when it needs it.
- **P2. A fuller session form**: ✓ built (API level 3) for what this map's moves read: `drives`,
  `terminal` (`{pane, resume: {command, warning, live}}`), `description`, `taskAssignedBy`, and
  `ctx.herdr()`; level 9 added `keptOut`, `standingGrant`, `subagents`, `turnStartedAt`,
  `nameHint` and `saidHint` (the Ledger; `lineHint` from level 20); level 75 added `model`
  (the shown model, for the agent icon's tooltip). Page form only: the daemon's `_session_form` is
  unchanged. Not yet: asks, `runsIn`, `origin`, `interrupted`, task name (`ctx.tasks()` has it),
  `resumable`, `gate`.
- **P3. More core settings** in `CORE_SETTINGS` (now nine): `terminalView` (level 3, for
  Terminal actions), `historyStyle` and `historyCount` (level 4, for Activity history). The
  others are not.
- **P4. Panel tabs and a panel bar**; sections at a chosen place. ✓ The place is built (API
  level 2): `panel.section`'s `at`, with the anchors `actions`, `activity`, `end`. ✓ Tabs are
  built (API level 15, [Panel tabs](https://github.com/maxxhuang/hage/issues/354)):
  `hage.panel.tab({key, title, order, mount, when})` after Activity and Conversation, with the
  header and the asks and no section anchors; `hage.panel.open(id, {tab})` and
  `ctx.open(id, e, {tab})`. A tab not shown (owner off, `when` false) gives Activity. A bar is
  not. The task panel has its own list (API level 8,
  [#338](https://github.com/maxxhuang/hage/issues/338)): `hage.task.section` at the anchor
  `sessions`, with `ctx.task` and the task's `ctx.sessions()`.
- **P5. Layout and Constellation points**: a layout, a lineage style, hubs, edges, blocks.
  The hub stays core; a pill on it is the host point `hage.task.badge` (API level 10,
  [#339](https://github.com/maxxhuang/hage/issues/339)), the same shape as the session badge.
  Edges between nodes: ✓ built (API level 16,
  [#355](https://github.com/maxxhuang/hage/issues/355)) as `hage.constellation.wires(key, fn)`,
  UI as data: `fn(ctx) → [{from, to, tone, line, count, title, press}]`, and core draws each
  wire from node edge to node edge, with an arrowhead and a count bead, in each layout and
  through a drag (`Ext.wires`, `Ext.moveWires`; fleet.js keeps each drawn node's box in
  `nodeBoxes`). A wire with an end not drawn is not drawn. A layout, a lineage style and blocks
  are not points.
- **P6. Ledger rows**: ✓ built (API level 9,
  [#340](https://github.com/maxxhuang/hage/issues/340)) as host points for a view, not as a row
  wrap: the whole Ledger is the built-in `ledger`. `ctx.panelHere(el)` and
  `ctx.taskPanelHere(el, taskId)` put core's panel in the view's element; `ctx.columns()`,
  `ctx.columns(id)` and `ctx.badges(id)` draw `hage.ledger.column` and the badges; the view state
  (`picked`, `pick`, `pickedTask`, `focus`, `halo`, `glow`, `shown()`, `pulled`), the task order, `hold`,
  `redraw`, `editTask`, `newSession`, and `open`'s `{subagent}`. ✓ Rows under a session
  (API level 26, [#342](https://github.com/maxxhuang/hage/issues/342)):
  `hage.session.rows(key, fn)`, drawn by a view with `ctx.rows(id)`; `subagents` fills it, and
  the Ledger keeps no copy of the subagent rows.
- **P7. Mounts outside `#root`**: ✓ the modal is built (API level 6,
  [#326](https://github.com/maxxhuang/hage/issues/326)): `hage.layer({key, kind, mount})` →
  `{open(args), close(), isOpen()}`, on `body`, with the mount, update and dispose of a
  section and an `escape()` that may keep it open; the host owns Esc (first, before core's),
  the backdrop, the focus, one modal at a time, and the close at a page-half change. The kinds
  `bar` and `float` (Compose) throw "not yet built" until their move builds them. The
  **pressable badge** came with it: `hage.session.badge(key, fn, {press})`, on the node pill,
  the Ledger flag and the panel fact; a daemon badge is not pressable. ✓ `popover` is built (API
  level 16, [#355](https://github.com/maxxhuang/hage/issues/355)): `open({anchor: el, …})`, a box
  placed once next to the anchor; a press outside closes it (`Ext.pressed`, from core's capture
  `pointerdown`), Esc closes it before a modal; one popover at a time. The subagent room's
  popover can move onto it.
  Points from one extension to another as HTML (`hage.marks`, `history.turn`) and the soft
  need `wants`: [History turn marks](https://github.com/maxxhuang/hage/issues/356).
- **P8. A focus keep across a redraw** (`drive.js` wraps `render` for it).
- **P9. Rows in a core Settings tab** (now an extension has only its own tab). For agents only, the
  other way: core puts an agent's ask rows in its adapter extension's tab ([#420](https://github.com/maxxhuang/hage/issues/420)).
- **P10. A corner anchor** on a slot (for the start mark) and a legend item list.

### Daemon, CLI and hage web server

| Feature | Core code | Verdict |
|---|---|---|
| Agent adapters | the registry (`agents.py`: `load`, `registry`, `form`; read by the daemon at its start, `preflight.py`, `web/terminal.py`, `web/__init__.py`), `adapters/` (the contract and shared helpers), `agent.list` | ✓ **done** ([D4](https://github.com/maxxhuang/hage/issues/308), [ADR 0004](../adr/0004-agent-adapters-are-extensions.md)): the registry, `hage.agent_api` and the agent form, with **pi** as the built-in adapter extension `extensions/pi/` ([#420](https://github.com/maxxhuang/hage/issues/420), level 30); **omp** ([#421](https://github.com/maxxhuang/hage/issues/421)), **agy** ([#422](https://github.com/maxxhuang/hage/issues/422)), **codex** ([#426](https://github.com/maxxhuang/hage/issues/426)) and **claude**, the lowest `order` ([#423](https://github.com/maxxhuang/hage/issues/423)), as `extensions/<agent>/`. Core has no agent of its own: `default_adapters()` and `CORE_ORDER` are gone. `adapters/` keeps the contract and the helpers `hage.agent_api` re-exports. Of those, two serve both pi and omp, so neither extension owns them: the transcript format in `adapters/pi_family.py` (`omp_identity`, `omp_updates`, `pi_family_records`; omp is a fork of pi and writes the same records) and the agent-extension installer in `adapters/extension_hook.py` (`ExtensionHook`, `ExtensionHookPart`, `standing_env`). omp's fork helpers (`omp_parent`, `omp_fork_copy`) are omp's only, in `extensions/omp/fork.py` |
| Discovery and the sweep | `sweep`, `_scan`, `_adopt`, `discovery.py`, `exitwatch.py`, `ledger.py`; `session.discover` | **core**: it writes the store and is the source of the core events |
| Asks and the gate | `asks.py` (`Asks`: every open ask and its waiter, the ACP gate, the hook park and deadlines, the agy dialog watch, `policy_refusal`); in `daemon.py` `_gate_for` and `_rpc_hook_permission` (routing only) and `_hold`; `extensions/agy/policy.py`, `claude_rules.py`, `ask.*`, `hook.*`, `hook_shim.py`; the Never level of the grant check (no agent session answers or hands back an ask, #402) | **core**: a human decides, one place answers. An auto-answer or a rule needs D2 |
| Agent access (the grant check) | `grants.py` (`CORE`, the level table; `NotGranted`, `check`, `switches`); in `daemon.py` `_grant_check`, `_command_check` and the target rules (`_not_on_own_session`, `_only_own_session`, `_only_own_task`); `access` in `extension.json` (`Manifest.access_commands`, `access_methods`); `agentAccess` in settings and Settings → Agent access | **core**: one gate for every agent caller ([#463](https://github.com/maxxhuang/hage/issues/463), [#565](https://github.com/maxxhuang/hage/issues/565)); it replaced `_refuse_if_agent` and `_refuse_agent_setting`. The *hage for agents* extension owns only the standing text |
| Ask settings (`askTools`, `askDeadline`) | `_ask_tools`, `_ask_deadlines` | **core**: they are the gate's rules |
| Drive: send, steer, cancel, mode | `session.prompt`, `_send_during_turn`, `_steer_through_extension`, `session.cancel`, `setMode`, `setConfig`, `attach`, `watch`, `journal.py` | **core**: the one writer of a driven session |
| Spawn, resume, stop | `session.new`, `_new_in_pane`, `paneStarted`, `session.resume`, `_one_writer`, `session.stop`, `_resume_interrupted` | **later** ([out of scope: D1](https://github.com/maxxhuang/hage/issues/285), [D1](https://github.com/maxxhuang/hage/issues/295)): core runs them; D1 ([#347](https://github.com/maxxhuang/hage/issues/347), level 11) lets an extension prompt (with `wake`, a headless resume), stop and read the turn; its first user is agent messages |
| Hand over (Take over, Move to Herdr) | `handOverPlan`, `takeOver`, `moveToHerdr`, `_end_terminal` | **later** ([out of scope: D1](https://github.com/maxxhuang/hage/issues/285), [D1](https://github.com/maxxhuang/hage/issues/295)): it needs D1 and D4 |
| Fork and seed hand-off | `_fork_source`, `_fork_and_let_go` (the pane fork path), `_spawn_start`, `_handoff`, `_handoff_agents`, `handoff.py` (`ID`, `OFF`) | ✓ the text builder ([#290](https://github.com/maxxhuang/hage/issues/290)) and the seeding ([#304](https://github.com/maxxhuang/hage/issues/304)): `ext.handoff.seed` makes the preamble and the File-mode file, with the Handoff settings in the extension; no D1 needed. Core: the fork, the spawn and the handoff folder (`_read_dirs` on resume, `_drop_handoff` on forget and on a failed spawn, `seeded`) |
| Subagents reader | `session.subagents`, `_subagents_for`, `subagent_lists.py`, per-adapter `subagents()` | ✓ **core** ([D4](https://github.com/maxxhuang/hage/issues/308)): `session.subagents`, `_subagents_for` and `subagent_lists.py`; each adapter's `subagents()` is in its adapter extension (pi has none; claude's moved in [#423](https://github.com/maxxhuang/hage/issues/423)) |
| Background jobs reader | `session.backgroundJobs`, `hage jobs`, per-adapter `background_jobs()` (`extensions/claude/jobs.py`, #371; `extensions/omp/jobs.py`, #373); the panel section and the row field `running` (#585, through `hage.sessions.backgroundJobs`) are already the built-in `background-jobs` | **later** ([D4](https://github.com/maxxhuang/hage/issues/308)): it moves with the adapters |
| Skill uses reader | `session.skills`, `hage skills`, per-adapter `skills()` (`extensions/<agent>/skills.py`, `adapters/pi_family_skills.py`, #446); the panel section and the rail are the built-in `skills` extension (#447, page half only) | **later** ([D4](https://github.com/maxxhuang/hage/issues/308)): it moves with the adapters |
| Activity history | `session.activity/read/stop/range`, `history.py`, `_history_on_sweep`, `turns.py` | **later** ([out of scope: D3, D5–D9, P3, P5–P10](https://github.com/maxxhuang/hage/issues/285)): the daemon half needs D5; the panel moved ([#303](https://github.com/maxxhuang/hage/issues/303)) |
| ~~Row prose (title, first message, quote)~~ | moved: built-in `prose` ([#289](https://github.com/maxxhuang/hage/issues/289)); core keeps `agentTitle` in the session form | done |
| Conversation (Toad) and `acp-proxy` | `web/conversation.py`, `web/views.py`, `web/retention.py`, `web/spare.py`, `toad.py`, `web/toad_patch/`, `acp_proxy.py` | **core**: the bridge and the ACP client. A move needs D6 |
| Herdr and terminal (Focus, Open, Watch) | `herdr.py`, `web/terminal.py`, `/api/focus`, `/api/open`, `/api/watch`, `_settle_panes` | ✓ **core** ([D4](https://github.com/maxxhuang/hage/issues/308)): the routes, `herdr.py` and `_settle_panes`; `herdr_join_field`, `pane_start` and `resume_argv` are in each adapter extension, and `web/terminal.py` reads them from the registry (no agent named there since [#423](https://github.com/maxxhuang/hage/issues/423)). The panel buttons moved ([#301](https://github.com/maxxhuang/hage/issues/301)) |
| `hage doctor` | `preflight.py` (`CHECKS`, `CORE`, `TOOLS`, `declared`), `cli.py` doctor | **core**: the framework; the `model` check (the model driver stays core; `HAGE_INFERENCE` switches it off, and each feature that needs it is `off`); History text (it goes with the daemon half of Activity history, **later**); the Herdr and Toad checks (their owners, the pane binding and the Conversation, stay core). ✓ Subject and Activity ([#291](https://github.com/maxxhuang/hage/issues/291)): `inferred.lines` in `inferred`, which needs the core check `model` |
| Settings | `settings.get/set`, `web/settings.py` `OPTIONS`, `/api/settings` | **core**: the framework. Each key moves with its feature (Part 1, step 5) |
| Archive, forget, rename and Reclaim | `session.archive`, `forget`, `forgotten`, `unforget`, `describe`, `inventory`, `inventoryAdopt`; retained tombstones in `Store`; `hage.sessions.forgotten/restore/inventory/adopt`; retained and missing-reference session form fields | **core** ([#330](https://github.com/maxxhuang/hage/issues/330), API level 56): retained metadata, reserved names, original-id Restore without starting a process, missing-parent/task references and explicit all-date non-adopting inventory. `PAGE_CORE` opens these reads/actions and `session.list/resume/forget/stop`; the Closed window, the panel's Resume and Archive and the Undo after a forget were the built-in `closed` extension ([#331](https://github.com/maxxhuang/hage/issues/331)); since [#706](https://github.com/maxxhuang/hage/issues/706) they are the built-in `search` extension, the ⌘K Palette (Resume and Archive stay in the panel); the missing nodes are drawn by core in the Constellation and by `lanes` and `ledger` in their views |
| Tasks and filing rules | `task.*`, `session.assign`, `_file_by_rule`, `_refile`, `tasks.py`; the placers `HUMAN`, `RULE` and `EXTENSION` in `store.py` | **core**: the grouping that the views and Task editing draw. Filing rules from an extension would need D3. The panel's Filing and Describe moved ([#306](https://github.com/maxxhuang/hage/issues/306)). The placer `extension` ([#411](https://github.com/maxxhuang/hage/issues/411), API level 27) records a Task an extension gave to `hage.session.create`; `hage ls` shows `[by extension]`, the panel's task fact (`TaskPanel.fact`) "placed by the extension that created it" |
| Plan progress ([#573](https://github.com/maxxhuang/hage/issues/573)) | `_plans_for` (stat-key cache `_plans_seen`), `session.plan`, the `session.list` row field `plan` (`plan: true`), `hage plan`; the reader is the adapter member `plan` (`hage.agent_api.plan_progress`) | **core**: each agent's plan is an `AgentAdapter` member (concern 1), and the daemon fans it out at `session.list` as it does `skills` and `subagents`; an extension has no row-list hook to add a field to every row at list time (D3). Card G's chip is the page half's (`session-node`, form field `plan`, level 66) |
| Git branch ([#575](https://github.com/maxxhuang/hage/issues/575)) | `_branches` (stat-key cache `_branches_seen`), the `session.list` row field `branch`; the reader is the adapter member `branch` | **core**: an `AgentAdapter` member read at list time, as plan progress. `session-node`'s + PR / CI reads the checked-out branch itself (`git symbolic-ref`), since only claude and codex record one |
| Agent schedules reader ([#716](https://github.com/maxxhuang/hage/issues/716)) | `session.list {schedules: true}`, `_schedules_for` and `_stored_turns` in `daemon.py`, `agent_schedules.py` (`view`: the state and the next fire, computed at each read), the per-adapter `schedules()`; `hage.agent_api.agent_schedule_view` (level 111) | **core**: an `AgentAdapter` member read at list time on a view's request, as skills and subagents; each agent's reader is its adapter extension's. The scheduler's page half draws the rows. |
| Last time you wrote ([#575](https://github.com/maxxhuang/hage/issues/575)) | `_you_wrote`, `Store.last_written`, the `session.list` row field `youWroteAt` | **core**: it reads the turn index (`activity_turn`) and the live turns of driven sessions, which only core has; `hage.extension_api` exposes neither |
| Trail ([#574](https://github.com/maxxhuang/hage/issues/574)) | `Store.trails`, the `session.list` row field `trail`; Next by rules in `needs-you.js` `cardNext` | **core**: it reads the end lines in the turn index (`activity_turn.line`), which no extension can read; card G draws it from the form fields `trail` and `next` (level 65) |
| Temp-folder sessions | `tempcwd.py`, the `tempCwd` filter in `session.list` | **later** ([out of scope: D3, D5–D9, P3, P5–P10](https://github.com/maxxhuang/hage/issues/285)): it needs D3 (a list filter) |
| Model driver | `inference.py` (`ClaudeCliDriver`, `HAGE_INFERENCE`, `HAGE_MODEL`) | **later** ([out of scope: D3, D5–D9, P3, P5–P10](https://github.com/maxxhuang/hage/issues/285)): it needs D7 |
| Notifications (new) | none in core | **later** ([out of scope: new features](https://github.com/maxxhuang/hage/issues/285)): not a move, as nothing is in core; a new extension can use `ask.opened`, `turn.ended`, `hage.notice`, `hage.status` now |
| Agent messages (new) | none in core: the terms in `GLOSSARY.md` | ✓ **new extension** ([#345](https://github.com/maxxhuang/hage/issues/345), built in [#350](https://github.com/maxxhuang/hage/issues/350)): the built-in `agent-messages`, its messages in `hage.state` (`m/<id>`), `hage message` on D8, delivery on D1 (`hage.sessions.prompt(ifIdle=True)`), the standing text on #349, a panel row and a badge. The limits ([#351](https://github.com/maxxhuang/hage/issues/351)) are in the extension too: hop, rate and body size at send, frame escaping, the per-session refuse (`refuse/<session>`), expiry in its `hage.every` tick, the woken-process cap and the idle stop (`w/<session>`, `hage.sessions.stop(ifIdle=True)`), the numbers as its settings; the off switch is its on/off. The review fixes: Discard (web only, as Deliver now and the refuse: no CLI verb, because caller None is also an unadopted session), the body from stdin (D8 level 14), the "woken by an agent message" note (D1 `wakeNote`), the hop limit at hop ≥ `maxHops`, hop 1 for the Assistant and triggers, the kind from `SENDERS` by the stamped extension id, no expiry for messages to `assistant`. The view ([#353](https://github.com/maxxhuang/hage/issues/353), level 18, `wants: ["history"]`): the page draws the `✉n` badge (pressable, `hage.panel.open` to the Messages tab; the daemon badge is gone), the "Do not accept" switch at `actions`, the not-delivered messages at `activity`, the "woken by" strip at `end` (from the newest turn in `session.activity`, matched to a delivery by the turn's `requestId`), the Messages tab (`hage.panel.tab`, setting `messagesTab`), the pair wires (`hage.constellation.wires`, setting `wires`) with a `popover` card, and the `history.turn` marks; a refused send or reply is a record `r/<id>` |
| Live delivery (new) | `_prompt_through_channel` and `_ask_extension` in `daemon.py`, `live_channel.py` (`Channels`: holds, requests, the `channel_turn_*` and `channel_queue_drop` events); `session.prompt`, `frames` and `agent_end` in `hage_extension.ts`; `CHANNEL_LEVEL` in `extension_api.py` | **core** ([#360](https://github.com/maxxhuang/hage/issues/360), built in [#387](https://github.com/maxxhuang/hage/issues/387), API level 22): it holds the agent's channel and writes the turn record, as a driven start does; `agent-messages` (level 22, [#388](https://github.com/maxxhuang/hage/issues/388)) only maps the refusals to hold reasons (`in a turn`, `you are typing`, `not driven; <agent> has no channel`, the last with `noChannel` and no Deliver now). The queue behind a turn ([#389](https://github.com/maxxhuang/hage/issues/389), API level 23: `queue`, `QUEUE_LEVEL` and the `channel_turn_start` event in core; `message_start` in `hage_extension.ts`) is core too; `agent-messages` (level 23) only passes its setting `queueInTurn` and marks `queued` as delivered, "queued in the agent". The claude channel ([#393](https://github.com/maxxhuang/hage/issues/393), API level 24: `extensions/claude/channel.py` since [#423](https://github.com/maxxhuang/hage/issues/423), behind the adapter's `queue_prompt`; `_prompt_queue_only`, `_queue_only_receipt` and `_channel_record_since` in `daemon.py`, `Channels.transcript_turn`, the adapter's `queue_only_channel` and `channel_record`, `QUEUE_ONLY_LEVEL` and the core event `channel.receipt`) is core too; `agent-messages` (level 24) marks it "queued in claude" and maps the receipts (`waiting in claude's dialog`; held again with `letGo`) |
| Session names (new) | `session.name` column and `session_name` table, `check_session_name`, `free_name`, `name_session`, `release_name`, `child_name`, `advised_name`, `fold_session_name`, `untaken_name`, `folded_name`, the fixed name (`name_fixed` column, `fix_name`, `SessionNameFixed`) and the name step of `resolve` in `store.py`; the `nameFixed` row field and `SessionNaming.renamable` (no rename control) in hage web; `[fixed name]` in `hage ls`; `session.name` (and its `advise`, #487), the `name` of `session.new` and `_name_spawn` (the name is held before the agent starts) in `daemon.py`; `hage name` (bare: the name or the advice; `--suggest` calls `ext.inferred.suggestName`), `hage new --name` and the `NAME` column of `hage ls`; `hage.sessions.resolve`, `hage.sessions.foldName` (API level 33), `hage.sessions.nameSources` (API level 34; the built-in `inferred` suggests a name from them, #489) and the form fields `name` and `line` (the old form for an extension of level 19 or lower) | **core** ([#363](https://github.com/maxxhuang/hage/issues/363), built in [#367](https://github.com/maxxhuang/hage/issues/367), API level 20): `hage ls`, the panel, the node, every `<session>` argument and agent messages use it; the extension resolves with `hage.sessions.resolve`. The fixed name ([#411](https://github.com/maxxhuang/hage/issues/411), API level 27) is core too: an extension asks for it with `hage.session.create(fixedName=True)`, and core refuses a rename and a clear in every caller |
| A prompt's origin (new) | `origin` and `rule` on `hage.sessions.prompt` (`ORIGIN_*`, `SENDER_*`, `REFUSED_ACTING_OFF` in `extension_api.py`), the checks in `_Sessions.prompt` (`extension_host.py`), the sender, hop and switch in `extension_prompt` and `_assistant_acting` (`daemon.py`), the `origin` and `rule` columns of `turn_origin` (`store.py`), `live_channel.STARTER`, and the adapter fact `queue_prompt_is_human` | **core** ([#491](https://github.com/maxxhuang/hage/issues/491), decided in [#261](https://github.com/maxxhuang/hage/issues/261) and [#262](https://github.com/maxxhuang/hage/issues/262), API level 41): core sets the sender and the hop of a prompt that counts as the human's and checks `assistantActing` itself (ADR 0006), so no extension can act for the human with the switch off |
| Acting on a Question ask (new) | `Asks.act` and `acted_by` in `asks.py`, `ask` and `act_on_ask` in `_ExtensionCore` (`daemon.py`), the `assistantActing` daemon setting, `hage.asks` in `extension_api.py` | **core** ([#492](https://github.com/maxxhuang/hage/issues/492), API level 42, [ADR 0006](../adr/0006-the-assistant-may-answer-a-question-ask-under-an-acting-rule.md)): the ask gate is core, so core checks the switch and refuses permission asks, plan approvals and free text; the Assistant extension calls `hage.asks.answer` |
| Web bridge, journal limit | `web/__init__.py`, `_journal_limit_*` | **core**: the host |
| Artifact store (new) | `store.py` (`artifact`, `artifact_session`, `artifact_gap`), `artifacts.list/status/delete`, `hage artifacts` | **core** ([#322](https://github.com/maxxhuang/hage/issues/322), API level 5): a second extension will need it; extractors write through the message feed ([#323](https://github.com/maxxhuang/hage/issues/323)), the built-in `artifacts` finds and shows. The three methods are in `PAGE_CORE` |
| Artifacts window (new) | `hage.layer` and the badge `press` in `ext-host.js`; the Esc hook and the pill's pointer skip in `fleet.js`; `.xlayer` and `.xpress` in `style.css` | **core** host points ([#326](https://github.com/maxxhuang/hage/issues/326), API level 6); the window, its table and the one-line panel section are the built-in `artifacts` |
| Task panel sections (new) | `hage.task.section` and `taskSections` in `ext-host.js`; the call in `taskForm` (`fleet.js`) | **core** host point ([#338](https://github.com/maxxhuang/hage/issues/338), API level 8); the task form stays core. The artifacts line "K kept / N new · Open" and the task window are the built-in `artifacts` |
| Task hub badges (new) | `hage.task.badge` and `hubBadges` in `ext-host.js`; the call on the hub in the Constellation (`fleet.js`) | **core** host point ([#339](https://github.com/maxxhuang/hage/issues/339), API level 10); the hub stays core. The artifacts count "K/N" on the hub, which opens the task window, is the built-in `artifacts` |
| Artifact descriptions (new) | `description` in `store.py` (`set_artifact_description`), `hage.artifacts` in `extension_api.py` with its backend in `_ExtensionCore` (`daemon.py`) | **core**: the column and its one-column writer ([#335](https://github.com/maxxhuang/hage/issues/335), API level 7); the model calls and Describe are the built-in `artifact-notes` (a row's Describe is its mark on `artifacts.item`, [#450](https://github.com/maxxhuang/hage/issues/450); Describe N in the selection is still drawn by `artifacts`); no CLI verb, as core does not call `ext.artifact-notes.*` (D8) |
| Message feed (new) | `feed.py` (`MessageFeed`, `messages_of`), `message_extractor` and `message_cursor` in `store.py`, `hage.messages.extractor`, `messages.lookBack`, `hage artifacts <s> --look-back`, the normalizers' `effect`, `rawOutput` and `cwd` | **core** ([#323](https://github.com/maxxhuang/hage/issues/323), API level 5): one cursor, retry and gap rule for every extractor of every extension. `messages.lookBack` is in `PAGE_CORE` |
| Artifact viewer reads (new) | `artifact_view.py` (`viewer_of`, `look`, `read_text`, `served_as`, `TEXTUAL`), `artifacts.file` and `_artifact_text_limit` in `daemon.py`, `artifacts.file` in `FORWARDED` and `PAGE_CORE` | **core** ([#468](https://github.com/maxxhuang/hage/issues/468), API level 37): the path comes from the artifact store, which is core, so a page half never names a path; the daemon caps the text it reads at the Text viewer limit. The pane that draws it is the built-in `artifacts` |
| Text settings (new) | the `text` kind in `SETTING_KINDS`, `_setting` and `setting_error` (`extension_host.py`), with a per-OS `placeholder`; its field in the Settings tab | **core** ([#465](https://github.com/maxxhuang/hage/issues/465), API level 36): the manifest check and the Settings shell are core, as for the other kinds; the first user is `artifacts`' Editor command and URL command |
| Agent-friendly CLI (new) | `session.whoami`, `access_levels` and the reader branch of `session.read` (`AGENT_READ_BUDGET`) in `daemon.py`; `read_cursor` in `store.py`; `whoami`, `read --budget` and `--json` in `cli.py` | **core** ([#581](https://github.com/maxxhuang/hage/issues/581)): they rest on `_caller`, the session store and core's own read cursor, which are core; no extension point is needed |
| Model catalogs (new) | `models.py` (`ModelCatalogs`, `merged`), `model_catalog` in `store.py`, `agent.models`, `hage models`, `_doctor_models`; each adapter's `model_catalog` and `adapters/models.py` (`ModelCatalog`, `CatalogModel`, `session_catalog`, `SessionModels`); `hage.models.seen` in `extension_api.py` | **core** ([#589](https://github.com/maxxhuang/hage/issues/589), [#591](https://github.com/maxxhuang/hage/issues/591), API level 72): one store row for each agent that the spawn form, the live popover and `hage doctor` read; the agent's own list is read in its adapter extension, which hands a session's report to `hage.models.seen` |
| Live config (new) | `session.setConfig`, `session.config`, `_state_config`, `_apply_held`, `held_config` on `LiveSession` (`daemon.py`), `config_at` in `store.py`, `hage config`, the `config_update` journal kind; each adapter's `set_config_option`, `pane_start(config=)` and `resume_argv` flags | **core** ([#595](https://github.com/maxxhuang/hage/issues/595), [#593](https://github.com/maxxhuang/hage/issues/593)): the one writer of a driven session holds a change for the turn end, as it does a prompt; the agent's own command line and option ids are in its adapter extension |
| Reported model (new) | `reported` in `store.py` (`set_reported`), `_store_reported`, `_read_reported_models` and `_read_reported` (`daemon.py`), `adapters/models.py` (`ReportedModel`, `newest_reported`, `reported_update`), `shown_model.py` and `web/static/shown-model.js` (one rule, one fixture), the `MODEL` column of `hage ls`; each adapter's `reported_model` reader | **core** ([#598](https://github.com/maxxhuang/hage/issues/598), [#599](https://github.com/maxxhuang/hage/issues/599), [#600](https://github.com/maxxhuang/hage/issues/600), API level 75: the form field `model`): the row field every view shows; the record reader of each agent is in its adapter extension |
| Update (new, [#688](https://github.com/maxxhuang/hage/issues/688), [#687](https://github.com/maxxhuang/hage/issues/687)) | `update.py` (`hage update`, the restart, the marker that resumes, the rollback), `upgrade.py` (the install per channel, the companion pins), `install.py` (the install channel), `version_check.py`; the drain in `daemon.py` (`drain`, `_rpc_update_*`) | **core**: it stops, installs and starts hage itself, and rolls back a start that fails. An extension runs only in the daemon that the update replaces, so no extension can own the restart |
| Uninstall (new, [#679](https://github.com/maxxhuang/hage/issues/679)) | `uninstall.py`; `uninstall.agents` in `daemon.py` (each agent's hook, shim and skill file, through its hook part) | **core**: it removes the tool itself and what hage wrote into each agent. Each agent's files are its hook part, which an adapter extension declares |
| Update check (new, [#692](https://github.com/maxxhuang/hage/issues/692)) | `update_check.py` (the daemon's check, `update-check.json`, the CLI line, the notice and the doctor row); `update_check` in the daemon settings | **core**: the check runs at daemon start and the CLI, hage web and doctor read its one file. Its source is the install channel (`install.py`), which only core reads |

### hage web

| Feature | Core code | Verdict |
|---|---|---|
| Constellation view | `fleet.js` `constellation`, `drawEdge`, `wireField`; `spots.js`, `task-lines.js` | **core**: the view the others draw into; an extension draws wires between nodes into it (P5, level 16, `hage.constellation.wires`) |
| Artifact file route (new) | `/artifact/<id>/<key>`, `file_key` and `FILE_CSP` in `web/__init__.py`, the `url` it adds to `artifacts.file`; `/artifact/<id>/<key>/<path>` and the `base` it adds for a Markdown file, with `image_beside` in `artifact_view.py` | **core** ([#468](https://github.com/maxxhuang/hage/issues/468), [#505](https://github.com/maxxhuang/hage/issues/505), API level 38): an `<img>` or a frame sends no header, so the route takes a key made from hage web's token, which only core holds; it serves only an image or PDF viewer, or an image in a Markdown file's folder, with a CSP and `nosniff` |
| Status glow (new) | `static/status-glow.js` (which state glows, the swatches, the breath phase), `glowOf` and `noteLooked` in `fleet.js`, `ctx.glow` in `ext-host.js`, the `glow*` keys in `web/settings.py` | **core** ([#486](https://github.com/maxxhuang/hage/issues/486), API level 39): the state comes from core's row and turn facts, the per-browser record of what you looked at and the page's settings, as the halo's does; the offer and error states read only the Assistant's optional row field `ext.assistant.looseEnd`. hage draws the bloom behind the session node outside its drawer (`ext-host.js`, with `StatusGlow.bloom`, as the tray row does), and `ledger` the dot from `ctx.glow` |
| Markdown renderer (new) | `static/markdown.js`, `ctx.markdown` in `ext-host.js` | **core** ([#467](https://github.com/maxxhuang/hage/issues/467), API level 35): one renderer that builds page elements with `h()` and no `innerHTML`, so every page half gets the same hostile-input rules; the first user is `artifacts`' viewer pane |
| ~~Ledger view~~ | moved: built-in `ledger` ([#340](https://github.com/maxxhuang/hage/issues/340)), a `hage.view` on P6 with the task picker, the task drag and the folds; the subagent rows come from `subagents` through `ctx.rows` ([#342](https://github.com/maxxhuang/hage/issues/342)); core keeps the window (`Lineage.drawn`), the task order, the panel (`panelHere`) and the task panel (`taskPanelHere`) | done |
| Legend | `fleet.js`, in `constellation` | **later** ([out of scope: D3, D5–D9, P3, P5–P10](https://github.com/maxxhuang/hage/issues/285)): it needs P10 |
| Lineage styles (Stack, Orbit, Branch, Tray) | `lineage.js`, `fleet.js` `drawBlock`, `orbitTree`, `toggleTray` | **core**: the geometry and the drag |
| ~~Start mark~~ | moved: a top-left corner mark of the built-in `session-node` ([#1217](https://github.com/maxxhuang/hage/issues/1217), P10, API level 143, `hage.session.corner`, order 0), from the form's `start`, with a host hover card that adds the parent's name; core's `startBadge` is gone. `fleet.js` keeps a copy of the icon paths (`START_ICON`) for the legend until [#1218](https://github.com/maxxhuang/hage/issues/1218) | done |
| Tray rows | `fleet.js` `trayRow`, `trayBadge`; plate CSS in `style.css` | **later** ([out of scope: a second session-node slot](https://github.com/maxxhuang/hage/issues/285)): it needs a second `session-node` slot (`session-node.row`); the plate CSS moves with it |
| ~~Subagent room, beads, popover~~ | moved: built-in `subagents` ([#341](https://github.com/maxxhuang/hage/issues/341)) on the node edge (P5, level 25, `hage.session.edge`), with its list as a followed `popover` and the focus as a host value; core keeps `subagent-tree.js` and the mark shapes (`subagent-nodes.js`) for the Tray marks and the legend until [#343](https://github.com/maxxhuang/hage/issues/343). ✓ The Ledger rows are `subagents`' too, through `hage.session.rows` (level 26, [#342](https://github.com/maxxhuang/hage/issues/342)), with the Tab count row and the Rail's `+N more` fold. ✓ The beads are corner marks (bottom-left, level 143, `hage.session.corner`, [#1220](https://github.com/maxxhuang/hage/issues/1220)): hage owns their layout, `+N`, hover row and pin; the Rail and the Tab stay edges | done |
| ~~Subagents in the panel~~ | moved: built-in `subagents` ([#299](https://github.com/maxxhuang/hage/issues/299)), at the `activity` anchor; the host keeps `ctx.focus` for the link from the subagent marks (#341) | done |
| ~~Activity history in the panel~~ | moved: built-in `history` ([#303](https://github.com/maxxhuang/hage/issues/303)), a **history** row at the `activity` anchor; its settings stay core (read-only `historyStyle`, `historyCount`, API level 4) | done |
| ~~The open turn ("now")~~ | moved: built-in `open-turn` ([#307](https://github.com/maxxhuang/hage/issues/307)), a **now** row at the `activity` anchor (`order` 50, before `history`), over `drives` and `hage.core.follow("session.journal")`; core keeps the journal route and `session.watch`; the row and the asks wait for the 2 s poll | done |
| Facts, panel shell, hover card | `fleet.js` `facts`, `panelBody`, `drawCtx`, `placeCtx`, `showCard`; `task-panel.js` | **core**: the panel itself |
| Ask cards | `fleet.js` `askBlocks`, `askBlock`, `answer`, `handBack`, `policyLine` | **core**: a human decides; crimson |
| Needs you: strip, badge, sidebar ([#359](https://github.com/maxxhuang/hage/issues/359)) | `fleet.js` `coreNeeds`, `needsBlocks`, `needsStrip`, `needsBadge`; `needs-you.js`; the list's order and dismissal filter in `ext-host.js` (`needs`, `needsList`) | **core**: asks are the human-needed signal. Extensions add problems and notices through `hage.notice` (level 19). Since [#572](https://github.com/maxxhuang/hage/issues/572) a session also waits on you for a loose end of tier action or higher: core reads the Assistant's optional row field `ext.assistant.top` in one predicate, `NeedsYou.waitsOnYou` (`needs-you.js`), and the card's Needs line from `NeedsYou.cardNeeds` |
| Interrupted sessions problem, Resume all | `fleet.js` `coreNeeds`, `stoppedLine`, `resumeAll` | **later** ([#333](https://github.com/maxxhuang/hage/issues/333)): a Needs you problem now (#359); #333 moves it to an extension problem through `hage.notice` |
| Hook health and unmatched-process problems | `needs-you.js` `hookProblems`, `unmatchedProblems` | **core**: from `session.list`'s `hooks` and `unattributed`; [#211](https://github.com/maxxhuang/hage/issues/211) replaces the hook checks with the `hage doctor` diagnosis |
| Header and controls | `fleet.js` `chrome`, `troubleBox`, `controls` | **core**: the page frame |
| Page layouts (Inset glass, Three panes, Focus + sheet) | `layouts.js`, `sheet.js`, `panel-motion.js`, `fleet.js` `render` | **core**: the page frame |
| Conversation tab | `conversation.js` (wraps `panelBody`, `drawCtx`, `placeCtx`, `chooseSetting`; sets `holdsPanel`, `showActivity`) | **later** ([out of scope: panel tabs and the Conversation tab](https://github.com/maxxhuang/hage/issues/285)): it needs P4 tabs, P7, P3. Large |
| Compose, Send, Interrupt, Stop, hand over | `drive.js` (wraps `drawCtx`, `render`), `drive-model.js` | **later** ([out of scope: D3, D5–D9, P3, P5–P10](https://github.com/maxxhuang/hage/issues/285)): it needs P7 and P8 |
| Spawn and Close forms | `spawn.js` | **later** ([out of scope: D3, D5–D9, P3, P5–P10](https://github.com/maxxhuang/hage/issues/285)): it needs P7 |
| Task editing | `fleet.js` `openTask`, `taskForm`, `taskPanelBody` | **core**: the grouping |
| ~~Filing and Describe in the panel~~ | moved: built-in `filing` ([#306](https://github.com/maxxhuang/hage/issues/306)), two sections at the `actions` anchor (`order` 10 and 20, before `terminal-actions`); core keeps `keptOut` (the `task` fact); the Ledger's picker went with `ledger` | done |
| ~~Terminal actions~~ | moved: built-in `terminal-actions` ([#301](https://github.com/maxxhuang/hage/issues/301)), at the `actions` anchor, after Filing and Describe (by `order`); core keeps `focusPane`, `focusButton` and the ack helpers for the ask block, and the `terminal` fact | done |
| Settings tabs | `fleet.js` `settingsStrip`, `optionRow`, `chooseSetting`; `settings-groups.js` | **core**: the shell. ✓ P9 for agents ([#420](https://github.com/maxxhuang/hage/issues/420)): an adapter extension's tab holds core's `asks:<agent>` and `deadline:<agent>` rows at its top (`extSettings`, `Ext.settingTabs(agentRows)`); `agentGroup` is gone ([#423](https://github.com/maxxhuang/hage/issues/423)): every agent has its extension's tab. No general P9 API |
| Theme | `style.css` `:root` variables, `data-theme` | **core**: the `:root` variables; the list of the variables that `.ext-<id>` CSS may use is not written yet |

### Core that still reads an extension

`fleet.js` reads `row.ext.inferred` directly (`inferredOf`, `wroteAt`, `lineOf`, `saidOf`, the
Subject and Activity facts) and `row.ext.prose` (`proseOf`, the same places and the form's
`lineHint` and `saidHint`);
and the daemon's `_session_form` reads `ext.prose` for `line` and `said`. This is
allowed (core reads the public output), but it ties core to one extension's id. A later move can
give the line and the said line through a provider point, so that core reads no extension id.

### The wraps that are left

`facts` is no longer wrapped: its last wrap (`live.js`) went with the open turn
([#307](https://github.com/maxxhuang/hage/issues/307)). `drawCtx` by `drive.js`, then `conversation.js`. `render` by `drive.js`.
`panelBody`, `placeCtx` and `chooseSetting` by `conversation.js`, which also sets `holdsPanel` and
`showActivity`. Each wrap goes when its feature moves onto a mount point.

On the Conversation tab, `conversation.js`'s `panelBody` keeps the extension sections that
`fleet.js` mounted (`ConversationModel.head`), under the header and the asks: only those at
`end`. Those at `actions` act on the session beside its facts, and those at `activity` are in the
facts list, so the tab shows neither.

### Per-agent places

Done in [#420](https://github.com/maxxhuang/hage/issues/420) (pi is an adapter extension, and these
places no longer name it): `turns.POSITION_STEERING` is the hook point
`AgentAdapter.steers_by_position`; the optional adapter members are defaults of the base class
`AgentAdapter` (`adapters/base.py`, public as `hage.agent_api.AgentAdapter`), so `daemon.py` reads
them with no `hasattr`/`getattr`; an agent's handoff reader is `adapter.records_reader`, read by the
`handoff` extension through `hage.agents.get(name)` (pi and omp: `pi_family_records`); the page's
agent facts come from the **agent form** (`agent.list`, `data-agent-forms` on the page,
`ctx.agent(name)`); the hook note in `drive.js` is the form's `hookNote`; an adapter extension's
Settings tab holds core's `asks:<agent>` and `deadline:<agent>` rows at its top (P9).

Done in [#421](https://github.com/maxxhuang/hage/issues/421): omp is the built-in adapter extension
`extensions/omp/` (adapter, hook, own turns, subagents and jobs readers, `omp_gate.yml`, icon), and
these places no longer name it: `default_adapters()`, `CORE_ORDER`, `GLYPH`, `BRAND` and
`PANE_ASKS`. Its `steers_through_extension` and `own_turns` are members of `AgentAdapter`; its
doctor checks keep their ids through `hage.doctor.declare`.

Done in [#422](https://github.com/maxxhuang/hage/issues/422): agy is the built-in adapter extension
`extensions/agy/` (adapter, hook, policy, dialog, session, transcripts, summaries, subagents and
jobs readers, icon), and these places no longer name it: `default_adapters()`, `CORE_ORDER`,
`READERS` in the `handoff` extension (agy's `records_reader`), `GLYPH`, `BRAND`, `PANE_ASKS` and
the Interrupt title in `drive.js` (the agent form's `interruptTitle`, from
`AgentAdapter.interrupt_title`). Its doctor checks keep their ids through `hage.doctor.declare`.

Done in [#426](https://github.com/maxxhuang/hage/issues/426): codex is the built-in adapter
extension `extensions/codex/` (adapter, hook, session, transcripts, titles, subagents and jobs
readers, icon), and these places no longer name it: `default_adapters()`, `CORE_ORDER`, `READERS`
in the `handoff` extension (codex's `records_reader`), `GLYPH`, `BRAND`, and the "queued in"
check in the `agent-messages` extension (it reads the adapter's `queue_only_channel` through
`hage.agents.get`; the extension's API level is 30 for it). Its doctor checks keep their ids
through `hage.doctor.declare`.

Done in [#423](https://github.com/maxxhuang/hage/issues/423): claude is the built-in adapter
extension `extensions/claude/` (adapter, channel, hook, rules, transcripts, subagents and jobs
readers, icon) with the lowest `order`, and core names no agent:

- Daemon: no `default_adapters()`, `CORE_ORDER` or `DEFAULT_AGENT`; the default agent is the
  `defaultAgent` setting, else the agent of the lowest order. `READERS` is gone from the `handoff`
  extension. The queue-only channel is the adapter's `queue_prompt(..., pid=, receipt=)` and its
  `close()` at the stop; core holds no `ClaudeChannel`. The `claude` check moved to claude's
  `hage.doctor.declare`.
- Hook: claude's entries carry `--agent claude`; the shim has no default agent, and the daemon
  declines a hook call that names none. An entry from before the flag is stale, and the daemon
  rewrites it at its start (`ClaudeHook.refresh`). `hage hook install` with no `--agent` takes
  the default agent.
- CLI: no `CALLER_ENV_SUFFIXES`; it sends the variables `agent.sessionEnv` names.
- Views: `acp_proxy.py` reads `_meta.hage` (`subagent`, `background`, `parentCall`), which
  claude's adapter makes from `_meta.claudeCode`; the command line of a call is in the adapter's
  `command_keys` (given by `session.attach`), and the `artifacts` extension reads `command_keys`
  and `cwd_keys` through `hage.agents.get`.
- Page: no `GLYPH`, `BRAND`, `PANE_ASKS`, `/static/agents/`, `agentGroup` or default agent in
  `spawn.js`.

What still names claude in core, and why: `inference.py` (`claude -p`, the model's command and
`NO_SESSION_PERSISTENCE`) and the `model` check in `preflight.py` belong to
[A model provider (D7)](https://github.com/maxxhuang/hage/issues/312). The omp/pi shared format
(`adapters/pi_family.py`) and agent extension (`extension_hook.py`, `hage_extension.ts`) are the
shared helpers ADR 0004 names. Comments that give measured facts of one agent stay.

An extension gets per-agent facts only from the session
form, `ctx.agentIcon` and `ctx.agent`, never from its own per-agent table.
