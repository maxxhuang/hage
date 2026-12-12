# What each agent's records show as evidence of work

> Research for ticket [#770](https://github.com/maxxhuang/hage/issues/770), part of map
> [#769](https://github.com/maxxhuang/hage/issues/769) (Coordinator Bot). Measured on the owner's
> machine on 2026-11-29. Read only. This research changed no record, called no model and did
> not touch the live `~/.hage` daemon. The hage code citations are at commit `1f44bb4c`, with
> paths under `app/src/hage/`. This is a research result, not a decision. The grilling ticket
> [#772](https://github.com/maxxhuang/hage/issues/772) decides.

When the Bot says that a task is "Ready for you to check", hage shows the done-when items beside
the evidence that hage saw, and gives no verdict (ADR 0013,
`docs/research/hage-coordinator-bot.md` "What you see"). This note finds what that evidence can
be for each agent: a shell command and its exit code, a file written or edited, a git commit, a
git push, and a test run with its result.

Each fact has a tag:

- **[M]** measured here, on the records on this machine. Counts are from field names and
  structure only. No record content is in this note.
- **[S]** read from shipped code or a bundle, with the file or the string.
- **[R]** a fact from an earlier hage research note or code comment, with its name.
- **[I]** inferred from the facts beside it.

## Corpus

| agent | installed | records read |
|---|---|---|
| claude | 2.1.311 | the 300 to 600 newest main transcripts (record `version` 2.1.285 to 2.1.316), and the 500 newest subagent files |
| codex | codex-cli 0.172.0 | the 150 to 174 newest rollouts (`cli_version` 0.164.0 to 0.172.0) |
| omp | omp 18.22.2 (source read from `@oh-my-pi/pi-coding-agent` 17.4.0) | the 150 to 400 newest sessions |
| pi | `@earendil-works/pi-coding-agent` 1.1.0 | the 400 newest sessions |
| agy | 1.5.19 | the 300 newest conversations |

The probe scripts read each record as JSON and count keys, types and fixed agent strings. Each
count below names the corpus it comes from.

## Summary

- **Exit codes.** All five agents record the exit code of a failed foreground command. Only codex
  and agy also write the code 0. For claude, omp and pi, "no error" means exit 0, with one claude
  exception (`returnCodeInterpretation`) [I].
- **The codex record of a command is the most complete, and hage does not read it.** Each
  command has an `item_completed` `CommandExecution` item with `command`, `cwd`, `exit_code` and
  `duration`. The codex normalizer skips these items today.
- **Only claude gives structured git facts.** `toolUseResult.gitOperation` names a commit (`sha`)
  or a push (`branch`), and a `pr-link` record names a pull request. Both come from git's own
  output, so a quiet `git commit -q` or `git push -q` gives no fact. On this machine, 268 of 283
  claude commit commands used `-q`.
- **A test run is only a command line and its code.** No agent marks a test run. In 503 of 639
  claude test commands, a pipe to `tail`, `head` or `grep` follows the test runner, so the
  recorded code is the code of that last command.
- **hage's own git check is the reliable source for commits, pushes and changed files.** It works
  the same for every agent. It needs a base commit that hage records when the assignment starts.

## Where the records live, and what hage reads today

| agent | records | hage code that reads them |
|---|---|---|
| claude | `~/.claude/projects/<slug>/<session>.jsonl`, subagents in `<session>/subagents/agent-<id>.jsonl` | `extensions/claude/transcripts.py` (`claude_updates`, `claude_records`, `claude_branch`), `extensions/claude/jobs.py` |
| codex | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` (`$CODEX_HOME`) | `extensions/codex/transcripts.py` (`codex_updates`, `codex_records`, `codex_branch`), `extensions/codex/jobs.py` |
| omp | `~/.omp/agent/sessions/<slug>/<session>.jsonl`, subagents one folder down | `adapters/pi_family.py` (`omp_updates`, `pi_family_records`), `extensions/omp/jobs.py` |
| pi | `~/.pi/agent/sessions/<slug>/<session>.jsonl` | `adapters/pi_family.py` |
| agy | `~/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript.jsonl` | `extensions/agy/transcripts.py` (`agy_updates`, `agy_records`), `extensions/agy/jobs.py` |

The roots are `SESSIONS_ROOT` or `HOME` in each `extensions/<agent>/adapter.py` [S]. The support
matrix in `docs/agents/adding-a-coding-agent.md` (Part 2, "Discovery and reading") has the full
rows.

Each normalizer maps one record to neutral updates. The message feed (`feed.py`) turns them into
`tool` messages (`name`, `input`, `effect`, `write`, `paths`, `cwd`, `ref.offset`, `at`) and
`result` messages (`text`, `failed`, `truncated`) [S]. No normalizer puts an exit code on a
result. The only exit codes that hage reads today are those of background jobs, in each agent's
`jobs.py` [S].

Two parts of hage already observe work without a verdict [S]:

- `extensions/session-node/daemon.py` keeps the files that a session wrote (each `tool` message
  with the `write` effect), and the pull request of the branch in the session's folder through
  `gh pr view` (`number`, `state`, `draft`, `ci`, `url`).
- The session row has a `branch`. claude gives it on each record (`gitBranch`). codex gives it
  once, at the session start (`session_meta.payload.git.branch`). omp and pi give none, and agy
  is not measured (`docs/agents/adding-a-coding-agent.md`, row "Branch").

The feed runs its extractors when a turn ends (`turn.ended` in `extension_host.py`) and at each
sweep of live sessions, every 60 s (`SWEEP_INTERVAL` in `daemon.py`) [S]. The Bot's "Ready" comes
after the worker's report, which ends a turn, so the feed is current at that time [I].

## claude

**Shell command.** The `Bash` `tool_use` block has `input.command` [S]
(`docs/agents/adding-a-coding-agent.md`, row "Shell command line"). Each record has its own
`cwd`, which follows a `cd` [S] (`_cwd` in `extensions/claude/transcripts.py`).

**Exit code.** A failed command gives a `tool_result` block with `is_error: true`, and its
`content` starts with `Exit code N` [M]. The record's `toolUseResult` is then a string that
starts with `Error: Exit code N` [M]. In the 300 newest main transcripts there are 13,599 `Bash`
results. 297 have `is_error: true`, and 218 of these start with `Exit code N` [M]. The other 79
did not run or did not finish. Their `toolUseResult` strings start with, for example,
`Error: Permission`, `User rejected tool`, `Error: Blocked` or `Error: PreToolUse:` [M].

A command with no error has no code. Its `toolUseResult` is an object with `stdout`, `stderr`,
`interrupted`, `isImage` and `noOutputExpected` [M]. One exception exists. claude does not count
some nonzero codes as errors, and then writes `returnCodeInterpretation` [M]. In the 400 newest
main transcripts, the values are "No matches found" (192), "Some directories were inaccessible"
(6), "Files differ" (2) and "Command failed with exit code 145" (2) [M]. So "no error" means
exit 0, or a code that claude names in `returnCodeInterpretation` [I].

A command that moves to the background has `backgroundTaskId`, and its code comes later in a
`<task-notification>` [S] (`extensions/claude/jobs.py`).

**File written or edited.** `Write`, `Edit`, `MultiEdit` and `NotebookEdit` name the file in
`input.file_path` or `input.notebook_path` [S] (`_CLAUDE_EFFECTS`). Their `toolUseResult` has
`filePath` (absolute in 1,179 of 1,179), `structuredPatch` and `userModified` [M]. A `Write`
result also has `type`, `create` (441) or `update` (31) [M]. A shell command that changed files
has `toolUseResult.bashEditDiff` [M]. claude's schema says that `changedFiles` holds "absolute
paths of every changed file known, shown or not, at most 200" [S] (claude 2.1.311 bundle,
`bashEditDiff` description). In the 400 newest main transcripts, 306 `bashEditDiff` objects have
`changedFiles`, 205 have `unavailable` and 180 have `shared` [M]. hage does not read
`bashEditDiff` today [S].

**Git commit and push.** claude classifies git acts in `toolUseResult.gitOperation`. Its schema
says "Structured classification of git/gh operations detected in this command
(commit/push/merge/rebase/PR). Client-facing ... not surfaced to the model" [S] (claude 2.1.311
bundle). The shape is [S]:

- `commit` has `sha`, `kind` (`committed`, `amended` or `cherry-picked`) and `branch`.
- `push` has `branch`.
- `branch` has `ref` and `action` (`merged` or `rebased`).
- `pr` has `number`, `url` and `action` (`created`, `edited`, `merged`, and more).

The detection reads git's own output [S]. A commit needs git's summary line, which the bundle
matches with ``^\[(?:([\w./-]+)|detached HEAD)(?: \(root-commit\))? ([0-9a-f]{4,})\]``. A push
needs a ref-update line after `To <remote>`, such as `abc..def  main -> main` or
`* [new branch]`. A dry run (`-n`, `--dry-run`) gives no push. So `git commit -q` and
`git push -q` give no fact, and neither does a rejected push or "Everything up-to-date" [I].

The measured counts agree [M]. In the 600 newest main transcripts:

- 283 commands run `git commit`. 268 of them use `-q`. 2 carry `gitOperation.commit`, and these
  are the only 2 whose output has the summary line.
- 277 commands run `git push`. 22 failed. 134 carry `gitOperation.push`, and 138 have a
  ref-update line. No failed result carries `gitOperation.push`.

claude also writes a `pr-link` record (`prNumber`, `prRepository`, `prUrl`, `timestamp`) when it
links the session to a pull request [S] (`linkSessionToPR` in the bundle). There are 190 such
records in the 600 newest main transcripts [M]. claude writes the same fact again with the
session's metadata, so one pull request can have many `pr-link` records [S].

The bundle also has a `system` message `vcs_state_changed`, "A harness-observed shell command
mutated repository state", and calls it "Best-effort, not exhaustive" and "a prompt to look,
never a claim" [S]. No transcript holds it (0 in the 600 newest) [M], so it is a stream event,
not a record [I].

**Test run.** claude does not mark a test run. A test run is a `Bash` command that names a test
runner, with its exit code [I]. In the 400 newest main transcripts, 639 commands match `pytest`,
`just test`, `just check`, `npm test`, `cargo test`, `go test` and similar names [M]. In 503 of
them, a pipe to `tail`, `head`, `grep`, `tee`, `sed`, `awk` or `cat` follows the runner, and the
command does not set `pipefail` [M]. "The return status of a pipeline is the exit status of the
last command, unless the pipefail option is enabled" [S] (`man bash`, Pipelines). So the record
shows the code of `tail`, not of the tests [I]. In 116, a `; echo`, `|| true`
or `; true` follows the runner, which also hides its code [M].

**Subagents.** A worker's subagent writes its own file. hage already reads these as the
session's companions (`extensions/claude/subagents.py`) [S]. A subagent file from an SDK session
(`entrypoint: sdk-ts`) has no `toolUseResult` on a result with no error [M]. In the SDK files
among the 500 newest subagent files, 19,182 `Bash` results have none, and 490 have the error
string [M]. So a subagent's commands keep `is_error` and `Exit code N`, but lose `gitOperation`,
`bashEditDiff` and `returnCodeInterpretation` [I]. Main transcripts from the SDK, which is how
hage drives claude, keep `toolUseResult` (17,226 objects and 458 strings in the 500 newest) [M].

**How soon.** A failed `Bash` command in this session printed the time T just before it ended.
Its result record had a `timestamp` 7 ms after T, and was on disk 126 ms after T, with a 20 ms
poll [M]. This was one measurement, in a subagent file of claude 2.1.311.

**How long.** claude deletes transcripts after `cleanupPeriodDays`, "default: 30" [S] (claude
2.1.311 bundle, settings schema). Evidence that hage computes from the records later can be lost.

## codex

**Shell command and exit code.** For each command, codex writes an `event_msg` `item_completed`
whose `item.type` is `CommandExecution` [M]. The item has `command` (argv), `cwd`, `exit_code`,
`status` (`completed` or `failed`), `duration`, `aggregated_output`, `process_id`, `source` and
`parsed_cmd` [M]. In the 150 newest rollouts there are 2,740 such items. All 2,740 have an
integer `exit_code`, the code 0 included, and the 288 with a nonzero code are the 288 with
`status: failed` [M]. On main threads, the item count matches the count of
`tools.exec_command(` calls in the `exec` scripts to within 3 per version [M]. A subagent's
rollout starts with a copy of its parent's history, which has the calls but not their items
(`extensions/codex/jobs.py`) [S], so its counts do not match [M].

hage does not read these items. `codex_updates` says that the `item_completed` items "carry what
no call names (`CommandExecution`, `FileChange`), so none is read" [S]. In code mode, one `exec`
script runs many commands, and the script's own result is "Script completed" or "Script failed"
[M]. So today a command that fails inside a script that completes shows as completed in the
feed [I]. Only `extensions/codex/jobs.py` reads `CommandExecution`, and only for background
terminals [S]. A thread with `history_mode: legacy`, and an older rollout, has no
`CommandExecution`. There the code is in a header line, `Process exited with code N` [S]
(`extensions/codex/jobs.py`). All 150 measured heads have `history_mode: paginated` [M].

`parsed_cmd[].type` has only `read`, `search`, `list_files` and `unknown` in these rollouts [M].
It does not mark a test run or a git act.

**File written or edited.** An `apply_patch` call names its files in its `*** Add/Update/Delete
File:` lines [S] (`docs/agents/adding-a-coding-agent.md`, row "Tool effect"). codex also writes
an `item_completed` `FileChange` item. Its `changes` maps each absolute path to `type` (`add`,
`update` or `delete`), `unified_diff` and `move_path` [M]. The 150 newest rollouts have 165
`FileChange` items with 214 paths (165 `update`, 48 `add`, 1 `delete`) [M]. A file that a shell
command changes has no record [I].

**Git commit and push.** codex writes no git fact for a command [M]. The command's argv and
`exit_code` show it. In the 174 newest rollouts, 22 commands run `git commit` and 15 run
`git push`, all with code 0 [M]. 14 commit outputs have git's summary line, and 8 push outputs
have a ref-update line, in `aggregated_output` [M]. In the scratch repository below, git 2.54.0
wrote the push lines to stderr and the commit summary to stdout [M]. So `aggregated_output`
likely holds stderr too [I].

The session head has `session_meta.payload.git` with `commit_hash`, `branch` and, on most,
`repository_url`. codex writes it once, at the session start [M]
(`docs/agents/adding-a-coding-agent.md`, row "Branch"). This is a base commit for the session,
but not for an assignment that starts later in the same session [I].

**Test run.** 150 `CommandExecution` items in the 150 newest rollouts name a test runner, and 7
of them pipe its output [M].

**How soon.** A `sleep 8` call was on disk before it ended. codex wrote its `CommandExecution`
at the end, and its output 0.1 s later [R] (`docs/research/codex-column.md` §7).

## omp

**Shell command and exit code.** A `bash` call has `arguments.command` [S]. Its result is a
`toolResult` message with `isError` and `details` [M]. omp 17.4.0 sets `details.exitCode` only
when the code is not 0 (`if (failedExit) details.exitCode = exitCode` in `src/tools/bash.ts`),
and adds the line `Command exited with code N` to the text [S]. The 18.x records agree [M]. In
the 400 newest sessions, 612 `bash` results have `details.exitCode`, all with `isError: true`,
and no result has `exitCode: 0`. 128 results have `isError: true` and no `exitCode`. These are
cancels and timeouts, which the source writes as `[Command cancelled]` or `Command timed out`
[S]. 13 results have the text "exit code N" with `isError: false`. That text is the command's
own output [I].

omp 18 adds `details.trace` to some results, with `status` and a `history` of `CmdStart` and
`CmdEnd` events for each command in the line [M]. It is on 197 of the 5,679 measured `bash`
results [M]. This note does not trace its meaning.

A background command has `details.async`, and its code comes later in an `async-result` message
[S] (`extensions/omp/jobs.py`).

**File written or edited.** `edit` results have `details.path`, `details.op` (`update`,
`delete`) and `details.diff`. `write` results have `details.resolvedPath` [M]. 14 `write` results
have `details.touchesNoFiles: true` and wrote no file [M]. A file that a shell command changes
has no record [I].

**Git commit, push and test run.** No structured fact [M]. The command text and `isError`, with
`details.exitCode` when it failed, show them. In the 400 newest sessions, 114 commands name a
test runner, and none pipes its output [M].

**How soon.** omp writes each record within 0.05 s (`OWN_TURN_POLL` comment in `daemon.py`,
#231) [R].

## pi

**Shell command and exit code.** A `bash` call has `arguments.command` [S]. pi 1.1.0 adds
`Command exited with code N` to the text and sets `isError: true` when the code is not 0 [S]
(`dist/core/tools/bash.js`). It also builds `structuredContent` with `exit_code`, but the stored
message keeps only `content`, `details`, `usage`, `isError`, `durationMs` and `timestamp` [S]
(`createToolResultMessage` in `pi-agent-core/dist/agent-loop.js`). No measured record has
`structuredContent` [M]. A timeout gives `Command timed out after N seconds`, and an abort gives
`Command aborted` [S].

In the 400 newest sessions there are 1,624 `bash` results, and 88 have `isError: true`. 69 of
these have the exit line. 14 of the other 19 end with a timeout or an abort line [M]. pi's
`bash` has no background mode (`docs/agents/adding-a-coding-agent.md`, row "Background jobs")
[R].

**File written or edited.** `edit` results have `details.diff`, `details.patch` and
`details.firstChangedLine`. The path is in the call's `arguments.path` [M]. `write` results have
no `details` [M].

**Git commit, push and test run.** No structured fact [M]. The command text and the exit line
show them.

**How soon.** pi appends each entry with `appendFileSync` [S]
(`_persist` in `dist/core/session-manager.js`). It writes the file only after the first user or
assistant message [S].

## agy

**Shell command and exit code.** A `run_command` call has `args.CommandLine` and `args.Cwd`, as
JSON-quoted strings [S] (`agy_arg` in `extensions/agy/transcripts.py`). Its result is the next
`GENERIC` step [R] (`docs/research/agy-column.md`). The step's `content` starts with
`Created At:` and `Completed At:`, then a line `The command exited with code N.` or
`Command exited with code N.`, then `Output:` [M]. agy writes the code 0 too [M].

In the 300 newest conversations there are 7,670 `run_command` results [M]:

- 6,480 have `status: DONE`, and all 6,480 have the exit line (5,972 with code 0, 508 with
  another code). 7 have a second matching line, from the command's own output.
- 1,146 have `status: RUNNING`. agy moved these to the background, and the code comes later in
  `messages/*.json` [S] (`extensions/agy/jobs.py`).
- 43 have `status: ERROR` and 1 has `INVALID`, with no exit line.

`status` stays `DONE` when the code is not 0 [M]. So the exit line, not `status`, gives the
result. The first match before `Output:` is agy's own line [I].

**File written or edited.** `write_to_file`, `replace_file_content` and
`multi_replace_file_content` name the file in `TargetFile`. `write_file` and `edit_file` use
`Path`, which can be a `file:///` URI [S] (`_AGY_EFFECTS`). The result `status` is `DONE` or
`ERROR` [M].

**Git commit, push and test run.** No structured fact [M]. The command line and the exit line
show them. 53 commands in the 300 newest conversations name a test runner, and 5 pipe its
output [M]. agy records no branch and no cwd. hage takes the cwd from `history.jsonl` or
`conversation_summaries.db` [S] (`agy_identity`).

**How soon.** A `sleep 8` run wrote the call at about 3 s and the result at about 9 s [R]
(`docs/research/agy-column.md`). `created_at` has a resolution of one second [R].

## What hage can see without the records

hage can run git in the worker's folder, as `extensions/session-node/daemon.py` already does for
the branch and the pull request [S]. These checks do not depend on the agent:

| Check | Command | What it shows |
|---|---|---|
| Base | `git rev-parse HEAD` when the assignment starts | the commit that the work starts from |
| New commits | `git log --format=%H%x09%s <base>..HEAD` | each commit, with its subject |
| Files in commits | `git diff --name-status <base>..HEAD` | added, changed and deleted files |
| Files not committed | `git status --porcelain` | changed and new files in the folder |
| Pushed | `git rev-parse --abbrev-ref @{upstream}`, then `git rev-list --left-right --count @{upstream}...HEAD` | the upstream, and how many commits are not on it |
| Pull request | `gh pr view <branch>` (session-node `pr`) | number, state, CI |

In a scratch repository with a local remote (git 2.54.0), a commit made the ahead count 1. A
`git push -q`, which prints nothing, set it back to 0 [M]. So the local upstream ref shows a quiet
push that claude's `gitOperation` misses [I]. The check reads local refs only. A push to another
remote or branch does not move `@{upstream}`, and a `git fetch` also moves it. `git ls-remote`
asks the remote itself, over the network [I].

The git state is current when hage reads it. It needs no record and no turn end.

The check has limits [I]:

- hage does not record a base commit today. The Bot extension must take it when it starts an
  assignment. codex's `session_meta.payload.git.commit_hash` is the base of the session only.
- In a folder that other sessions or the person also change, the diff holds their changes too.
  A worktree for each worker keeps it clean. claude's `bashEditDiff.shared` flag may mark this
  case, but this note does not trace its meaning.
- A file outside the repository (a scratch file, another checkout) is not in the git check. The
  records show it for the agent's own edit tools.
- A folder that is not a git repository has no check.

## What is missing, per agent

These gaps make "Ready" show less evidence:

| Gap | claude | codex | omp | pi | agy |
|---|---|---|---|---|---|
| Exit code 0 written | no (no error means 0) | yes | no | no | yes |
| Exit code in a structured field | no (text `Exit code N`) | yes (`exit_code`) | yes, failures only (`details.exitCode`) | no (text) | no (text) |
| hage reads the exit code of a foreground command today | no | no | no | no | no |
| One code for each command in a compound line | no | no | partly (`details.trace`, rare) | no | no |
| Files changed by a shell command | partly (`bashEditDiff.changedFiles`) | no | no | no | no |
| Commit as a fact | partly (`gitOperation.commit`, not with `-q`) | no | no | no | no |
| Push as a fact | partly (`gitOperation.push`, not with `-q`) | no | no | no | no |
| Pull request as a fact | yes (`pr-link`, `gitOperation.pr`) | no | no | no | no |
| Test run marked | no | no | no | no | no |
| Full facts in subagent files | no (`toolUseResult` missing in SDK subagents) | partly (copied history has no items) | yes | no subagents | yes (own conversation) |

Other gaps for every agent [I]:

- A test run behind a pipe or a `|| true` gives the wrong code. For claude workers on this machine
  this is most test runs (503 of 639).
- A script or a recipe (`just ship`) hides the commands inside it. The record shows one line and
  one code.
- A background command that has not ended at "Ready" has no code yet.
- A command can make a commit or a push in another way, for example an alias, a script or
  `gh pr create`. Only the git check sees the result.
- An agent can delete its records later (claude after 30 days by default). Evidence that hage
  does not keep when it sees it can be lost. This note does not check the retention of codex,
  omp, pi and agy.

## Agent and evidence kind

| agent | Shell command and exit code | File written or edited | Git commit | Git push | Test run and result |
|---|---|---|---|---|---|
| claude | **yes**. `Bash` `input.command`. A failure has `is_error` and `content` that starts `Exit code N`. A success has no code, except `toolUseResult.returnCodeInterpretation` | **yes**. `Write` and `Edit` `input.file_path`, `toolUseResult.filePath`, `type` (`create` or `update`). Shell edits are **partial** (`bashEditDiff.changedFiles`) | **partial**. `toolUseResult.gitOperation.commit.sha`, only when git prints its summary line (2 of 283) | **partial**. `toolUseResult.gitOperation.push.branch`, only with a ref-update line (134 of 277). `pr-link` for a pull request | **partial**. A `Bash` command that names a runner, with its code. A pipe follows the runner in 503 of 639 |
| codex | **yes**. `item_completed` `CommandExecution` `command`, `cwd`, `exit_code` (0 too), `status`. Not read by hage today | **yes**. `apply_patch` lines. `item_completed` `FileChange` `changes` (path, `type`, `unified_diff`). **No** record of shell edits | **partial**. The command argv and `exit_code`. The summary line in `aggregated_output` | **partial**. The command argv and `exit_code`. The ref line in `aggregated_output` | **partial**. A command that names a runner, with `exit_code` |
| omp | **yes**. `bash` `arguments.command`. A failure has `isError`, `details.exitCode` and the text `Command exited with code N`. A success has no code | **yes**. `edit` `details.path`, `details.op`. `write` `details.resolvedPath`. **No** record of shell edits | **partial**. The command text and exit fields | **partial**. The command text and exit fields | **partial**. A command that names a runner, with its code |
| pi | **partial**. `bash` `arguments.command`. A failure has `isError` and the text `Command exited with code N` only. A success has no code | **yes**. `edit` `arguments.path`, `details.diff`. `write` `arguments.path`. **No** record of shell edits | **partial**. The command text and exit line | **partial**. The command text and exit line | **partial**. A command that names a runner, with its exit line |
| agy | **partial**. `run_command` `args.CommandLine`, `args.Cwd`. The text `The command exited with code N.` (0 too) before `Output:`. `status` stays `DONE` | **yes**. `TargetFile` or `Path` of the write tools. **No** record of shell edits | **partial**. The command text and exit line | **partial**. The command text and exit line | **partial**. A command that names a runner, with its exit line |
| hage git check (any agent) | no | **yes**. `git diff --name-status <base>..HEAD`, `git status --porcelain` | **yes**. `git log <base>..HEAD` | **yes**. Ahead count against `@{upstream}`. `gh pr view` | no |

## Recommendation for the first release

The Bot runs on claude in the first release ([#769](https://github.com/maxxhuang/hage/issues/769)).
This note takes the first worker agent to be claude too. So the first release needs the claude
reader and the git check. The other agents can follow.

1. **Take the base when the assignment starts.** The Bot extension records `git rev-parse HEAD`
   and the branch in the worker's folder, as an entry by hage. A worktree for each worker keeps
   the diff to that worker's work.
2. **Read the evidence lines from the worker's claude records, through the feed.** Scope them to
   the assignment, from the record offset of the brief's prompt to the end of the report's turn,
   and include the subagent files. Each line keeps its record offset, so a click opens the record.
   - Each `Bash` command, with its code. `is_error` with `Exit code N` gives N. No error gives 0,
     or the text of `returnCodeInterpretation`. `is_error` with no code gives "did not run or did
     not finish".
   - Each file from `Write`, `Edit`, `MultiEdit` and `NotebookEdit`, and from
     `bashEditDiff.changedFiles`.
   - claude's `gitOperation` commits and pushes and its `pr-link`, shown as "claude reported".
3. **At "Ready", run the git check** and show its lines beside the record lines. They give the
   new commits, the files changed, the files not committed, the upstream ahead count and the pull
   request. These are the lines for commits and pushes, because claude's own facts miss `-q`.
4. **Show a test run as its command line and its code, with what limits the code.** Mark a pipe,
   a `|| true` and a compound line as "code of the last command". hage gives no verdict on the
   tests. The Bot's worker brief can ask for test commands with no pipe, so that the code is the
   runner's.
5. **Keep each line when hage sees it.** claude deletes transcripts after 30 days by default, so
   the task record stores the evidence lines as hage's own entries.

For the agents after claude, the git check needs no change. The record lines need one neutral
field, an exit code on each command end. Each normalizer can give it. codex gives it from
`CommandExecution`, one line for each command, not for each `exec` script. omp gives it from
`details.exitCode`. pi and agy give it from their exit text line, with `isError` for pi and the
first line before `Output:` for agy. A guard in `app/tests/test_agent_guards.py`, like the
fixture guards, can then require the field from every agent.
