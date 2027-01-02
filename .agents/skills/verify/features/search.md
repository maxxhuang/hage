# Search

`hage search` finds sessions, tasks, messages and artifacts by text, from the built-in `search`
extension's index (`search.db`). It also takes the sessions an agent left on disk into the index
set (`index`, `unindex`), and resumes one of them with a model and effort (`resume`). In hage
web, the Palette (#706) gives the same search, with filters, a preview and the actions of each
place.

## Sub-features

- `search-help-nodaemon`: `hage search help` (and `-h`, `--help`) prints the usage from the extension's folder with no daemon: under a new `--home` it exits 0 and creates no home (#1261).
- `search-separator`: after `--`, `-h` and `--help` are query words: `hage search -- -h` searches for `-h` (exit 0, "no hits for '-h'" when nothing matches), and `hage search index -- -h` takes `-h` as a target (exit 1 before a scan: "no On disk scan yet") (#1284).
- `search-sections`: a query prints the hits in sections (sessions, tasks, messages, artifacts), one line per hit with its key.
- `search-json`: `--json` prints the method's answer; `--session` searches one session's messages only.
- `search-usage`: a bad `--since` exits 2 with the usage; `--help` prints it and exits 0.
- `search-disk-index`: after `hage inventory --scan`, `index` adds a session on disk to the index set, and `--state disk` lists it.
- `search-unindex`: `unindex <binding>` prints `removed <binding>`; a binding that is not in the index set prints `not in the index set: <binding>`, exit 1.
- `search-resume-model`: `resume` adopts an On disk session by its binding and resumes it with `--model` and `--effort`; the stored config carries both.
- `search-refusals`: `resume` refuses a running session that hage holds and a key that is not in the last scan; `context` refuses an unknown message key. A held session that has exited is resumed on its own conversation.
- `search-order`: Best match prints "Exact words · n" and "Related · n" (the totals of the whole list) and a match tag on each hit (`exact · 60%`, `all words · 57%`, `meaning · 63%`); `--sort recent` puts all hits newest first, with no separators.
- `search-pages`: `--page N` with `--limit` prints that page ("21–29 shown"); the pages of a kind join to its whole list, with no repeat.
- `search-meaning-cut`: `settings.set {"extensions":{"search":{"meaningCut":45}}}` (45 to 70, steps of 5) changes the meaning hits of the next search; 52 or 40 is refused.
- `search-meaning-why`: a search that runs without meaning starts with "meaning search off: <reason>": a query under 3 characters, a model that is being fetched, `HAGE_INFERENCE=off`, "Meaning search is off in Settings", "off outside the default home; HAGE_INFERENCE=on turns it on", "its model is not loaded: install hage[search]", or, for a search scoped to one session, "the session has no agent conversation yet". After the idle unload (10 min with no search, "the meaning model is unloaded" in `h/daemon.log`), the next search loads it again and has meaning hits.
- `palette-open`: ⌘K opens the Palette over the page; a second ⌘K closes it; the header button opens it too.
- `palette-search`: typing does not search (#800); the field shows **Search ↵** instead. Enter, or that
  button, searches the words and lists the hits by section. A filter press, or a typed token such as
  `state:archived ` (with its space, so it becomes a chip), searches at once. On open, the empty query
  searches at once. Enter with no new words and no running search runs the selected hit's first action.
- `palette-running`: while a search runs, `.pal-glass` has `spin`, `.pal-track` has `on`, `.pal-list` has
  `dim` (when hits show) and `.pal-run` says "Searching… N ms" (from 1 s on, "Searching… X.X s"); after it,
  `N hits for "q" · T ms` (`1 hit` for one; no `for` part with no words; `X.X s` from 1 s on). The `.pal-footrow` `.pal-hint` says `↵ Search` (new words), `↵ Wait` (a search
  runs) or `↵ <first action>`. Esc during a running search stops it and keeps the Palette open with the old
  hits, the first one selected; a second Esc closes the Palette.
- `palette-preview`: the inspector (#741). A live hit has **Go to node**; a session or message hit starts with
  its card G header, whose title is the one on its node; a forgotten one is a dashed card ("No node: from its
  saved record"). A message hit has the messages around it, marked, with **▲ Earlier** / **▼ Later**; an
  artifact has line excerpts with **▲ 5 lines** / **▼ 5 lines**; a session hit lists all its labels.
- `palette-filters`: the filters row under the field (State with counts, Last activity with an N days field,
  Task checkboxes with Show all, Scope, Reset), in three lines and about 100 px tall at 1440×900 (#756): Task is
  one line of truncated names, and Show all wraps them into a scrolling list; ▾ folds it to one line and ▸ opens it. A typed `state:live `
  becomes a chip left of the text. The kinds take several at once. Settings → Search → Filters layout and
  Filter chips place them elsewhere (`settings.set` `{"extensions":{"search":{"filtersLayout":"popover"}}}`).
- `palette-restore`: a forgotten hit has **Restore**, which brings the record back and opens its panel.
- `palette-resume`: an archived hit's **Resume…** opens the sheet with its model and effort chips;
  Escape closes the sheet first, then clears the text, then closes the Palette.
- `palette-undo`: after a forget, the header shows **Closed «name» · Undo** for about 10 s, then it goes.
- `palette-picker`: **Index sessions on disk…** opens the picker sheet over the Palette.
- `palette-disk`: a picked On disk session (`search index`, after a scan) is a hit with State **On disk**
  (`state:disk`, or the empty query lists it). Its card is dashed, with "Not in hage: from the disk scan"
  under the title; the inspector's Place says "On disk, not adopted; its messages are not indexed"
  (or "are indexed" once the session is in the index), and its actions are **Resume…**,
  **Adopt this one** and **Remove from index**. Until **Resume…** or **Adopt this one** runs, the session
  is not in `session.list`; **Remove from index** does not adopt it.
- `palette-resize`: a drag on the bottom-right corner resizes the Palette.

## How to get to it (user POV)

- CLI: `hage search <query>`, `hage search context <key>`, `hage search index <path|key|folder>...`, `hage search unindex <path|key>`, `hage search resume <key> [--model M] [--effort E]`.
- The index set needs a scan first: `hage inventory --scan` (the Rescan action in hage web, `ext.search.rescan`, does the same for the search).
- Page: hage web's **Search ⌘K** header button, or **⌘K** (Ctrl+K off a Mac), opens the Palette:
  one list of sessions, tasks, messages and artifacts, with filters, a preview (**▲ Earlier** /
  **▼ Later** for messages, **▲ N lines** / **▼ N lines** for a file), the actions of each
  place, the On disk picker and the Resume sheet. The page drives it through the extension's web methods (`ext.search.*`), `session.resume`/`session.unforget`, `session.inventoryAdopt` (**Adopt this one**) and `session.archive` with `undo: true` (**Unarchive**).

## Driving it with vh

Preconditions: the baseline in `README.md`.

- Sessions by name: `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name billing-api`, then `"$VH" hage prompt billing-api "echo:the rounding of the ledger totals is off"`.
- Search: `"$VH" record search-sections "$VH" hage search billing`; `"$VH" record search-json "$VH" hage search billing --json`.
  `vh` runs with `HAGE_INFERENCE=off`, so each search with words prints
  `meaning search off: HAGE_INFERENCE=off` first.
- Usage and help: `"$VH" record search-help "$VH" hage search --help`; `"$VH" record search-bad-since "$VH" hage search billing --since soon` (exit 2).
- Scope: `"$VH" record search-session-scope "$VH" hage search billing --session <s_…> --json` (the keys `messages` and `meaning`; no other section).
- Disk: a foreign session needs a transcript the instance's agent home holds and hage does not.
  Write a codex rollout with a `session_meta` line (`id`, `cwd`) and a `turn_context` line under
  `$HV_ROOT/home/.codex/sessions/2026/10/31/`. Then set its mtime more than 7 days back, for
  example `touch -t 202610011000 <that file>`. The sweep (every 60 s) adopts a transcript whose file mtime
  is within 7 days, whatever its path date or its records say, so a file written now is adopted as
  foreign within a minute. Then `"$VH" record inventory-scan "$VH" hage inventory --scan`
  (`"$VH" rpc ext.search.rescan '{}'` also starts a scan: `{"scanning":true,"started":true}`).
  A rollout that stays on disk shows as `codex/<id>` in the scan and in no `session.list` row.
- Index and resume: `"$VH" record search-index-foreign "$VH" hage search index codex/<id>` (it needs
  the scan above to list the id: scan again after each new rollout), then
  `"$VH" record search-resume-model-effort "$VH" hage search resume codex/<id> --model gpt-fake --effort high`.
  `"$VH" record search-unindex "$VH" hage search unindex codex/zzz` prints `not in the index set: codex/zzz`, `[exit 1]`.
  Read the stored config with `"$VH" rpc session.list '{"tempCwd":"show"}'`: the row's `config` has `model` and `effort`.
- Refusals: `"$VH" record search-resume-in-hage "$VH" hage search resume codex/<agentSessionId of a running hage session>`
  is refused: "<key> is in hage and has not exited: nothing to resume". After `hage stop`, the same
  command resumes the session. `"$VH" record search-context-unknown "$VH" hage search context nope` (exit 1, `hage search: no message 'nope'`).

- Meaning search (#905): start the instance with `HV_UV_ARGS="--extra search" "$VH" up --env
  HAGE_INFERENCE=on` and stub `claude` (see the skill's Gotchas). The first search says the model
  is being fetched; `h/daemon.log` says "the meaning model is loaded" when it is ready. Session text
  holds the name and the folder, which lowers a short description's similarity: in the #905 run,
  descriptions such as "invoicing payments subscription charges" and "payment invoice charges fees"
  reached 58 to 63 % for the query `billing invoices`, and "invoices for the billing team, batch N"
  (20 of them) made a second page. Measure candidate texts with the instance's model before you seed.

### Palette

- Palette (#905): the Sort control is the last child of `.ext-search .pal-bar`; the separators are
  `.pal-subsep`, the tags `.pal-mt`, the pager `.pal-pager` with `.pal-pg` buttons and `.of` (the
  range). A `click:.ext-search .pal-pg|2` step loads page 2.
  A page request repeats its search's `filters.asOf` (set only with a Last activity filter, else `null`; `search/rows.js`): wrap `window.fetch` in a `read:` step to
  see it. Activity times need a turn and a read: `"$VH" hage prompt <name> "echo:…"`, then
  `"$VH" hage read <name>` (a session with no read has no `lastActivityAt`).

Proof: `scripts/page_steps.mjs` has `chord:<mod+key>` (for ⌘K, `chord:meta+k`: a `Input.dispatchKeyEvent`
with the modifier bit), so a run with the Palette opens it with a step and needs no header click. There
is no `drag:` step, so a resize is not proven by these steps; say so. Read `.ext-search .pal-hit`, `.ext-search .pal-insp` and
`.ext-search .pal-acts button` for the hits, the inspector and the actions. Message hits need a
transcript with messages: a fake agy session and `scripts/agy_say.py` (see `artifacts.md`) give
both messages and an artifact. Seed a forgotten session with `hage forget` after `hage stop`, and make
sure the page is open when it is forgotten, or the Undo status never shows.

A search in the isolated store answers in about 100 ms, too fast to see the running state. A
`page_steps.mjs` `type:` step only fills the field, so press `key:Enter` after it. To hold a search,
use a CDP driver with `Fetch.enable` on `*/api/rpc*`: log each paused request whose body has `method`
`ext.search.search`, and continue it after a delay (4 s is enough). The same log proves that typing
sent no request. A `MutationObserver` on `.ext-search` (attribute `class`, subtree, characterData)
records the `spin`/`on`/`dim` toggles and the `.pal-run` text.

## Gotchas

- Message search and `context` need a transcript that holds messages. The fake codex writes only a
  `turn_context` for an `echo:` prompt, and the fake agy writes its transcript only for its
  schedule and cron paths, so `search rounding` finds nothing after `echo:` prompts. Say so; the
  unit tests (`app/tests/test_search_cli.py`, `test_search_messages.py`) cover the message path.
- An agent caller's refusals (`drive` off for `resume`, `read` off for a bare query) need the
  agent's `FAKE_SESSION_ID`, which `vh` does not pass; the unit tests cover them.
- A disk recipe must not run `hage discover` (or `session.discover`) with `--since all` or `since: 0`:
  it adopts every transcript it finds, On disk ones too. The sweep's default window is 7 days by mtime.
- Adoption check (#755): a rollout written at 17:39:15 was adopted at the 17:39:53 sweep (`session.list`
  row with `origin` `foreign`). A rollout whose mtime was set to 2026-10-31 10:05 was not adopted, and
  it stayed On disk after `inventory --scan` and `search index`.
