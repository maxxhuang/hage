# Changelog

## v0.1.0

The first release of hage on PyPI.

hage is a daemon that owns your coding-agent sessions, a CLI that talks to it, and a browser page
(`hage web`) that shows the fleet. It runs on macOS and Linux.

- Create, prompt, steer, cancel, stop and resume sessions of claude, omp, pi, agy, codex, cursor
  and opencode, from one CLI or from `hage web`.
- Answer the permission requests and the questions of your agents in one list: `hage pending` and
  `hage allow`, or `hage web`.
- See and answer the sessions that you start in a terminal: `hage hook install --agent <agent>`.
- Group sessions by task, across repos and worktrees.
- Continue the sessions that a daemon stop ended: `hage resume --interrupted`.
- Run a prompt, a new session, a message or a command on a clock with schedules.
- Install with `install.sh`, see what is missing with `hage doctor`, move to a newer release with
  `hage update`, and remove hage with `hage uninstall`.

Install:

```sh
curl -LsSf https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh
```
