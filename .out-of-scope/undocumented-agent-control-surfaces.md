# Experimental or undocumented agent control surfaces

hage controls an agent only through a documented route: ACP, stream-json, app-server, hooks and
the records on disk. These are out of scope as a control route:

- agy: the per-process gRPC "language server" and the `--remote-control` daemon.
- codex: `codex cloud`, the `remote-control` and `exec-server` daemons, the shared app-server
  daemon as a control surface, and the Desktop app.
- A codex question on a session that hage did not create. codex writes it to no record and no
  hook, so hage cannot see it.

Reading what a shared daemon holds, to show its sessions, is in scope.

## Why this is out of scope

An experimental or undocumented interface can break on any agent update, without a notice. hage
would fail silently in front of the user.

## Prior requests

- #95: Full agy support
- #374: Full codex support
