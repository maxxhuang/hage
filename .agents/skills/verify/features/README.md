# hage verification map

This folder is the maintained source for verifying hage's user-facing behavior. Read
`../SKILL.md` first, then use the matching feature file as the recipe.

A maintenance pass gives each source reader `../maintain-brief.md`.

## Baseline preconditions

- `eval "$("$VH" up)"` started this run's instance from this worktree, and `"$VH" doctor`
  prints only `ok` lines.
- `source "$HV_ROOT/instance.env"` ran in the same shell. `up` exports only `HV_ROOT`; the
  recipes read `$PORT`, `$TOKEN`, `$EVIDENCE`, `$PY`, `$REPO` and `$HAGE_HOME_DIR` from that file.
  Without it they are empty: a script then gets no port, or writes its output into the worktree.
- The work folder exists: `mkdir -p "$HV_ROOT/work"`.
- The instance has no session that you created. A row with `origin: "foreign"` should not
  exist (#419); if one does, you never drive it.

## Driving conventions

- Run CLI steps as `"$VH" hage …` and page calls as `"$VH" rpc …`. Never use bare `hage`.
- Address sessions by the `s_…` id that `new` printed, or by a name that you gave.
- Use the fake agents unless the change is about a real agent's behavior.
- A local extension that is not in hage: `"$VH" up --ext <its folder>` installs it in
  `$HAGE_HOME/extensions/<id>/` before the daemon starts; `--env NAME=VALUE` points it at a fake
  service. Its feature file is in its own repo.
- Wrap each step whose output is proof in `"$VH" record <feature>-<step> …`.
- A bare `scripts/…` path in a feature file is `.agents/skills/verify/scripts/…`. Run it with that
  path from the worktree root, as `vh` refuses to run outside a hage worktree.

## Proof and skip reporting

- CLI proof: the command, its output and its exit code (`record`).
- Page proof: a `shot` PNG that you opened and looked at, and the `rpc` reply that it shows.
- State proof: a second, read-only view (`ls`, `watch --no-follow`, `session.list`, the fake
  agent's log).
- Report a path that you could not reach with the command that you tried and the missing
  precondition. Do not report one entry point as verified through a different one.

## Feature entry contract

Each feature file has an H1 and one paragraph, then four H2s in this order: `Sub-features`,
`How to get to it (user POV)`, `Driving it with vh`, `Gotchas`.

## Checked rules

`app/tests/test_verify_map.py` reads `../SKILL.md` and each feature file. It fails when:

- An upper-case `$NAME` is not a key that `vh` saves to `instance.env`, not in the instance
  environment (`inst_env` in `scripts/vh`), not a `HAGE_*` name in hage's code, and not set
  (`NAME=`, `for NAME in`, `read NAME`, "as `NAME`", "take `NAME`", "`NAME` is") in the same
  file, in `../SKILL.md`, in this README, or in a feature file that the file names.
- A path under `scripts/`, `fakes/`, `app/`, `docs/` or `tests/` (in `app/`), also after `$REPO/`,
  does not exist.
- A feature file does not have exactly one H1 and the four H2s of the contract, in that order.
- A version in hage's release range (from the first on PyPI to `version` in
  `app/pyproject.toml`) is on a line with no date. This holds for any tool's version in that
  range, too. Write `<version>` or `<PyPI's latest>`, or date the measured fact. A
  scratch build takes a version that PyPI never has: major 9 or more, or below 0.1.

## Features

- [Agent messages](./agent-messages.md): send an agent message; its wire and the card a wire opens.
- [Agent CLI](./agent-cli.md): an agent session runs `hage whoami`, reads with its own cursor and budget, and gets `--json`.
- [Session lifecycle](./session-lifecycle.md): create, prompt, watch, stop, resume and forget a session; Restore, Adopt and Undo after a close.
- [Assistant queue](./assistant.md): open asks and loose ends in one ranked queue, seen, dismissed, and the record.
- [Asks](./asks.md): an agent waits for permission, and the human allows or denies it from the CLI or the page.
- [Session ask](./session-ask.md): the row's `sessionAsk` and the fallback when a handoff is the first request (#838).
- [Session names](./session-names.md): name, rename and clear a session, and address it by name.
- [Own session](./own-session.md): an agent describes or names its own session with no id; two sessions in one folder each change only their own.
- [Fleet page](./fleet-page.md): hage web shows the sessions, and its API drives them; the ghosts of missing relatives. The ⌘K Palette (search) is in [Search](./search.md).
- [Artifacts](./artifacts.md): the files and links of a session in one place, and the files that the finder hides because of the user's earlier marks.
- [Skill uses](./skills.md): the skills a session loaded, by the person, the model or a schedule, in `hage skills` and `session.skills`.
- [Model choice](./model-choice.md): the model catalog, a model and effort at spawn and on a live session, and the reported model on the CLI and the page.
- [Plan progress](./plan.md): the agent's plan as done of total and the current item, in `hage plan`, `session.plan` and `plan` on each `session.list` row.
- [cursor](./cursor.md): hage reads cursor-agent chats from its folders (the full chat from `store.db`, the transcript when the store fails its guard), and creates, prompts, gates and stops its own cursor sessions.
- [OpenCode](./opencode.md): which OpenCode sessions are live (the shared service, a private writer, a killed writer, an idle session), in one script, `scripts/opencode_liveness.sh`; and the sessions hage creates and drives over `opencode acp` (gate, steer, cancel, stop, resume, fork, model and mode, question), in one script, `scripts/opencode_driven.sh`. The claude-agent provider's Claude sessions are not claude sessions, in `scripts/claude_agent_sessions.sh`. hage's plugin for sessions that hage did not start (live, asks, standing text, steps aside), in `scripts/opencode_plugin.sh`.
- [Install channel](./install-channel.md): `hage --version` says release, source (branch, commit, dirty) or unmanaged, and the doctor install row shows the same label.
- [Install script](./install-sh.md): `install.sh` installs the release with uv, checks uv's version, repairs a release install and refuses a source install.
- [Setup](./setup.md): `hage setup` runs the automatic fixes of `hage doctor` for the agents the machine has (adapters with npm, Node.js, hooks, Toad, update check, LaunchAgents), asks before a change outside hage's folders, and prints what is left for the person; absent agents are "not installed".
- [Version mismatch](./version-mismatch.md): the installed hage differs from the running daemon; one CLI line and a Needs you problem, until a restart.
- [Update notice](./update-notice.md): a newer hage is out: one CLI line, a closable Needs you notice, the doctor row, and the off switches.
- [Daemon LaunchAgent](./daemon-launchd.md): `hage daemon install` is refused in a verify instance; so is `hage daemon uninstall`, which calls no `launchctl` and keeps the plist (a fake `launchctl`).
- [Daemon and web control](./daemon-control.md): `hage daemon start|stop|restart|status` and `hage web start|stop|restart|status`; a `--port` outside 1 to 65535 is refused; a stop leaves the mark that stops every command from starting the daemon.
- [Web LaunchAgent](./web-launchd.md): `hage web install` is refused in a verify instance; so is `hage web uninstall`, which calls no `launchctl` and keeps the plist (a fake `launchctl`).
- [Uninstall](./uninstall.md): `hage uninstall` stops hage, removes what it wrote into each agent, and removes the tool; a dry run lists it.
- [Toad views](./toad-views.md): the Conversation tab and Watch in Herdr show a session in Toad; a closed tool card builds its content when it opens.
- [Page socket](./page-socket.md): the page's calls, events and journal follows on one WebSocket; an open does not wait behind slow polls.
- [Update restart](./update.md): `hage update` holds new prompts, waits for busy sessions, restarts hage and resumes the sessions it interrupted; `hage update --check` shows the plan without changing anything, and `hage update` says "up to date" when there is nothing to do.
- [Upgrade install](./upgrade.md): `hage update` installs the new code per install channel, upgrades the Toad and pi-acp pins, and rolls back a new hage that does not start.
- [Search](./search.md): `hage search` prints hits by section with a key; `index` takes an On disk session into the index set, and `resume` adopts it and resumes it with a model and effort; the ⌘K Palette searches from hage web.
- [Scheduler](./scheduler.md): `hage schedule` adds, lists, runs now, cancels, deletes and switches the schedules; a run in progress blocks a second run now; the Schedules view in hage web shows and edits them.
- [Doctor problems](./doctor.md): `hage doctor --problems` lists only the failing and warning rows, and the rows an update leaves: a PARTIAL claude hook, an old Watch view, the Toad and pi-acp pins, and the install row.
