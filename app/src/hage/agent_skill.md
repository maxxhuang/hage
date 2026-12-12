---
name: hage
description: The hage CLI, which runs and tracks the coding-agent sessions on this machine. Use to learn your own hage session (`hage whoami`), list or read other sessions, message one, name your session or its task, or start and prompt sessions.
---

# hage

hage runs and tracks the coding-agent sessions on this machine. You use it through the `hage`
CLI. In the commands below, `<s>` is a session id or name.

## Start here

1. Run `hage whoami`. It prints your session id, name, task and the access levels that are on.
   It works whatever levels are on.
   When it cannot tell which session you are, it prints the fix: do it.
2. Before you use a command, run `hage <cmd> --help` and use the flags it lists. Add `--json`
   where `--help` offers it.

## Commands by access level

The human switches each level on or off. hage refuses a command whose level is off and says
why. Tell the human the reason and stop there.

- Read: `hage ls`, `hage read <s>`, `hage activity <s>`, `hage subagents <s>`, `hage pending`,
  `hage show <ask id>`, `hage task ls`, `hage task show <task>`.
- Talk: `hage message send <s> "<text>"`, `hage message reply <id> "<text>"`. Run
  `hage message help` for the rest.
- Organise, on your own session and its task: `hage name <s> <name>`, `hage describe "<text>"`,
  `hage task new "<description>"`, `hage task rename <task> <name>`,
  `hage task set <task> --description "<text>"`, `hage assign <s> <task>`.
- Drive (off by default): `hage new --agent <agent> --name <name>`, `hage prompt <s> "<text>"`,
  `hage stop <s>`.
- Schedules (`hage schedule help`): read them with `ls`, `show`, `runs`; add a message schedule at Talk;
  add a prompt or spawn schedule, or `edit`, `pause`, `resume`, `run now`, `cancel` or `ask-cancel` one, at Drive.
  Never name a bypass permission mode (`bypassPermissions`, `yolo`) for a spawn; only the human may.

## Examples

```sh
hage ls --json                   # the sessions, grouped by task
hage read reviewer               # what session "reviewer" wrote since your last read
hage read reviewer --rewind      # read it again from the start
hage task new "Fix the CSV parser"
```

## Facts to know

- `hage read` gives an agent at most 16 KiB for each call. When its last line says that more
  remains, run the same command again.
- `hage show` takes an ask id from `hage pending`, not a session.
- A name or task can change after your session starts. Run `hage whoami` again for the current
  ones.
