# Session lifecycle

A user creates an agent session that hage drives. They prompt it and watch its turns. They stop it and resume it later on the same conversation, and in the end they forget it.

## Sub-features

- `create`: `hage new` starts an agent and prints the session id.
- `unknown mode` (#726): `hage new --mode` with a mode the agent does not offer fails, and
  leaves no row.
- `prompt`: `hage prompt` runs a turn, and the reply is in the journal.
- `watch`: `hage watch --no-follow` replays the journal.
- `stop`: the session ends `exited-clean` and stays resumable.
- `resume`: a new process continues the same conversation, and the next prompt is answered.
- `implicit resume`: `hage prompt` to a stopped, resumable session resumes it first and prints
  `(resumed: a new agent process is continuing this conversation)`.
- `forget`: hage retains metadata outside the fleet; native files stay untouched.
- `restore`: `hage unforget` restores the original id without starting an agent process.
- `after a close` (#706): in the ⌘K Palette, Archived, Forgotten and On disk hits have
  Unarchive, Restore and **Adopt this one**, and the panel does Resume and Archive; **Closed «name» · Undo**
  in the header undoes a Close for 10 s.
- `inventory`: an explicit all-date scan lists on-disk candidates without adopting them;
  adoption is a separate snapshot selection.
- `transcript gone` (#844): `hage activity` and `hage read` refuse a session whose transcript
  file was deleted, with a message, and the daemon logs no traceback.
- `daemon log`: the daemon writes `$HAGE_HOME/daemon.log` itself, and a watcher that leaves adds
  no ERROR line (#548).

## How to get to it (user POV)

- CLI: `hage new`, `hage prompt`, `hage watch`, `hage activity`, `hage read`, `hage stop`,
  `hage resume`, `hage forget`, `hage forgotten`, `hage unforget`, `hage archive` / `unarchive`,
  `hage inventory`, `hage inventory adopt`.
- Page: **New session**, then the panel's prompt box, **Stop session…** and **Close session…**.
  The page sends `session.new`, `session.prompt`, `session.stop` and `session.forget`.
- Page, after a close: the ⌘K Palette (State Archived, Forgotten and On disk; see `search.md`),
  the panel's **Resume** and **Archive** / **Unarchive**, and **Closed «name» · Undo** for 10 s
  after **Close session…**. They send `session.unforget`, `session.archive` (`undo`), `session.inventoryAdopt` and
  `session.resume`. The page does not send `session.inventory`.

## Driving it with vh

Preconditions: the baseline in `README.md`.

- **Unknown mode.** `"$VH" record lc-bad-mode "$VH" hage new --agent agy --mode default --cwd
  "$HV_ROOT/home"` exits 1 with `agy has no mode 'default'; it offers: accept-edits, plan`.
  On a fresh instance, `"$VH" hage ls --temp --json | jq '.sessions | length'` prints `0`.
- **Create.** `"$VH" record lc-new "$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name lc-demo`.
  The exit code is 0. The `s_…` id is on stdout, printed first; `name=` and `agent=` go to
  stderr. Take `S` with `grep '^s_'`.
- **Prompt.** `"$VH" record lc-prompt "$VH" hage prompt "$S" "echo:lifecycle one"`. The output
  has `stopReason=end_turn`.
- **Watch.** `"$VH" record lc-watch "$VH" hage watch "$S" --no-follow`. It shows
  `▶ (cli) echo:lifecycle one`, then `lifecycle one`, then `■ turn ended: end_turn`.
- **Stop.** `"$VH" hage stop "$S"`, then `"$VH" record lc-stopped "$VH" hage ls --temp`. The
  row for `$S` says `exited-clean/resumable`.
- **Resume.** `"$VH" record lc-resume "$VH" hage resume "$S"` prints `a new process is
  continuing this conversation`. Then `"$VH" hage prompt "$S" "echo:lifecycle two"` ends with
  `end_turn`, and `"$VH" hage ls --temp` shows `$S` as `live`.
- **Implicit resume.** `"$VH" hage stop "$S"`, then `"$VH" record lc-implicit-resume "$VH" hage
  prompt "$S" "echo:lifecycle three"`. It prints `(resumed: a new agent process is continuing
  this conversation)`.
- **Page view.** `"$VH" shot lc-fleet / 6000`. Open the PNG. The `lc-demo` node is on the
  page, in the Unassigned task.
- **Forget.** `"$VH" hage stop "$S"`, then `"$VH" hage forget "$S"`. It prints `forgotten (the
  agent's own files are untouched)`. Then `"$VH" record lc-forgotten "$VH" rpc session.list
  '{"tempCwd":"show"}'`. The reply has no row with `$S`.
- **Retained record.** `"$VH" record lc-retained "$VH" hage forgotten` shows `$S`, `lc-demo`
  and its folder. `session.forgotten` returns retained metadata, reserved names and saved
  references. Inspect it through `"$VH" rpc session.forgotten '{}'`.
- **Restore.** `"$VH" record lc-restore "$VH" hage unforget "$S"` reports the same `$S`,
  name and folder. `session.unforget` is the shared CLI/web Restore RPC. Verify with
  `session.list` that the original id and metadata returned, and no process started.
  Missing files must not prevent Restore: its response reports `resumable: false` and
  `notResumableReason`; the CLI explains why Resume is unavailable. Legacy records report
  `missingMetadata` and warnings rather than inventing lost history.
- **Inventory.** `"$VH" record lc-inventory "$VH" hage inventory --scan --json` starts
  `session.inventory` with `scan: true`, then polls the returned `inventoryId` until
  `scanning: false`. Save that id as `I`. Scan all dates; check `session.list` before and
  after to establish that enumeration adopted nothing. `hage inventory --inventory "$I"
  --offset 0 --limit 50 --json` reads the saved snapshot without rescanning; plain
  `hage inventory` also never starts a scan: with no saved snapshot it exits 1 with
  `no inventory: request an explicit scan first`. Errors are reported per agent.
  For synthetic old transcripts, stage each file outside the scanned root, set its old
  mtime, then move it into the root. Writing a fresh-mtime file into the root first can let
  the normal sweep adopt it before the inventory starts. Such stored bindings are excluded.
- **Selected adoption.** For a candidate created by this verification instance, call
  `hage inventory adopt AGENT NATIVE_ID --inventory "$I"` (`session.inventoryAdopt`).
  Check that only the selected binding became stored; repeating it returns the same id
  without another adoption. Forgotten bindings must use Restore instead. The vh ownership
  guard can refuse native ids: report that restriction rather than bypassing it.
- **Saved references.** Restore a session after its parent was forgotten or its task deleted.
  Inspect `missingParent` / `missingTask` in `session.list`; do not recreate relatives or tasks.
  The ghosts that the views draw for them are in `fleet-page.md` (**Missing nodes**).
- **Palette and Undo.** The Palette recipes are in `search.md` (`palette-filters`,
  `palette-restore`, `palette-undo`). For Undo: open a session's panel, press **Close session…**
  and the dialog's **Close session**; the header has core's `closed <short id>: stopped and
  forgotten` (the 8 characters after `s_`) and the status **Closed «name» · Undo**. A press
  within 10 s unforgets and does not open the panel; the fake codex log gets no new line. After
  10 s the status is gone, and the Palette's Forgotten hit **Restore** still works. A plain remove (a
  merged duplicate, a failed spawn) sends `session.forgotten` with no `restorable` key (`store.py`; the extension API reads it as
  `false`), and no Undo shows.

- **Daemon log.** `$HV_ROOT/h/daemon.log` has `INFO hage.daemon: listening on`, and
  `$HV_ROOT/daemon.out` is empty. `"$VH" hage doctor` has the line `daemon log: $HV_ROOT/h/daemon.log` (not with `--problems`;
  a failed required check prints a note after it).
  Prompt a session about 25 times with 20 kB of `echo:` text, then open raw `session.watch`
  connections to `$HV_ROOT/h/daemon.sock` with `replay: true` and abort each after the first
  bytes. This is the one exception to the SKILL.md rule against direct socket calls: it needs
  a watcher that leaves in the middle of a replay. `grep -c "ERROR\|Traceback" "$HV_ROOT/h/daemon.log"` stays 0. Rotation (at 10 MB)
  counts only what this daemon wrote, plus the size at its start: to see it, fill `daemon.log`
  past 10 MB before a daemon starts.

- **Agent-made session (#758).** Turn on Drive: `"$VH" rpc settings.set '{"agentAccess":{"drive":true}}'`,
  then `"$VH" hage task new t758 --name t758`. A human `"$VH" hage new --agent codex --cwd
  "$HV_ROOT/work" --task t758 --description mine` is placed `human`. Then write the codex session's
  `agentSessionId` (from that call's stderr) into `$HV_ROOT/extra.env` as `CODEX_THREAD_ID=<id>`, so
  `$VH hage` runs as that agent. `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --description x`
  exits 1 with `hage: a session an agent starts takes no description: ...`. The same call with
  `--task t758` and no description prints a new id, and `"$VH" hage task show t758` lists
  `assigned <id>  agent` (two spaces before the detail).
- **Drive prompt sender and hop (#757, #806).** Turn on Drive and set a low limit:
  `"$VH" rpc settings.set '{"agentAccess":{"drive":true}}'`, then `"$VH" rpc settings.set
  '{"maxHops":2}'`. Make two codex sessions `drv-a` and `drv-b`; keep their session ids as `A`
  and `B`, and their `agentSessionId` values as `AA` and `BB` (from `session.list`). A human
  turn on A runs until cancelled: `"$VH" rpc session.prompt '{"sessionId":"A","text":"slow",
  "wait":false}'`. The page's `/api/rpc` is always the human, so drive as an agent through the
  CLI: write `CODEX_THREAD_ID=AA` into `$HV_ROOT/extra.env`, then `timeout 10 "$VH" hage prompt B
  slow` (the CLI waits for the turn; the timeout ends only the client). The fake codex rollout
  has no messages, so read the turn marker in `$HV_ROOT/h/journals/B.ndjson`: the second
  `turn_started` has `from` `session`, `sender` `A`, `hop` 1 and `senderLabel` `session "drv-a"`.
  Now write `CODEX_THREAD_ID=BB` and run `"$VH" hage prompt A echo:x`: it exits 1 with `hage: too
  many agent hops since the user last prompted; ask the user`, and A's journal has no new
  `turn_started`. Remove the `CODEX_THREAD_ID` line from `extra.env` and cancel both turns with `session.cancel`.
- **Transcript gone (#844).** Make a codex session `gone`, prompt it `echo:hello` and stop it.
  Delete its own rollout, named by its `agentSessionId` (every codex session of the instance writes
  one in the same folder): `AID=$("$VH" hage ls --temp --json | jq -r '.sessions[] | select(.name ==
  "gone") | .agentSessionId')`, then `rm "$(find "$HV_ROOT/home/.codex/sessions" -name "rollout-*-$AID.jsonl")"`.
  `"$VH" record lc-gone-activity "$VH" hage activity gone` and `"$VH" record lc-gone-read "$VH"
  hage read gone` each show `[exit 1]` with `hage: session s_…: its transcript is gone or not
  written yet (<path>), so there is nothing to read`. No output has `FileNotFoundError`, and
  `grep -c "rpc session\.\(activity\|read\) failed" "$HV_ROOT/h/daemon.log"` prints `0`.

## Gotchas

- Use the `--temp` flag on `ls`, and `tempCwd: "show"` on `session.list`: the work folder is
  under `/tmp`, and hage hides temp folders by default. `vh up` turns the page's own setting on.
- Restore of a session whose agent reported its model failed with `type 'dict' is not supported`
  before the fix in #331: prove Restore on a session that ran a turn, not only on a new one.
- `forget` refuses a live session (`is live in this daemon; stop it first`).
- The fake codex writes a rollout on the first turn, so `hage read` on it exits 0, but the body
  has no messages. Use `watch` to see the turns.
- `stop` and `resume` act on the fake agent's process. Proof that a real agent remembers the
  conversation needs `--agents real`, with the same steps.
