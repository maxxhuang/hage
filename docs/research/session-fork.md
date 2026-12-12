# Session fork, per agent

Measured or read on 2026-10-04 for the side-session effort. A **fork** makes a new agent session
whose context is a copy of an existing conversation. The source transcript is not written.
How each fork behaves for a mid-turn or foreign parent, and what hage can drive after it, is in
[native-fork.md](native-fork.md) (2026-10-10).

| Agent | Fork over ACP | Fork from the CLI |
|---|---|---|
| claude | Yes. `claude-agent-acp` 0.79.0 advertises `sessionCapabilities.fork` and routes `session/fork` to `unstable_forkSession`, which calls the Agent SDK's standalone `forkSession()` (`dist/fork-session.js`). An optional fork point (`_meta.jetbrains.air.fork`) becomes `upToMessageId`. The reply holds only the new `sessionId`; the client must then resume or load it. | Yes, measured on 2.1.285: `--fork-session` with `--resume` or `--continue`. |
| omp | Yes. `omp acp` 17.4.0 advertises `fork` and calls its own `session.fork()` (`src/modes/acp/acp-agent.ts`). It refuses while a prompt runs and before the source session is persisted. | Yes: a `--fork <value>` flag that `--help` does not list, and the `/fork`, `/branch` and `/tree` slash commands. |
| pi | No. pi 0.80.3 has no ACP (measured: no ACP code in its `dist/`). | Yes, measured: `--fork <path\|id>`, and `/fork`, `/clone`, `/tree`. |
| agy | No ACP. | No flag; `/fork` exists only in the TUI. See [agy-column.md](agy-column.md). |

## Caveats

- The Python SDK that hage pins (`agent-client-protocol==1.0.0rc1`) has `fork_session()` →
  `session/fork`, and its schema marks the capability **UNSTABLE**. Check
  `sessionCapabilities.fork` before the call.
- "The source transcript is not written" is read from the API shape. [native-fork.md](native-fork.md)
  measured it for claude (sha1), and found one omp case that writes a stub at the source path.
- The `claude-agent-acp` source read was the copy in the npx cache. That hage runs that exact build
  is not confirmed.
