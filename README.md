# hage

Create, prompt, monitor and manage coding-agent sessions, grouped by task.

hage is a daemon that owns your coding-agent sessions, a CLI that talks to it, and a browser page
(`hage web`) that shows the fleet. One seam drives seven agents: claude, omp, pi, agy, codex,
cursor and opencode.

![hage web: four sessions in a fleet; one waits on you for permission to edit files](docs/assets/hage-web.png)

## Why hage

- **One place for every session.** Create, prompt, steer, cancel, stop and resume sessions of
  different agents from one CLI or one browser page.
- **Asks come to you.** A permission request or an agent's question waits in one list. Answer it
  with `hage pending` and `hage allow`, or in `hage web`. Only the human answers; an agent session
  cannot.
- **It sees the sessions it did not start.** hage finds the agents that you start in a terminal,
  reads their transcripts, and answers their asks through a hook.
- **Grouped by task.** A task groups sessions across repos and worktrees. A session can spawn a
  child as a fork or from a hand-off.
- **Durable.** Each session has a journal that a view can replay. After a daemon stop,
  `hage resume --interrupted` continues the sessions that the stop ended.
- **Schedules.** Run a prompt, a new session, a message or a command on a clock, with no one
  watching. A schedule never answers an ask, and nothing fires while the daemon is down; on macOS,
  `hage daemon install` keeps the daemon up.

## Supported agents

| Agent | How hage drives it | Resume | Asks that hage answers |
|---|---|---|---|
| claude (Claude Code) | ACP, through `claude-agent-acp` | yes, and fork | its sessions: the ACP gate in a gating mode; your own sessions: a hook |
| omp (oh-my-pi) | ACP, with `omp acp` | yes, and fork | its sessions: the ACP gate (`bash`, `delete`, `move`); your own sessions: the hook only observes |
| pi | ACP, through the third-party `pi-acp` | yes | its sessions: hage's gate extension in `default` mode; your own sessions: none |
| agy (Antigravity CLI) | `agy` stream-json, no ACP | yes; a cancel restarts the process | a hook that decides first, for its sessions and your own |
| codex (OpenAI Codex CLI) | `codex app-server` | yes, and fork | its sessions: the app-server gate in `default` mode; your own sessions: a hook |
| cursor (Cursor CLI, `cursor-agent`) | hage reads its chats and creates, prompts, cancels and resumes its own sessions over `cursor-agent acp` | yes (`session/load`); no fork | its sessions: the ACP gate (Allow or Deny) in `default`, and the plan's Question (Approve or Reject); your own sessions: a hook that reports tool events and the standing text, and asks nothing (`hage hook install --agent cursor`) |
| opencode | hage reads its sessions from its store, and creates, prompts, cancels and resumes its own sessions over `opencode acp`, in hage's own OpenCode folders | yes, and fork, for its own sessions | its sessions: the ACP gate (Allow or Deny) in `default` and `plan`, and its question tool as a Question; your own sessions: hage's optional plugin, beside OpenCode's own dialog (`hage hook install --agent opencode`) |

hage installs no agent. `hage doctor` lists the agents and tools that are missing, what you lose
without each, and the command that installs it. The full matrix is in
[`docs/agents/adding-a-coding-agent.md`](docs/agents/adding-a-coding-agent.md).

## Install

hage runs on macOS and Linux. The installer uses [uv](https://docs.astral.sh/uv/) (it installs a
pinned one if you have none), and uv gets Python 3.14 for hage.

```sh
curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh
```

The installer ends with `hage setup`. It sets hage up for the agents you have, asks before each
install outside hage's own folders, and lists what is left; `HAGE_NO_SETUP=1` skips it.

A contributor installs from a checkout instead, with `uv tool install --editable hage/app` (it
needs `git`). If your shell does not find `hage`, run `uv tool update-shell` and open a new
shell. [`app/README.md`](app/README.md) gives the verify-first form, the packages for each
platform, the agent installs, and how to upgrade with `hage update`.

## Quick start

```sh
hage doctor                                   # what is missing, what you lose, and the fix
hage hook install --agent claude              # see and answer sessions you start yourself
hage new --agent claude --cwd ~/src/my-app    # start a session; prints its id
hage prompt <id> "what changed in this repo?" --watch
hage pending                                  # the asks that wait on you
hage web                                      # the fleet in your browser
```

The first command starts the daemon. `<id>` can also be a session name or a unique id prefix.

## Docs

- [`app/README.md`](app/README.md): the full guide. Commands, configuration, extensions, the
  browser view, and the permission and approval path.
- [`CONTRIBUTING.md`](CONTRIBUTING.md): how to report a bug, propose a change and send a pull
  request.
- [`GLOSSARY.md`](GLOSSARY.md): the domain terms (session, task, ask, fleet).
- [`docs/adr/`](docs/adr/): the decisions that are hard to reverse.
- [`docs/`](docs/): guides for agents, explainers, research notes and test plans.

## For coding agents

- Read [`AGENTS.md`](AGENTS.md) before you change the code. It gives the commands, the layout
  and the git rules. Scoped files in [`app/src/hage/extensions/`](app/src/hage/extensions/AGENTS.md)
  and [`app/tests/`](app/tests/AGENTS.md) add rules for those folders.
- Read [`CONTRIBUTING.md`](CONTRIBUTING.md) before you open an issue or a pull request. hage
  accepts a pull request only for an issue that is marked ready.
- Work comes from the [issue tracker](https://github.com/maxxhuang/hage/issues). Refer to an
  issue as `(#N)`, never with a close keyword.
- To prove a change end to end, use the `verify` skill (`.agents/skills/verify/`). It starts an
  isolated hage from your worktree, and never touches your own `~/.hage` daemon.

## Development

hage is a [uv](https://docs.astral.sh/uv/) project in `app/`. The root
[`justfile`](justfile) runs the checks from the repo root:

```sh
just check        # lint, test, JS tests, private-data scan, advisory concern lint; run before you commit
just check-docs   # lint, shellcheck, scan, concern lint and the doc and skill tests; for a docs-only change
just test         # the default pytest suite, on 4 workers; arguments go to pytest
just test-fast    # the same without the slow Toad subprocess tests
just test-js NAME # one JS test file, app/tests/js/NAME.test.js
just test-real    # also the tests that drive real agent binaries
just fmt          # ruff format and ruff check --fix
just concerns     # the cross-cutting concerns and the docs that the diff against main touches
just concern-lint # the advisory hazard lint on the lines a diff adds (prints hits, never fails)
just ask-accuracy # the Session ask accuracy checks on a store copy (real model calls)
just ask-lifecycle-home # the ask-lifecycle scratch home: makes it, prints the one-time sign-in steps
just release X.Y.Z # cut a release: draft the changelog, then commit and tag (docs/agents/releasing.md)
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs the lint, the pytest suite, the
JS tests and the private-data scan, and lints the workflow files with actionlint and zizmor (the
`workflows` job), on each push to `main` and on each pull request.

## Security

To report a vulnerability, and to read the threat model, see [`SECURITY.md`](SECURITY.md).

## License

hage is under the MIT license. See [`LICENSE`](LICENSE). hage web bundles the Roboto Mono font,
which is under the Apache-2.0 license (`app/src/hage/web/static/fonts/LICENSE.txt`).
