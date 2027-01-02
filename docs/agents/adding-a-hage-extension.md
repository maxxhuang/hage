# Adding a hage extension

How to build a **hage extension**: a feature that runs on hage's one public API, with no change
to hage's core. Use it for a new built-in, for a local extension in `$HAGE_HOME/extensions/`, and
when you move a core feature (then also follow
[`extension-migration-checklist.md`](extension-migration-checklist.md)).

- **The reference** is `app/README.md`, "hage extensions": the manifest, every call of the `hage`
  object in both halves, the load status, reload. This doc does not repeat it. It gives the steps,
  the tests and the traps.
- **The terms** are in `GLOSSARY.md`: **hage extension**, **built-in** and **local** extension,
  **daemon half** and **page half**, **extension setting**. An **agent extension** (`hage.ts`, the
  file hage installs into omp or pi) is a different thing; this doc is not about it.
- **The decisions** are on the map
  [hage extensions: hage built on its own extension system](https://github.com/maxxhuang/hage/issues/245).
  The two built-ins are the worked examples: `inferred` (daemon half,
  `app/src/hage/extensions/inferred/`) and `session-node` (page half,
  `app/src/hage/extensions/session-node/`).

This doc is concern 12 of [`cross-cutting-concerns.md`](cross-cutting-concerns.md). **Keep it
current**: a change that adds an extension point, or finds a new trap, adds it here in the same
change.

## 1. Choose the id and the halves

- The id is the feature's kebab-case slug (`inferred`, `session-node`), and the folder name.
- A **daemon half** when the feature reacts to sessions, keeps state, calls a model, or gives a
  method to the CLI. A **page half** when it draws something the page cannot draw from data.
- Prefer **UI as data** to a page half: `hage.session.badge/line`, `hage.status` and
  `hage.notice` from the daemon half are drawn by hage in its own style, in each view. Write a page
  half only for a real view, column, panel section or drawing.
- Test the API against the acceptance case of the map: "the Project → Task → SubTask view can be
  built as an extension with no change to core". If your feature needs a point that is not in the
  API, stop and add the point first (step 7).

## 2. Write `extension.json`

Built-ins go in `app/src/hage/extensions/<id>/`, local ones in `$HAGE_HOME/extensions/<id>/`. Set
`id`, `name`, `description`, `api` (the API level it needs: the lowest level that has every call it
uses, listed in the README), and `daemon` and/or `page`.
Add `version`/`oldestVersion` only when other extensions can `needs` it or its own methods change, `style` only with a page
half, `settings` only for a setting of its own (declared as data, drawn by hage; the built-in
`handoff` is an example).
Use `needs` for an extension yours cannot work without (it is skipped without it), and `wants`
(level 17) for one it only adds to: `"wants": ["history"]` loads yours after `history` when
`history` is there, and drops nothing when it is not. A mark on another extension's marks point
needs its id in `needs` or `wants`.

`"sessionData": ["skills"]` (level 143) says the extension needs skill uses in the page's
`session.list` while it is loaded, whatever the core Skills setting says. A page half's own
Settings tab saves with `hage.settings.set(key, value)` (level 143).

A **local copy with the id of a built-in replaces the whole built-in** (shadowed). To change a
built-in, edit it in the package; a local copy is for an experiment.

**Declare an access level** (level 58) for each operation that a coding-agent session can reach:
each verb of each command, and each RPC method that a core CLI command calls. A coding-agent
session that runs `hage` goes through the grant check in the daemon, and an operation with no
level is refused for it (deny by default). Pick the level by what the operation does: `read`
(looks only), `talk` (sends an agent message), `organise` (names or places the caller's own
session or task), `drive` (starts, prompts or stops another session) or `never` (only the human
runs it). A command with verbs takes a map, with `help` for no word, `-h` and `--help`. A help
call that `hage` answers from a `help` file (level 144, below) is not checked:

```json
"access": {
  "commands": {"message": {"help": "read", "send": "talk"}},
  "methods": {"ls": "read", "suggestName": "organise"}
}
```

A verb with no entry takes the level of the RPC method of its name (API level 105): `ls` above
is Read from its method, and `run now` is `run-now`. Declare a verb only when it has no method or
its level differs. A word that is no verb of the map takes its `"*"` level, when the map has one: a
command whose main form takes free words (`hage search <query>`, `"search": {"*": "read", "index":
"organise"}`). Without `"*"` such a word is refused. The `"*"` level needs API level 96 or later: an
older host reads no `"*"`, so a free word has no level there and an agent caller is refused.

A command without verbs takes one level (`"greet": "read"`). A target rule (only the caller's own
session, never its own session) is a check in the command, not a level: compare `caller` in
`CommandCall`. Test the refusal with `FAKE_SESSION_ID` set (see `app/tests/test_agent_access.py`).

An **adapter extension** (level 30) registers a coding agent: `"agents": ["<name>"]` names each
agent it registers, and its id is the agent's name (`pi`). It needs a daemon half.

## 3. Write the daemon half

`register(hage)` is sync and **only records**: methods, events, handlers, row fields, doctor checks.
It imports only `hage.extension_api`, the standard library and pydantic (`search` also imports
numpy and model2vec, the `hage[search]` extra, only inside the functions that use them)
(`test_extension_load.py` checks the built-ins). A service used inside `register` raises
`NotInRegister`.

- **Event handlers are short.** A handler has 5 s, a method 30 s. Long work (a model call, a
  whole-transcript read) goes on the extension's **own threads**, started from the handler, as
  `inferred` does with its 2 workers.
- **Long work stops when its copy is gone.** `hage.model` is `None` when model summaries are off
  and also when this copy was reloaded or switched off. Check it before each job and stop.
  Work that holds a process (a command, a socket) ends in `hage.on_stop(fn)` (API level 101),
  which runs once when the copy stops: a reload, the off switch or a daemon stop.
- **Push a row field under the lock that guards its value**, so two workers cannot push an older
  value last (`Inferred._push`).
- **Core events only notify.** They come after the change, in the order it happened. Get the full
  data from `hage.sessions` and `hage.transcripts`, not from the payload.
- **Normalized or the agent's own records.** `hage.transcripts.tail/read` give normalized updates
  (no tool result text, no parent links). `hage.transcripts.records` gives the whole file in the
  agent's format, each record with `said` (who wrote a person's words in it): use `said`, do not
  copy core's provenance rules. A reader of an agent's format is the adapter's
  (`records_reader`, read through `hage.agents.get`), not a table in the extension.
- **Read messages through an extractor, not a cursor of your own.** To find things in what a
  session says (API level 5), register `hage.messages.extractor(key, handler)`; core keeps the
  cursor per extractor and session, batches in order, retries, records gaps and offers a
  look-back: `hage.messages.lookBack(sessionId, key)` (API level 93) reads one session again from
  its start for this extension's extractor, and `messages.lookedBack` says when it is done (the
  built-in `search` backfill runs one session at a time this way). `handler(batch, store)` runs in the feed's own pool with 120 s (a plain handler
  past it keeps its thread, and its extractor gets no batch until it returns: never block
  without a limit); it reads
  `batch.messages` (`text`, `tool` with `effect`, `write` and absolute `paths`, `result`; for
  a path in text, `extension_api.local_path` makes it absolute as the feed does) and writes with
  `store.put([...])`, which takes rows of this extractor only and writes them when the handler
  returns. Keep it a pure function of the batch: a retry or a look-back gives the same messages
  again, and a value found again only counts. To know a tool's name in a later `result`, keep
  your own map: a result is not paired with its call. `artifacts.changed` tells when rows changed;
  `messages.lookedBack {sessionId, extractor, new}` tells when a look-back of one session is done
  for one extractor (a page half: `hage.ext("messages").on("lookedBack", fn)`). Put a real title
  in `title` only; the words around a find go in `context`, which the store keeps from its first
  find. To let the human turn one extractor (or a part of one) off, declare a `switch` setting
  and read it in the handler at each batch (`artifacts`: `file`, `url`, `shortRefs`); settings
  do not reload the extension.
- **Freshness needs a timer.** For a session hage does not drive, `turn.*` events come only at the
  60 s sweep. A row field that must follow a transcript within a poll uses `hage.every(seconds,
  fn)` and keeps each tick cheap: a stat per transcript, a read only on a change (`prose`). The
  host ends the timer at a reload, the off switch and a daemon stop; a free thread would leak.
- **Keep state in `hage.state`**, not in a file or a new table. It stays across a reload and a
  restart. The one exception is a derived index that search needs in SQL (and its vector file): `search` keeps
  `search.db` in the hage home, made again when it is deleted or its `user_version` changes.
  Row fields, badges, lines and status are in memory only: push them again at the first
  `sweep.done` after a start (`Inferred.swept`).
  A check that runs on a fresh home reads with `hage.state.peek()` (level 104), which never
  creates `hage.db`; `hage.state` itself creates it on the first read.
- **Mark a session unseen, not a badge.** A thing the human has not seen yet (the Assistant's
  loose ends) is `hage.session.attention(id, "unseen")`, which core draws as the ink dot on the
  node and the Ledger row; clear it with None. It is memory only, as row fields are.
- **Forget with the session.** Handle `session.forgotten`: drop the queue, the cache and the
  `hage.state` keys of that session. A job that was running for it must not write back.
- **Read a session's background jobs** (level 77). `hage.sessions.backgroundJobs(id)` gives
  what `session.backgroundJobs` gives (`{sessionId, readable, backgroundJobs}`), from the same
  reader; it reads the agent's files, so call it from a plain handler. The built-in
  `background-jobs` pushes the running ones as a row field with it.
- **Read and restore Closed sessions** (level 56). `hage.sessions.forgotten()` returns the
  tombstone list, with named display fields, retained `metadata`, `missingReferences`,
  `missingMetadata` and `warnings`. `hage.sessions.restore(handle)` restores the original
  hage id without starting a process; missing conversation files do not prevent Restore.
  Its result includes `restored`, `metadata`, the missing-data fields, `resumable` and
  `notResumableReason`. Do not turn Restore into Resume or restore relatives implicitly.
- **On disk is explicit and read-only** (level 56).
  `hage.sessions.inventory(scan=True)` starts an all-date background enumeration, without
  adopting; it invalidates the previous snapshot. From a plain handler only, poll
  `inventory(inventoryId=id)` until `scanning` is false. The result has `inventoryId`,
  `scanning`, `items`, `total`, `nextOffset` and per-agent `errors`; request another page
  with `offset=nextOffset`, `limit=50` (1–200). There is no implicit scan. Each item has
  `agent`, `agentSessionId`, `cwd`, `path` (the transcript), `lastActivityAt`, `agentTitle`
  and a bounded `firstPrompt` excerpt only when there is no native title. `hage.sessions.adopt(inventoryId, agent,
  agentSessionId)` adopts only that snapshot selection and returns `sessionId`,
  `agentSessionId`, `adopted`; already stored selections are unchanged, and forgotten
  bindings must use Restore. Known, forgotten and other-home bindings are excluded.
  By binding (level 94, the built-in `search` index set): `hage.transcripts.disk(agent,
  agentSessionId, cursor, budget)` reads the messages of a snapshot session without adopting
  it (feed-shaped, no turn number; read again from `cursor` while `truncated`), and
  `hage.sessions.adoptBinding(agent, agentSessionId)` adopts it after a fresh scan, with no
  snapshot id. `hage.sessions.resume(id)` then resumes it; both are plain-handler calls.
- **A command of its own** (level 12): `"commands": {"<name>": "<method>"}` in
  `extension.json`, and `hage.rpc("<method>", fn, params=CommandCall, result=CommandResult)`.
  `fn` parses `p.argv` itself (`argparse` with `exit_on_error=False`, or by hand: a
  `SystemExit` in a method is a failure) and returns `CommandResult(text, exit)`; a refusal
  is a not-0 `exit` with the reason in `text`. Trust `p.caller` (core found it), never a name
  in `argv`. The method is not reachable by `hage ext` or by other extensions; to share the
  logic, register a second, `public` method. For stdin (level 14), return
  `CommandResult(stdin=True)` with no other effect: `hage` reads its stdin and calls again with
  `p.stdin` (`""` for a terminal, or an open stdin that gives nothing in 2 s). For a stream
  (level 107), return `CommandResult(text, cursor=c)` with `c` not None: `hage` writes `text` as it
  comes, waits half a second and calls again with `p.cursor` set to `c`; a result with
  `cursor=None` ends it. Ask only when the words do not give the text. Give the command a help
  file (level 144): `"help": {"<name>": "help/<name>.txt", "<name> <verb>": "help/<name>-<verb>.txt"}`.
  `hage` prints it for `help`, `-h` and `--help` from the folder, with no daemon, and the method
  never gets these words; read the same file for any usage text the method returns. Choose a name that no core command has: a clash fails the load
  (`CORE_COMMANDS` comes from the CLI parser). `caller` is None for a human shell and also for
  a session hage has not found yet (foreign, not adopted): word a refusal for both ("hage
  cannot tell which session you are", `agent-messages`). When `ps` did not answer and no agent
  session variable names the caller, core refuses the command before the extension gets it. A
  human-only action goes in hage web (`agent-messages`' Deliver now and Discard); when it also
  gets a verb, the verb refuses a caller that is not None ("only the human sends this: run it
  in your own terminal"), which is for correctness, not security. A method waits at most about 25 s for its own thread's job
  (it polls its job, then says "still sending" and where the result shows).
- **A session action waits.** `hage.sessions.prompt` with `wake` resumes a process first, and
  any call blocks its thread. Do not call it from a command method or an event handler (30 s
  and 5 s): store the work and do it on the extension's own threads (`agent-messages` has
  one thread per recipient, and tries again at `turn.ended`, `ask.closed` and `hage.every`).
- **A public method for another extension only** checks `call.via == "daemon"` and takes the
  caller's identity from `call.extension`, never from the params: `hage ext <id> <method>`
  reaches a public method too (`agent-messages`' `send`). A right that goes with the caller
  (to wake, as the Assistant) comes from a fixed map of extension ids, never from a kind the
  caller says (`SENDERS` in `agent-messages`).
- **To send agent messages**, call `agent-messages`' public `send` and add your extension id to
  `SENDERS` in `app/src/hage/extensions/agent-messages/daemon.py`, with kind `assistant` or
  `trigger`. That map is the only grant of the rights to send and to wake; it is in code so that
  only a change the human merges can extend it. Without your id there, every `send` is refused.
  Add a test that a send from your extension is accepted.
- **A session of your own is `hage.session.create`** (level 27): a driven, headless session
  for any agent hage can create, with a model, a working folder, standing text, a name and an
  optional Task (placer `extension`). Keep the session id in `hage.state`: core keeps no mark
  of who created it. The name is advised (a taken one gets `-2`), so read the name from the
  answer. Ask for `fixedName` only for a name others address (the Assistant's). It waits for
  the agent to start: call it from your own thread, as for `prompt`. Level 91 adds `effort`,
  `mode` (one of the agent's modes), a first `prompt` with its `sender` (hop 0; keep the
  answer's `requestId`), `forkOf` (a fork of a session, its lineage child) and `startedBy`, a
  label core keeps on the session and shows as "started by <label>". Use `startedBy` for a
  mark that must outlive a restart, not a row field: a row field is memory only.
- **Never write to a session you do not drive** (level 91). An unattended action (a schedule)
  calls `hage.sessions.prompt(..., channel=False)`: a session live in a terminal or a pane is
  `not-driven` in the same step as the check, so the extension does not race the human. A
  check of `drives` first and a prompt after can race.
- **Cancel only your own turn** (level 91). `hage.sessions.cancel(id, requestId=)` cancels
  the turn with that key while it runs and this extension started it, the session's open asks first
  (an ask has no link to its turn).
  Keep the `requestId` from `prompt` or `session.create`; core refuses `not-yours` and
  `not-running`, so a cancel never ends a turn that came later.
- **Check and act in one step.** Between `hage.sessions.turn` and `hage.sessions.stop` a turn
  can start: use `stop(id, ifIdle=True)` (level 14), which core checks and does in one loop
  step, as `prompt(ifIdle=True)`.
- **Method opt-ins.** `web=True` only for what hage web calls; `public=True` only for what other
  extensions call. Give each method pydantic `params` and `result` models: the daemon checks them,
  and `hage extensions contract <id>` shows them.
- **Write to core's store only through its narrow writer.** An extension that adds to a row of
  core (an artifact's `description`, through `hage.artifacts.describe`) gets a writer of that
  one column, not the store. A write sends `artifacts.changed`; a handler of that event that
  writes again must not loop, so it acts only on a change it is told of (`artifact-notes`
  queues only the event's `kept` ids, the rows that changed to kept, with no description).
- **A model call per item needs a limit.** Call the model only for what the human chose (a kept
  artifact, a Describe press), never for each find. Do not retry a failed item on an unrelated
  change: only the human's next act (a new keep, a Describe) tries it again. Say
  why an on-demand action cannot run (`artifact-notes` gives `off` in its reply, and the page
  shows it).
- **Standing text is a public `standing` method** (level 13): `hage.rpc("standing", fn,
  params=StandingFor, result=StandingText, public=True)`. Core calls it at each create, fork
  and resume of a session it drives, for an agent with a route only, with 5 s; return
  `StandingText(text=None)` when the feature is off or the session refuses it. Keep it cheap
  and pure (a `hage.state` read at most): a slow one holds up the create. The agent sees the
  text only from its next create or resume, so a change is not a way to tell a live session
  something. Keep the text at most 500 characters and test that in the extension: above 4,096
  characters in all, core drops whole extension texts from the end (`hage doctor` names them).
  Do not repeat the session's identity or hage's usual commands: the `hage-for-agents` text,
  which core puts first, has them. A text for an access level reads the level from
  `hage.settings.core("agentAccess")` (level 59) and gives nothing when it is off
  (`agent-messages` for Talk). See concern 28.
- **An outside need is a doctor check.** Declare it with `hage.doctor.check` or
  `hage.doctor.feature(needs=(...))`; reuse a core check id where one exists (`inferred` needs
  `model`, so its feature is `off` when `HAGE_INFERENCE` switches the model off). A check that an
  extension setting switches off takes `off=` (level 52): a function that gives the reason, else
  `None` (the Assistant's `terminal-notifier` and `terminal-notifier-allowed` checks while
  `notifications` is off). Add
  `show_found=True` to the feature when a person needs to see what the check found while it is
  ok; the rule is in the README "hage doctor" paragraph. See concern 2.
- **An adapter extension** (level 30, [ADR 0004](../adr/0004-agent-adapters-are-extensions.md))
  registers a coding agent. It also imports `hage.agent_api` (the adapter contract and the
  shared helpers), names its agent in `extension.json` `agents`, and calls
  `hage.agents.register(adapter, order=n)` and `hage.doctor.declare(checks, features)` in
  `register`. The daemon takes the agent at its start: a reload or the off switch shows
  "restart needed" and changes nothing until the next start. To add an agent, follow
  [`adding-a-coding-agent.md`](adding-a-coding-agent.md): its section "The adapter extension"
  gives the folder, the imports and what core gives the extension, and its Part 1 gives the
  steps. The five built-in agents (`extensions/pi/`, `omp/`, `agy/`, `codex/`, `claude/`) are
  the worked examples.
- **Per-agent behaviour is a hook point, not a branch.** Where core or a built-in needs one fact
  of each agent, read it from the agent: `hage.agents.get(name)` gives the adapter of an agent
  that is on (the `handoff` extension reads `records_reader`, `agent-messages` reads
  `queue_only_channel`, `artifacts` reads `command_keys` and `cwd_keys`), and the page's `ctx.agent(name)`
  gives its agent form.

## 4. Write the page half

An ES module, `export default function register(hage)`, no build step. `register` is sync and only
records; `hage.call` inside it throws.

- **Only the `hage` object.** No global from `web/static/`, no `window.` or `globalThis.`.
  `test_extension_page_convention.py` fails a built-in that reaches the page another way.
- **Draw from the session form and `ctx`.** The form (`extSessionForm` in `ext-host.js`) is frozen
  and cached once per poll; view state (picked, halo, glow, pulled) is in the draw `ctx`. A fact the form
  does not have is a new form field or `ctx` item in the host (step 7), not a read of a core global.
  Show a session by `line` (the display line); `name` is the session name, often `null`. To find
  the session a person or an agent typed, call `hage.sessions.resolve` (daemon half): do not
  match names yourself, so a former name and the resolve order stay the same everywhere.
  Level 56 adds `retained` (saved metadata or null), `missingParent` and `missingTask`
  (saved references or null), `resumable` and `notResumableReason` to both session forms.
  Missing references are display facts, not instructions to recreate a Task or restore
  another session. Use the resumability reason rather than hiding a restored record.
- **Use the page's helpers** in `ctx`: `text.width/fit/clip/wrap` (SVG text does not wrap;
  `fit` counts an average glyph width, `clip` measures, so cut text that must end before a
  neighbour with `clip`),
  `agentIcon(agent)` with its glyph fallback, `html` and `svg`. Then a new agent needs no change
  in your extension.
- **A slot drawer is `measure` then `draw`.** Give `anchors` if badges and lines belong in the
  face; else hage draws them in a strip under it. Replace is a wrap: `prev` is what you wrap.
- **CSS** goes in the `style` file, with selectors that start with `.ext-<id>`; the one exception
  is a panel section's `dt`, which is outside the mount: `dt.xsection-dt[data-ext="<id>"]`. Do
  not move CSS that core still uses (the plate CSS in `style.css` is shared with the Tray rows).
- **Core methods** go through `hage.core.call`/`.follow`, and only the names in `PAGE_CORE`
  (`web/__init__.py`). A move that needs one more method adds it there (an API change, step 7),
  with its route in `EXT_ROUTES` (`ext-host.js`) when it is a hage web route and not a daemon
  method. `follow` does not reconnect: keep the cursor and call it again. A `bridge-gone` error
  is a stream that hage web dropped (stopped, restarted or broke): keep what you show, say that
  it reconnects, and clear that at the next follow's first line (`open-turn`).
  Level 56 opens `session.list`, `session.forgotten`, `session.unforget`,
  `session.inventory`, `session.inventoryAdopt`, `session.archive`, `session.resume`,
  `session.forget` and `session.stop`. The page's Restore is `session.unforget
  {sessionId: handle}`; On disk uses `session.inventory {scan?, inventoryId?, offset?,
  limit?}` and adopts with `session.inventoryAdopt {inventoryId, agent, agentSessionId}`.
  These share the daemon half's Restore and inventory semantics above.
- **A panel section names its anchor** (`at`: `actions`, `activity`, `end`), never a core row or
  another section. At `activity` it is a `dt`/`dd` pair in the facts list. An empty mount element
  hides the section, so a section that waits for its data shows nothing until it has some
  (`subagents` empties its element when a session has no subagents). `title` may be a function of
  the session form; it is read at each draw, so a title from data that came later shows at the
  next draw. An empty `title` at `actions` or `end` draws no heading (`terminal-actions`).
  A section at `end` with `toggle: {label, count}` (level 54) is hidden on the Conversation tab until
  the person presses its button in the status row (`artifacts`).
- **A panel tab is `hage.panel.tab`** (level 15) for a body too big for a section (a list of
  its own). It shows after Activity and Conversation, with the header and the asks and no
  sections. Hide it with `when(session)`, read at each draw (a setting off: return false); do not
  register it conditionally. Open the panel at it with `hage.panel.open(id, {tab: "<id>.<key>"})`
  from a badge `press`; a tab that is not shown gives Activity.
- **A mark on another extension's row is a `marks` point** (level 17), the HTML twin of a slot's
  badge. The owner makes it with `hage.marks(name, {public: true})` and calls
  `.marks(item, session)` for each item it draws; it gets `[{ext, key, text, tone, title, press}]`
  and draws them in its own HTML (`history` draws chips under each turn row, outside the row's
  button, so a chip with a press is a button of its own). Another extension adds with
  `hage.ext(owner).marks(name).add(key, (item, session) => ({text, tone, title, press}) | null)`;
  with the owner not there, `add` does nothing, so the rest of your page half works without it.
  Marks come in the extensions' load order (a topological sort of `needs` and `wants`, then by
  id), then in `add` order: `artifact-notes`' Describe comes before the marks of an extension
  that loads after it.
  Say the item's shape in README "Built-in extensions" (`history.turn`: the turn, a group's
  latest). A point that is not there or not public is a fault, not a failed load. A mark with
  `href` (level 32, http(s) only) is a link: the owner draws it as `<a target="_blank"
  rel="noopener">`. An owner that draws only on its own signal (`artifacts`, not `history`, which
  draws at each page draw) calls `point.onChange(fn)`: the host runs it after a `hage.watch` of
  an extension with marks on the point delivers, so a mark that follows daemon state
  shows its change. A mark provider needs nothing more than its own `hage.watch`.
- **A task panel section is `hage.task.section`** (level 8), the same shape at the anchor
  `sessions` (under "N sessions in this task", above Archive and Remove). `mount(el, ctx)` gets
  `ctx.task` (`{id, name, description, archived, colour}`) and `ctx.sessions()`, the task's
  sessions only; `title` may be a function of the task. Core builds the task form again only at
  its own writes (a rename, a root), so `update` does not run at each poll: draw the element
  again on your own signal (`artifacts`: the count reads again at `artifacts.changed`).
- **A badge on the task hub is `hage.task.badge(key, fn, {press})`** (level 10), the same shape
  as `hage.session.badge`: `fn(task, ctx)` with the task form and `ctx.sessions()`, the task's
  sessions only; `press(task, el)`. The host draws the pills after the hub's `+` in the
  Constellation, for a task only (not Unassigned). A result may carry `data` (level 85), a plain
  object a view reads from `ctx.taskBadges(taskId)`: give counts there, so a view never parses
  `text` (`artifacts`: `{kept, new}`). Core draws the hub at each render, so a count shows at
  the next draw. Give the action a button in a task panel section too (`artifacts`:
  **Open**), as the SVG pill takes no focus.
- **A box in the panel is yours to close.** A focused `select`, `textarea` or `input` in the panel
  holds core's render, so keep what is typed in the mount. Core's Esc closes the panel: a box
  that Esc must close takes the key itself (`keydown`, `stopPropagation`). A button beside a box
  stops its `pointerdown` (`preventDefault`), or the blur redraws the row before the click lands
  (`filing`'s Describe). Say what a write did with `hage.notice`.
- **A problem is a notice with `kind: "problem"`** (level 19). It goes into **Needs you** and
  stays until you remove it (`hage.notice("", {kind: "problem", key})`). It must have a `key`
  (without one the call throws: core stores a dismissal by key). Give it a `fingerprint` of only
  what makes it a new problem: a person's × hides it until the fingerprint changes. A count that moves is not a new problem, so leave it out (core's unmatched-process
  problem keys on the agent only). An extension cannot add an ask: only core does.
- **A notice or problem may have several buttons** (level 120): `actions: [{label, run}, ...]`, one button
  each, in order. `action` takes one, as before.
- **A button's answer is the section's own state.** Keep what a press is doing in the mount and
  draw the element again when it changes (`terminal-actions`); hage draws the panel again only at
  a poll or a core change. There is no call to close the panel or to poll now: the next poll
  shows what the press changed.
- **Your own signal, not core's.** Core cannot reset your cache. Watch the session forms with
  `hage.on("sessions", fn)` (after each poll) and read again on the change you need: `history`
  reads again when a session's `state` changes, which is how it sees a turn end. In the
  Constellation the next poll of every row can be 10 minutes away: when a read that a badge or a
  node mark shows is done, call `hage.redraw()` (level 145, `artifacts`).
- **A core event a page half may hear** is `hage.core.on` (level 87), only `session.forgotten` and
  `session.archived`. Everything else is the next poll.
- **A failed read waits.** Your async read ends in a redraw of your mount; if that redraw starts
  the next read at once, a failed read loops. Keep the error with its time and wait (`history`).
- **A stream lives with its mount.** Open `hage.core.follow` from the mount or its `update`, and
  stop it in `dispose` (the host calls it when the element leaves the page). Keep the cursor in
  the module, per session, not in the tab's storage; after `{end}` or `{error}` follow again
  from it at a later draw, after a wait (`open-turn`).
- **No poll call.** Nothing in the API makes core poll at once: what a journal line changes in
  core's rows shows at the next 2 s poll (`open-turn` draws its own row at once).
- **A view is `hage.view`**, beside the Constellation; its mount is kept in the page and
  `update` runs at each draw (at least each 2 s poll). Build again only what changed: an element
  that `update` replaces loses its hover, and a press on it makes no click (#821). Put a redraw's
  new elements in the mount with `hage.keep(parent, kids)` (level 116, `keep.js`): an element equal
  to the one at its place is dropped and the old one stays; a focused or edited input is always
  replaced. A kept element keeps its old listeners, so read the data in a handler at the event, not
  from a closure over the draw. Rows of a table pass a key function as the third argument (level
  117): `hage.keep(tbody, rows, (n) => n.dataset.key)` matches each row to the old row with its key,
  so a row that moves is kept. A card under the
  pointer survives only if every container above it is kept too: key each part (lane, group, card)
  and keep it by key, with the key in its markup, so a new part is never equal to a kept sibling
  (Lanes, #831). `order` places it in the View toggle (the Ledger is 10). A view's
  `ctx` has the window (`shown()`, `pulled(id)`), the view state (`picked`, `pickedTask`,
  `focus`, `halo(id)`, `glow(id)`), the panel places (`panelHere(el)`, `taskPanelHere(el, taskId)`: hage
  puts its own panel in your element when the Panel is Anchored), the task order
  (`taskOrder()`, `setTaskOrder(keys)`), `hold(on)` for a drag, `redraw()`, the task
  actions (`editTask`, `newSession`), and a task's badges as data (`taskBadges(taskId)`, level
  85). Draw other extensions' Ledger columns, badges and rows with `ctx.columns()`/
  `ctx.columns(id)`, `ctx.badges(id)` and `ctx.rows(id)`, not with their ids. A view that draws
  one extension's task badge in its own way picks it by `ext` and `key` from `taskBadges`, and
  puts that id in `needs` or `wants` (`lanes` draws the `artifacts` count as its chip). Mark a session's element `data-session="<id>"` and a task's `data-task="<id>"`:
  **locate**, the docked and floating panel and the Three panes task list find them by those
  (`ledger`). Build its filters one time and draw only the list again, or a draw closes an
  open picker (`artifacts`). A URL to open is an `<a target="_blank">` for `http(s)` only:
  `window.open` is a global.
- **A window over the page is `hage.layer`** (`modal` and `popover` are built; `bar` and
  `float` throw "not yet built" until a move builds them). A `popover` opens with
  `open({anchor: el})` next to that element (a pressed badge or wire gives you `el`); it takes no
  focus, and a press outside or Esc closes it and draws the page again (so your draw can show
  the anchor closed). Make the handle in `register`
  and `open(args)` it from a press: each open mounts again with `ctx.args`, `update(ctx)` runs
  after each draw of the page (as for a section), and `dispose` runs at close. Do not listen
  for Esc, the backdrop or the focus: the host does. Esc goes first to the view's
  `escape()`: return true when it cleared something of its own (a selection, a confirm), and
  the layer stays open; else the layer closes. A second `open` replaces the open modal, and a
  page-half change (an extension off or reloaded) closes it. A layer is on `body`, so core's
  draw neither moves it nor holds for a box in it: read again on your own signal, as a view
  does (`artifacts`: the window is the view's table for one session).
  A popover whose anchor the draw makes again (a mark on a node) opens with
  `open(args, {anchor: () => el})` (level 25): keep the element of your latest draw in a map and
  give it back; the host follows it after each draw, scroll and resize, and closes the popover
  when it gives `null` or an element out of the page (`subagents`: the Tab's list).
- **A button in the page header is `hage.header.status` with `press`** (level 48): return
  `{text, press(el)}` from `fn`, and open your layer from `press` (the built-in `assistant` opens its
  Desk, a full-page modal, this way).
- **A column beside the page is `hage.side`** (level 47), one in the page (the built-in
  `assistant`'s Rail). It mounts once after boot and lives with the page; call `ctx.width(px)`
  to make room (each frame of your own resize or spring), read `ctx.reserved()` for the room core
  keeps beside it (not its CSS), keep its width in `localStorage`
  under your id, and draw only what changed in `update`: a row built again under a pointer
  loses the click. To open a session from it, call `hage.panel.go(id, {tab, from, focus, panel})`: core
  pans every view, flies `from`, and says why when there is no node; `panel: false` (level 80) only
  centres the node and closes an open panel; do not compose `panel.open` and a scroll.
- **A mark at a corner of the node's border is `hage.session.corner`** (level 143), as data: a
  key, an icon (a character, or a function drawing in a 12-unit box) and a title, with a corner
  and an `order`. Never place it yourself: the host lays the marks of every extension in one row
  along the top or bottom border, lowest `order` nearest the corner (the start mark is 0), folds
  an overflowing row to "+N" and opens it on hover, wrapped at the node's width, with a pin seat at its end that keeps it
  open (a row that fits never opens). A mark with
  `signal: true` has the signal colour. Give `card(session, key, ctx)` and
  `press(session, key, e, ctx)` as for an edge part. To pin a popover under a mark, open the layer
  with `{anchor: () => ctx.mark(key)}`: the host gives the mark's element that the pointer can see on
  the page (the pressed one while it stays in the row that is shown, else the page's own, also when a
  redraw kept the previous node), and keeps the mark's row open until the popover closes (`skill-beads`
  does). Marks that are not at a corner stay edges. `subagents` gives its beads as corner marks
  (bottom-left, order 0) and keeps its Rail and Tab as edges.
- **Marks on the node's border are `hage.session.edge`** (level 25), not a wrap: a wrap draws
  the face, and an edge is drawn outside every wrap. Draw from the face box `at`; return a
  `measure` only for space under the face (the Rail), as a Tab sits on the border and beads are
  corner marks.
  Edges under the face stack in load order, and `ctx.room.t` is where yours starts. To hang
  under another extension's edge, put its id in `wants` (`subagents` wants `background-jobs`).
  For room on the node's right (`skills`' Rail) give `side: "right"` (level 31) and have `measure`
  return a width, or `{w, h}` when the edge is taller than the face: the node's box grows, the
  face keeps its width, `at` is still the face box, and `ctx.room` is `{l, t, w, b}`. Core
  meets lines and the lift at the face, so draw nothing that expects the box centre.
  Mark each pressable element with `ctx.part(el)` and put what the press needs in its
  `data-*` (`press(session, el, e, ctx)` gets that element): the host keeps the press from
  dragging the node, shows `card` in the hover card and grows the part on hover. To open the
  panel at a subagent, call `ctx.open(sid, e, {subagent})`; the panel section and a layer
  then read `ctx.focus` (`subagents` lights that row in its list). A turn works the same way:
  `{turn}` lights the turn's history entry (level 110).
- **Rows under a session in a list view are `hage.session.rows`** (level 26), not a copy in
  the view: `fn(session, ctx)` gives rows of named parts (`mark`, `kind`, `state`, `flags`,
  `age`, `title`, `line`) with a `key`, a `level`, `lit`, `open` and `press(e)`; the view
  places the parts in its own columns (the Ledger puts `ext-<id>` on the row, so your
  `.ext-<id>` rules style your elements in it). Keep a fold's state in your module and call
  `ctx.redraw()` from `press` (`subagents`: the Tab count row and the Rail's `+N more`).
- **A badge that does something is `press`**: `hage.session.badge(key, fn, {press(session,
  el)})`. The host makes it a button on the node pill, the Ledger flag and the panel fact, and
  keeps the press from dragging the node or picking the row. The SVG pill takes no focus, so
  give the same action a button in a panel section too (`artifacts`: **Open**).
- **Core keeps the scroll.** Each draw, core notes every scrolled element in the page and the
  panel and scrolls it back after (`scroll-keep.js`), found again by its `data-key`, else its tag,
  classes and place. Do not restore `scrollTop` yourself; give a list whose rows change a stable
  `data-key` or class if its place must not follow a row added above it.
- **Order at an anchor.** Sections sort by `order` (default 100), then by extension id. To stay
  before a built-in at the same anchor, give an `order` below it (`open-turn` is 50, before
  `history`; `filing` is 10 and 20, before `terminal-actions`). Style the section's `dt` with
  `dt.xsection-dt[data-ext="<id>"]`: it is outside your mount.
- **In a panel section, `ctx.session` is the picked session's form**, not the lookup
  `session(id)` of other mounts: find another session in `ctx.sessions()` (`agent-messages`).
- **Data your daemon half changes is a `hage.watch`**: `hage.watch(method, params, onChange,
  {on: [event]})` in `register` reads it when the event stream connects and after each of your
  own events, and hage draws again after it (`agent-messages` reads its list at each
  `changed`). A watch has one call out at a time: the events during it give one more call after
  it. Emit an event only when the data changed: each one makes every open page read again.
- **A section that differs per tab reads `ctx.tab`** (`activity` or `conversation`; `title`
  gets it as `{tab}`). To hide the section on one tab, leave its element empty: core does not
  show an empty section. `artifacts` shows only its new rows on the Conversation tab.
- **A link from a core view is a `ctx` item.** The Constellation's subagent nodes open the panel
  at a row of `subagents`: core gives `ctx.focus` (`{subagent, reveal(el)}`), the extension lights
  the row. Do not reach into the core view.
- **Do not take core's CSS classes for your look.** `subagents` draws the same marks as the
  subagent nodes (`sm sm-<state>`), but its own `.ext-subagents .sm-*` rules colour them, so a
  change in core's CSS does not change the extension.
- **Browser storage is yours, per key.** A page half may keep view state in `localStorage`
  (a browser API, not a page global); name the keys after the extension, or keep the keys core
  used before a move so that the state survives it (`ledger` keeps `hage.folded`, `hage.closed`).
- **Keep hage web usable when the half is off.** If core calls your drawer at a fixed place (as
  the session node slot), the host must have a bare fallback (`bareNode` for the session node).

## 5. Test it

Run from `app/`: `uv run pytest` (Python and, through `test_web_spots.py`, the node tests) and
`node --test tests/js/` for the page alone.

- **Daemon half, alone**: load the file by spec (`importlib.util.spec_from_file_location`, as
  `test_inferred_rows.py` does) and test its pure parts with a fake model.
- **Daemon half, in a daemon**: `running_daemon` and `FakeAdapter` from `conftest.py`; call its
  methods with `await call(paths, "ext.<id>.<method>", {...})` and read `session.list` rows (`ext.<id>`). Give
  the extension a way to wait for its own threads in tests (`ext.inferred.status`).
- **An extractor, alone**: load the daemon half by spec, `register` it on a fake `hage` that keeps
  the handlers, and call a handler with `Batch` and `Finds` from `hage.extension_api`. Make the
  messages from hand-made records in each agent's format, through that agent's normalizer and
  `hage.feed.messages_of` (`test_artifacts_finder.py`).
- **An extractor, in a daemon**: a test extension with `hage.messages.extractor`, a live foreign
  session whose transcript the test writes, then `daemon.sweep()`, `daemon.turns.drain()` and
  `daemon.feed.drain()` (`test_message_feed.py`). Patch `feed.RETRY_DELAYS` to short delays to
  test a gap. The fake adapter needs a real `read_tail`: the feed takes its end cursor for a
  session older than the extractor.
- **Page half**: a `node --test` file in `app/tests/js/` that loads the half through the real host,
  `ExtHost.create(deps)`, with fake `svg`/`html` builders (`session-node.test.js`). Node imports
  the module one time for the whole file, so state at module level (a cache by session) is
  shared by the tests: give each test its own session id (`subagents.test.js`).
- **A service outside the machine**: an autouse fixture in `conftest.py` points its address
  override at nothing, and a fake of the service runs in-process on `127.0.0.1` where a test
  presses (the verify skill can also start it alone: `vh up --env NAME=<its URL>`). Load the
  daemon half by spec and drive its class with a small fake `hage`.
- **A fake agent and a per-agent built-in**: copy the built-in into
  `paths.home / "extensions" / <id>` and add the fake to the copy (`test_seed_spawn.py`,
  `reads_the_fake`). The local copy replaces the built-in.
- **Host tests** use the `no_builtins` fixture (`test_extension_daemon.py`), so a new built-in
  does not change their lists. A test that needs the built-ins loads them on purpose.
- **An adapter extension**: import its files as `hage.extensions.<id>.adapter` (a namespace
  package; the host's copy is another module object). A daemon that takes the agents of the
  extensions is `Daemon(..., extension_builtins=root, extension_agents=True)`
  (`test_adapter_extensions.py`); `running_daemon` keeps the fakes it is given as the whole
  registry. `every_adapter()` in `conftest.py` gives every agent hage knows.
- **Then the real thing**: a smoke test with the real `hage` CLI and hage web in an **empty** temp
  home (`--home /tmp/<name>`). Do not copy the live `hage.db` into a test home: the test daemon
  takes the live driven sessions as interrupted and offers Resume all. After an edit, run
  `hage extensions reload`; a page half shows after a page reload. Stop the test servers by exact
  PID.

## 6. Document it

- `app/README.md`, "Built-in extensions": what it shows, what it needs, how to switch it off, its
  methods. A new or changed call of the `hage` object goes in the reference above it.
- `GLOSSARY.md` for a new term; `docs/adr/` for a decision that is hard to reverse.
- Walk [`cross-cutting-concerns.md`](cross-cutting-concerns.md): settings (7), CLI and web (8),
  subagents (11), docs (13) apply to extensions as to core.

## 7. When the API lacks a point

Add the point to the host first, in its own commit, then build the extension on it.

- **Daemon**: the call in `extension_api.py` (the only contract; extensions never import
  `extension_host` or other internals), its backend in `extension_host.py`, a test in
  `test_extension_daemon.py`, and a line in the README reference.
- **Page**: the call or mount point in `ext-host.js`, its call from core at a fixed place (not a
  new wrap of a core global), a test in `app/tests/js/ext-host.test.js`, and a row in the README
  table "The page half".
- **API level**: an addition raises `API_LEVEL`, a break raises `OLDEST_API_LEVEL`
  (`extension_api.py`, and `API_LEVEL` in `ext-host.js`). The first builds kept their additions
  in level 1; level 2 (`hage.core`, the panel anchors) also took the additions made after it
  (`hage.every`, `agentTitle`, `hage.transcripts.records`). From now on every addition raises the
  level, and the README lists what each level added. Level 3 is the fuller session form (P2):
  `drives`, `terminal`, `description`, `taskAssignedBy`, `ctx.herdr()` and the core setting
  `terminalView`. Level 4 adds the core settings `historyStyle` and `historyCount` (Activity
  history). Level 5 adds the artifact store's core methods, the message feed
  (`hage.messages.extractor`, `messages.lookBack`) and the core events `artifacts.changed` and
  `messages.lookedBack`. Level 6 adds `hage.layer` (P7, `modal` only) and the badge
  `press`. Level 7 adds `hage.artifacts` in the daemon half: read the store, and write only an
  artifact's `description`. Level 8 adds `hage.task.section` (a task panel section). Level 9
  adds the Ledger's points (P6): the form fields `keptOut`, `standingGrant`, `subagents`,
  `turnStartedAt`, `nameHint`, `saidHint`; `ctx.picked`, `pick`, `columns`, `badges` and
  `open`'s `{subagent}`; `order` on `hage.view`; and the view `ctx` items above. The
  Level 10 adds `hage.task.badge` (a pill on the task hub). Level 11 adds D1, session actions
  ([#347](https://github.com/maxxhuang/hage/issues/347)): `hage.sessions.prompt`, `stop` and
  `turn` (daemon half), and the turn source `extension` with `extension`, `sender` and `hop`
  on `turn.started` and `turn.ended`. Level 12 adds `commands` in `extension.json` (D8:
  `hage <name>` with a caller core stamps) and the models `Caller`, `CommandCall` and
  `CommandResult`. Level 13 adds the public method `standing` (standing text at create and
  resume, `StandingFor`/`StandingText`). Level 14 adds `wakeNote` on `hage.sessions.prompt`
  (the note a woken session's conversation shows), `ifIdle` on `hage.sessions.stop`, and
  stdin for a command (`CommandResult.stdin`, `CommandCall.stdin`). Level 15 adds panel tabs
  (P4, [#354](https://github.com/maxxhuang/hage/issues/354)): `hage.panel.tab`,
  `hage.panel.open` and `open`'s `{tab}`. Level 16 adds `hage.constellation.wires` (P5:
  wires between nodes, as data that core draws) and the `popover` layer (P7). Level 17 adds
  `wants` in `extension.json` and the page's `marks` kind
  ([#356](https://github.com/maxxhuang/hage/issues/356)): `hage.marks`,
  `hage.ext(id).marks(name).add` and the public marks point `history.turn`. Level 18 adds
  `requestId`, the key of a turn hage started, on `hage.sessions.prompt`'s result, on
  `hage.sessions.turn` and on a `session.activity` turn an extension started. Level 19 adds
  `kind`, `fingerprint`, `key`, `title`, `keep` and `action` on the page half's `hage.notice`
  ([#359](https://github.com/maxxhuang/hage/issues/359), Needs you). Level 20 adds
  session names ([#367](https://github.com/maxxhuang/hage/issues/367)): `hage.sessions.resolve`,
  and in both session forms `name` is the session name and the line moved to `line` (page form:
  `lineFrom`, `lineHint`). That rename is no break: the host gives an extension that declares
  `api` 19 or lower the old form (`session_form_for` in `extension_host.py`, `seenBy` in
  `ext-host.js`). A later rename of a form field does the same at both seams, or it is a break
  and raises `OLDEST_API_LEVEL`. Level 21 adds
  the core method `session.backgroundJobs` to `PAGE_CORE` (the built-in `background-jobs`).
  Level 22 adds live delivery ([#387](https://github.com/maxxhuang/hage/issues/387)):
  `hage.sessions.prompt(ifIdle=True)` reaches a live session hage does not drive through the
  agent's channel, with the refusals `busy`, `typing`, `no-channel` and `no-answer`; an extension of level
  21 or lower still gets `not-driven` (`CHANNEL_LEVEL`, passed by `_Backend.prompt`).
  Level 23 adds `queue` to `hage.sessions.prompt` ([#389](https://github.com/maxxhuang/hage/issues/389)):
  on the channel path, a running turn gets the text in the agent's follow-up queue (`sent`:
  `queued`); below level 23 it is dropped (`QUEUE_LEVEL`).
  Level 24 adds the queue-only channel ([#393](https://github.com/maxxhuang/hage/issues/393)):
  with `queue`, a live session of an agent with `queue_only_channel` (claude) gets the text in
  the agent's own queue, and the core event `channel.receipt` (`ChannelReceipt`) says what the
  agent did with it; below level 24 such a session stays `no-channel` (`QUEUE_ONLY_LEVEL`,
  passed by `_Backend.prompt`).
  Level 25 adds the node edge (P5, [#341](https://github.com/maxxhuang/hage/issues/341)):
  `hage.session.edge` with `ctx.part`, `press` and `card`, the host's hover growth of pressable
  parts, the focus as a host value (`ctx.open(sid, e, {subagent})`, then `ctx.focus`), and
  `open(args, {anchor})` on a popover, with `anchor` a function the popover follows.
  Level 26 adds `hage.session.rows` and `ctx.rows(sid)`
  ([#342](https://github.com/maxxhuang/hage/issues/342)): rows under a session in a list view,
  so the Ledger's subagent rows come from `subagents`.
  Level 27 adds `hage.session.create` ([#411](https://github.com/maxxhuang/hage/issues/411)):
  an extension creates a driven session, with the Task placer `extension` and a fixed name. The
  page `CORE_SETTINGS` (`ext-host.js`) and the daemon's
  (`extension_host.py`) are one list: change both.
  Level 28 adds `status` to an extractor's find (`Finds.put`): `hidden` stores a new row apart
  from the shown ones, with the reason in `how` (the artifacts finder hides a file by the
  human's earlier marks). It sets no status of a row that exists.
  Level 29 adds `questionTool` to the daemon session form
  ([#425](https://github.com/maxxhuang/hage/issues/425)): the name of the agent's question tool
  that reaches the human in a session hage drives, else `None`.
  Level 30 adds adapter extensions ([#420](https://github.com/maxxhuang/hage/issues/420),
  [ADR 0004](../adr/0004-agent-adapters-are-extensions.md)): `"agents"` in `extension.json`,
  `hage.agents.register`, `get` and `list`, `hage.doctor.declare`, the public module
  `hage.agent_api`, `agents` and `restartNeeded` on an `extensions.list` row, the agent form in
  `agent.list` and the page's `ctx.agent(name)` (its `interruptTitle` is the Interrupt tooltip),
  and core's ask rows at the top of an adapter extension's Settings tab. Within level 30 (not
  released yet), [#423](https://github.com/maxxhuang/hage/issues/423) adds the adapter members
  `close`, `command_keys` and `cwd_keys`, the keyword arguments `pid` and `receipt` of
  `queue_prompt`, and `NO_SESSION_PERSISTENCE` and `STEP_LENGTH` in `hage.agent_api`.
  Level 31 adds `side: "right"` to `hage.session.edge` ([#447](https://github.com/maxxhuang/hage/issues/447)),
  the page session form field `skills` (`name`, `short`, `origin`, `at`, `turn`, `subagentId`,
  `subagentLabel` of each use) and the core settings `skillsTree` and `skillNodes` (the page
  `CORE_SETTINGS` and the daemon's are one list: change both).
  Level 32 adds `href` on a mark (http(s) only, drawn by the owner as a link), `onChange(fn)`
  on a marks point, and the public marks points `artifacts.item` and `artifacts.itemRows`
  ([#440](https://github.com/maxxhuang/hage/issues/440)).
  Level 33 adds `hage.sessions.foldName` ([#487](https://github.com/maxxhuang/hage/issues/487)):
  the fold and the taken-name check of core's session name advice, for a name an extension
  suggests.
  Level 34 adds `hage.sessions.nameSources` ([#489](https://github.com/maxxhuang/hage/issues/489)):
  the short sources of that advice, for a model that suggests a name from them.
  Level 35 adds `ctx.markdown` ([#467](https://github.com/maxxhuang/hage/issues/467)).
  Level 36 adds the setting kind `text` (`default`, `placeholder`, which can differ per OS)
  ([#465](https://github.com/maxxhuang/hage/issues/465)). A new setting kind is checked in
  `_setting` and `setting_error` (`extension_host.py`) and drawn in `extSettingRow`
  (`ext-host.js`).
  Level 37 adds the core method `artifacts.file` to `PAGE_CORE`
  ([#468](https://github.com/maxxhuang/hage/issues/468)): what the viewer pane may show of a
  file artifact, and hage web's keyed URL `/artifact/<id>/<key>` for its image or PDF.
  Level 38 adds `sessionFiles` and `base` to `artifacts.file` for a Markdown file
  ([#505](https://github.com/maxxhuang/hage/issues/505)): the session's file artifacts that its
  relative links may open, and `/artifact/<id>/<key>/<path>` for an image in its folder
  (`artifact_view.image_beside` keeps it there).
  Level 39 adds `ctx.glow` (the session node's draw) and `ctx.glow(id)` (a view): the status
  glow ([#486](https://github.com/maxxhuang/hage/issues/486)).
  Level 40 adds the value `unseen` to the session form's `attention`
  ([#493](https://github.com/maxxhuang/hage/issues/493)): a loose end the user has not seen.
  Level 41 adds `origin` and `rule` on `hage.sessions.prompt` ([#491](https://github.com/maxxhuang/hage/issues/491)):
  a prompt that counts as the human's (`prepared reply` or `acting rule`), the same two fields
  on the turn events, and the core setting `assistantActing`.
  Level 42 adds `hage.asks.get` and `hage.asks.answer` ([#492](https://github.com/maxxhuang/hage/issues/492)):
  the Assistant answers a Question ask for the human under an acting rule; core checks
  `assistantActing` and refuses permission asks, plan approvals and free text (ADR 0006).
  Level 43 adds `turnId` on `turn.started` and `turn.ended`, and `finalText`, `ended`,
  `stopReason` and `late` on `turn.ended` ([#490](https://github.com/maxxhuang/hage/issues/490)).
  Level 44 adds the core event `session.archived` (`sessionId`, `archived`), the unseen mark
  `hage.session.attention(sessionId, "unseen" | None)` (attention `unseen-result`, kept in
  memory: push it again at the first `sweep.done`) and `hage.asks.pending()`
  ([#494](https://github.com/maxxhuang/hage/issues/494)).
  Level 45 adds `model=` on `hage.model.complete` ([#495](https://github.com/maxxhuang/hage/issues/495)):
  one call on a named model; a driver that cannot switch (`for_model`) answers it itself.
  Level 46 adds `hage.tasks.get(handle)` (a task's name, id, `launchCwd` and `archived`) and
  `hage.home` (the hage home folder) ([#496](https://github.com/maxxhuang/hage/issues/496)).
  Level 47 adds the page half's `hage.side({key, mount})` (a column at the right edge; the page
  leaves `ctx.width(px)` for it) and `hage.panel.go(sessionId, {tab, from, focus})` (pan the node to
  the centre, fly `from` onto it, open the panel) ([#498](https://github.com/maxxhuang/hage/issues/498)).
  Level 48 adds `press` on the page half's `hage.header.status` (the status is a button)
  ([#499](https://github.com/maxxhuang/hage/issues/499)).
  Level 49 adds `assistantActing` to the core settings of `hage.settings.core` (both halves),
  and the page core method `settings.acting {on?}`: it reads the switch for acting as the
  human, and turns it from hage web; an agent session is refused
  ([#502](https://github.com/maxxhuang/hage/issues/502)).
  Level 50 adds `humanOnly` on a manifest setting: core's `settings.set` refuses an agent
  session that writes it, as it refuses `assistantActing` (the Assistant's acting limits,
  [#262](https://github.com/maxxhuang/hage/issues/262)).
  Level 51 adds the core events `task.archived` (`taskId`, `archived`) and `task.removed`
  (`taskId`), from the store as `session.archived`, and `hage.sessions.archive(sessionId,
  archived=True)` (the Assistant's sessions follow their Task,
  [#257](https://github.com/maxxhuang/hage/issues/257)).
  Level 52 adds `focus` on `hage.panel.go` (default `true`): `false` keeps the keyboard on
  the page, as the Conversation frame does not take it when it shows (the Desk's `o`, then
  `b`, [#499](https://github.com/maxxhuang/hage/issues/499)); and `off` on
  `hage.doctor.check`, a function that gives why the person switched the check off, else
  `None` ([#497](https://github.com/maxxhuang/hage/issues/497)).
  Level 56 adds the Reclaim methods `hage.sessions.forgotten`, `.restore`, `.inventory`
  and `.adopt`, the retained metadata, missing-reference and resumability fields in both
  session forms, and the Closed page core methods listed above
  ([#330](https://github.com/maxxhuang/hage/issues/330)). Core owns retention, Restore and
  explicit inventory; the Closed window is a built-in extension
  ([#331](https://github.com/maxxhuang/hage/issues/331)).
  Level 57 adds, for an adapter extension, the `AgentAdapter` members `driven_session_env`
  and `terminal_session_env`, the methods `session_id_env(hage_session_id)` and
  `terminal_env(hage_session_id, hage_home)`, and the `hage_session_id=` keyword on
  `create_session`, `resume_session` and `fork_session`: the agent process gets
  `HAGE_SESSION_ID` and `HAGE_HOME`. It also changes the caller of an extension command:
  the first agent process above the command decides; the agent's own session variable
  picks one session of a shared process, or names the session when no known agent process
  is above; a shared process that nothing picks is an error
  ([#583](https://github.com/maxxhuang/hage/issues/583)).
  Level 58 adds `access` in `extension.json`: the access level of each command verb and each
  CLI-reachable RPC method for an agent caller; with it, `settings.set` is Never for an agent
  caller, and hage no longer reads `humanOnly` (a manifest that has it still loads)
  ([#565](https://github.com/maxxhuang/hage/issues/565)).
  Level 60 adds card G's slots `now` and `needs` to the page session form, `hidden` on a
  manifest setting (kept and read, no Settings row: a display flag whose data is not built), the
  view `ctx.node(id)` (the node's face as an `<svg>`, for a view that draws HTML) and
  `ctx.defaultAgent()` ([#569](https://github.com/maxxhuang/hage/issues/569)).
  Level 61 adds `branch` and `youWroteAt` to the page session form, from the `session.list`
  row fields of the same names ([#575](https://github.com/maxxhuang/hage/issues/575)).
  Level 62 adds card G's title `ask` (`{text, from: sessionAsk | request | youWrote}`) to the
  page session form, and `kind=` on `hage.model.complete`, which logs the call's measured cost
  and time as `<extension id>:<kind>` ([#576](https://github.com/maxxhuang/hage/issues/576)).
  Level 63 adds `ctx.shown()` to the page ctx, `{under, folded}` to the view `ctx.node` and the
  view `ctx.children` (card G's Children setting), so a view can draw a family as card G expects
  ([#571](https://github.com/maxxhuang/hage/issues/571)).
  Level 64 adds card G's + chips `pr` and `files` to the page session form, from the row
  fields of `session-node`'s daemon half ([#577](https://github.com/maxxhuang/hage/issues/577)).
  Level 65 adds card G's `next` (`{text, from: offer | result | turnEnd | plan | done}`, Next by rules) and
  `trail` (`{steps: [{text, at}], open}`, from the `session.list` row field `trail`) to the page
  session form ([#574](https://github.com/maxxhuang/hage/issues/574)).
  Level 66 adds `waitsOnYou` (the one "waits on you" rule, `NeedsYou.waitsOnYou`), `turnRuns`,
  `view` on the view `ctx.node`, and card G's
  `plan` (`{done, total, current, stale}`, from the `session.list` row field `plan`) to the page
  session form ([#566](https://github.com/maxxhuang/hage/issues/566)).
  Level 67 adds `needsYou` (`{kind, tier}`, the Needs you lane rule, `NeedsYou.laneNeed`) to the
  page session form, a red loose end's kind to `next.from`, and `glow: false` on the view
  `ctx.node`; `waitsOnYou` and `needs` are an open ask only (the crimson card)
  ([#566](https://github.com/maxxhuang/hage/issues/566)).
  Level 68 adds `hage.sessions.turns()`: each live, not archived session with a turn, as
  `{id, agent, turn}`, read from the live sessions only. `hage.sessions.list()` builds a form
  for every session in the store on the event loop; a call each second stalled the daemon
  ([#606](https://github.com/maxxhuang/hage/issues/606)).
  Level 76 adds `priorText` on `turn.ended`: the agent message before the final one, when a tool
  call came between them. A Stop hook can make the agent close with one more line after its
  report, and the loose-end check reads both.
  Level 77 adds `hage.sessions.backgroundJobs(sessionId)`: `session.backgroundJobs` for a
  daemon half ([#585](https://github.com/maxxhuang/hage/issues/585)).
  Level 78 adds `jobs` (the background-jobs row field `running`, `{count, newest, jobs}`) and
  `realTurn` (a turn hage sees run, `StatusGlow.realTurn`) to the page session form, and the
  status glow state `job`: a running job of a session with no real turn glows Job and is an
  Assistant row in the Running tier ([#586](https://github.com/maxxhuang/hage/issues/586),
  [#587](https://github.com/maxxhuang/hage/issues/587)).
  Level 79 adds `name` to the page session form's `model`: the name the agent's catalog gives
  the shown model (`ModelPick.name`), else null. The page reads each shown agent's catalog
  (`catalogs.js`) on the poll; the built-in `session-node` writes `name` in the footer
  ([#615](https://github.com/maxxhuang/hage/issues/615)).
  Level 80 adds `panel` on the page half's `hage.panel.go` (`false`: centre the node, leave the
  panel), and `go` works in every view: the node's plate (`NodeFlight.plateOf`) is centred in
  every scroller that holds it, a closed Ledger section opens first, and the pulse rides
  `rect.plate` (`.flight-pulse`; a Ledger row gets `.flight-wash`). The built-in `assistant`
  calls it with `panel: false` when a Rail item expands
  ([#628](https://github.com/maxxhuang/hage/issues/628)).
  Level 81 adds `looseEnd` to the page session form, from the row's `ext.assistant.looseEnd`. A
  page half sees only the form, never the row's `ext` map, so a field another extension sets
  reaches it only as a form field; the built-in `session-node`'s eraser bead reads it.
  Level 82 adds `hage.sessions.brief()`: each session as `{id, agent, cwd, archived, live,
  liveness, lastActivityAt}`, with the values of `list()` and no form for each session. The
  built-in `background-jobs` tick reads it each 5 s
  ([#632](https://github.com/maxxhuang/hage/issues/632)), and the `session-node` PR tick each
  30 s ([#613](https://github.com/maxxhuang/hage/issues/613)).
  Level 83 adds `looseEnds` to the page session form, from the row's `ext.assistant.looseEnds`: each
  kind of the session's open loose ends and results to review, by tier, else empty. The built-in
  `lanes` puts a session in a lane per kind
  ([#634](https://github.com/maxxhuang/hage/issues/634)).
  Level 84 adds `plain` to the view `ctx.node` (`false`: the whole session node, with its own part
  presses); the built-in `lanes` reads it for Card details Full.
  Level 85 adds `data` to a `hage.task.badge` result and `taskBadges(taskId)` to the view `ctx`.
  The built-in `lanes` draws the `artifacts` task badge as a chip in a task's lane header
  ([#655](https://github.com/maxxhuang/hage/issues/655)).
  Level 86 adds `wires(at, {sc})` to the view ctx: the wires of `hage.constellation.wires` drawn on
  the view's own node boxes, with the Constellation's look and presses, as an SVG group or null.
  These are not the Constellation's drawn wires, so its drag moves only its own. The built-in
  `lanes` lays them over its cards, a session's box being its first card shown
  ([#656](https://github.com/maxxhuang/hage/issues/656)).
  Level 87 adds `hage.core.on(event, fn)` to the page half: the core events `session.forgotten` and
  `session.archived`, which the daemon hints to the page stream, and `archived` on the page session
  form. `session.forgotten` carries `restorable`: true after a forget, which keeps a tombstone; false
  after a plain remove (a merged duplicate, a failed spawn), which `session.unforget` cannot undo.
  The built-in `search` hears the forget for its Undo, and offers Undo only when `restorable`
  ([#331](https://github.com/maxxhuang/hage/issues/331)).
  Levels 88 to 90 added adapter members and `hage.agent_api` helpers (`binary`'s `version_of`,
  `upgrade_companion`, `extension_loaded`; see `adding-a-coding-agent.md`).
  Level 91 adds the points a scheduler needs ([#710](https://github.com/maxxhuang/hage/issues/710),
  [ADR 0010](../adr/0010-hage-may-act-on-a-clock-with-no-human-present.md)): `effort`, `mode`,
  `prompt`, `sender`, `forkOf` and `startedBy` on `hage.session.create` (its answer has
  `requestId`); `channel` on `hage.sessions.prompt` (`False`: a session live in a terminal or
  a pane is `not-driven`, with no channel write); `hage.sessions.cancel(id, requestId=)`; and
  `startedBy` (`{extension, label}`) on `session.list` rows and both session forms, kept in
  the store (`ext-host.js` `API_LEVEL` is 91 too).
  Level 92 adds `hage.tasks.list()` and, on the daemon half's session forms, `agentSessionId` (the
  binding's agent session id) and `sessionAsk` (`{text, from}` or None), for the built-in `search`
  index (`ext-host.js` `API_LEVEL` is 92 too).
  Level 95 adds `model` and `effort` to `hage.sessions.resume(id, model=, effort=)`, as
  `session.resume` takes them (the built-in `search` resume, `hage search resume`).
  Level 98 adds `agent.models` to the page's core methods (`PAGE_CORE`): the agent's model and
  effort catalog, for a page half's model chips (the built-in `search` Resume sheet).
  Level 97 adds `caller=` to `hage.sessions.resume(id, model=, effort=, caller=)`: the
  `Caller` of the command that asks (its `CommandCall.caller`), or None for a human. A session
  never resumes itself, so an agent caller that names its own session is refused with
  `NotGranted` (reason `own-session`), as the socket's `session.resume` refuses it.
  Pass the caller on from any command that resumes a session on its caller's behalf.
  Level 99 adds the core event `session.changed` (`sessionId`), a write to a session's row. On the
  page half, `ctx.session(id)` is null until the row is read, and on the Constellation
  `ctx.sessions()` holds the rows the board's window draws, with every row of a drawn task. A row
  the page does not hold is read by id, once per full read.
  Level 100 adds `handoffLine` to a `turn_started` update: the first paragraph of a seeded
  child's handoff. The update's `seed` stays in the journal and is not sent to a watcher.
  Level 101 adds `hage.on_stop(fn)` and `hage.daemon_status()`, and the schedule time helpers in
  `hage.agent_api`.
  Level 102: none (withdrawn; see #751).
  Level 103: `session.changed` comes for every write to a session's row (liveness, activity
  time, folder, transcript, pane, reported model, bound id, who started it), not only the
  human's edits. A handler of it runs much more often; keep it cheap.
  Level 104 adds `hage.state.peek()`, a read-only view of the extension's state that never creates
  `hage.db` (#737).
  Level 105: a verb with no entry in `access` takes its method's level (#739).
  Level 106 adds `hage.sessions.storedTurns(sessionId)`: the turns hage read from a session's
  transcript, each with the agent record it started from (#736).
  Level 107 adds `CommandResult.cursor` and `CommandCall.cursor`: a command that streams (#738).
  Level 108 adds `hage.motion`, `hage.toast`, the layer's `open(args, {from})` and a view's
  `escape()` (#717).
  Level 109 adds `AgentAdapter.cancel_schedule_prompt`: the prompt that makes an agent cancel one
  of its schedules with its own tool (#767).
  Level 110 adds `{turn}` to `hage.panel.open` and to `open(sid, e, {turn})`: the panel opens on
  Activity with that turn's entry lit, and `ctx.focus.turn` gives its id (#762).
  Level 111 adds `hage.agent_api.agent_schedule_view`: an agent's schedules with the state that
  `session.list {schedules: true}` gives them (#767).
  Level 112 adds `stopped` to `session.ended`: true when `session.stop` ended the session.
  Level 113 adds `maxHops` to `hage.settings.core` (the hop limit of agent messages and Drive
  prompts, #806), and the turn source `session`: a prompt an agent session sent (no extension),
  with its `sender` and `hop` on `turn.started` and `turn.ended`, and `senderLabel` on the entries
  of `session.activity`.
  Level 114 adds `AgentAdapter.fidelity` (a session read from a lossy copy: `reduced`), the
  standing route `first-prompt` (the adapter sends the standing text with the first prompt of a
  session it creates), and the optional `AgentAdapter.check_create` (refuse a create before its
  session row) and `read_path_for` (the file a session hage created is read from).
  Level 115 adds `AgentAdapter.pane_prompt_waits_for_session` (a typed first prompt in a Herdr
  pane waits until Herdr names the session) and `herdr_names_sessions` (whether Herdr does).
  Level 116 adds `hage.keep(parent, kids)` (page half): the keep rule of `keep.js`, which hage web
  uses for its own redraw (#826). See the step on redraws above.
  Level 117 adds the `keyOf` argument of `hage.keep`: the kids are matched to the old children by key.
  Level 118 adds `hage.pickSession({title})` (a promise of the session the person picks, or `null`) and
  `hage.sessionPicker({key, mount})`, which draws it over the open modal (the search Palette does).
  Level 121 adds `hage.sessions.forget(sessionId)` (a session the extension stopped) and
  `indexed=False` on `hage.session.create` (a session the search index leaves out).
  Level 122 adds `AgentAdapter.journal_position`, `journal_legacy` and `journal_turn_end`: a store's
  turn offsets stand in for a journal's transcript size, and a size that is no position is an older
  byte count (#868). A store's turn ends at `journal_turn_end(start)` (#869).
  A session's `transcript` may name a store file, and the `cursor` of a store read is a snapshot
  (`snapshot`) with `mark`, `seen` (offset to digest), `summary_digest` and `more` (#861).
  Level 123 adds `width` (px) to the view `ctx.node`: the card is drawn that wide, its text
  wrapped to it (default 345 px); a width that is not a finite number above 0 is the default.
  The built-in `ledger` draws a Plain card at 240 px.
  Level 124 adds `processStartedAt` to a session's facts (`hage.sessions.get`, `resolve`): when
  the agent's current process started (hage started it, or the sweep saw it), else `null`. The
  fact comes from #798 (agy's schedules die with the process); #768 exposed it. `hage.agent_api`
  gets its sources: `AgentSession.process_started_at` (None in `SpawnedProcess`) and
  `ProcessHandle.started_at`.
  Level 125 adds `error` to a journal `turn_ended` update: the text a failed turn ended with
  (an agent's refusal, a stream cut), and no `error` key when the turn did not fail (#877,
  #886). A page reads it as a string; the Activity history shows it as the entry's failure.
  A journal turn's `startOffset` and `endOffset` are negative (minus its journal seq), so a page
  that keys marks or calls `session.range` takes them as given (#890).
  Level 126 adds `step` to a `number` setting (#905): `_setting` refuses a step that is not a
  number above 0 or a default off the step from `min`, `setting_error` refuses a value off the
  step, and `extSettingRow` draws it on the input. The search setting `meaningCut` uses it.
  Level 127 adds `ctx.text.clip(text, px, font)` (page half): the longest head of `text`, with
  `…`, whose measured width in `font` fits `px`; `""` when not even `…` fits (#904). The Rail
  pills of `subagents`, `skills` and `background-jobs` cut with it.
  Level 128 adds `ownTerminal` to a session's facts (`hage.sessions.get`, `resolve`): true for a
  foreign session or one in a pane while hage does not drive it. The Assistant keeps a mark of
  each session it saw `live` with `ownTerminal`, and drops its items when it closes.
  Level 129 adds `data-plate-h` to the `<svg>` of the view `ctx.node`: the plate's height; the
  plate sits at the svg's top left, over the room for the node's strip. The built-in `lanes`
  joins its family lines to the plate with it, as the Constellation's Stack does.
  Level 130 adds `store_file(path)` to `hage.extension_api`: the file to stat for a session's read
  path. An agent that keeps every session in one store file gives each session the read path
  `<store file>/<key>`; the helper gives the store file for such a path, else the path. Stat or
  size a read path through it.
  Level 131 adds `stat_with_wal(path)` and `change_key(path, activity_at, plain)` to
  `hage.extension_api`. The first gives the stat of a read path's file and of its WAL. The second
  gives what changes when a session changes: for a member path the store's inode and the
  session's own `activity_at`, else `plain(stat, wal)`; None when the file is not there. Key a
  cache of a session on it, so a write to another session of the store does not make it stale.
  Level 132 adds to `hage.agent_api`: `HookPart.end_may_precede_ask` (a call's end can reach
  hage before its ask opens, so the ask ends when it opens) and `HookPart.held_process_writes_many`
  (the held connection's process runs many sessions, so hage never ends it), and on
  `ExtensionHook` the parameter `template` (the file it renders) and a `folder` that may be a
  function, read at each use. The built-in `opencode` uses them for its plugin (#1014).
  Level 133 adds the process helpers to `hage.agent_api`: `Proc` and `ProcessKey` (a process by its
  PID and its start time), `process_table` (None when `ps` failed), `descendants_of`, `still_running`, `end_processes`,
  `PROCESS_LIST_TIMEOUT` (the seconds a `ps` read may take), and `read_process_record` /
  `write_process_record` for a record of the processes an agent started. It also adds the optional
  `AgentAdapter.member_written_at(path)`: when the session at a member path last wrote. The check
  for a conversation written after a daemon stop asks it for a member path, so a write by another
  session of the store does not clear the mark; without it, the file's and its WAL's mtime count.
  And it adds the optional `AgentAdapter.refuse_resume(agent_session_id, transcript_path, origin)`:
  why hage cannot resume one session of an agent it resumes, else None. The daemon asks it on its
  loop, so it opens no store.
  An agent that starts child processes records them while its own process lives and ends what is
  left after it exits, each only while its PID, start time and command still match (concern 43).
  Level 134 adds to `hage.agent_api`: `newest_reported_in(records, reader)` (`newest_reported` over
  records given newest first) and the optional `AgentAdapter.records_backwards(path)`: the records
  `reported_model` reads, for an agent whose read path is a member of a store, not a JSONL file.
  Level 135 adds `AgentAdapter.pane_prompt_on_argv` (`False`: the first prompt of a Herdr pane is
  typed by the bridge, never put on argv). The built-in `opencode` sets it (#1021).
  Level 136 adds `PaneStart.env` (variables for the pane's shell), `AgentAdapter.pane_views_shared_writer`
  and `AgentAdapter.pane_views_writer(handle)`: a move of a shared writer's session to a pane ends
  nothing when the pane only views it, and `AgentAdapter.own_terminal_beats_shared` (#1021).
  `AgentAdapter.pane_views_writer(handle)` and `AgentAdapter.own_terminal_beats_shared` came later at
  this level, with the OpenCode move to Herdr and the OpenCode writer fix (#1021): a level-136 hage
  built before them lacks them.
  Level 137 adds `hage.transcripts.written(agent, path)`: the session's last write (`writtenAt`,
  its own time for a member path) and whether a turn runs in it (`busy`, from
  `AgentAdapter.member_busy(path)`). The On disk writer check uses it (concern 34).
  Level 138 adds `reserved()` to the side column's ctx (`hage.side`): the px at the right edge that
  core keeps for its own parts beside the column (Three panes: the sidebar, the list's 320 px and
  the inspector's floor, 320 px or 240 px below 1100 px wide; else 0), read live. The column's
  `update(ctx)` runs after each draw, so a layout switch reaches it at once.
  Level 139 adds `SteerResult` and `steer_result_of` to `hage.agent_api`: a steer's answer
  (`injected`, `refused` or `idle`) and the mapping of a `_session/steering` reply to it.
  Level 140 adds `HookFileKind` and `InstallWrite` to `hage.agent_api`: the name of an agent
  hook's one file (`shim`, `extension` or `plugin`), which the state of each hook gives as its
  `kind`, and what an install did to that file (`created`, `rewritten` or `current`).
  Level 141 adds `format_marker`, `version_in` and `FORMAT_LOSS` to `hage.agent_api`: the
  `Found` of an agent file's format marker against the value hage was tested on (`ok`, or
  `unknown` with the found and the tested value), a dotted-version range test, and the impact
  words of an optional format feature. It also adds `newest_file` (the newest file by mtime
  among glob matches), `first_json_record` (the first non-empty line of a JSONL file, when it is
  a JSON object), `session_header_version` (the header `version` of an omp or pi session file)
  and `FORMAT_FIX` (the fix text of a format check).
  Level 142 adds `exitedAt` to `session.ended`: when the session ended, by the daemon's clock,
  or null when nobody saw it end.
  Level 143 adds the corner anchor to the page host: `hage.session.corner(key, {corner, order,
  marks, card?, press?})` (see its row below), the page API `hage.settings.set(key, value)`, and
  the manifest field `"sessionData": ["skills"]`. The built-in `session-node` now gives the start
  mark and the clear bead as corner marks, and `scheduler` its clock.
  Level 144 adds the manifest field `help`: a help file for a command or a verb, which `hage`
  prints with no daemon.
  Level 145 adds the page API `hage.redraw()`, and `hage.on("sessions", fn)` also gives a page half
  the poll that ended before the page halves loaded.
  Level 146 gives `AgentAdapter.unprompted_turn_end` the keyword `prompted` (true while a hage
  prompt is in flight). The host calls the hook of an adapter extension below level 146 with the
  update only.
- **Events**: new core events are notify-only and versioned by their pydantic model; extensions
  accept event names they do not know. A point that must change what core does (a gate, a chain)
  is a design decision: open a ticket before you build it.

**A local extension in its own repo** (not shipped in hage, as an extension that talks to an
internal service): keep its tests in that repo and run them against a hage checkout at a
pinned version: load hage's `app/tests/conftest.py` for its fixtures, and copy the extension
into `paths.home / "extensions" / <id>` for a daemon test. Its `"api"` must stay between
`OLDEST_API_LEVEL` and `API_LEVEL` of the hage that it runs on.
