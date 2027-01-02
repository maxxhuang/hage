# cursor

hage reads the chats of `cursor-agent` (Cursor's CLI) from its chats and projects folders. It also creates, prompts, cancels and resumes its own sessions over `cursor-agent acp` (#789), gates them through the ACP gate and a plan's Question (#808), and its hook (`hage hook install --agent cursor`) reports tool events and the standing text, and asks nothing (#788).

## Sub-features

- `cursor-rows`: a chat in `$CURSOR_DATA_DIR/projects/<slug>/agent-transcripts/<id>/<id>.jsonl` appears in `hage ls` with its agent `cursor`.
- `cursor-store`: a chat with a readable `store.db` shows its tool calls with their results; the doctor row "Read full cursor-agent chats" is `ok`.
- `cursor-store-broken`: a `store.db` the reader does not know makes the check `cursor-store` `broken` (a line under "Read full cursor-agent chats"), and the chat still shows from its transcript, marked "reduced fidelity" in `hage ls`, `hage read` and the web session panel.
- `cursor-create`: `hage new --agent cursor --cwd <dir>` starts a `cursor-agent acp` process and a session. The session is `origin: "created"`, and its row shows the cursor icon.
- `cursor-stop-tree` (#878): with the `cursor-create` steps (no turn needed), wait until `ps eww` shows a `worker-server` whose environment has the instance `HOME`, then `"$VH" hage stop <id>`. Then no process with that `HOME` is left but the instance's own daemon and web, and `"$VH" down` succeeds with no manual step. Walked 2026-12-06 (cursor-agent 2026.12.04-3564be9): the acp, its `worker-server` and the `typescript-language-server` under it all ended; the daemon and web stayed.
- `cursor-acp-dies` (#888): with the `cursor-create` steps, wait for a `worker-server` in `ps eww` with the instance `HOME`, then kill only the session's `cursor-agent acp` by its exact PID (`ps -o pid=,command=`, verified). The worker and its language server stay until the daemon's sweep, at most about 30 s later, then no process with that `HOME` is left but the daemon and web. Walked through `vh` on 2026-12-06 (cursor-agent 2026.12.04-3564be9): the worker and its language server were gone 8 s after the kill, and `vh down` returned 0. Evidence: `~/Data/hage-notes/780/888/evidence-walk/` (`walk.sh`, `walk.out`, `logs/`). The real test `test_a_cursor_worker_whose_acp_died_without_a_stop_is_ended_by_a_sweep` checks it in a scratch HOME.
- `cursor-prompt`: `hage prompt <id> "<text>"` returns the stop reason `end_turn`, and the reply shows in the session's transcript view.
- `cursor-cancel`: `hage cancel <id>` during a turn ends it `cancelled`. Prompts queued behind it come back as `notSent`, and each open tool call ends `stopped` (#780).
- `cursor-stop-turn` (#1171): `hage stop <id>` during a running turn first cancels the turn and waits up to 10 s for it to end (`STOP_WAIT`), then ends the process tree. Walked 2026-12-26 (cursor-agent 2026.12.15): the turn ended `stopReason=cancelled`, and the stop returned in 3 s.
- `cursor-resume`: after `hage stop <id>`, `hage resume <id>` loads the chat in a new process, and the transcript shows the earlier turns.
- `cursor-gate`: `--mode default` gates a shell command: the page shows an ask with "Allow once" and "Deny" only, with no "always allow". `--mode auto` runs it with no ask. A gated mode (`default`, `plan`) starts `cursor-agent --trust acp` (#1057), which writes a lasting trust marker in the Cursor data folder (`$CURSOR_DATA_DIR`, the instance's own in `vh`).
- `cursor-plan`: `--mode plan`, then a prompt that asks for a plan: the page shows the plan verbatim as a Question with Approve and Reject. Approve ends the turn `end_turn`; Reject tells the model it was not approved.
- `cursor-hook-install`: `hage hook install --agent cursor` writes the hook file and its shim, and the hage skill in `~/.cursor/skills/hage/SKILL.md`; `hage hook status` says `available`; `hage doctor` row "The hage skill in cursor" is `ok`; uninstall removes exactly its entries and the skill.
- `cursor-models`: `--model <id>` with an id that `cursor-agent --list-models` does not name is refused before the start (about 1.5 s, "has no model"). hage checks the id only at create. A resume sends `--model` as typed, and `cursor-agent` refuses an unknown model at `session/load` (#1061).
- `cursor-herdr-doctor`: with no Herdr cursor hook in the scratch home, `hage doctor` shows the check `herdr-cursor-integration` as `missing` (fix: `herdr integration install cursor`) under the `warn` row "Focus in Herdr finds a cursor-agent chat that starts in a Herdr pane". After `mkdir -p "$HV_ROOT/home/.cursor"` and `HOME="$HV_ROOT/home" herdr integration install cursor`, that row is `ok` and the check line is gone.
- `cursor-created-read` (#860, #861, #866): a chat `hage new --agent cursor` creates keeps its turns in `$HAGE_HOME/cursor/config/acp-sessions/<id>/store.db`. `hage read <id>` shows each prompt and reply, a prompt after it adds one turn, and `hage activity <id>` shows the turn `completed` once the ACP turn ends.
- `cursor-node-rails`: a driven chat shows its recent native subagent on the session node and a
  separate pill for a running background shell job. A child created by ACP has its own store
  under `<hage home>/cursor/config/chats`; the subagent details include its type and last step.
- `cursor-doctor-rows` (#865, #860): the `hage doctor` checks `cursor-store` (under "Read full cursor-agent chats"), `cursor-process-files` (under "See which cursor-agent sessions are running"; `broken` on Linux with NOFD, `ok` on macOS) and `cursor-login` (under "Create, prompt and resume cursor-agent sessions"; `ok` when `cursor-agent status --format json` says signed in, `broken` "not signed in", `unknown` "cannot tell" for an older cursor-agent with no JSON status). The doctor prints a check id only when the check fails; a passing check shows only as its `ok` row. Other cursor rows: "Reopen cursor-agent sessions", "Standing text from extensions in cursor-agent sessions hage starts", and "End the processes a stopped or dead cursor-agent session left" (feature `cursor-process-cleanup`; its failing check prints `cursor-process-folder`).
- `cursor-format` (#966): the optional doctor row "Read cursor-agent transcripts in a tested format" always prints its check line: `cursor-format: ok; … found no file yet` with no chat, `ok (tested message, role)` for a newest transcript whose first record has `message` and `role`, and `warn` with `unknown (found foo, tested message, role)` for one that does not.
- `cursor-skill-foreign` (#818): the hage skill in `~/.cursor/skills/hage` and `~/.claude/skills/hage` reaches a chat hage did not start: its system context lists `hage` once, its model reads the file, and `session.list` shows the use. Walked 2026-12-01.
- `cursor-skill-compat` (#874): synthetic skills in the instance `HOME` (a linked folder, an enabled Claude plugin, invalid YAML, one name in five places, a script-backed skill). A driven chat's command list (`available_commands_update` in the session journal) has the user skills once and no plugin skill and no skill with invalid YAML; a prompt runs the script skill and its token comes back. Walked 2026-12-22 on cursor-agent 2026.12.15-99da7c2, with the prompt steps (script skill, `/hv-linked`, `/hv-dup`). Facts: `docs/research/cursor-skills.md`.
- `cursor-toad` (#818): a driven chat opens in the web Conversation tab with its replay and its tool card opens to the output; a prompt typed in Toad reaches the chat once. Walked 2026-12-01.
- `cursor-herdr-pane`: not drivable in `vh`, because the verify skill never uses Herdr from an instance. With Herdr, **Run in** = pane for a cursor session starts `cursor-agent --force` in a pane; the row says starting in its pane, then its id is bound (Focus in Herdr finds it). **Move to Herdr** of a live chat ends its TUI by SIGTERM and resumes it with `--resume=<id>` in a pane. A model or effort is refused. Pane join and pane start walked in #818; Move to Herdr walked 2026-12-01 from a plain tmux chat, with and without `--force` (see Gotchas); the multi-line trust-dialog fix (#819) is to be walked.

## How to get to it (user POV)

- CLI: `hage ls`, `hage read <id>`, `hage doctor`, `hage new --agent cursor`, `hage prompt`, `hage cancel`, `hage stop`, `hage resume`, `hage hook install --agent cursor`.
- Page: the fleet lists the chat with the cursor icon.

## Driving it with vh

Preconditions: the baseline in `README.md`.

Sign-in: `cursor-agent` finds its sign-in through `$HOME/Library/Keychains`. A scratch `HOME` says "Not logged in" until it holds a symlink to the real folder. With the link, `cursor-agent status` under the scratch `HOME` says "Logged in" (measured 2026-12-01, cursor-agent 2026.11.30-6facbbb, #817 and #818). So a real Cursor turn runs with the instance's own `HOME` and files. Link it after `"$VH" up`, and only for a walk that needs a real Cursor turn, because the link gives the instance's processes the login keychain:

```sh
(cd "$HV_ROOT/home" && mkdir -p Library && ln -s "$HOME/Library/Keychains" Library/Keychains)
```

`vh` sets each agent's skill root (`HAGE_CURSOR_SKILLS`, `HAGE_CLAUDE_SKILLS`, and the others) inside the instance `HOME`, so `hage hook install` writes the hage skill there (#818). Before a walk, record the mtime and checksum of the live `~/.cursor/hooks.json` (a read). The #818 runs with the scratch `HOME` left no write there. On 2026-12-01 the live `hooks.json` and `~/.cursor/herdr-agent-state.sh` changed at 11:16:23. Another session's Herdr walk, whose `cursor-agent` ran with the real `HOME`, is the likely writer (not proven).

Read-only sub-features need no Cursor turn: make the folders with a synthetic chat. The layout is in `docs/research/cursor-column.md` §3, and `app/tests/test_cursor_adapter.py` builds one.

- `"$VH" record cursor-rows "$VH" hage ls`: the synthetic chat's row shows `cursor`.
- `cursor-format`: the transcript steps of `doctor-format` in [Doctor problems](./doctor.md).
- `"$VH" record cursor-store "$VH" hage doctor`: the output has `ok    Read full cursor-agent chats` and no `cursor-store` line (a passing check prints no id).
  With no chats and no sign-in link, the same `cursor` section also has `warn  See cursor-agent sessions` (`cursor-projects: missing`) and `FAIL  Create, prompt and resume cursor-agent sessions` (`cursor-login: broken (not signed in)`, fix `cursor-agent login`); measured 2026-12-31.
- Break the `store.db` blob (change one byte of a `blobs` row: its `id` is hex text, so `WHERE id = '<hex>'`; the walk changed byte 0 of the root blob that meta key `0` names in `latestRootBlobId`) and run `"$VH" record cursor-store-broken "$VH" hage doctor | grep cursor-store`: `broken`, with the reason `hage shows transcripts`.
- A foreign chat, for the `foreign` row and the reduced label: start `cursor-agent` in print mode in a scratch folder, in tmux on a private socket: `tmux -L hagewalk new-session -d -s foreign -c "$HV_ROOT/work" env -i "PATH=$PATH" "HOME=$HV_ROOT/home" "CURSOR_CONFIG_DIR=$HV_ROOT/home/.cursor" "CURSOR_DATA_DIR=$HV_ROOT/home/.cursor" cursor-agent --trust -p 'Reply with the word ok.'`. The `env -i` keeps your `XDG_*` out: with them, the guard refuses every `$VH` call while the chat runs. Give the command as separate words, not as one string: tmux then starts it with no shell, so a `PATH` with a space or a single quote stays whole. As one string, tmux runs it through a shell, and such a `PATH` splits or ends the quote, so the command does not start (measured 2026-12-25 with tmux 3.6a and `/bin/sh` in place of `cursor-agent`: with a `PATH` that held `it's dir` and `a b`, the separate words gave the command that `PATH` whole and only `HOME` besides; the one string did not start). `--trust` is needed: the interactive start stops at "Trusting workspace..." and does not go on (measured). The chat is a foreign row within about 60 s.
- After the first sweep (up to 60 s), `"$VH" record cursor-fidelity-ls "$VH" hage ls`: the chat with the broken store shows `reduced fidelity` in STATE, and the readable chat shows nothing there.
- `"$VH" rpc session.list '{"tempCwd":"show"}'`: the broken chat's row has `"fidelity": "reduced"`, and the readable chat's has `null`.
- `"$VH" record cursor-hook-install "$VH" hage hook install --agent cursor`, then `"$VH" hage hook status`: `available`.
- The hage skill in a chat hage did not start (`cursor-skill-foreign`, #818): with the skill roots set, `"$VH" hage hook install --agent cursor` and `--agent claude` write `$HV_ROOT/home/.cursor/skills/hage/SKILL.md` and `$HV_ROOT/home/.claude/skills/hage/SKILL.md`. Run the foreign chat from the work folder with the scratch `HOME`, `env -i PATH="$PATH" HOME="$HV_ROOT/home" CURSOR_CONFIG_DIR=… CURSOR_DATA_DIR=… cursor-agent --trust -p "Do not run any shell command. Use your file read tool on the SKILL.md of the skill named hage, then reply with only its description line."`. Its reply names `hage` once. `"$VH" rpc session.list '{"tempCwd":"show","skills":true}'` gives that foreign row `skills: [{"name":"hage","origin":"model"}]`. The chat's `store.db` (under `$HV_ROOT/home/.cursor/chats/`) has one `agent_skill fullPath=…/skills/hage/SKILL.md` in its system context.
- A driven chat in Toad (`cursor-toad`, #818): `"$VH" hage new --agent cursor --cwd "$HV_ROOT/work" --mode auto --name toad-cursor`, then `"$VH" hage prompt <id> "Run the shell command echo cursor-toad and then reply with the word ok."`. Web: `node .agents/skills/verify/scripts/toad_web_cards.mjs "$PORT" <id> <chrome dir> "$EVIDENCE"`: the closed row is `` ▶ 🔧 `echo cursor-toad` ✔ `` with no output, and after the click (`▼`) the row shows the `stdout`. Headless, with the PYTHONPATH line of `toad-views.md`: `toad_tool_cards.py <id> …` gives `receivedPrompt: "hage watch: the prompt once"` for the typed prompt (a fake codex still gives the prompt list from its log).

Real-turn sub-features use small prompts in a scratch folder under `$HV_ROOT`. Report any quota or plan-limit error.

- `cursor-skill-compat` (#874): after the Sign-in link and the seed in Gotchas, build the
  fixtures in the instance: the builder `_cursor_skill_fixtures(home, project, token)` in
  `app/tests/test_real_agents.py` (copy it into a scratch script, or import it with `app/tests`
  on `sys.path`), with `home="$HV_ROOT/home"` and `project="$HV_ROOT/work"`. Then
  `"$VH" hage new --agent cursor --cwd "$HV_ROOT/work" --mode auto --model composer-2.5 --name skills`.
  No turn is needed for discovery: read `$HV_ROOT/h/journals/<id>.ndjson` (read-only) and find
  the `available_commands_update`. Expect `hv-dup` once (with the `~/.claude` copy's
  description), `hv-linked`, `hv-script`, `hv-script-dep`, and no `hv-plugin-ok`,
  `hv-plugin-bad`, `hv-bad` or `hv-bad-claude` (walked 2026-12-06 and 2026-12-22). Then, with model use:
  `"$VH" hage prompt <id> "What is the hv service token? Reply with the token line only."`: the
  reply has `HV-SCRIPT-<token>`, and the session journal has the `python3 …/hv-script/scripts/token.py`
  command (`hage read <id>` shows only the tool titles, `⚙ Read` and `⚙ Shell`, and the reply);
  `"$VH" hage prompt <id> "/hv-linked"`: the reply has `HV-LINKED-<token>` after one `⚙ Read`;
  `"$VH" hage prompt <id> "/hv-dup"`: the reply is `DUP-CLAUDE-USER`. Each turn ends `end_turn`
  (walked 2026-12-22 on 2026.12.15-99da7c2).
  The print-mode and ACP stages are in the two real-agent tests that the recipe's facts name.

- `cursor-create` and `cursor-prompt`: `"$VH" hage new --agent cursor --cwd "$HV_ROOT/work" --mode auto`, then `"$VH" hage prompt <id> "Reply with the word ok."`: `end_turn`.
- `cursor-resume`: `"$VH" hage stop <id>`, then `"$VH" hage resume <id>`: the reply to a new prompt is `end_turn`.
- `cursor-gate`: the same with `--mode default` and a prompt that runs `touch gate.txt` in a shell: the ask shows "Allow once" and "Deny" only (the options are `allow_once` and `reject_once`).
- `cursor-plan`: `--mode plan`, prompt "Make a plan to create hello.txt containing hi. Only plan it; call the plan tool.", then answer the Question with Approve.
- `cursor-cancel`: prompt a `sleep 20` command, then `"$VH" hage cancel <id>`: the turn ends `cancelled`.
- `cursor-stop-turn`: prompt "Run the shell command sleep 20, then reply done.", then `"$VH" hage stop <id>` while it runs: the turn ends `stopReason=cancelled`, and the stop returns in a few seconds (3 s on 2026-12-26).
- `cursor-models`: `"$VH" hage new --agent cursor --cwd "$HV_ROOT/work" --model not-a-model`: refused before the start with ``hage: cursor-agent has no model 'not-a-model'; `cursor-agent --list-models` lists them``.
- `cursor-created-read`: the `cursor-create` steps, then `"$VH" hage read <id>`: the first prompt and its reply show, and the reply is `end_turn`. A second prompt adds its turn without a reset (`hage read` lists both). `"$VH" hage activity <id>` shows the turn `completed`.
- `cursor-refused-turn` (#886): a chat created with no model (`hage new --agent cursor --mode auto`) and `hage prompt <id> "Reply OK."` on a plan that refuses it: the prompt exits 1 with `Upgrade your plan to continue`. `hage read <id>` shows `▶ (cli) Reply OK.` and the `turn ended` line with the text; `hage activity <id>` shows the turn as `error` with `asked:` and `error:`; the Conversation tab (`toad_web_cards.mjs`) shows `[hage] the turn failed: …`. A control chat with `--model composer-2.5` reads from its store (`read` says `bytes`, not `journal seq`). Walked 2026-12-06 (cursor-agent 2026.12.04-3564be9).
- `cursor-node-rails`: create a named Cursor chat in auto mode in the scratch work folder.
  Prompt it to start one foreground `generalPurpose` subagent to count the files, then
  start `sleep 90` with `block_until_ms: 0` and reply without waiting. Without changing
  Fleet view settings, `"$VH" rpc session.list '{"tempCwd":"show"}'` gives the parent row
  one subagent (`type`, `lastStep`) and `ext.background-jobs.running.count: 1`.
  Capture the Constellation with `"$VH" shot cursor-node-rails / 6000`; expect both
  `.xedge.ext-subagents` and `.xedge.ext-background-jobs` on that node. In Settings →
  Fleet view, set **Subagents in the tree** to **Off**; only its subagent edge should disappear.

## Gotchas

- **A model for a real turn**: with no `--model`, `cursor-agent acp` (2026.12.04) starts on
  `auto-smart`, and on this account each turn's reply was only `Upgrade your plan to continue`,
  with `end_turn`. hage holds that reply, and a usage-limit reply, as a refusal: the prompt exits 1
  with the text (`cursor-refused-turn`). Pass `--model composer-2.5` (or another listed id). Print mode refuses
  `auto-smart`. A team usage limit comes as `ActionRequiredError: Your team has reached its usage
  limit` on stderr of `-p`: stop the real turns and report it.
- **Skill lists differ by session type** (#874): a driven chat (ACP) gets no Claude plugin
  skills; a print-mode chat does. Check the command list and the model's list in the store apart. A `/name` with several copies runs the `~/.claude` copy in all three session types, though the model's list does not have that copy.
- A foreign chat run from a shell takes the caller's `PATH`. Do not ask it to run `hage`: that is the real CLI, not the instance's. The skill check asks for a file read only.
- A chat that the sweep finds is `origin: "foreign"`. `$VH hage` and `$VH rpc` refuse any call that names it (`vh_guard.py`), so `hage read <id>` on it is refused, unless its transcript is under the instance's `HOME` (then `read` is allowed: `vh_guard.py`). Read its row with `session.list` and no session id. A `vh` run does not show the `hage read` line or the web panel line for such a chat: the unit test in `test_cursor_adapter.py` (a test home) covers the `hage read` line, and the panel line is checked by reading `fleet.js` only.
- Walk 2026-12-01 (#816), no Herdr in the instance: `agent.list` says `pane: true` and `moveToHerdr: true` for cursor; `session.new` with `runsIn: "pane"` and a model is refused before any Herdr call ("takes no model or effort"), and leaves no row.
- Created sessions are `origin: "created"`, so the guard allows calls that name them.
- A cursor session started with `--mode auto` runs its shell commands with no ask (its `--force`). Use `--mode default` for the gate.
- The Linux layout is not measured. Run this feature on macOS only.
- `vh` sets no `HAGE_CURSOR`, so the real `cursor-agent` from `PATH` runs in every instance, also with fake agents: at daemon start for `--list-models`, for the doctor probes, and for `hage new --agent cursor`.
- Without the Keychains link in Sign-in, `cursor-login` is `broken` ("not signed in"), the required row "Create, prompt and resume cursor-agent sessions" is `FAIL`, and `hage doctor` exits 1. The read-path steps still work; expect that row.
- Not for a `vh` walk (the verify skill never uses Herdr from an instance); a fact from the #818 walk: an instance that talks to a named Herdr session needs `--env` at `vh up`: `HERDR_SESSION=<name>` when the server runs under the instance's `HOME` (next Gotcha), else `HERDR_SOCKET_PATH=<that session's socket>`. `HERDR_SESSION` alone fails for a server under the real `HOME`: the instance's scratch `HOME` moves Herdr's config dir, so the instance cannot find it (#818). `vh` strips every `HERDR_*` variable, so these go in only through `--env`.
- Panes that hage starts from an instance get no `CURSOR_CONFIG_DIR` from the instance, so their cursor chats land in the real `~/.cursor`. Check the live `~/.cursor` before and after such a walk (a read only), and expect its chats there (#818).
- Walk 2026-12-01 (#813): `hage read` of a created chat reads its ACP store (fixed); a `--model` the list does not name leaves no session row (fixed). Open: `hage new --start fork` is refused with "cursor cannot fork a session", and leaves no row. The standing text of a created session shows at the top of its first user message in `hage read` (no view strips it yet, #808).
- Walk's web check (#813): the page shows "Allow once" and "Deny" on a gate ask, and "Approve" and "Reject" radios with "Send answers" on a plan Question (answered from the page); the section label is "ASKS 1". The reduced label is in the foreign panel's text ("reduced fidelity: hage reads a lossy copy, not the full record"); the screenshot cut it off, so it is proven by the page text only.
- **Plugin-sync hang (a `cursor-agent` TUI in a scratch `HOME`)**: a TUI started in a plain tmux session with the instance's `HOME` stops at its plugin sync (a `git fetch` child waits on the network) and never shows the trust dialog (measured 2026-12-01, #816). Seed the scratch Cursor dir first, read-only from the live `~/.cursor` (`cp -R`; the source is not written): `cli-config.json`, `agent-cli-state.json`, `statsig-cache.json`, `managed/` and `plugins/` into `$HV_ROOT/home/.cursor`, plus the Keychains link in Sign-in. With the seed, the trust dialog shows and the prompt gets its reply. At the end, `rm -rf` those five paths under `$HV_ROOT/home/.cursor` and `unlink` the Keychains link. Use `unlink`, not `rm -r`, so the live keychain folder stays.
- **Herdr server environment** (the #818 walk; not for a `vh` walk): start a named server with the instance's `HOME` and Cursor dirs: `env -i PATH="$PATH" HOME="$HV_ROOT/home" CURSOR_CONFIG_DIR="$HV_ROOT/home/.cursor" CURSOR_DATA_DIR="$HV_ROOT/home/.cursor" herdr --session <name> server`. A pane takes its environment from the server, not from the instance, so a pane `cursor-agent` without these two variables writes its chats to the real `~/.cursor`. With the same `HOME`, the socket is `$HV_ROOT/home/.config/herdr/sessions/<name>/herdr.sock`, which `vh up --env HERDR_SESSION=<name>` finds. Your own `herdr` calls need the same `HOME`, or they reach the real session. `herdr session list` from the real `HOME` shows this server as `running: false`: expected. Stop it with `server stop` under the same `HOME`.
- **`ps eww` hides the environment of Apple platform binaries**: a `/bin/sleep` run with `HV_PROBE_MARK=abc` shows 0 marks, and a `node` process with the same variable shows 1 (2026-12-01). `vh_guard.py` reads a process's `HOME` from `ps eww`. For a process that is an Apple binary it finds none, so a `session.moveToHerdr` is refused ("runs a process outside this instance's HOME"). The guard fails closed. A `cursor-agent` runs as a node process, so its `HOME` is visible.
- Walk 2026-12-01 (#816), Move to Herdr of a foreign chat from a plain tmux session (private socket, scratch `HOME`, the seed above) into the instance's own `hproof` Herdr server. (i) `cursor-agent` with no flag: mode `default`, pane argv `["cursor-agent","--resume=<id>"]`. (ii) `cursor-agent --force`: mode `auto`, pane argv `["cursor-agent","--resume=<id>","--force"]`. In both, the pane resumes the same chat id, the row has `runsIn: "pane"` and `terminal.pane` set, the pane shows the chat's last reply, and the tmux process is gone. Evidence: `.verify-evidence/20261201-160711-hv.Da8k39/`.
