# omp gate coverage: subagents and the main agent

> Research for ticket [#67](https://github.com/maxxhuang/hage/issues/67), part of map
> [#60](https://github.com/maxxhuang/hage/issues/60). Read and measured on 2026-10-08 against
> `omp` 17.4.0 (`~/.bun/install/global/node_modules/@oh-my-pi/pi-coding-agent`, below `src/`).
> Evidence for S13: branch `task/ask-lifecycle-tests`, `docs/testing/results/acp-A.md` (omp S13).

Each fact has a tag:

- **[S]** read in the omp source (file and line are given).
- **[M]** measured on this machine (the probe is given).
- **[I]** inferred from [S] and [M]. Not measured.

## Answer

| Question | Answer |
|---|---|
| Why did the S13 subagent run `bash` with no ask? | omp gives every subagent its own settings with `tools.approvalMode: "yolo"` and no client bridge. A subagent never sends `session/request_permission`, in every hage mode. **[S]** **[M]** |
| What does omp gate on surface A, main agent? | Only `bash`, `delete`, `move`, and `edit` when the patch deletes or moves a file. Every other tool runs with no ask. **[S]** |
| Is that only "ordinary file writes"? | No. `eval` (Python/JS code, with `subprocess`), `task` (starts a subagent), `browser`, `computer`, `gh` writes, MCP tools, `write` and `read` on an `ssh` target are also not gated. **[S]**; `eval` **[M]** |
| Which hage modes? | `default` and `plan`: the gate above, main agent only. `auto`: no gate. Subagents: no gate in any mode. **[S]** |
| Correct declared gate | `coverage="partial"` stays. The note must change (see "Proposed gate text"). |

## 1. Why the subagent is not gated

- omp gates over ACP in one place only: a `Proxy` on `execute` that
  `SessionTools.#wrapToolForAcpPermission` puts on a tool (`session/session-tools.ts:625-722`)
  **[S]**. It returns the tool unwrapped when one of these is true:
  1. The session has no client bridge with `requestPermission` (`:626-628`).
  2. The tool name is not in `PERMISSION_REQUIRED_TOOLS` (`:629`).
  3. `#isExplicitAutoApproveMode()` is true: the `autoApprove` flag, or `tools.approvalMode`
     is *configured* to `yolo` (`:632-636`, `:724-730`).
- The ACP agent sets the client bridge only on the session it creates
  (`modes/acp/acp-agent.ts:1137`, `session.setClientBridge(createAcpClientBridge(...))`) **[S]**.
  `task/` never calls `setClientBridge` (grep: 0 hits) **[S]**.
- A subagent session gets isolated settings with `"tools.approvalMode": "yolo"`
  (`task/executor.ts:896-900`, `createSubagentSettings`). The comment says: "Subagents run
  headless — there is no UI to confirm prompts against, so the parent task approval is the
  authorization boundary." It also gets `hasUI: false` (`task/executor.ts:3108`) **[S]**.
- So two of the three skip conditions are true for each subagent. Its `bash` is never wrapped
  **[S]**. This agrees with S13: `bash` ran, `s13.txt` exists, 0 asks **[M]** (acp-A.md, omp S13).
- "The parent task approval is the authorization boundary" is false over ACP: `task` is not in
  `PERMISSION_REQUIRED_TOOLS`, so the parent's `task` call is not gated either **[S]**. S13 had
  0 asks in total, so neither the `task` call nor the subagent's `bash` asked **[M]**.
- The only stop that is left in a subagent is a user policy in `~/.omp` config:
  `tools.approval.<tool>: deny` blocks the call; `prompt` fails the call with "requires approval
  but no interactive UI available", because `hasUI` is false
  (`extensibility/extensions/wrapper.ts:306-320`, `tools/approval.ts:146-174`) **[S]**. Neither
  reaches hage as an ask. Not measured.

## 2. What the main agent gates

- `PERMISSION_REQUIRED_TOOLS = { bash, edit, delete, move }`
  (`session/acp-permission-gate.ts:8-13`) **[S]**.
- `getPermissionIntent` returns no intent for an `edit` that is not a delete or a move, and the
  proxy then runs the tool with no ask (`acp-permission-gate.ts:102-104`,
  `session-tools.ts:647-650`) **[S]**.
- The tier gate (`tools/approval.ts`, run in `ExtensionToolWrapper`) does not help on the ACP
  path with hage's argv. The schema default of `tools.approvalMode` is `yolo`
  (`config/settings-schema.ts:3791-3794`), so `resolveApproval` allows every tier that has no
  tool or user policy (`approval.ts:156-174`) **[S]**.
- So these tools run with no ask in hage `default` and `plan` (tier from the tool's own
  `approval`) **[S]**:

  | Tool | Tier | What it can do |
  |---|---|---|
  | `eval` | exec (`tools/eval.ts:296`) | runs Python/JS/Ruby/Julia code, so also any process |
  | `task` | exec (`task/index.ts:502`) | starts subagents, which are not gated at all (section 1) |
  | `browser` | exec (`tools/browser.ts:141`) | drives a browser |
  | `computer` | per call (`tools/computer.ts:91`) | desktop control |
  | `gh` | exec for write ops (`tools/gh.ts:196-199`) | writes to GitHub |
  | `vibe`, `security_scan` | exec (`tools/vibe.ts:105`, `tools/security-scan.ts:107`) | worker sessions, scans |
  | `read`, `grep` on an `ssh` path | exec (`tools/read.ts:578-581`, `tools/grep.ts:906-909`) | remote access |
  | MCP tools | write (`mcp/tool-bridge.ts:467`) | anything the server does |
  | `write`, `edit` (not delete/move), `ast_edit` | write | file create and rewrite (known) |

- **[M] `eval` runs code with no ask.** Probe: scratch daemon (`HAGE_INFERENCE=off`,
  `HAGE_HOME=.`), `hage new --agent omp --mode default` (it printed
  `gate=partial: omp gates bash, delete and move; …`), prompt "use ONLY the eval tool:
  `open('ev.txt','w').write('from-eval'); subprocess.run(['touch','ev2.txt'])`".
  Result: `stopReason=end_turn`; omp transcript has one `eval` call
  (`tool_execution_start` 15:10:54.087Z, `toolResult` 15:10:54.223Z); `ev.txt` and
  `ev2.txt` exist; the `ask` table has 0 rows. Control in the same session: a `bash`
  `touch b.txt` raised ask `a_1c0f615b6b96` (`execute`, four options); I denied it.
- So in hage `default` mode, a process can start with no ask through `eval` or through `task`.
  The note "omp gates bash" reads as "shell commands ask", and that is false **[I]**.

## 3. By hage mode

| hage mode | argv | Main agent | Subagent |
|---|---|---|---|
| `auto` | `acp --approval-mode=yolo` | nothing gated (S7 **[M]**) | nothing gated **[S]** |
| `default` | `acp` | `bash`, `delete`, `move`, `edit` delete/move **[S]** **[M]** | nothing gated **[S]**, S13 **[M]** |
| `plan` | `acp` (+ ACP mode `plan`) | as `default` **[S]** | nothing gated **[S]** |

Side finding **[S]**: hage's gated modes omit `--approval-mode`, so the gate depends on the
user's omp config. If `~/.omp/agent/config.yml` sets `tools.approvalMode: yolo`,
`#isExplicitAutoApproveMode()` is true and hage `default` has **no** ACP gate. The current
config has no such key, so today this does not occur. The adapter docstring for `_argv` names
this choice. A non-yolo `--approval-mode` would also turn on the tier gate in the main agent,
which asks through ACP elicitation, not `session/request_permission` (`acp-agent.ts:2320`).
hage does not answer elicitation. Not measured.

## Proposed gate text

`OmpAdapter.gate(mode)` for `default` and `plan`:

```python
Gate(coverage="partial", note=UNGATED_NOTE, standing_grant="per-tool")

UNGATED_NOTE = (
    "omp asks only for bash, delete and move (and an edit that deletes or moves);"
    " eval, task, browser, MCP and file writes run with no ask,"
    " and a subagent runs every tool with no ask"
)
```

`coverage` stays `partial`: some calls are gated, and the main-agent `bash` ask is real.
`none` would hide the asks that do come. A new value is not necessary.

## UI and doc claims to fix

These claims are built on the old note. None is changed in this branch.

| Place | Claim now | Fix |
|---|---|---|
| `app/src/hage/adapters/omp.py:14-16` (module docstring) | "`bash`, `delete` and `move` are routed to the gate … creating or rewriting a file asks nobody" | add `eval`/`task`/MCP and subagents |
| `app/src/hage/adapters/omp.py:70-74` (`GATED_TOOLS`, `UNGATED_NOTE`) | "omp gates bash, delete and move; an ordinary file write is never gated, in any mode" | the proposed text |
| `app/src/hage/adapters/base.py:147-155` (`Gate` docstring) | "`omp` routes `bash`, `delete` and `move` but lets an ordinary file write run untouched" | say "and many exec tools, and all subagent calls" |
| `app/src/hage/daemon.py:1643-1645` (`_gate` docstring) | "`omp` in a gating mode stops every shell command and no file write at all" | false: `eval` and subagents start processes with no ask |
| `app/src/hage/adapters/claude.py:72-73` (comment) | "Unlike `omp`, there is no tool the gate cannot see" | true for claude; keep, but the omp contrast is now wider |
| `app/src/hage/cli.py:99-103` (`hage new`), `:491-504` (`hage ls` `gate=` column + note) | print `UNGATED_NOTE` | follows the new note; no code change |
| `app/src/hage/web/static/fleet.js:537` (session detail "gate" row) | shows `coverage — note` | follows the new note; no code change |
| `app/README.md:348-355` ("What the gate covers is not what the mode is called") | "`omp` routes `bash`, `delete` and `move` …" | add the exec tools and subagents |
| `app/tests/test_adapter_seam.py:191-196` | asserts `"file write" in note` | add asserts for `subagent` and `eval` |
| `docs/agents/adding-a-coding-agent.md:296` ("Gate coverage" row, omp) | "`partial`: an ordinary file write is never gated" | the proposed text; add a checklist step "check that subagent tool calls reach the gate" |
| `docs/testing/ask-lifecycle-scenarios.md` S13 (branch `task/ask-lifecycle-tests`) | "ask raised inside a subagent … closes as S4 / S1" | for omp, expect "no ask" and the declared note says so (acp-A.md gap 5) |

## Build work (ticket candidates)

1. Change the omp gate note and the claims above (small, one change). Add the S13 row for omp as
   "no ask expected; the declared gate says so".
2. Decision (side finding): hage `default` leaves the gate to the user's omp config. Decide
   whether hage must warn (in `hage doctor` or `hage new`) when `~/.omp` config sets
   `tools.approvalMode: yolo`, because then `default` has no gate at all.
3. Not hage's to fix: omp has no switch that gates subagent calls over ACP. A user
   `tools.approval.<tool>: prompt` makes a subagent call fail (no UI), not ask. If Max wants
   subagent calls gated, that is an upstream request to oh-my-pi.
