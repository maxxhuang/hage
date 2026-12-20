# opencode: its column in the support matrix

> Research for ticket [#991](https://github.com/maxxhuang/hage/issues/991), part of map
> [#990](https://github.com/maxxhuang/hage/issues/990). Measured on this machine (macOS, arm64) on
> 2026-12-21 against `opencode v2.6.6` (`~/.opencode/bin/opencode`, the official installer). It
> covers the Discovery and reading rows and the Terminal and web rows of Part 2 of
> [`adding-a-coding-agent.md`](../agents/adding-a-coding-agent.md), and the non-ACP Control rows
> (sign-in, resume, fork, shell env). `opencode acp` (#992) and OpenCode's plugins, hooks and
> skills (#993) have their own tickets.

Each fact has a tag:

- **[M]** measured here on 2026-12-21 with `opencode v2.6.6` (the command or the table is given).
  All real turns ran in scratch folders, with a scratch `XDG_CONFIG_HOME`, `XDG_DATA_HOME`,
  `XDG_STATE_HOME` and `XDG_CACHE_HOME`, and `--standalone`, `acp` or a private `serve`. No run
  joined or replaced the user's shared service.
- **[S]** read from the v2.6.6 source tree (tag v2.6.6), read 2026-12-21. Paths are under
  `packages/`.
- **[D]** read from the opencode.ai docs.

Placeholders: `~` is the home folder, `<ses-id>` is a session id (`ses_…`), `<msg-id>` a message id
(`msg_…`), `<uuid>` a Claude Code session uuid, `$XDG_DATA_HOME` defaults to `~/.local/share`,
`$XDG_STATE_HOME` to `~/.local/state`, `$XDG_CONFIG_HOME` to `~/.config`.

## Facts that change the plan

(filled below as the facts are measured)

## Summary

(filled at the end)

## 1. Version, executable, paths (concern 9)

- **[M]** `opencode --version` → `opencode v2.6.6`. The binary is one executable (a Bun single-file
  build; its stack traces name `/$bunfs/root/chunk-….js`).
- **[M]** `opencode debug paths` prints every folder. With the four XDG variables set to scratch
  folders:

  | Name | Path |
  |---|---|
  | data | `$XDG_DATA_HOME/opencode` |
  | cache | `$XDG_CACHE_HOME/opencode` |
  | config | `$XDG_CONFIG_HOME/opencode` |
  | state | `$XDG_STATE_HOME/opencode` |
  | tmp | `/private/tmp/opencode` (not moved by XDG) |
  | bin | `$XDG_CACHE_HOME/opencode/bin` (downloaded helpers: `opencode-pty`) |
  | log | `$XDG_DATA_HOME/opencode/log` (`opencode.log`, one file for every process of the home) |
  | db | `$XDG_DATA_HOME/opencode/opencode.db` |

  So the four XDG variables isolate the store, the config, the service registration and the log
  (concern 6). `home` stays the real `~`, which the claude-agent provider uses (§3).
- **[S]** `cli/src/database-path.ts`: the store file is `$OPENCODE_DB` when set (`:memory:` is
  allowed; a relative name resolves under the data folder), else `opencode.db` for the channels
  `latest`, `dev`, `beta`, `next`, `prod` (or with `OPENCODE_DISABLE_CHANNEL_DB=1`), else
  `opencode-<channel>.db`.
- **[M]** The CLI log line `cli starting` records `version`, `channel=latest` and the full argv
  (the prompt text too) for every command.
