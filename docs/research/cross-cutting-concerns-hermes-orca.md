# Cross-cutting concerns for agents: Hermes Agent, Orca and hage

> Written 2026-12-05. Read only. Sources: the repos' own files, read from shallow clones.
> No script from a cloned repo was run.
>
> - Hermes Agent: `github.com/NousResearch/hermes-agent` at commit `2e446270eafea372935d0942f71bdcdd938fa1e1`.
> - Orca: `github.com/stablyai/orca` at commit `029819796e62679f9beee8d406028a1985012f56`.
> - hage: this repo at commit `fec4056f`.
>
> A path tagged `hermes:`, `orca:` or `hage:` is relative to that repo's root at that commit.
> The simplified explainer is
> [`docs/explainers/cross-cutting-concerns-hermes-orca.html`](../explainers/cross-cutting-concerns-hermes-orca.html).

Question: do Hermes Agent and Orca keep an agent-facing document for cross-cutting concerns or for
architecture? How does hage do it today? What can hage take from them?

## Summary

1. **Neither repo has a list of cross-cutting concerns with a trigger and an action for each.**
   Both put their concerns into a short root `AGENTS.md` and route to area docs.
2. **Hermes** has the strongest machinery. The root `AGENTS.md` is a hub with two named
   invariants, a contribution rubric, "rules that apply everywhere" and a routing table to 15
   area `AGENTS.md` files. Most rules carry a lint rule id (`HX001` to `HX018`), and CI enforces
   them. A script caps the size of every `AGENTS.md` and of every root-to-area chain.
3. **Orca** has a 61-line `AGENTS.md` with a 4-item "First Class Citizens" list (cross-platform,
   remote hosts, mobile, folder workspaces) that "every change must consider", and a "Footguns"
   section. Each item points to a reference file in `docs/agents-md-refs/`. Enforcement is by
   path-selected ratchet scripts, a PR template with a required Performance and Risk section, and
   a CI check on the Performance answer.
4. **hage is ahead on the concern list itself.** `docs/agents/cross-cutting-concerns.md` has 42
   concerns, each with a trigger and an action, and a 3-step protocol (start, implement and
   verify, recheck at handoff). It has grown from 10 to 42 concerns in 117 commits since
   2026-10-17.
5. **hage is behind on enforcement.** Nothing checks that an agent read the list, recorded its
   matching concerns, or rechecked them. The PR template does not name it. CI runs ruff, pytest,
   node tests, the leak scan and the workflow lints, and no concern-specific guard with a rule
   id. Some concerns have a guard test (`test_agent_guards.py`, `test_extension_load.py`).

## 1. Hermes Agent

### Identity

The repo `NousResearch/hermes-agent` describes itself as "a personal AI agent that runs one agent
core across a CLI, a TUI, an Electron desktop app, a web dashboard, ACP editors and a messaging
gateway" (`hermes:AGENTS.md` lines 12-14).

### Documents found

| Path | What it covers | Shape |
|---|---|---|
| `hermes:AGENTS.md` (170 lines) | Hub: two design invariants, contribution rubric, footprint ladder, dev environment, package shape, "Rules that apply everywhere", routing table | Prose bullets and one table |
| 15 area files: `hermes:agent/AGENTS.md`, `gateway/`, `cron/`, `hermes_cli/`, `hermes_platform/`, `plugins/`, `pm/`, `skills/`, `tests/`, `tools/`, `tui_gateway/`, `utils/`, `web/`, `apps/desktop/`, `apps/desktop/src/` | Area invariants, for example `hermes:gateway/AGENTS.md` § "Profile scope" (line 96) | Prose with bold rule names |
| `hermes:CONTRIBUTING.md` (1,093 lines) | Setup, skill vs tool, cross-platform rules (§ "Cross-Platform Compatibility", line 771), security, dependency pinning, PR process | Long prose, numbered "Critical rules" |
| `hermes:website/docs/developer-guide/architecture.md` | System overview, data flow, subsystems, a "Design Principles" table (line 263: prompt stability, observable execution, interruptible, platform-agnostic core, loose coupling, profile isolation), file dependency chain | Prose and tables |
| `hermes:website/docs/developer-guide/` (about 70 files) | Long-form area docs: `agent-loop.md`, `gateway-internals.md`, `codebase-ownership.md` and more | Prose |
| `hermes:website/docs/developer-guide/contributing.md` § "Repo-local review checklists: `.agents/checks/*.md`" (line 459) | Advice to Hermes users: keep one review checklist per concern, a trigger at the top, checks as verifiable actions | Prose. The Hermes repo has no `.agents/` folder itself. |
| `hermes:.github/PULL_REQUEST_TEMPLATE.md` | PR checklist, with "updated `CONTRIBUTING.md` or `AGENTS.md` if I changed architecture or workflows" and "considered cross-platform impact" (lines 60-61) | Checkboxes |

No `CLAUDE.md`, `.cursor/rules`, `.cursorrules` or `.github/copilot-instructions.md` is tracked
(`git ls-files` at the pinned commit). Hermes itself loads `AGENTS.md`, `CLAUDE.md` and
`.cursorrules` per directory as the agent moves into it (`hermes:agent/subdirectory_hints.py`
lines 1-5 and 20).

### How agents are told to use it

- "This root file is a hub ... Each area's `AGENTS.md` loads automatically when you work in that
  directory; read it before editing there" (`hermes:AGENTS.md` lines 3-4).
- Two invariants "are the lens for reviewing any change": prompt caching is sacred, and the core
  is a narrow waist (`hermes:AGENTS.md` lines 16-24).
- The rules apply to all code; there is no per-change trigger step and no handoff recheck.
- "Moving a symbol means fixing its docs in the same PR (search `website/docs`, `skills/`, every
  `AGENTS.md`)" (`hermes:AGENTS.md` lines 113-114).

### Enforcement

| Rule | Enforced by | Citation |
|---|---|---|
| Root `AGENTS.md` at most 12,100 chars; each root-to-area chain at most 30,600 chars; area file at most the loader's hint cap | `scripts/ci/check_agents_md_size.py`, in `scripts/check`, in CI `repo-guards.yml`, and in the pre-push hook when an `AGENTS.md` changes | `hermes:scripts/ci/check_agents_md_size.py` lines 1-27; `hermes:scripts/check` line 121; `hermes:.github/workflows/repo-guards.yml` line 153; `hermes:scripts/pre_push.py` lines 406-412 |
| "Rules that apply everywhere" carry lint ids: `HX001` no hardcoded `~/.hermes`, `HX003` no process identity from argv, `HX002`/`HX004`/`HX005`/`HX012` profile scope, `HX006` timeouts, and more to `HX018` | `scripts/code_health/config.py`; a finding is waived only by `# health: allow <RULE> -- <why>`, not by `# noqa` | `hermes:AGENTS.md` lines 70-72 and 120-129; `hermes:scripts/code_health/config.py` lines 98-187 |
| Profile-scope hazards on added lines | Advisory lint in CI that always exits 0; a reviewer reads each hit | `hermes:scripts/check_profile_scope_patterns.py` lines 1-19; `hermes:.github/workflows/lint.yml` line 86 |
| No new core/plugin crossings | `scripts/boundary_lint.py` with a baseline; fails the test suite | `hermes:AGENTS.md` lines 138-140; `hermes:tests/scripts/test_boundary_lint.py` |
| A new config key or slash command ships with docs | `tests/ci/test_docs_drift.py` (a ratchet: only new gaps fail) | `hermes:AGENTS.md` line 141; `hermes:tests/ci/test_docs_drift.py` lines 1-4 |
| Prompt surface does not change without review | Snapshot test plus a code-owner approval | `hermes:AGENTS.md` lines 26-28 |
| Cross-platform footguns | `scripts/check-windows-footguns.py`, in `scripts/check` and CI | `hermes:CONTRIBUTING.md` lines 776-778; `hermes:scripts/check` line 110 |

History: the GitHub API lists 173 commits that touch `AGENTS.md`, the oldest on 2026-02-03
(`gh api repos/NousResearch/hermes-agent/commits?path=AGENTS.md`).

## 2. Orca

### Identity

Three hints point to `github.com/stablyai/orca`. Its README calls Orca "Bots inside your agent IDE"
and an Electron desktop app (`orca:README.md` lines 1-26). The source publishes an agent hook
endpoint (`orca:src/shared/agent-hook-listener/transport/agent-hook-endpoint-file.ts`), and tests
use `ORCA_AGENT_HOOK_PORT`. `orca:package.json` has version `1.4.214`, a later version of the
`Orca.app` 1.4.152 on this machine. I found no other candidate, so I did not compare others.

### Documents found

| Path | What it covers | Shape |
|---|---|---|
| `orca:AGENTS.md` (61 lines) | Checks to run, repo rules (tests are the exception), design system, Electron UI validation, code style, **"First Class Citizens"**, **"Footguns"** | Short prose bullets |
| `orca:docs/agents-md-refs/` (7 files, 416 lines) | `cross-platform-support.md`, `git-workflow.md`, `test-antipatterns.md`, `component-fixtures.md`, `macos-daemon-tcc-attribution.md`, `electron-45-upgrade.md`, `protected-telemetry-milestones/` | One reference per concern, prose bullets |
| `orca:src/main/daemon/AGENTS.md` | Socket endpoint ownership: two invariants, why they exist, the protocol, "Traps That Already Cost Us" | Prose with quoted invariants |
| `orca:tests/AGENTS.md`, `orca:tests/e2e/AGENTS.md`, `orca:src/renderer/src/components/native-chat/composer/AGENTS.md` | Background app launch rules, E2E rules, composer rules | Short bullets |
| `orca:docs/STYLEGUIDE.md` | UI design system | Prose |
| `orca:.github/CONTRIBUTING.md` (73 lines) | Setup, code guidelines, checks before a PR | Prose |
| `orca:.github/pull_request_template.md` | ELI5, What Changed, Why, Visual Proof, Testing, **Performance** (required), **Risk** with level, AI disclosure, and "Ensure no issues in: Security, Cross-platform support (Linux, Windows, Mac), Remote SSH, Mobile, general backwards compatibility, performance" (line 67) | Sections and checkboxes |
| `orca:docs/agent-skill-sharing-implementation-checklist.md` | One feature's build status | A dated status checklist, not a standing rule |
| `orca:skills/*/SKILL.md` | Product skills for Orca users (for example `orchestration`), not developer guides | Skill files |
| `orca:.claude/settings.json`, `orca:opencode.json` | Enable a repo TypeScript LSP plugin for Claude Code and OpenCode | Config |

No `CLAUDE.md`, `.cursor/rules` or `.github/copilot-instructions.md` is tracked.

### The "First Class Citizens" list

`orca:AGENTS.md` lines 45-55:

> Every change must consider these areas:
> 1. Cross-Platform Support (mac/linux/windows) ... Before changing platform-specific code,
>    processes, shells, shortcuts, paths, or native modules, read `cross-platform-support.md`.
> 2. Remote hosts. Features should work locally and on remote hosts
> 3. Mobile
> 4. Folder Workspaces. Don't assume every workspace is a git worktree.

"Footguns" adds one trigger: "If changing code around `git`, `gh`, source-control, or review
behavior read `git-workflow.md`" (`orca:AGENTS.md` lines 57-61). Item 1 and the footgun have a
trigger and a linked file. Items 2-4 have no trigger, no action and no file.

### Enforcement

| Rule | Enforced by | Citation |
|---|---|---|
| One gate before push | `pnpm check:changed`: format, lint, typecheck, the tests that import the change, "and the ratchets your paths select"; a pass is cached | `orca:AGENTS.md` line 3; `orca:package.json` line 27; `orca:config/scripts/preflight/changed-checks/check-changed-selection.mjs` |
| Codebase invariants (main-process blocking calls, sync spawn, flaky test patterns, process boundaries, source budget) | 34 ratchet scripts named `check-*-ratchet.mjs`, found by file name | `orca:config/scripts/static-analysis/ratchet-runner/run-ratchets.mjs` lines 8-33 |
| PR Performance answer | CI job `PR description` fails a missing, empty or placeholder "None, because" answer. It says that a green result "does not assess the reasoning". | `orca:.github/workflows/pr-description.yml`; `orca:.github/scripts/check-pr-performance-section.mjs` lines 195-206 |
| Cross-platform | Windows typecheck parity and Windows/WSL E2E workflows | `orca:.github/workflows/windows-typecheck-parity.yml`, `windows-wsl-e2e.yml` |
| Remote, Mobile, Folder workspaces | No dedicated check found. The PR template asks the author to consider them. | `orca:.github/pull_request_template.md` lines 67 and 77 |

History: the GitHub API lists 100 or more commits that touch `AGENTS.md` (the paginated count
stopped at 100; I could not confirm the total).

## 3. hage today

### Mechanism

- `hage:AGENTS.md` § "Cross-cutting concerns": "Before changing code, and for every feature or bug
  fix with or without a ticket, read `docs/agents/cross-cutting-concerns.md` and identify the
  matching triggers. Before handing off, recheck the diff against the triggers, verify the
  matching actions, and update the checklist in the same change if you found a missing or stale
  concern."
- `hage:docs/agents/cross-cutting-concerns.md` (665 lines, 42 concerns). Each concern has a
  **Trigger** (when a change touches it) and an **Action** (what that change must do), with
  links to a source of truth. § "How to use this list" has 3 steps:
  1. **Start**: read the triggers, note each match and its action in the issue or work notes.
  2. **Implement and verify** each matching action in the same change; record why an action does
     not apply or a check cannot run.
  3. **Recheck at handoff** against the actual diff; name each concern's evidence or gap in the
     PR or handoff; add a missing concern or fix a stale one in the same change.
- Concerns delegate to dedicated checklists: concern 1 to
  `hage:docs/agents/adding-a-coding-agent.md` (1,734 lines, a Part 2 matrix per agent), concern 12
  to `hage:docs/agents/adding-a-hage-extension.md` and
  `hage:docs/agents/extension-migration-checklist.md`. Those docs name themselves "concern 1" and
  "concern 12".
- Scoped files: `hage:app/src/hage/extensions/AGENTS.md` (import boundary for built-ins),
  `hage:app/tests/AGENTS.md` (markers, daemon cleanup).
- Domain: `hage:GLOSSARY.md` (1,145 lines) and 15 ADRs in `hage:docs/adr/`;
  `hage:docs/agents/domain.md` says to read them before exploring.
- Skills: one repo skill, `hage:.agents/skills/verify/` (isolated hage to prove CLI and web
  behaviour). Concern 26 "Skills for every harness" governs skills.

### What it covers

The 42 concerns span: agent support and agent versions (1, 9, 11, 15, 20, 35, 40); outside
dependencies and `hage doctor` (2); terminal hosts and macOS/Linux (3, 10); daemon restart,
durability, stored data and retention (5, 38); test isolation and host state in tests (6, 29);
settings, CLI, web and page RPC (7, 8, 37); extensions (12); docs (13); privacy, private data,
licenses and security (14, 21, 22, 25); CI (23); agent access levels and acting as the human (24,
27, 33, 42); performance on the daemon loop (30, 31, 32); one-writer delivery (36); packaging and
upgrades (41).

### Enforcement

- **Automated, per concern:** some actions name a guard test, for example
  `hage:app/tests/test_agent_guards.py` (19 tests, "a new agent that misses a place fails here"),
  `hage:app/tests/test_extension_load.py` (built-ins import no core),
  the leak scan `scripts/check-private-paths.sh` (concern 21, in CI job "Private-data scan").
- **CI** (`hage:.github/workflows/ci.yml`): ruff check and format, shellcheck, pytest, node
  tests, the private-data scan, actionlint and zizmor.
- **Not enforced:** that an agent read the list, wrote down matching concerns, or rechecked at
  handoff. `hage:.github/pull_request_template.md` has Summary, Issue, Proof, Test plan and
  Agent and model; it does not name the concern list. No size cap on `AGENTS.md` or the concern
  list. No rule id per concern.

### Evolution

`git log --oneline -- docs/agents/cross-cutting-concerns.md` shows 117 commits. The file
started at `e3b64971` (2026-10-17, "Cross-cutting concerns: one list with a trigger and an action
per concern") with 10 concerns. Concern count by sampled commit: 13 at `9b0009b1` (10-24), 18 at
`92fbf7cd` (10-30), 20 at `31de4b21` (11-03), 24 at `195db18c` (11-08), 28 at `0a1fa67e` (11-17),
32 at `75f43e87` (11-28), 42 at `fec4056f` (12-05). The newest 30 commits:

```
f5cfef30 Require shared skill references and compatibility checks (#874)
155ba139 Show recent subagents on session nodes and read Cursor ACP child stores
3b5074b3 Merge origin/main into integ/780b; the store journal API takes level 122 (#868)
dd88dbda Cursor turn boundaries read the store's position off the loop (#869)
1c1f51ba Document the read path concern, the legacy journal and the cursor verify rows (#860, #865, #868)
580a4ab6 Docs: schedule sessions in the scheduler's labels, concern 33, README and SECURITY (#847)
a9bb4e14 Docs: the scheduler in the README, SECURITY, the concerns, the migration checklist and the agent guide (#644)
f2d0267c Merge 558-743-747-integ: hage web owns kept Toad views, ... (#743, #744, #745, #746, #747)
788253d2 Merge main into 558-743-747-integ
ed695b2d Daemon: hage daemon install and uninstall write the LaunchAgent that keeps the daemon up (#764)
43a4b345 Agent access: a command verb with no entry takes its method's level (#739)
75f43e87 The README says what a hidden view's latency measures, and points at the moved modules (#558)
f2c958ea The Toad memory limit comes from RAM, and hidden views are recycled (#747)
0f08c29b One Store._changed for the session.changed tells; freshById in session-list.js; ... (#733)
439d612a Merge branch '558-733-742-integ' into 733-fleet-events
a31f488a Open trace: wait for Toad's last paint mark; paint ends at #hage:ready; verify recipe (#742)
50298be1 Every fleet row field arrives by an event; the full read reports what it had to fix (#733)
9f82cfec Perf: the version and update notices are checked off the daemon loop (#730)
4b4eab59 Docs and Settings: search access rows, rescan level, stale closed built-in, tqdm, floors, the * level (#328)
61cbd90e Every test clears the supervisor env, and host inputs in tests become a cross-cutting concern
fe28efb7 Record the ungated update calls in concern 27 (#677)
bcae4055 hage doctor --problems, and the Toad, pi-acp and update checks (#685)
d4be2de3 A daemon that cannot get the lock does not shut down (#689)
63f7abfb Background jobs: review fixes (#369, #585, #586, #587)
152cb4de Merge build/369-background-job-signals into build/587-assistant-job (#587)
874abc22 assistant: the Running tier shows a running job (#587)
0a1fa67e background-jobs: a job rail and a Job glow on the session node (#586)
0bf73be2 background-jobs: running jobs on the session row (#585)
7a91f69d docs: grants.ALWAYS in concern 27 (#565)
bc31835a Merge origin/main into build/397-review-fixes
```

Most edits come with a feature commit, as step 3 of the protocol asks. The list grows by about one
concern every two days.

## 4. Comparison

| | hage | Hermes Agent | Orca |
|---|---|---|---|
| Named concern list | Yes: 42 concerns in `docs/agents/cross-cutting-concerns.md` | No list. 2 invariants plus "Rules that apply everywhere" in `AGENTS.md` | 4 "First Class Citizens" plus 1 footgun in `AGENTS.md` |
| Shape per concern | Trigger + Action + source of truth | Bold rule + seam to use + rule id | One line; 2 of 5 have a trigger and a ref file |
| When to read | Start of every change; recheck at handoff | Root always; area file when the agent enters the folder | "Every change must consider" |
| Record of matches | In the issue or work notes; named in PR or handoff | None | PR template "Notes" line and checkboxes |
| Routing to area docs | Concerns link to guides; 2 scoped `AGENTS.md` | Routing table to 15 area `AGENTS.md` and about 70 developer-guide docs | 4 nested `AGENTS.md`, 7 `agents-md-refs` |
| Self-update rule | Yes: add or fix a concern in the same change | Yes for moved symbols; PR checkbox for `AGENTS.md` | No |
| Size cap on agent docs | No | Yes, CI script per file and per chain | No |
| Rule ids and lint per rule | No | Yes, `HX001` to `HX018`, waiver needs a reason | Ratchets by file name, no ids in `AGENTS.md` |
| Path-selected checks | No (`just check` runs all) | Yes, pre-push picks guards by changed paths | Yes, `check:changed` picks tests and ratchets by paths |
| PR template ties to concerns | No | Partly (cross-platform, `AGENTS.md` checkboxes) | Yes (Performance, Risk, cross-platform/SSH/mobile checklist) |
| CI check on PR text | No | No | Yes, Performance answer |
| Architecture doc | ADRs (15) + glossary | `developer-guide/architecture.md` with a Design Principles table | None found beyond `AGENTS.md` and refs |

## 5. Ideas for hage

hage is ahead on the concern list: neither repo has triggers, actions and a handoff recheck. The
ideas below close the enforcement gap.

1. **Give each concern a guard id, and say in the concern which test or script enforces it.**
   Hermes binds each rule to a lint id (`HX001` and on) and a waiver with a reason
   (`hermes:AGENTS.md` lines 70-72). hage could add an **Enforced by** line to each of the 42
   concerns (a test path, a script, or "manual"). That shows at once which concerns rely only on
   memory. Candidates for a guard: concern 29 (host state in tests), concern 30 (loop-side disk
   and process work), concern 28 (standing text size, which already has a test).
2. **Add a size cap test for the always-loaded agent docs.** Hermes fails CI when `AGENTS.md` or a
   root-to-area chain exceeds its budget (`hermes:scripts/ci/check_agents_md_size.py`). hage's
   concern list is 665 lines and grows by about one concern every two days; a cap on `AGENTS.md`
   and a check that every concern has a Trigger and an Action line would keep it readable.
3. **Add a "Concerns" section to `.github/pull_request_template.md`.** Step 3 of the protocol
   asks to name each matching concern's evidence or gap "in the PR or handoff", but the template
   has no place for it. Orca shows the pattern: a required section and a small CI check that it
   is not empty or a placeholder (`orca:.github/scripts/check-pr-performance-section.mjs`), with
   an honest note that a green result does not assess the reasoning.
4. **Map file paths to concerns, and print the matches.** Orca's `check:changed` and Hermes'
   `pre_push.py` (lines 395-412) pick checks from the changed paths. A small `just concerns`
   recipe could map path globs to concern numbers (for example `app/src/hage/extensions/*/` to 1
   and 12, `app/tests/` to 6 and 29) and print the matching triggers for `git diff main...`. This
   makes step 1 and step 3 cheap and the same for every agent.
5. **Add an advisory diff lint for hazard patterns, as Hermes does for profile scope.**
   `hermes:scripts/check_profile_scope_patterns.py` prints hits on added lines and always exits
   0. hage could do the same for concern 30 (sync `subprocess`, file I/O in async daemon code),
   concern 6 (a literal `~/.hage`), and concern 3 (a Herdr call in core).
6. **Write the "why" and the "traps" for the hardest concerns.** Orca's daemon `AGENTS.md` states
   two invariants, why they exist, and "Traps That Already Cost Us"
   (`orca:src/main/daemon/AGENTS.md`). hage concerns 5 (daemon restart) and 36 (one writer) could
   link a short trap list built from past incidents.

Not worth copying: Orca's one-line items with no trigger (Remote, Mobile), and Hermes' advice to
keep `.agents/checks/*.md`, one file per concern (`hermes:website/docs/developer-guide/contributing.md`
line 459). hage already has one list with triggers, and a split would lose the single read at
the start.

## Claims I could not verify

- Orca's total count of commits that touch `AGENTS.md`: the API count stopped at 100.
- Whether Hermes maintainers use a private `hermes-agent-dev` skill as a concern checklist: the
  root `AGENTS.md` names it, but it is "not shipped here" (`hermes:AGENTS.md` line 170).
- Whether any agent in Orca or Hermes is told to recheck concerns at handoff outside the files
  read here (for example in a private skill or a bot prompt).
