# Scheduler

`hage schedule` adds, lists, shows, changes and deletes the schedules that the built-in `scheduler`
extension fires, runs a schedule now, lists its runs, cancels a run in progress and turns the
Schedules switch on or off. The rules are in ADR 0010: a run now is refused while a run of that
schedule is in progress, above a cap, or with the switch off; a run now works on a paused or a done
schedule, and a busy target makes it wait in the grace window. A cancel or a delete says what stays.
Each verb is one daemon method (`ext.scheduler.<verb>`), and `hage ext` refuses it from a shell.
The Schedules view (`/?view=scheduler.schedules`) lists every hage schedule and the agents' own
schedules, with the Table look (default), Agenda and Cards. A row opens the inspector (facts, run
history, the live run, the verbs). The form follows the look: Table opens one sheet; Agenda is a
sentence whose brackets each open a picker; Cards is a four-step stepper ending in a review. Delete
asks for a confirmation. The header has the Schedules switch, the caps and the filters. A session's
panel has a Schedules tab. The page reads `overview` and `session.list {schedules: true}`, and the
form checks with `preview` before it saves.

## Sub-features

- `sc-help`: `hage schedule help` (and `-h`, `--help`) prints the usage from the extension's folder with no daemon: under a new `--home` it exits 0 and creates no home (#1261).
- `sc-add`: `hage schedule add` prints the new schedule's card; a short interval and a duplicate name are refused.
- `sc-ls`: `hage schedule ls` lists each schedule with its state, when, action and next fire.
- `sc-run-now`: `hage schedule run now` starts a run at once; a prompt run ends at the turn's end, a command run at its exit.
- `sc-run-refuse`: a second run now while a run is in progress is refused with the reason, exit 1.
- `sc-edit-session`: `hage schedule edit <schedule> --session <s>` moves a prompt or a message to another session; a missing session and a command schedule are refused, exit 1.
- `sc-runs`: `hage schedule runs` lists a schedule's runs; `hage schedule run <run-id> --follow` shows one run, its reply or its command output.
- `sc-follow-stream`: `hage schedule run <run-id> --follow` streams a command run's output as the command writes it, then prints the run's card.
- `sc-cancel`: `hage schedule cancel <run-id>` stops the turn and says the session stays; for a command run it prints `The command's process group is killed; its output so far stays.`
- `sc-rename-pause`: `rename <schedule> <name>`, `pause <schedule> --reason R` and `resume <schedule>`; the inspector also has Duplicate.
- `sc-delete`: `hage schedule delete` cancels a run in progress first, then deletes the schedule and its runs.
- `sc-switch`: `hage schedule off` refuses a run now, and `on` allows it again.
- `sc-doctor`: `hage doctor` warns in the `scheduler` group while a schedule is active and no LaunchAgent keeps the daemon up; a paused schedule shows nothing.
- `sc-run-done`: a run now starts a schedule that has fired and is done (`ls --done`); the run record says `runNow`.
- `sc-verbs`: `hage ext scheduler` lists the verb methods; `hage ext scheduler ls` is refused from a shell, since the verbs are reached through `hage schedule`.
- `sc-reload`: `hage extensions reload` stops the old copy's running command: its run ends `interrupted`, not running.
- `sc-create-ways`: every way to create a schedule saves its row and the run fires: the human's CLI, an agent's CLI at Talk
  (a message allowed; a prompt, a new or kept session, a command and an owner other than the agent's own refused) and at Drive
  (no command, no bypass mode, no prompt to its own session), and the web forms. The pairwise table is in
  `app/tests/test_scheduler_ways.py` (#849).
- `sc-per-run-fail`: a failed run of a new-session schedule keeps its session, stopped and resumable (`hage ls --all --temp`).
- `sc-kept-reuse`: a kept schedule's second run prompts the session the first run started (the same `sessionId` in `runs`).
- `sc-kept-gone`: a kept session that is closed or forgotten fails the run with `kept-session-gone`; the schedule stays active and `show` names the problem. `schedule new-kept` makes the next run start a new kept session.
- `sc-end-retire`: a kept schedule whose end date passes after its run retires its kept session (`--end forget`: stopped and forgotten) and reads done.
- `sc-restart-settle`: a per-run session whose run ended is forgotten by the first tick after a daemon stop, even when the stop came before its settle (a SIGKILL of the daemon, then a start).
- `sc-ask-cancel`: `hage schedule ask-cancel <session> <schedule id>` asks the agent to cancel its own cron (a claude session cron, an agy cron or an OpenCode automation); a schedule that is not open, or that the agent cannot cancel, is refused, exit 1. A session that is not live is refused with "session <id> is not live: resume it, then ask again".
- `sc-page-table`: the view lists the schedules in the Table look, sorted by next fire.
- `sc-page-inspect`: a row opens the inspector with the facts, the run history and the verbs.
- `sc-page-form`: New schedule shows the plain-words preview and the next fires; a bad interval is refused inline.
- `sc-page-agenda-form`: the Agenda's New schedule is one sentence; a bracket opens its picker, and a name taken by another schedule shows as the banner.
- `sc-page-cards-form`: the Cards' New schedule is four steps; Next stops on a step with a problem and shows it; the Review says the schedule in plain words and Add saves it.
- `sc-page-owner`: `hage schedule add --owner session:<handle>` shows the owner in the inspector.
- `sc-page-steady`: the element under the pointer stays while nothing it shows changes (no hover flicker), and every press on a row or a chip makes a click (#821).
- `sc-page-agent-open`: an agent schedule's row opens its session with Open session (#822).
- `sc-agent-resumed`: an agy cron reads `ended` once its session is stopped and resumed (#798), and its row
  is no longer `cancellable` (#873). A claude wakeup does the same, proven only by the real-agent test
  `test_a_claude_wakeup_shows_ended_after_its_session_is_stopped_and_resumed` (claude is not logged in under `vh`).
- `sc-page-edit-session`: Edit on a prompt schedule enables the Session button, which opens the session picker (Table look); a new session saves and `show` names it.
- `sc-page-clock`: a session that a schedule started has a clock mark (`.xmark[data-mark=clock]`, order 10) in its node's top-left corner; a session started by hand has none. Its card reads `started by schedule <name>`.
- `sc-page-tab-read`: a session's Schedules tab says `Reading schedules…` before its first read, then shows its rows and the summary `N owned · N target it · N agent`. A failed `overview` read shows `Could not read schedules: <reason>` above the rows that are still there, and no `No schedule owns or targets this session.` note; the next good read clears it. The Table, Agenda and Cards views show the same `Could not read schedules: <reason>` line, with no empty-state note (#1200).

## How to get to it (user POV)

- CLI: `hage schedule …` in a shell. `hage schedule help` lists the verbs (not `new-kept`).
- A schedule is named by its name or its id. A session in a prompt is named as `hage ls` names it.
- Page: `hage web`, then the Schedules view (`/?view=scheduler.schedules`), or a session panel's Schedules tab.

## Driving it with vh

Preconditions: the baseline in `README.md`.

### CLI

- Make a codex target: `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name sched-target`.
- `sc-add`: `"$VH" record sc-add "$VH" hage schedule add --name nightly --every 1h --prompt sched-target --text "echo:hello"`.
  The card has `state    active`.
  Then `"$VH" record sc-add-short "$VH" hage schedule add --every 30s --prompt sched-target --text x`
  (exit 1, "an interval is at least one minute"), and the `sc-add` command with `--name nightly` again, at `--every 1h` (exit 1, "already"; with `--every 30s` the interval error comes first).
- `sc-ls`: `"$VH" record sc-ls "$VH" hage schedule ls`; `show nightly` for the card.
- `sc-run-now`: `"$VH" record sc-run-now "$VH" hage schedule run now nightly`, then after a few
  seconds `"$VH" hage schedule runs nightly` for the run id, and `"$VH" record sc-run-follow "$VH" hage schedule run <run-id> --follow`.
  A command schedule with `--command 'echo tidy-ran $HAGE_SCHEDULE_ID $HAGE_RUN_ID' --cwd "$HV_ROOT/work"` prints its output in the run.
- `sc-follow-stream`: `"$VH" hage schedule add --name streamer --every 1h --command 'for i in 1 2 3 4; do echo line$i; sleep 2; done' --cwd "$HV_ROOT/work"`,
  then `run now streamer` and `"$VH" record sc-follow-stream "$VH" hage schedule run <run-id> --follow` straight after it. The lines
  must come about 2 s apart (time each line as it arrives), then the card shows `succeeded`.
- `sc-run-refuse` and `sc-cancel`: a `--text slow` prompt schedule (`slowjob`): run it now
  (`started run <rid> of schedule slowjob`), run it again (exit 1,
  `schedule slowjob is not run now: a run of it is in progress`), then
  `"$VH" record sc-cancel "$VH" hage schedule cancel <run-id>`
  (`The turn stops and its open asks close. The session stays.`), and `runs slowjob` shows `<rid>  cancelled  runNow`.
- `sc-delete`: run `slowjob` now, then `"$VH" record sc-delete "$VH" hage schedule delete slowjob`; the text says the turn stops and the session stays.
- `sc-switch`: `"$VH" record sc-off "$VH" hage schedule off` (`Schedules are off: no new firing starts; a run in progress keeps going.`), then `run now` is refused with "the Schedules switch is off"; `on` turns it back on.
- `sc-doctor`: with `nightly` active, `"$VH" record sc-doctor "$VH" hage doctor --problems` shows the `scheduler` warning
  "Schedules fire while no hage command runs" (the daemon was started by hand). `"$VH" hage schedule pause nightly`
  then `doctor --problems` shows no scheduler row; `resume` brings the warning back. Start the instance with
  `"$VH" up --env XPC_SERVICE_NAME=com.example.verify` and the same row reads ok: the daemon reports a launchd label.
- `sc-run-done`: `AT=$(date -v+1M "+%Y-%m-%d %H:%M")`, then `"$VH" hage schedule add --name once --at "$AT" --prompt sched-target --text echo:fired-once`.
  Wait about 75 s; `"$VH" record sc-run-done-ls "$VH" hage schedule ls --done` lists `once`. Then
  `"$VH" record sc-run-done "$VH" hage schedule run now once`, `runs once` shows a `runNow` run, and the
  session's turn is in `hage watch sched-target --no-follow`.
- `sc-ask-cancel`: `"$VH" record sc-ask-cancel-none "$VH" hage schedule ask-cancel <session> c1` on a live agy session with no
  agent schedule exits 1: "no open agent schedule c1 in session …; open: none". An unknown session is refused
  earlier, with "no session matches '<handle>'" (exit 1), and `"$VH" rpc ext.scheduler.ask-cancel '{...}'` gives the same refusal. The cases that send
  a prompt are a claude session cron, an agy cron and an OpenCode automation (`opencode.md`). A claude cron needs `--agents real` (#767). For agy (#768),
  start an agy session in a folder outside `/tmp` (the evidence folder will do) and prompt it `own-cron`;
  `session.list {"ids":["<s>"],"schedules":true}` shows the row `active` and `cancellable: true`. Then
  `"$VH" record sc768-ask-cancel "$VH" hage schedule ask-cancel <s> <cid>/task-2` (or the inspector's
  **Ask to cancel**) prints `Asked the agent of <s> to cancel its schedule <cid>/task-2.`; the fake agy writes the `manage_task` kill, and the row reads `ended`, `endState`
  `cancelled`. After `"$VH" hage stop` and `"$VH" hage resume`, an ask for a cron of the old process is refused:
  "no open agent schedule". `own-cron held` writes a cron without `IsDaemon`: its row reads
  `cancellable: false`, and an ask to it exits 1 with "agy cannot cancel this schedule from hage".
- `sc-verbs`: `"$VH" record sc-ext-methods "$VH" hage ext scheduler` lists the verb methods;
  `"$VH" record sc-ext-refused "$VH" hage ext scheduler ls` is refused (exit 1) with "hage schedule".
- `sc-reload`: `"$VH" hage schedule add --name slowcmd --every 1h --command 'sleep 300' --cwd "$HV_ROOT/work"`,
  then `run now slowcmd` (note the run id), then `"$VH" record sc-reload-before "$VH" hage schedule run <run-id>`
  shows `running`. Then `"$VH" record sc-reload "$VH" hage extensions reload`, and `run <run-id>` shows
  `interrupted`, not `running`.
- `sc-edit-session`: with `nightly` (`--prompt sched-target`) and a second codex session `sched-other`,
  `"$VH" record sc-edit-session "$VH" hage schedule edit nightly --session sched-other`, then `show nightly`
  shows the action `prompt <sched-other id>`. `"$VH" record sc-edit-session-nobody "$VH" hage schedule edit nightly --session nobody`
  exits 1 ("no session"). A command schedule with `--session` exits 1 ("only a prompt or a message has --session").
- `sc-per-run-fail`: `"$VH" hage schedule add --name perfail --every 1h --new-session codex --cwd "$HV_ROOT/work" --text fail --end forget`,
  then `run now perfail`; the run reads `failed` and `"$VH" hage ls --all --temp` lists `perfail-1` stopped, resumable.
- `sc-kept-reuse`: `"$VH" hage schedule add --name keeper --every 1h --kept-session codex --cwd "$HV_ROOT/work" --text echo:kept-one --end forget`,
  then `run now keeper` twice (wait for each end); both runs name the same `sessionId`.
- `sc-kept-gone`: `"$VH" hage stop <kept session>`, then `"$VH" hage forget <kept session>`, then `run now keeper`. The run reads
  `failed` with "the kept session is gone"; `show keeper` names the problem, and `ls` still lists the schedule `active`.
  `"$VH" hage schedule new-kept keeper` then `run now keeper` starts a new kept session.
- `sc-end-retire`: `E` is the minute boundary in the minute after now + 60 s: first `E=$(( ($(date +%s)+119)/60*60 ))`,
  then `ENDS=$(date -r $E "+%Y-%m-%d %H:%M")`. The name `keeper` is taken after `sc-kept-reuse`, so use a new name (`ender`) in each
  command of this step. `"$VH" record sc-end-add "$VH" hage schedule add --name ender --every 1m --kept-session codex
  --cwd "$HV_ROOT/work" --text echo:kept-one --end forget --ends "$ENDS"`. Wait past the first fire (about 70 s). The run reads
  `succeeded`, `show ender` reads `done`, and `"$VH" hage ls --all --temp` has no session: `session.forgotten` lists the kept session.
- `sc-restart-settle`: `run now` a new-session schedule with `--text echo:ok --end forget` and wait for `succeeded`. Then check
  that `"$VH" rpc session.forgotten '{}'` does not list its session yet: the settle can run within 1 s of `succeeded`
  (measured 2026-12-19), and a kill after the settle does not show the restart path: say so in the evidence. Then `kill -KILL` the daemon's recorded pid (only after `lsof -t "$HV_ROOT/h/daemon.lock"`
  shows that pid), start the daemon again with `HV_EXEC=1 "$VH" hage daemon &`, record its pid as the last `DAEMON_PID=` in
  `instance.env`, and read `session.forgotten`: the tombstone's `forgottenAt` must come after the old pid's death. A TERM stop
  settles inside its own shutdown, so use KILL to show the restart path.

Read the state after each write with `"$VH" hage schedule ls --all` (a read-only view).

### Page

- Start the instance, make a target (`"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name sched-target`),
  add `nightly` (`--every 1h --prompt sched-target --text echo:hello`) and a command schedule.
- `sc-page-table`: `"$VH" shot sched-table "/?view=scheduler.schedules" 6000`, then read the PNG.
- `sc-page-inspect`: `page_steps.mjs` with a `click:` on the row; `shot:` the inspector.
- `sc-page-form`: `page_steps.mjs` with a click on New schedule; check the preview text.
- `sc-page-agenda-form`: set the look with `click:button[data-look=agenda]`, then `click:button|New schedule`.
  Click the `.sc-br|Once on` bracket and set its select with a `read:` that changes the value and fires
  `change`. The session bracket opens a `Pick a session…` button: click it, then the session's hit in the
  ⌘K Palette, which draws the pick (`click:.pal-hit|sched-target`). Fill the text bracket like the first one, then
  `click:button.act.fill|Add schedule`.
- `sc-page-cards-form`: `click:button[data-look=cards]`, `click:button|New schedule`, then `Next` once
  on the When step, then again: the Do step names no session and stays (`shot:`). Pick the session with
  `click:[data-f=target] button` (its text is `Pick a session…`), then `click:.pal-hit|sched-target`
  in the picker. Type the text in `[data-f=text] textarea`, then Next through Owner & limits
  (type the name in `[data-f=name] input`) to the Review; `click:button.act.fill|Add schedule`.
- `sc-page-steady`: with `nightly` in the table, `node "$S/scheduler_steady.mjs" "$PORT" "$HV_ROOT/chrome"`
  (`S` is the verify `scripts` folder; `PORT` is in `$HV_ROOT/instance.env`). It prints a JSON and exits 0 when
  nothing under the pointer was replaced with the same text or moved in 20 s, and every press clicked.
- `sc-page-agent-open`: start an agy session in a folder outside `/tmp` (the page reads `session.list` with
  temp folders hidden) and prompt it `own-cron`: the fake writes a `schedule` cron that the schedules reader
  reads (`*/1 * * * *`, prompt `PING`). `session.list {"schedules": true, "window": "all"}` then lists it. Run
  `node "$S/scheduler_agent_open.mjs" "$PORT" "$HV_ROOT/chrome" "$EVIDENCE/agent-open.png"`: it exits 0 when the panel shows the session.
- `sc-agent-resumed`: start an agy session and prompt it `own-cron` (the fake writes a `schedule` cron
  in agy 1.5.23's shape, stamped now). `"$VH" rpc session.list '{"ids":["<s>"],"schedules":true,"tempCwd":"show"}'`
  shows it `active`; `hage stop`, wait 1 s, `hage resume`, and the same read shows it `ended` with no next fire.
  A second `own-cron` after the resume gets a new task id (the fake goes on from the transcript's
  last step, as agy does) and reads `active` beside the `ended` one.
- `sc-page-edit-session`: `page_steps.mjs` with `click:td.sc-name|nightly`, `click:button|Edit`, then
  `click:[data-f=target] button` and `click:.pal-hit|sched-other` in the picker, then `click:button.act.fill|Save`.
  `show nightly` names the new session. On edit, the Table form's Session button has no `disabled` attribute.
- `sc-page-clock`: on a fresh instance, `"$VH" hage schedule add --name clocky --every 1h --new-session codex --cwd "$EVIDENCE" --text echo:tick --end leave`, `"$VH" hage schedule run now clocky`, and a hand-made session `plain-ctl`. `page_steps.mjs` with `read:` of `[...document.querySelectorAll('.xmark[data-mark=clock]')].map(m=>m.closest('.xcorner')?.dataset.corner)`: one `top-left`, on `clocky-1` only. On a crowded fleet the press on the mark can hit the header; hover it on a fresh instance to read the card.
- `sc-page-tab-read`: with `nightly` (`--prompt sched-target`) and a second session `sched-empty` that no schedule names,
  open each session's panel on its Schedules tab and `shot:` it. `sched-target` lists `nightly` and reads
  `0 owned · 1 target it · 0 agent`; `sched-empty` reads `No schedule owns or targets this session.` `Reading schedules…`
  shows only before the first read. To see it and the error state, install a script before the page loads
  (`Page.addScriptToEvaluateOnNewDocument`) that wraps `WebSocket.prototype.send` and `fetch` to `/api/rpc`: hold each
  `ext.scheduler.overview` call to shot `Reading schedules…`, then send it renamed (for example
  `ext.scheduler.overview-unreadable`) so hage web replies with a real error. A stopped daemon shows the page's own
  stopped banner, not the tab error.

## Gotchas

- OpenCode automation rows (name, every or at, command, the paused chip) and `ask-cancel` on an
  OpenCode session are verified in `opencode.md` (`opencode_schedules.sh`, #1111).
- An agent session may run the same verbs, at the levels in `app/src/hage/extensions/scheduler/extension.json`.
  This feature drives the human's shell only; the agent rules are tested in `app/tests/test_agent_access.py`.
- The time of a fire is the machine's zone (`Asia/Taipei` on the verify machine); a `show` or `ls` next fire is in it.
- `run <run-id> --follow` streams until the run ends, with no time limit; Ctrl-C stops the watch, not the run. `--json` prints nothing until the run ends.
- The `XPC_SERVICE_NAME` of `up --env` only stands in for a LaunchAgent label. No LaunchAgent is installed, and the
  late-fire warning needs a timer that does not run; the unit tests in `app/tests/test_scheduler_doctor.py` cover that case.
- Dark mode: set the web setting `theme` to `dark` (its Settings row, kept by the bridge in
  `web/settings.py`), then `nav:` the page again.
  The look is kept in `hage.schedules.look`. Three Layouts: not yet automated.
