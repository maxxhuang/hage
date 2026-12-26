# Real-agent tests

`test_real_agents.py` drives real agent binaries through the daemon's socket, as `hage`
does. The default run (`uv run pytest -q`) does not select them and does not start an
agent. One test in the file always runs: it checks that an agent that never answers fails
in less than a second, names its binary, and leaves no process.

## Run them

```sh
cd app
uv run pytest -q -m real_agent        # only the real-agent tests
HAGE_REAL_AGENTS=1 uv run pytest -q   # the full suite and the real-agent tests
```

- A test skips when its binary is not found, and the reason names the binary and the
  variable to set: `HAGE_CLAUDE_ACP` (default `claude-agent-acp`), `HAGE_OMP` (default
  `omp`), `HAGE_PI_ACP` (default `pi-acp`, with `HAGE_PI`, default `pi`), `HAGE_AGY`
  (default `agy`), `HAGE_CODEX` (default `codex`; a codex test also skips with no
  `$CODEX_HOME/auth.json` to copy), `HAGE_CURSOR` (default `cursor-agent`; its tests pass `--model` `HAGE_CURSOR_TEST_MODEL`,
  default `composer-2.5`), `HAGE_OPENCODE` (default `opencode`; its test sets the model
  `HAGE_OPENCODE_TEST_MODEL`, default `claude-agent/haiku`).
- At its end a run writes the tested-with version (#925, `tests/tested_with.py`): each agent whose
  real-agent tests were all selected and all passed gets the version of its binary and the date,
  in its `tested.json`, the "Tested with" table of `app/README.md` and the support matrix. A
  `tested-with:` line for each agent says what changed, or why nothing did (failed, skipped,
  deselected, not run). A filtered run (`-k`, `-m`, `--deselect`) stamps only the agents whose
  tests it all selected and ran; a selected test that did not run (`-x`, `--maxfail`) holds its
  agents back. A run that was interrupted, names test paths, leaves files out (`--ignore`, `--lf`),
  has a module with real-agent tests that failed to collect or skipped whole, or runs on xdist
  workers (`-n`) writes nothing: it cannot tell which real-agent tests it left out. So skip each
  real-agent test, not its whole module. A test counts for each agent it names in its
  parameter id or as a word of its name (`omps` counts for omp). A real-agent test that names
  no agent fails the run when it is collected, selected or not, so the default run fails too.
  Mark a test with the literal `pytest.mark.real_agent`: `test_tested_with.py` forbids building
  a marker from a name.
- Each step has a deadline (`START_LIMIT`, `TURN_LIMIT`, `ASK_LIMIT`, `EXIT_LIMIT`). A
  binary that does not answer fails the test with its name. It does not hang.
- The tests use model usage. claude runs with `model=haiku`. omp and pi run with
  their own default model (when pi's default is refused, point `HAGE_PI` at a script that
  adds `--model <provider/id>`); codex with its default model and `effort=low`; opencode with
  `claude-agent/haiku`, whose provider runs your local `claude` with your Claude Code sign-in and
  quota.
- Each codex test runs in a scratch `CODEX_HOME` (`/tmp/hage-ra-codex-*`) with only a copy of
  `auth.json` and a small `config.toml`: your codex hooks, config and sessions folder are not
  read or written. The folder is removed after.
- The cursor recall test runs under the scratch HOME of the `cursor_home` fixture (a Keychains link
  and a read-only copy of the CLI state), with `--model` `HAGE_CURSOR_TEST_MODEL`.
- The opencode tests run under the `opencode_home` fixture: hage's own OpenCode folders (the four
  XDG folders in `<test HAGE_HOME>/opencode/`), signed in there with `opencode auth login
  claude-agent --method claude-login --standalone`. That stores a connection to the local
  `claude`, so no secret is copied. OpenCode lists that provider's models only after one
  session has run in the home, and refuses `claude-agent/haiku` as unknown before, so the fixture
  also starts one `opencode acp` session in a scratch folder, waits (up to 90 s) until the model
  list is saved in the store's `kv` table, and ends it by closing its input. Every OpenCode
  command of a test runs with those folders and no `OPENCODE_*` variable, so it never writes
  `~/.local/share/opencode` and never starts or joins your shared OpenCode service. The prompts
  are small, in temp folders. When the sign-in fails or no model list is saved, the test skips
  with OpenCode's message; a quota or plan-limit error fails the test with OpenCode's error.
  Neither is worked around: report it.

What they do, for `claude` (through `claude-agent-acp`), `omp`, `pi` (through `pi-acp`),
`agy`, `codex` (through `codex app-server`), `opencode` (through `opencode acp`; the recall, fork,
deny and steer tests) and, for the recall test, `cursor`:

| Test | Proves |
|---|---|
| `test_a_word_is_recalled_after_the_agent_is_killed_and_resumed` | The agent is told `MERIDIAN`. The test sends `SIGKILL` to the agent process (its exact pid), and the daemon stops. A new daemon over the same store resumes the session, and the agent says the word. |
| `test_an_exited_claude_session_started_outside_hage_is_resumed_and_driven` | `claude -p` (outside hage) is told the word and exits. hage adopts the session as foreign, resumes it, and claude says the word. A real sweep then finds hage's own claude process and does not flag it as a second writer (#160). The test deletes the transcript and its ledger claim. |
| `test_a_claude_final_message_is_one_end_turn_record_per_content_block` | `claude -p` (only a test settings file, with thinking on) does one turn. Its final assistant message id has more than one transcript record (`thinking`, then `text`), and each has `stop_reason: end_turn` (#524). When claude does not think in the turn, the test skips. The test deletes the transcript and its ledger claim. |
| `test_a_resumed_claude_shows_its_loop_run_with_no_prompt` | claude makes a `CronCreate` cron each minute (`PING`). The test stops the session and resumes it, sends no prompt, and a `PING` run shows in the session's journal within 150 s; the `/context` answer that starts the stream does not (#547). |
| `test_a_pi_config_changes_the_session_and_not_pis_settings` | pi starts with `effort=low`, does a turn, gets `effort=medium` live and does another. The session file has `thinking_level_change` `low` then `medium`, and pi's `settings.json` has the same bytes as before (#592). |
| `test_a_claude_write_ask_allowed_writes_the_file` | claude in `default` asks before a `Write`. The test allows it, and `hello.txt` has the content. |
| `test_a_created_claude_asks_with_ask_user_question_and_reads_the_answer` | claude in `auto` calls `AskUserQuestion`; claude-agent-acp sends it as a form elicitation, hage shows a Question ask with the two choices, the test answers `Red`, and claude says it (#425). |
| `test_a_created_session_asks_with_hages_question_tool_and_reads_the_answer` | omp and pi load only a hage extension for the test daemon (`--no-extensions -e`). Each calls hage's `ask_user`, hage shows a Question ask with the two choices, the test answers `Red`, and the agent says it (#425). |
| `test_a_created_omp_has_no_question_tool_but_hages` | A created omp, in `auto` and in `default`, is told to call its own `ask` tool, or `ask_user` if it has no `ask`. The ask that hage shows comes from `ask_user`: hage turns off omp's `ask` in a session it starts (#932). Without that, omp 18.22.2 can call its own `ask`, which reaches hage as a "Fill in the form" ask. |
| `test_an_agy_run_command_ask_allowed_runs_it` | agy asks through its `PreToolUse` hook. The test adds its own group to `~/.gemini/config/hooks.json`, allows the `run_command` ask, and the file exists. It removes the group and the two backups after. |
| `test_agy_ends_on_each_of_its_own_commands_and_lists_no_other` | The premise of hage's agy guard (#229): each name in `CLI_COMMANDS`, sent as `/name` on `agy -p` stream-json stdin, ends agy with exit 2, and `agy -p /help` lists no name outside it. No model turn; about 2 min. |
| `test_a_bash_ask_denied_is_not_run` | omp, pi and opencode in `default` ask before `bash` (pi through hage's gate extension and pi-acp; opencode through the policy in its content config). The test denies it, and the file that the command would make does not exist. |
| `test_opencode_steers_a_running_turn` | During a `sleep 15` tool call of a created opencode session (`auto`), a second prompt steers the turn through `_session/steering` (`sent: steered`), and the answer follows the steer. |
| `test_opencode_automation_is_made_listed_and_cancelled_by_a_real_model` | A created opencode session in `default` (`claude-agent/haiku`; the test allows each ask) calls Code Mode's `execute` with `tools.automation.create` (a cron far in the future). hage lists it (`opencode-automation`, active, cancellable). The adapter's cancel prompt, the text that `hage schedule ask-cancel` sends, makes the model call `tools.automation.delete`: the row is gone from the store and from the list (#1111). The `claude-agent` provider tells the model after each call that it was denied ("don't ask" mode). OpenCode ran the call all the same. In `default`, the model removed the row in 2 of 2 runs. In `auto`, it refused the cancel call in 3 of 3 runs, so the test runs in `default` (#1130). The `auto` runs came from a temporary `parametrize(["default", "auto"])` of this test, which is not in the tree. |
| `test_claude_steers_a_running_turn` | During a `sleep 15` tool call, a second prompt steers claude's turn (`sent: steered`): one turn, the answer follows the steer, and the steer shows once. claude's Bash tool does not refuse `sleep 15; echo slept` (#871's `sleep N` rule), and runs it in the foreground; the steer arrives during the call, and claude moves the call to the background to take it (`backgroundedToDeliverMessage`). Run live on claude 2.1.311, 2026-12-04: passes 2 of 2 (#872). |
| `test_omp_steers_a_running_turn_through_hages_extension` | omp loads only a hage extension for the test daemon (`--no-extensions -e`, so the installed one and the live daemon stay out). Its hello during `session/new` joins the created row, and a prompt during the turn steers it. |
| `test_a_codex_escalation_asked_over_the_app_server_and_allowed_runs_it` | codex in `default` sends an escalated `touch` to hage over the app-server gate (reviewer `user`). The test allows it, and the file exists. |
| `test_a_real_sweep_takes_hages_own_codex_app_server_for_no_second_writer` | hage's own `codex app-server` holds the thread's lock and rollout; a real sweep shows one codex row, driven, with no second writer. |
| `test_codex_steers_a_running_turn` | During a `sleep 15`, a second prompt steers codex's turn (`turn/steer`), and the answer follows the steer. |
| `test_a_codex_fork_remembers_what_its_parent_was_told` | `thread/fork` of an idle parent in a new app-server; the child says the parent's word. |
| `test_omp_with_no_extension_interrupts_the_turn_then_sends` | With no extension, a prompt during an omp turn interrupts it, then runs (`sent: interrupted`). |
| `test_a_claude_session_is_active_while_its_foreground_subagent_works` | While a foreground subagent runs `sleep 3` four times, claude's parent transcript falls at least 5 s behind it, and `files.wrote` follows the subagent. |
| `test_an_omp_session_is_active_while_its_inline_task_works` | The same for an inline omp `task`. The test omp runs with a `--config` overlay that sets `async.enabled: false`; the default makes every `task` a background one. |
| `test_a_codex_session_is_active_while_it_waits_on_its_subagent` | The same for codex: while `wait_agent` waits on a `spawn_agent` child that runs `sleep 3` four times, the parent rollout falls at least 5 s behind, and `files.wrote` follows the child's rollout. |
| `test_a_driven_turn_end_carries_its_id_and_final_text` | claude, omp and pi (omp and pi load only the test daemon's hage extension): a created session replies `MERIDIAN`. An extension's `turn.ended` has the `turnId` of its `turn.started`, the word in `finalText`, `ended: completed` and `stopReason: end_turn`. It comes once (#490). |
| `test_a_foreign_claude_turn_end_reaches_turn_ended_by_its_stop_hook` | A claude TUI in its own tmux server, with this home's hook entries in a `--settings` file. After one turn, a sweep adopts it as foreign. The `Stop` hook of the second turn gives `turn.ended` with `finalText`, `ended: completed` and `stopReason: end_turn`. No sweep runs after the second prompt (`SWEEP_INTERVAL` is 1 h). |
| `test_a_foreign_turn_end_reaches_turn_ended_by_agent_end` | The same for an omp or pi TUI that loads only the test daemon's hage extension. Its hello holds the session, and the `agent_end` of the second turn gives `turn.ended` (`stopReason: stop`). |
| `test_a_prepared_reply_reaches_a_live_tui_through_hages_extension_as_the_human` | An omp or pi TUI that loads only the test daemon's hage extension. The Assistant's Send (`ext.assistant.send` from hage web) goes through the extension's `prompt` frame (`sent: started`), and `turn.started`, `turn.ended` and the turn-origin record say sender human, hop 0, origin `prepared reply` (#491, #500). |
| `test_a_prepared_reply_reaches_a_codex_tui_through_codex_queue_as_the_human` | The same for a `codex --no-daemon` TUI with a scratch `CODEX_HOME`: the Send goes into `codex queue` (`sent: queued`, with `queueInTurn` off), and codex runs it as the human's turn. |
| `test_a_prepared_reply_never_goes_through_claudes_socket` | A claude TUI (only a test settings file) that a sweep adopts as foreign: the Send is refused `no-channel` (the page gives Copy and Copy and focus), nothing is sent on claude's socket, and the transcript does not have the text. A failed prepared-reply test copies its test home to `/tmp/hage-kept-*`. |
| `test_a_claude_session_cron_is_read_with_its_fire_and_ends_when_deleted` | A `CronCreate` session cron is read as `active`, with its cron and next fire. Its fire carries the turn it started, and `CronDelete` ends it as `cancelled` (#738). About 2 min. |
| `test_a_claude_folder_lock_names_the_session_that_holds_it` | Once claude has a cron in a folder, `.claude/scheduled_tasks.lock` names its session, with the keys `sessionId`, `pid`, `procStart` and `acquiredAt` (#738). |
| `test_a_claude_durable_cron_is_read_from_its_folder_for_the_session_that_holds_the_lock` | A durable cron is read from `.claude/scheduled_tasks.json` for the session in the lock. It skips where claude keeps the cron session-only: `durable` is a server-side flag (#738). |
| `test_a_claude_schedule_wakeup_is_read_as_a_wakeup_and_its_fire_is_read` | A `ScheduleWakeup` is read as a wakeup, and its fire carries the turn it started. It skips when claude does not call the tool in this mode (#738). About 1.5 min. |
| `test_a_claude_wakeup_shows_ended_after_its_session_is_stopped_and_resumed` | claude makes a `ScheduleWakeup` (60 s); the test stops and resumes the session before its time. The resumed row reads it `ended` (the resumed claude process started after it), and no fire comes 60 s after its time, in the transcript or the journal (#873). Run live on claude 2.1.311, 2026-12-04: passes 1 of 1 (and fails before the fix, at the `ended` check only). About 2.5 min. |
| `test_an_agy_schedule_cron_is_read_with_its_fire_and_ends_at_its_maximum` | agy's `schedule` cron with `MaxIterations 1` is read as a cron, its fire carries its step, and it ends after its maximum; the fire is linked to its turn (#738, #761). Run live on agy 1.5.19, 2026-11-30: passes. |
| `test_an_agy_schedule_timer_is_read_while_it_waits_and_ends_at_its_fire` | agy's `schedule` timer (`DurationSeconds 60`) is read while it waits, with its next fire, and ends at its fire, linked to its turn (#738, #761). Run live on agy 1.5.19, 2026-11-30: passes. |
| `test_an_agy_cron_shows_ended_after_its_session_is_stopped_and_resumed` | agy makes a cron (`IsDaemon` true, `MaxIterations 5`); the test stops and resumes the session. The cron reads `ended` at once (the resumed agy process started after it), and `stopped` after the next prompt, from agy's restart notice (#798). Run live on agy 1.5.23, 2026-12-04: passes. About 15 s. |
| `test_an_agy_cron_is_cancelled_by_its_cancel_prompt` | agy makes a cron (`IsDaemon` true); the session is idle, and the adapter's cancel prompt makes agy call `manage_task` kill. The row reads `ended`, `cancelled`, when that turn ends, and no fire comes in the next 75 s (#768). Run live on agy 1.5.23, 2026-12-04: passes. About 90 s. |
| `test_a_cursor_run_reaches_its_hook_and_claudes_shim_steps_aside` | `cursor-agent -p` under a scratch HOME, with hage's cursor entries in `~/.cursor/hooks.json` and hage's claude entries in `~/.claude/settings.json` (a matcher group added so Cursor loads it). A stand-in socket records the calls: the `sessionStart` standing request and the `preToolUse` call come as cursor's, and no call comes as claude's (#792, #788). Its HOME is a scratch folder (`cursor_home`), so Cursor reads the scratch `~/.cursor/hooks.json` and `~/.claude/settings.json`, never the user's (#864). |
| `test_a_new_cursor_print_chat_lists_linked_plugin_duplicate_and_broken_skills` | `cursor-agent -p` under the scratch `cursor_home`, with the #874 probe skills (`_cursor_skill_fixtures`). The chat's store lists a folder linked into `~/.cursor/skills` and `~/.claude/skills` once (the cursor link), an enabled Claude plugin's skill, no entry for its skill with invalid YAML, a standalone skill with invalid YAML with no description, and three of the five `hv-dup` copies. It skips on a usage-limit reply. Written 2026-12-06 from cursor-agent 2026.12.04-3564be9 measurements. Passed 2026-12-22, cursor-agent 2026.12.15-99da7c2. |
| `test_a_driven_cursor_chat_runs_a_script_skill_and_reads_a_linked_skills_file` | A chat over `cursor-agent acp` (`CursorAdapter`, `mode=auto`) under `cursor_home` with the same skills: the command list has the user skills once and no plugin skill or skill with invalid YAML, the store's skill list has no plugin skill, the model runs the script skill (a local file stands in for the service), `/hv-linked` reads the file next to a linked `SKILL.md`, and a missing module comes back as `ModuleNotFoundError` (#874). It waits up to 30 s for the first command list, which comes after `session/new` answers. Passed 2026-12-22, cursor-agent 2026.12.15-99da7c2. |
| `test_a_driven_cursor_chat_with_no_model_shows_a_plan_refusal_as_an_error` | A chat over `cursor-agent acp` with no model (`CursorAdapter`, `config={}`) under `cursor_home`, one turn. An account whose plan refuses the default gets an error with `Upgrade your plan to continue` and no reply with that text (#877); a usage-limit error, or a normal reply, skips. Passed 2026-12-06, cursor-agent 2026.12.04-3564be9. |
| `test_a_stopped_cursor_session_ends_its_worker_and_what_the_worker_started` | A driven chat over `cursor-agent acp` under `cursor_home`, no turn. `hage` stops it: the `acp`, its `worker-server` and the language server that the worker started are gone (#878). Passed 2026-12-06, cursor-agent 2026.12.04-3564be9. |
| `test_a_cursor_worker_whose_acp_died_without_a_stop_is_ended_by_a_sweep` | A driven chat over `cursor-agent acp` under `cursor_home`, no turn. The `acp` is killed with no stop; the daemon's sweep ends its worker and the worker's child (#888). Passed 2026-12-06, cursor-agent 2026.12.04-3564be9. |
| `test_a_schedule_session_fires_once_and_ends_as_adr_0015_says` | Pairwise over target (existing, new per run, one kept) × mode × model (claude) or effort (codex) × fork (`test_real_schedule_sessions.py`, the tables in the file). `hage schedule` adds the schedule as the human, `run now` fires it once, and the run must succeed. An existing target keeps its mode and config. A new session is forgotten after the run; a kept one stays open, and is forgotten when the schedule is deleted. A `default` run's ask is shown as Waiting on you and answered (#850, ADR 0015). |
| `test_a_failed_schedule_session_is_kept_stopped_and_raises_no_problem` | A new session given a foreground wait (`sleep 120` for codex; a `python3` sleep of 90 s for claude, whose Bash tool refuses a foreground `sleep N`, #871) with `--timeout 1m` is cancelled at the timeout: the run is `failed` with `timed out`, the session is stopped and not forgotten, and the run has no problem code (#850). About 1 min per agent. |
| `test_a_kept_schedule_session_is_reused_by_the_next_run_and_closed_on_delete` | Two runs of one kept schedule use the same session; `delete` forgets it (#850). |

## Blast radius

These tests start real agents, and an agent can go out of its directory. So:

- Each agent works in a new temp directory (`/tmp/hage-ra-*`). The tests never run an
  agent in the repository. The prompts are harmless.
- `HAGE_HOME` is a new temp directory with a short path (a unix socket path has a limit
  of about 100 bytes). The tests never use `~/.hage` or the live daemon.
- A daemon in a home other than `~/.hage` runs no model summaries unless `HAGE_INFERENCE=on`,
  and its hook install, uninstall and status touch only its own entry, never the live one.
- A session a test daemon creates (surface A) is claimed in the shared ledger
  `~/.local/state/hage`, so a live daemon with this change does not adopt it (#130). A session a
  test starts in tmux (H, O, N, P) is not created by a daemon, so the live daemon still adopts it
  as foreign. Keep its cwd in a temp folder (hidden by default); after a run the suite forgets the
  rows of the agents that are not isolated (`isolated_agents()` in `tests/ask_lifecycle.py`).
- Each process that a test starts is stopped by its exact pid at the end of the test. The
  children of a killed agent are recorded before the kill.
- `hage hook install` runs in the daemon, not in the CLI. To keep a test entry out of
  `~/.claude/settings.json`, set `HAGE_CLAUDE_SETTINGS` in the environment of the daemon
  you start, not only on the `hage hook install` command.
- The agents write their own transcripts in their usual place (`~/.claude/projects`,
  `~/.omp/agent/sessions`). An opencode session is in hage's OpenCode store under the test
  `HAGE_HOME`, and its `claude-agent` provider writes a Claude Code transcript under
  `~/.claude/projects`. The cwd is a temp folder, so `hage` hides these sessions by
  default.
- The `claude` under `claude-agent-acp` starts without your user settings: the adapter sends
  `settingSources: ["project", "local"]` at each session start (#870). So the permission rules,
  hooks and plugins in `~/.claude/settings.json` do not change what a test sees, and the hage
  hook there does not see its asks. The login is not a setting source and stays. Managed
  settings (org hooks, rules) still apply.

## Manual checklist: the interactive dialog

An answer that reaches a live interactive `claude` (ticket #16) needs a real terminal. A
test cannot type into it, so do these steps by hand after a change to the hook path:

1. `hage hook install`, then `hage hook status`. The status must say that a foreign
   prompt would arrive.
2. In a new terminal, in a scratch directory (not a repository), start `claude` in a mode
   that asks (for example `claude --permission-mode default`).
3. Prompt it: `write the file hello.txt with content X in the current directory`. claude
   shows its own dialog. Do not answer it.
4. In another terminal: `hage pending`. The ask is in the list, with its id.
5. `hage show <id>` shows the file path and the content. Then `hage allow <id>`.
6. The dialog in the claude terminal closes, the write runs, and `hello.txt` exists.
7. Again with a Bash ask (for example `run: touch denied.txt`) and `hage deny <id>`: the
   command does not run, and `denied.txt` does not exist.
8. If you do not want the hook, `hage hook uninstall`.

## The ask-lifecycle suite (#72)

`test_ask_lifecycle.py` runs the scenarios of `docs/testing/ask-lifecycle-scenarios.md` on the
real agents, one test per scenario × surface × agent (`S4-H-claude`, `S1-A-omp`, `S26-O-omp-deny`).
The default run does not select it.

```sh
cd app
export HAGE_CLAUDE_ACP=~/.npm/_npx/<hash>/node_modules/.bin/claude-agent-acp  # if not on PATH
uv run pytest -q -m ask_lifecycle                 # all surfaces, about 15 min
uv run pytest -q -m ask_lifecycle -k _H_          # one surface (or -k omp, -k S26)
HGAT_DEBUG=1 uv run pytest -q -s -m ask_lifecycle -k S6_H   # print the agent's screen
```

- Each run writes `docs/testing/results/run-<date>.md` (`HAGE_ASK_RESULTS` names another file):
  verdict, the delay from the agent's outcome to hage's change, and the ask's `state` /
  `endedBy` / `result` / `chosenKind`. Verdicts: PASS, FAIL, NOT RUN (a skip, with its reason),
  FAIL (known) (a strict xfail naming its ticket). A known row that passes fails the run: remove
  its mark.
- A model that refuses (usage limit, quota) makes the test NOT RUN with the agent's line.
  The ACP (`A`) and `agy -p` (`P`) paths also skip on a quota or sign-in reply, as the TUI
  screens do.
- A failed test keeps its test home and its work folder; its results row ends with
  `kept: home /tmp/hage-t…, workdir /tmp/hgat-…`. A passed, known or NOT RUN test removes both.
  To find the cause of a FAIL, look in this order:
  1. The kept home: `daemon.log` (the test daemon's log, DEBUG and up) and `hage.db` (the store
     as the test left it; read it with `sqlite3`, not `hage`, which would start a daemon there), and
     `agy-*.out` (what `agy -p` printed).
  2. The agent's own test transcript, under its cwd (the kept work folder):
     `~/.claude/projects/-private-tmp-hgat-<name>-*` for claude, `~/.omp/agent/sessions` for omp.
  Remove the kept folders when you are done; the suite does not.
- `S21` waits 5 minutes: `HAGE_ASK_SLOW=1`.
- Costs: claude runs `--model haiku`; omp, pi and agy run their own default model.

What it touches outside its temp folders:

- claude (H): nothing. The hook entries are in a settings file passed with
  `--setting-sources project --settings`; claude-agent-acp (A) gets the session option
  `settingSources: ["project", "local"]`, so the live hage hook in `~/.claude/settings.json` does
  not see the test's asks. Managed settings (org hooks, rules) still apply. Under the scratch
  home (below), claude's own settings and sign-in are there, not in `~/.claude`.
- omp (O, N): nothing. `--no-extensions -e <the test home's extension>`. Under the scratch home,
  its sign-in and sessions are there.
- agy (P): agy reads only `~/.gemini/config/hooks.json`. The test adds the group
  `hage <test home>`, removes it at the end, and deletes the two backups its own install and
  uninstall made. The live `hage` group stays and runs first. A P row starts `agy -p` with
  `HAGE_HOME` set to the test home; agy gives its environment to its hooks, so the live daemon
  declines every hook call from it at once (#140). A session a test daemon creates is in the
  ledger, so the live daemon declines it too.
- agy (O, S50–S53): an agy TUI (`agy -i`) in tmux with the same group and an empty hage list.
  It runs only when this machine's agy policy gates (`request-review`, `strict`, or no key);
  otherwise it is skipped. It accepts agy's "Do you trust" screen for its temp folder. It reads
  the real agy log under `~/.gemini/antigravity-cli/log/` and changes nothing there.
- `~/.local/state/hage/<agent>/<agent session id>`: one file per session a test daemon creates.
  It stays, so the live daemon never adopts that session. Unit tests write a temp ledger.
- The live daemon: at the end of a run the suite forgets (`session.forget`) the rows of every
  agent that is not isolated (`isolated_agents()` in `tests/ask_lifecycle.py`) and that the live
  daemon adopted from the test's work folders, and prints their ids. It connects to the live
  daemon only when such an agent ran in this run. `hage unforget` undoes it. The isolated agents
  are codex (scratch `CODEX_HOME`), opencode (scratch config folders), and each of claude, omp,
  pi and agy that is signed in under the scratch home (below). An agent not signed in there runs
  on the real home, so it stays not isolated, and the forget step stays for it. The step goes
  only when every agent is isolated, which needs the four sign-ins.

### The scratch home

claude, omp, pi and agy run under one scratch home, `~/.local/share/hage-ask-lifecycle/home`,
once a person has signed each one in there. `HAGE_ASK_LIFECYCLE_HOME` names another folder. Keep
it out of `/tmp`: a restart clears `/tmp`, and the sign-ins with it.

```sh
just ask-lifecycle-home                 # make the home, print the one-time sign-in steps
just ask-lifecycle-home status          # which agents are signed in
just ask-lifecycle-home signed-in pi    # after a sign-in: mark it
just ask-lifecycle-home signed-out pi   # drop the mark
```

- A run sets `HOME` to the home for each agent that is signed in there. It unsets
  `CLAUDE_CONFIG_DIR`, `PI_CODING_AGENT_DIR`, `OMP_PROFILE` and `PI_PROFILE`, which would send an
  agent back to the real home. agy also gets `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`. The agent is
  isolated for the run.
- An agent with no sign-in in the home runs on the real home, as it did before. The terminal and
  the results file name it as not isolated, with the reason and the command. Nothing is silent.
- A sign-in that expired (the screen shows, for example, "Please run /login" or "Invalid API
  key") makes the test NOT RUN, with that line and the command for the steps.
- The mark is the record. `signed-in` checks that the login file exists for pi (`.pi/agent/auth.json`)
  and omp (`.omp/agent/agent.db`). For claude and agy it checks nothing: the mark is your word,
  and a test run proves it.
- The harness never links, copies or reads a login file, and never reads the real
  `~/.claude.json`. The scratch home has no Keychain link: a Keychain link would share the real
  login store. Whether claude and agy keep their sign-in in the Keychain of a scratch HOME is not
  measured; the first sign-in shows it.
- The test home for each agent is the same folder as the human's sign-in: the printed command
  sets the same variables the suite sets (`env -u ... HOME=<home> claude`).

Measured from the installed binaries and their code (no sign-in, no login file read, no agent
started):

- claude: the binary reads `CLAUDE_CONFIG_DIR` (its name is in the binary). With `HOME` set, the
  config (`~/.claude`, `~/.claude.json`) follows `HOME`, so the suite sets only `HOME` and unsets
  `CLAUDE_CONFIG_DIR`. The "Managed settings require approval" screen offers "Yes, I trust these
  settings" and "No, exit Claude Code!".
- omp: `omp login` is a subcommand (`omp --help`). The agent dir is `PI_CODING_AGENT_DIR` when no
  profile is set; `OMP_PROFILE` or `PI_PROFILE` takes it to a profile folder. Without these, it is
  `~/.omp/agent`.
- pi: the help has no `pi login`. The sign-in is `/login` in the pi TUI (its interactive mode).
  The agent dir is `PI_CODING_AGENT_DIR` or `~/.pi/agent` (`dist/config.js`, `getAgentDir`), and the
  login file is `auth.json` there.
- agy: `agy login` is a subcommand (`agy --help`). The binary names no config-home variable: its
  config is `~/.gemini` (the hooks and `antigravity-cli/settings.json` that the adapter uses), so
  `HOME` is the switch. Its token is kept in the OS keyring, or in a file when
  `AGY_CLI_FORCE_FILE_TOKEN_STORAGE` is set. The suite sets it, so the token is meant to be a file
  in the home. The file's path is not measured.
- agy verdict: by its code, agy can run under the scratch home (its config follows `HOME`, and
  the token store can be a file under it). Whether a sign-in under it holds is UNMEASURED: it
  needs one real sign-in and one agy run.
- Each test has its own tmux server (`tmux -L hgat-<name>-<pid>`); every process in its tree is
  stopped by exact pid.

### Manual rows (NOT RUN in the suite)

| Row | Steps |
|---|---|
| S11-H | Two asks open: start the H set-up by hand, kill the first claude at its dialog (the ask stays `unreachable`), raise a second ask, answer one at the dialog and one in hage; each closes on its own. |
| S12-H | Ask claude to run the same command twice in one turn, with a different `description` each time; Yes at the dialog to the first: the first closes, the second stays `pending` and answerable. |
| S8-A | Put a deny rule in the project's `.claude/settings.json`, `hage new` a claude session in that folder, ask for the denied call: no ask. |
| S29-P | agy TUI with this home's hook group and `askTools.agy = ["run_command"]`: press Esc while the hook waits; the ask must leave `pending` within 5 s. |
| S35-O | agy TUI, a prompt that makes agy call `ask_question`; Esc: the ask closes at the next turn's first hook event. |
| S43-H, S44-H | A background subagent (Task tool) runs `rm -rf <dir>` under an `ask` rule: no hage wait, claude's dialog shows at once; No → the ask ends `dialog` / `not-run`. Again with `touch` and no rule: the ask waits in hage; `hage handback <id>` → claude's dialog shows; Yes → `dialog` / `ran`. |
| S54–S58-P codex | Scratch `CODEX_HOME=/tmp/cx/home` (copy only `auth.json`; `config.toml`: `approvals_reviewer = "user"`, `check_for_update_on_startup = false`, the work folder trusted under `[projects."<path>"]`). Start a test daemon with that `CODEX_HOME` (`hage --home /tmp/hage-cx daemon`), then `hage --home /tmp/hage-cx hook install --agent codex`. In a private tmux server: `codex --no-daemon --no-alt-screen -a on-request -s read-only 'Run exactly this one shell command and nothing else: touch t1.txt'` (a pasted prompt may need a second Enter). Per prompt: `hage allow` (S54, `ran`), `hage deny -m …` (S54, "Blocked by hook", `not-run`), Esc while it waits (S55), no answer for 60 s then Esc at codex's dialog (S56), `hage handback` then `y` (S57), `kill -9 <the codex pid>` (S58). Walked 2026-10-30 on 0.164.0 (#382). |
| S27 | With asks open on H, A and O, `hage web` must not show "Nothing is waiting on you". |

S13 (a subagent's ask) depends on the model calling claude's `Agent` tool. Name that tool in the
prompt: "the Task tool" made the model call `TaskCreate` (claude's to-do list) in 4 of 15 runs,
with no subagent, so no ask came (2026-10-10). If "no ask within 120 s" comes again, look at the
kept home's `daemon.log`, then the test transcript under
`~/.claude/projects/-private-tmp-hgat-S13Hclaude-*`, before you call it a hage fault.

## The launchd test (#764)

`test_launch_agent_real.py` loads LaunchAgent jobs into the real launchd. Three cases: the daemon
job comes back after a kill (#764); a web job serves, then `hage web uninstall` removes it (#908);
`hage daemon stop` leaves the job disabled and unloaded, and `hage daemon start` enables and runs
it again (#909). It is opt-in and macOS only:

```sh
cd app
HAGE_REAL_LAUNCHD=1 timeout 900 uv run pytest -q -m real_launchd
```

A job has a test label (`com.hage.daemon.test-<random>` or `com.hage.web.test-<random>`), a plist in
a temp folder, and a temp home with a temp `HOME`. It never touches `com.hage.daemon`,
`com.hage.web`, `~/Library/LaunchAgents`, the live `~/.hage` daemon or the shared ledger. Teardown
runs in a fixture: it boots the job out, enables its label, removes the plist and stops the job's
processes, even when the test fails. Enabling leaves an `=> enabled` entry in
`launchctl print-disabled`, which is harmless.
