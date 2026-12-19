# Proving that a socket caller is the human

hage does not prove that a caller on its daemon socket is the human. A caller that hage
identifies as an agent session (by its session variable, or by its process) gets the grant
check and is refused the human-only writes. A caller that hage cannot identify counts as the
human. A request to refuse that caller, or to make it prove that it is a human shell, is out of
scope.

This includes the human-only writes of the Assistant: the switch **Acting for you** (the core
setting `assistantActing`, through `settings.acting` or `settings.set`), the acting limits
(`assistantActingMaxInRow`, `assistantActingDelaySeconds`), and the acting rules
(`ext.assistant.setActingRules` and `addActingRule`, also through `extensions.fromWeb`).

## Why this is out of scope

The daemon socket, the settings file and the store belong to one user on one machine. A check on
the socket cannot stop a process of that user that wants to act as the human. That process can
write the files directly:

- The acting switch and the acting limits are in `$HAGE_HOME/daemon-settings.json` (the limits
  under `extensions.assistant`). The daemon reads `assistantActing` from that file at each check.
- The acting rules are in `hage.db` (the `extension_state` table, extension `assistant`,
  key `acting`).

So a stricter socket check gives no real protection against a hostile agent. It also needs a
proof of a human shell that hage does not have. The grant check is there to stop a careful agent
that uses the `hage` command, and it does that. [ADR 0006](../docs/adr/0006-the-assistant-may-answer-a-question-ask-under-an-acting-rule.md)
says that an agent session cannot write or turn on an acting rule; that holds for every caller
that says who it is.

`hage doctor` lists the gap under **Check the access level of each command from an agent
session** (`agent-grant-check`), and `app/README.md` names it under **Known gap**.

## Prior requests

- #521: refuse socket clients that do not say who they are, for human-only writes
