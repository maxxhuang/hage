# Artifacts

A user finds the files and links of a session in one place. The finder offers only files the
user will open again: it skips a file in a place that holds no results, and it follows the
user's earlier marks. A file like ones the user dismissed is hidden, with the reason, and the
user can list it and Keep it.

## Sub-features

- `find`: a file the agent names becomes a `found` artifact.
- `url`: an http(s) URL in the agent's or the human's text becomes a `url` artifact. With the
  `shortRefs` switch on, `#n` and `owner/repo#n` become GitHub links too; that needs `git` (doctor
  check `artifacts.git`).
- `mark`: Keep and Dismiss set a status that only the user sets.
- `hidden`: a new file in the folder of dismissed files is stored `hidden`, with `how` saying why.
  A file that Jev rejects is hidden too, with `how` `Jev: N%, below T%`; `vh` has no Jev key, so
  you cannot reach that here.
- `hidden-view`: the page says "N hidden by earlier marks or Jev", lists them on Show, and Keep
  makes one `kept`.
- `tie`: with as many kept as dismissed files in the folder, the finder decides nothing.
- `viewer`: a press on a file row shows it in the viewer pane (Markdown, text, HTML as source,
  image, PDF, too large, no viewer), in the **Split** and **Reader** layouts.
- `markdown-links`: in a Markdown file, an image in its folder shows (`..`, a symlink out or a
  non-image shows the alt text), and a relative link to a file artifact of the same session shows
  that artifact in the pane (an absolute path is text).
- `open`: a row's **Open** and **Show in Finder** send the id; the daemon runs the Editor or URL
  command, or the OS default. A gone file's buttons are off. The text settings show "empty = …".
- `toggle`: on the Conversation tab the new artifacts section is hidden until **Show artifacts**
  in the status row opens it. The button has a count badge, is disabled while closed at 0, and adds
  no height to the row. An open section stays open at 0, so its Undo stays.
- `badges`: the session node and the task's hub show `kept/new`, soon after a page load too, with no
  session change.

## How to get to it (user POV)

- CLI: `hage artifacts`, `hage artifacts --status hidden`, `hage artifacts keep|dismiss|delete <id>...`,
  `keep --session S` (all found of a session), `delete --session S` (all of a forgotten session),
  and the filters `--task T`, `--forgotten`, `--kind file|url|inline`, `--all`; `--look-back [--extractor <ext>.<key>]`.
- Page: **View → Artifacts** (`/?view=artifacts.list`), then the line above the table and its
  **Show**, and **Keep** on a row. The page sends `artifacts.list`, `artifacts.status`,
  `artifacts.delete` and `artifacts.file` (all forwarded by hage web), and the extension's own
  `ext.artifacts.opener` and `ext.artifacts.open`.

## Driving it with vh

Preconditions: the baseline in `README.md`. The finder reads the agent text of a session's
transcript, and the fake codex writes rollout records but no agent text, so use the fake agy:
`scripts/agy_say.py` appends one agent message to its transcript, as agy does. The files must be
outside `/tmp`, which the finder never offers: make them in `$EVIDENCE/seed`.

- **Seed.** `mkdir -p "$EVIDENCE/seed/out" "$EVIDENCE/seed/doc"`, then `echo x >` each of
  `out/old.md`, `out/new.md`, `out/later.md` and `doc/plan.html`.
- **Session.** `S=$("$VH" hage new --agent agy --cwd "$HV_ROOT/work" --name am | tail -1)`, then
  `"$VH" hage prompt "$S" "schedule it"`. This makes the fake agy write its transcript, and hage
  finds the path at its next sweep (up to 60 s): wait until `session.list` gives the session a
  `transcript`.
- **Find.** `python3 scripts/agy_say.py "$HV_ROOT" "Wrote $EVIDENCE/seed/out/old.md for you."` (with two or more agy sessions, add their `agentSessionId` as a third argument),
  then `"$VH" hage artifacts "$S" --status all` until `old.md` shows. A session that started while
  the finder was on is read from its first message (measured 2027-01-02: found in 75 s); one that
  started before it is read from its end, so run `"$VH" hage artifacts "$S" --look-back` for it
  (the command only starts the read).
  `"$VH" record am-found "$VH" hage artifacts "$S" --status all` shows `old.md` as `found`.
- **Mark.** `"$VH" hage artifacts dismiss <id of old.md>`.
- **Hide.** Say `Next I wrote $EVIDENCE/seed/out/new.md and $EVIDENCE/seed/doc/plan.html.` with
  `agy_say.py` and wait about 70 s (the feed polls). `--status hidden` lists `new.md` and `--status
  all` shows `plan.html` as `found`. `hage artifacts "$S"` prints on stderr "1 hidden by earlier
  marks or Jev: hage artifacts --status hidden; hage artifacts keep <id> puts one back".
  `$VH rpc artifacts.list '{"status":"hidden"}'` gives `how`: `like dismissed
  <path of old.md>`.
- **Page.** `node scripts/artifacts_hidden_shots.mjs "$PORT" "$HV_ROOT/chrome" "$EVIDENCE"`
  (`$PORT` is in `$HV_ROOT/instance.env`) shows the line, presses Show, then Keep on the hidden
  row, and saves three PNGs. Open them.
- **Badges at load.** With an artifact on a session that is in a task, and no session change:
  `node scripts/artifacts_badges_at_load.mjs "$PORT" "$HV_ROOT/chrome" "$EVIDENCE"` prints when the
  node's and the hub's badge show (under 1 s), saves a PNG, and exits 1 when one is missing after 10 s.
- **Tie.** After the Keep, `out/` has one kept and one dismissed file. Say `later.md` with
  `agy_say.py`: `--status all` shows it as `found`, not hidden.

- **Open.** Never press Open with an empty command: the OS default (`open`) opens on the real
  desktop. First set both commands to a recorder (a script that appends its arguments to a log in
  `$EVIDENCE`) with `"$VH" rpc settings.set '{"extensions":{"artifacts":{"editorCommand":"python3
  <rec.py> <log>","urlCommand":"…"}}}'`. Then `"$VH" rpc ext.artifacts.open '{"id":N}'` for a file,
  an HTML file and a URL (the log has each path or URL), a removed file (`refused`: "the file is
  gone"), and `"$VH" hage ext artifacts open '{"id": N}'` from the CLI. A missing set command
  is a `warn` in `"$VH" hage doctor` (`artifacts.editor-command`). Do not press Show in Finder:
  it takes no set command.
- **A program is not run.** With an empty Editor command, Open on a `.command` file (or one with
  the execute bit) runs `open -R`, a Finder window, and never the file. A real `open -R` opens
  Finder on the user's desktop, so first put a recorder named `open` in `$HV_ROOT/bin` (first on the
  daemon's `PATH`): `printf '#!/bin/sh\necho "$@" >> %s\n' "$EVIDENCE/open-R.log" > "$HV_ROOT/bin/open";
  chmod +x "$HV_ROOT/bin/open"`. Make the file write a marker, name it with `agy_say.py`, set both
  commands to `""`, and call `ext.artifacts.open` on it: `opened` starts with `open -R`,
  `open-R.log` has `-R <path>`, and the marker is absent. Remove `$HV_ROOT/bin/open` after.
- **Open on the page.** The script needs three rows in the view: `report.md`, `gone.md` (a named
  file that you then remove) and a URL artifact. Name them with `agy_say.py` first.
  `node scripts/artifacts_open_shots.mjs "$PORT" "$HV_ROOT/chrome"
  "$EVIDENCE" view` opens the group row, picks `report.md`, presses its Open (the recorder logs
  it) and prints a gone file's buttons and the URL row's Open (a button: it sends the id to the
  daemon, also with an empty URL command). Set both commands to `""`, then `… settings` shows Settings → Artifacts with the
  placeholders, types a URL command and saves it; `settings.get` shows it trimmed.

### The viewer pane

- **Seed.** Make the files with a script kept outside the evidence folder (run it with
  `python3 -I`): `plan.md` (headings, a list, a table, a quote with `<script>`), `run.py`,
  `page.html` (with `<script>`), `chart.svg`, `shot.png` (a real PNG), `doc.pdf` (a one-page
  PDF), `big.log` (over 2 MB) and `blob.bin` (bytes with NUL), all in `$EVIDENCE/seed/out`.
  Name them all in one `agy_say.py` message and `--look-back`.
- **Read.** `"$VH" rpc artifacts.file '{"id":<id>,"read":2097152}'` gives `viewer`, `size`,
  `text` (or `tooLarge`) and the keyed `url` for an image or PDF.
- **Page.** `node scripts/artifacts_viewer_shots.mjs "$PORT" "$HV_ROOT/chrome" <out dir>` opens
  the group row, presses each file in the view (Split), presses ↓ and Esc, shoots a narrow
  window, switches **Viewer layout** to Reader with `settings.set`, and opens the window from
  the session badge in each layout. It prints each pane's header and body text: check that
  `scripts` is 0 for `page.html` and `chart.svg`, and that the PNG and SVG have a
  `naturalWidth`. Open the PNGs.

### Markdown images and relative links

- **Seed.** In `$EVIDENCE/seed`: `out/report.md` with `![](img/shot.png)`, `![](../secret.png)`,
  `![](link-out.png)` and links to `spec.md` (with the link text `the spec`, which `artifacts_markdown_shots.mjs` follows), `missing.md` and an https page; `out/img/shot.png`
  and `secret.png` (real PNGs), `out/spec.md`, and `out/link-out.png` a symlink to `secret.png`.
  Name `report.md` and `spec.md` in one `agy_say.py` message and `--look-back`.
- **Read.** `"$VH" rpc artifacts.file '{"id":<report>}'` gives `sessionFiles` (spec.md) and `base`.
- **Route.** `curl --path-as-is` on `http://127.0.0.1:$PORT<base><path>` (curl keeps `..` only
  with that flag): `img/shot.png` is 200 `image/png` with `nosniff` and `sandbox`; `../secret.png`,
  `img/../../secret.png`, `%2e%2e/secret.png`, `link-out.png`, `spec.md` are 404; a wrong key 403.
- **Page.** `node scripts/artifacts_markdown_shots.mjs "$PORT" "$HV_ROOT/chrome" "$EVIDENCE"`
  presses `report.md`, prints its images (only `img/shot.png` loads; the others are alt text) and
  links (`#artifact-<spec id>` and the https one), presses the spec link and prints the pane:
  `spec.md`, with the page address unchanged.

### Show/Hide artifacts on the Conversation tab

- **Seed.** As in **Find**: one agy session with two `found` files, in a folder with no dismissed
  file (a dismissed neighbour makes a new file `hidden`).
- **Page.** `node scripts/artifacts_toggle_shots.mjs "$PORT" "$HV_ROOT/chrome" "$EVIDENCE" "$S"`
  picks the session, puts it on the Conversation tab and prints the state at each step:
  - at first, `sectionHidden` is true and the button says `Show artifacts` with the count;
  - after Show, the section shows and the button says `Hide artifacts`;
  - after the selection bar's Dismiss of all, the count is 0, the section still shows `Undo` and
    the button is still on;
  - after Hide, the section is hidden and the button is disabled at 0;
  - on the Activity tab there is no button and the section shows.

  `statusRowPx` is the same at each step. Open the three PNGs.

## Gotchas

- A file under `/tmp` is dropped by the temp-folder place rule, and `$HV_ROOT` is under `/tmp`.
- The fake codex writes no agent text in its rollout, so no artifact is found in a codex session.
- `vh` keeps no Jev key: the page header says that files are not filtered. The marks work without it.
- `agy_say.py` writes to the one agy transcript in the instance. With more than one agy session,
  pass the session's `agentSessionId` as its third argument; without it the script exits 1 and says so.
- A mark counts from the next batch: wait for the feed after each `agy_say.py`, or use
  `--look-back` (it reads the whole file again). A file found again keeps its status, except a `hidden`
  row that is found as `found`: it becomes `found` and counts as new.
- The Chrome that the page script starts is killed by its own PID when the script ends.
