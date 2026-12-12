# Repo layout and artifacts: what 14 strong repos do, and what hage needs

> Written 2026-11-06 by an `/arena` run: four candidate reports (opus, fable, sonnet, haiku) on
> one contract, scored blind by a cross-judge, then merged. Sections 1 and 2 come from the
> winning candidate, with the judge's corrections. Sections 3 to 5 merge the best points of all
> four. Section 7 tells how the report was made. Paths in sections 1 and 2 are relative to each
> studied repo's root; paths that start with `hage:` are in this repo.

Question: how do world-class repos lay out their files, and what do they ship for coding agents,
harnesses, developers and users? What must hage add before it goes public under MIT?

## Summary

1. **The standard is small.** Nearly every repo has a root `README.md`, a `LICENSE`, a
   `CONTRIBUTING.md`, YAML issue forms with `config.yml`, CI on push and PR, a short root
   `AGENTS.md` that routes to scoped docs, and a one-line install.
2. **The best repos add these:** a product skill that the user's agents load (herdr, orca); a
   written policy for agent-written issues and PRs (herdr, codex, uv, ruff, mattpocock); a public
   scope and rejection log (mattpocock `SCOPE.md` + `.out-of-scope/`); threat models that agents
   read (ruff, uv); a size cap on `AGENTS.md` (openclaw, hermes); one skill tree for many
   harnesses (openclaw, ruff); generated docs that CI checks for drift (llm, uv).
3. **hage is ahead on agent docs and behind on public basics.** It already has an `AGENTS.md`
   hub, `docs/agents/`, ADRs, a glossary and a `verify` skill. It has no root README, no
   LICENSE, no `.github/`, no CI, no CONTRIBUTING, no SECURITY, no CHANGELOG, no lint config and
   no task runner.
4. **Two things block going public.** All 1,174 commits and `hage:app/pyproject.toml` use the
   owner's work email address, so the owner must confirm who holds the copyright before the MIT
   license goes in. And 26 tracked files contain a local path, the work address or the employer
   name; the git history needs the same scan.
5. **Keep `app/`.** Many agent sessions commit to `main` in parallel. A move to the repo root
   touches every path for a small gain. Section 4 gives a cheaper fix.

## 1. Per-repo analysis

### 1.1 HKUDS/nanobot (Python, hatchling; 2,331 files)

Purpose: "an ultra-lightweight, open-source, self-hosted personal AI agent framework written in
Python" (`README.md`). Version 0.4.0, package `nanobot-ai` (`pyproject.toml`).

Top level: `.agent/` (agent guidance docs), `.github/`, `AGENTS.md`, `COMMUNICATION.md`
(community QR codes), `CONTRIBUTING.md`, `Dockerfile`, `LICENSE` (MIT), `README.md` (933 lines),
`SECURITY.md`, `THIRD_PARTY_NOTICES.md`, `conftest.py`, `docker-compose.yml`,
`docker-compose.bwrap.yml`, `docs/`, `entrypoint.sh`, `hatch_build.py`, `images/`, `nanobot/`,
`packages/`, `pyproject.toml`, `render.yaml`, `scripts/`, `tests/`, `tui/`, `webui/`.

(a) Agents and harnesses
- `AGENTS.md` (25 lines): one architecture sentence, then a "When working on | Read" routing
  table into `.agent/*.md`, `CONTRIBUTING.md` and `docs/releasing.md`, then 5 "Development
  constraints" (fix root causes, no defensive tests, "Do not run `ruff format`", one paragraph
  per line). It states that its no-format rule "takes precedence over" `CONTRIBUTING.md`.
- `.agent/` (8 files, 5-44 lines each), each opening with a "Read this when..." scope line:
  `navigation.md` (change -> owning code -> existing tests table), `design.md` ("core stays
  small; extend at the edges"), `simplify.md`, `copywriting.md`, `security.md` (workspace
  restriction for filesystem tools), `gotchas.md` (how to reproduce the CI typecheck env),
  `review-guide.md` (WebUI client/host compatibility checklist), `workflow.md`.
- No `CLAUDE.md`, `.claude/`, `.cursor/` (gitignored at `.gitignore:69`), `llms.txt`,
  devcontainer, `.editorconfig`.
- Product skills, not repo guidance: `nanobot/skills/*/SKILL.md` (11), `docs/mcp-presets.md`.

(b) Developers
- `CONTRIBUTING.md` (168 lines): Maintainers, Contribution Flow (discuss first, collaborator
  invitations), Development Setup, Strict Type Checking, Contribution License, Code Style,
  Modifying CI Workflows (stay in the free Actions tier), Release Packaging Contract.
- `SECURITY.md` (289 lines): private advisory or email, 48h target, then a 10-part hardening
  guide and checklist.
- No CODE_OF_CONDUCT, CODEOWNERS, PR template, dependabot, pre-commit, Makefile, FUNDING.
- No CHANGELOG file; `docs/release-archive.md` and `docs/releases/0.4.0.md` hold notes.
- Issue forms: `.github/ISSUE_TEMPLATE/bug_report.yml`, `feature_request.yml`, `config.yml`
  (`blank_issues_enabled: false`, one Discussions link).
- Workflows: `ci.yml` (584 lines; `scripts/ci_scope.py` picks jobs by changed paths, a final
  `required` gate job fails on unexpected skips, documented in `docs/ci.md`),
  `native-acceptance.yml`, `release-candidate.yml` (daily, builds and `twine check`s wheels,
  "no tags, GitHub Releases, PyPI or channel-feed writes"), `release-approve.yml` (Sigstore-signs
  a manifest SHA), `tui-release.yml` (manual upload gated by a `compliance_reviewed` input).
  PyPI publish stays manual (`docs/releasing.md`).
- Lint: `[tool.ruff]` (line 100, py311), `[tool.basedpyright]` strict, coverage `fail_under=75`
  in `pyproject.toml`. Architecture tests: `tests/architecture/test_import_boundaries.py`.
- Docker: two-stage `Dockerfile` (Bun WebUI build, then `ghcr.io/astral-sh/uv:python3.12`),
  `docker-compose.yml`, `render.yaml` one-click deploy.
- `.gitattributes`: `*.sh text eol=lf`; a sigstore fixture kept byte-exact (`-text`).
- `THIRD_PARTY_NOTICES.md` (854 lines) plus `tui/SOURCE_OFFER.md`, `tui/RELINKING.md`,
  `tui/licenses/` for LGPL compliance of the Bun TUI.

(c) Users
- `README.md` (933 lines): light/dark `<picture>` cover (`images/readme-cover-{light,dark}.svg`),
  badges (stars, PyPI, downloads, CI, Python, license, docs), language links to nanobot.wiki in 10
  languages (no in-repo translations), then Start Here, What can nanobot do, Why, Install (line
  75), Quick Start (line 214), Deploy, WebUI, Architecture, Docs, Releases, Recent Updates, Open
  Source Partners, Contribute, Maintainers, Community Contributors (avatar wall refreshed by
  `scripts/update_readme_contributors.py` between `<!-- contributors:start -->` markers).
- Install: `scripts/install.sh` / `install.ps1` one-liners (with `--dry-run`),
  `uv tool install nanobot-ai`, pip/pipx, source (needs Bun).
- `docs/` (63 md, plain Markdown, no generator in repo; site is nanobot.wiki): `docs/README.md`
  task index, ~33 top-level pages, `docs/guides/` (31 SEO-style task guides), `docs/releases/`.
  `tests/test_documentation_build.py` tests the docs. `hatch_build.py` bundles skill docs into
  the wheel so the built-in `nanobot-document` skill can answer from them.

Notable: hub-and-spoke agent docs (`AGENTS.md` -> `.agent/`); path-scoped CI with one required
gate; three non-publishing release stages with Sigstore approval; channels as self-contained
plugin packages with their own `tests/` (`nanobot/channels/telegram/`).

### 1.2 anthropics/claude-code (no product source; 1,483 files, 1,393 in `mods/`)

Purpose: "Claude Code is an agentic coding tool that lives in your terminal" (`README.md`). The
CLI source is not here; the repo is the issue tracker, changelog, examples, a plugin marketplace
manifest and the source of five built-in "mods". License: `LICENSE.md` is one line, "All rights
reserved" (proprietary).

Top level: `.claude/` (3 slash commands), `.claude-plugin/marketplace.json`, `.devcontainer/`,
`.gitattributes`, `.github/`, `.vscode/`, `CHANGELOG.md` (9,977 lines), `CLAUDE.md`,
`LICENSE.md`, `README.md` (72 lines), `SECURITY.md`, `Script/` (Windows devcontainer launcher),
`demo.gif`, `examples/`, `feed.xml`, `mods/`, `plugins/README.md`, `scripts/`.

(a) Agents and harnesses
- `CLAUDE.md` (40 lines, own content, no AGENTS.md anywhere): one section, "Security hardening
  for GitHub Actions": any job that calls Claude must run on `ubuntu-24.04-firewall`, keep
  `.github/egress-firewall.yaml` in `mode: enforce`, and pass `--permission-mode auto`.
  Enforced by `.github/scripts/check_workflow_hardening.py` (339 lines, with empty exemption
  tables) in `.github/workflows/workflow-hardening.yml`.
- `.claude/commands/commit-push-pr.md`, `dedupe.md` (5 parallel search agents, then
  `./scripts/comment-on-duplicates.sh`), `triage-issue.md` (labels only, "Don't post any
  comments", must use only `./scripts/gh.sh`, an allow-listed `gh` wrapper).
- `.claude-plugin/marketplace.json` (192 lines): 12 plugins, each `"source": "git-subdir"`
  into `anthropics/claude-plugins-official`.
- `.devcontainer/Dockerfile` (`node:20`, zsh, git-delta, claude-code installed globally),
  `devcontainer.json` (NET_ADMIN caps, bash-history and `~/.claude` volumes, VS Code
  extensions), `init-firewall.sh` (136 lines: default-DROP iptables, ipset of GitHub, npm,
  api.anthropic.com; self-checks that example.com is blocked).
- Workflows that run Claude: `claude.yml` (answers `@claude` via `anthropics/claude-code-action@v1`),
  `claude-issue-triage.yml`, `claude-dedupe-issues.yml` (both disallow WebFetch, Write, Edit).
- `mods/` ships five built-in plugins as source (`agents-md`, `diff`, `privacy`, `sec-default`,
  `telemetry`), each with `.claude-plugin/plugin.json` and `hooks/hooks.json`; the plugin API
  declarations are `mods/types/claude-code.d.ts` (13,521 lines, generated). `mods/README.md`
  documents "noun contracts" for composing mods. `.github/workflows/mod-tests.yml` runs
  `claude plugin test` per mod.

(b) Developers
- Absent: CONTRIBUTING, CODE_OF_CONDUCT, CODEOWNERS, PR template, dependabot, pre-commit,
  task runner, FUNDING, lint config.
- `SECURITY.md` (12 lines): HackerOne.
- `CHANGELOG.md`: hand-written "Added/Fixed" bullets per `## x.y.z`, newest first, no dates;
  `feed.xml` (1,486 lines) is an Atom feed of the same entries.
- Issue forms (all YAML): `bug_report.yml` (187 lines), `feature_request.yml`,
  `documentation.yml`, `model_behavior.yml` (219 lines), `github_connection.yml`; `config.yml`
  with `blank_issues_enabled: false` and 4 contact links.
- Issue-bot workflows: `auto-close-duplicates.yml` (daily), `lock-closed-issues.yml`,
  `sweep.yml` (cron twice daily), `issue-lifecycle-comment.yml`, `log-issue-events.yml`
  (Statsig), `non-write-users-check.yml`. Logic lives in `scripts/*.ts` (Bun), with
  `scripts/issue-lifecycle.ts` as "single source of truth for issue lifecycle labels, timeouts,
  and messages".
- `.gitattributes`: `* text=auto eol=lf`.

(c) Users
- `README.md` (72 lines): Node and npm badges, `demo.gif` above the first H2 "Get started",
  then Plugins, Reporting Bugs, Connect on Discord, Data collection. Install: `curl
  https://claude.ai/install.sh | bash`, `brew install --cask claude-code`, PowerShell, winget,
  npm (deprecated).
- No `docs/`; docs live at code.claude.com. `examples/` has gateway (AWS/GCP Terraform), hooks,
  MDM profiles and `settings/` presets (`settings-strict.json`, `settings-hipaa.json`...).

Notable: a CI-safety policy written as prose in `CLAUDE.md` and enforced by a linter; bots use a
constrained `gh` wrapper; a changelog Atom feed committed next to the changelog; issue-bot logic
as checked-in slash commands run from Actions.

### 1.3 astral-sh/ruff (Rust workspace + maturin; 11,300 files)

Purpose: "An extremely fast Python linter and code formatter, written in Rust"
(`pyproject.toml`). Also hosts ty. Version 0.17.4. License `LICENSE`: MIT plus bundled
third-party licenses (430 lines).

Top level: `.agents/`, `.cargo/`, `.claude/`, `.config/`, `.devcontainer/`, `.editorconfig`,
`.git-blame-ignore-revs`, `.gitattributes`, `.github/`, `.ignore`, `.markdownlint.yaml`,
`.pre-commit-config.yaml`, `.vscode/`, `AGENTS.md`, `BREAKING_CHANGES.md`, `CHANGELOG.md`,
`CLAUDE.md`, `CONTRIBUTING.md`, `Cargo.*`, `Dockerfile`, `LICENSE`, `README.md`, `_typos.toml`,
`assets/`, `changelogs/`, `clippy.toml`, `crates/`, `dist-workspace.toml`, `docs/`, `fuzz/`,
`hawk.toml`, `mkdocs.template.yml`, `mkdocs.yml`, `playground/`, `pyproject.toml`, `python/`,
`ruff.schema.json`, `ty.schema.json`, `rust-toolchain.toml`, `rustfmt.toml`, `scripts/`, `uv.lock`.

(a) Agents and harnesses
- `AGENTS.md` (241 lines): Before contributing, PR conventions (labels from `[tool.rooster]`,
  `[ty]` title prefix), Code Review Rules ("be deliberately nitpicky", number findings, use the
  threat models), Writing for human readers ("for its eventual reader, not for the current Codex
  conversation"), Running Tests (exact `cargo nextest` command with `INSTA_*` env), Writing
  mdtests, Running Clippy, Working on ty, Development Guidelines (no `unwrap`, `#[expect]` over
  `#[allow]`, PEP 723 scripts).
- `CLAUDE.md` (1 line): `@AGENTS.md`.
- `.claude/settings.json` (26 lines): enables plugin `ty-skills@ruff-agent-skills`, registers
  `extraKnownMarketplaces` from the `.agents` directory, SessionStart hook
  `.claude/hooks/session-start.sh` -> `session-start-web.sh` (installs `gh`, writes `GH_REPO` to
  `$CLAUDE_ENV_FILE`, only when `CLAUDE_CODE_REMOTE=true`).
- `.agents/.claude-plugin/marketplace.json` + `plugin.json`: one `.agents/` tree serves Codex
  and Claude Code. `.agents/skills/` (6 skills, 32-327 lines, YAML `name`/`description`
  frontmatter, some with `agents/openai.yaml` Codex metadata and `references/`):
  `adding-ty-diagnostics`, `minimizing-ty-ecosystem-changes`, `review-ty-changes`,
  `summarise-ecosystem-results`, `triage-ty-issue`, `wobbling-ty-constraint-order`.
- `.agents/references/`: `threat-models.md` index plus `cli-`, `language-server-`,
  `playground-`, `repository-threat-model.md`; the CI `security-review` job in
  `.github/workflows/ci.yaml` passes `threat-models: .agents/references` to a reusable
  org workflow.
- `.devcontainer/devcontainer.json` + `post-create.sh` (installs cargo-insta, maturin, prek).
  `.vscode/settings.json` (clippy on save, `*.snap` excluded from search), `.editorconfig`,
  `.ignore` (`!/.github/` so ripgrep searches workflows).
- `llms.txt`: not in repo; generated by the `llmstxt` mkdocs plugin (`mkdocs.template.yml`).
- `CONTRIBUTING.md` "Local skills for Codex or Claude" documents `/plugin marketplace add
  ./.agents`.

(b) Developers
- `CONTRIBUTING.md` (1,183 lines): Finding ways to help, Use of AI (org `AI_POLICY.md`;
  non-compliant PRs closed), The Basics, MkDocs, Release Process, Ecosystem CI, Benchmarking,
  `cargo dev`, Subsystems.
- No CODE_OF_CONDUCT/SECURITY in repo (org-level `astral-sh/.github`), no FUNDING, no
  dependabot (Renovate `.github/renovate.json5`, weekly), no Makefile/justfile.
- `CHANGELOG.md` (current minor series only, generated by rooster) + `changelogs/0.1.x.md` ..
  `0.16.x.md`; `BREAKING_CHANGES.md` (830 lines).
- `.github/CODEOWNERS` (notify-only teams) + `.github/pr-reviewer-pools.toml` for reviewer
  selection. Issue forms `1_bug_report.yaml`, `2_rule_request.yaml`, `3_question.yaml`,
  `config.yml` (`blank_issues_enabled: true`, links to ty, docs, Discord).
  `.github/PULL_REQUEST_TEMPLATE.md`: checklist comment, `## Summary`, `## Test Plan`.
- 26 workflows: `ci.yaml` (1,787 lines: fmt, clippy, hawk, shellcheck, tests, MSRV, fuzz,
  ecosystem, cargo-deny, prek, docs, playground, CodSpeed), `release-prepare.yml`,
  `release.yml` (cargo-dist), `publish-pypi/crates/wasm/docs/playground/versions/mirror.yml`,
  `sync_typeshed.yaml`, `ai-policy.yml`, `daily_fuzz.yaml`.
- `.pre-commit-config.yaml` (via prek): typos, rustfmt, prettier, zizmor, actionlint, mdformat,
  uv-lock, ruff-format, ruff-check, markdownlint. `_typos.toml`, `.markdownlint.yaml`,
  `rustfmt.toml`, `clippy.toml` (disallowed `std::fs` in ty crates), `.cargo/deny.toml`.
- `.git-blame-ignore-revs` (42 lines, commented SHAs). `.gitattributes`: `ruff.schema.json
  -diff linguist-generated=true`.
- `dist-workspace.toml`: cargo-dist 0.31, shell+PowerShell installers, 17 targets,
  attestations on, hosting at `releases.astral.sh`.
- `scripts/`: every `.py` has a sibling `.py.lock` (PEP 723); `add_rule.py`, `generate_mkdocs.py`,
  `transform_readme.py`, `update_schemastore.py`, `release.sh`.

(c) Users
- `README.md` (454 lines): endpoint badge (`assets/badge/v2.json`), PyPI, license, CI,
  Discord; light/dark benchmark `<picture>`; Testimonials; Table of Contents; Getting Started
  (line 114: Installation, Usage, Configuration); Rules; Contributing; Support; Acknowledgements;
  License. `<!-- Begin section: Overview -->` markers let `scripts/generate_mkdocs.py` split the
  README into docs pages.
- Install: `uvx ruff`, `uv tool install`, pip, pipx, `curl .../ruff/install.sh`, Homebrew, Conda.
- Docs: `mkdocs.yml` is 3 lines (`INHERIT: mkdocs.generated.yml`); `mkdocs.template.yml`
  (mkdocs-material, plugins search, gh-admonitions, llmstxt); 16 hand-written md; generated
  `rules.md`, `settings.md`, `contributing.md` listed in `docs/.gitignore`. `cargo dev
  generate-all` regenerates docs and both `*.schema.json`.

Notable: one skill tree for two harnesses; threat models shared by agents and CI; SessionStart
hook only in web; `AGENTS.md` ties PR labels to the changelog tool; reviewer pools split from
CODEOWNERS; `exclude-newer = "P7D"` dependency cooldown in `pyproject.toml`.

### 1.4 astral-sh/uv (Rust workspace + maturin; 1,888 files)

Purpose: "An extremely fast Python package and project manager, written in Rust" (`README.md`).
Version 0.13.7. Dual license `LICENSE-APACHE` + `LICENSE-MIT`.

Top level: `.cargo/`, `.codex/`, `.config/`, `.editorconfig`, `.gitattributes`, `.github/`,
`.ignore`, `.prettierignore`, `.prettierrc`, `.python-versions`, `AGENTS.md`, `BENCHMARKS.md`,
`CHANGELOG.md`, `CONTRIBUTING.md`, `Cargo.*`, `Dockerfile`, `LICENSE-*`, `README.md`,
`SECURITY.md`, `STYLE.md`, `_typos.toml`, `agents/`, `assets/`, `changelogs/`, `clippy.toml`,
`crates/`, `dist-workspace.toml`, `docs/`, `hawk.toml`, `mkdocs.yml`, `pyproject.toml`,
`python/`, `ruff.toml`, `rust-toolchain.toml`, `rustfmt.toml`, `scripts/`, `test/`, `uv.lock`,
`uv.schema.json`.

(a) Agents and harnesses
- `AGENTS.md` (49 lines): a flat ALWAYS/NEVER/PREFER/AVOID bullet list, no headings. Starts
  "Read CONTRIBUTING.md for guidelines on how to run tools". Rules on tests (integration tests,
  `insta` snapshots), Rust style, lockfile ("NEVER update all dependencies ... ALWAYS use
  `cargo update --precise`"), security ("ALWAYS use `.github/automations-dispatch.json` to
  trigger privileged workflows ... instead of adding `pull_request_target`"), and prose (do not
  leak the conversation into comments or PR text).
- No `CLAUDE.md`, `.claude/`, `.cursor/`, `llms.txt`, devcontainer, `.vscode/`.
- `.codex/skills/load-github-action-thread/SKILL.md` (88 lines) + `agents/openai.yaml`: a
  maintainer skill that imports a CI agent's retained Codex thread into the local app.
- `agents/` (30 files), the committed CI agent harness: `agents/codex/config.toml` (109 lines;
  `default_permissions = ":read-only"`, named permission profiles per job with filesystem scopes
  and a network allowlist), `agents/prompts/*.md` (11: triage-issue, reproduce-bug,
  create-bug-test, fix-reproduced-bug, update-issue-context, pull-request-code-quality-review,
  pull-request-labels, rebase-pull-request, diagnose-workflow-failure, editorialize-changelog),
  `agents/schemas/*.json` (7 structured-output schemas), `agents/references/threat-model.md`
  and `repository-threat-model.md`, `agents/templates/issue-context-template.md`,
  `agents/hooks/session-start*.sh` and `post-edit-format.py` (+ `.lock`).
- Workflows with `openai/codex-action` (SHA-pinned): `issue-triage.yml` -> `reproduce-bug.yml`
  -> `fix-bug.yml`, `update-issue-context.yml`, `pull-request-labels.yml`,
  `pull-request-code-quality-review.yml`, `rebase-conflicted-pull-request.yml`,
  `diagnose-workflow-failure.yml`, `release-prepare.yml`. `plan.yml:231` skips code tests for
  changes that touch only `agents/`, `.claude/`, `.codex/`.
- `STYLE.md` (136 lines): prose, docs and CLI output style, fed to the review agent.
- `.editorconfig`, `.ignore` (`!/.github/`), `hawk.toml` (338 lines, Rust lint config).

(b) Developers
- `CONTRIBUTING.md` (387 lines): Finding ways to help, Use of AI, Setup, Testing, Formatting,
  Linting, Crate structure, Docker, Profiling, Documentation, Code signing, Releases.
- `SECURITY.md` (15 lines): what is not a vulnerability; points to `astral-sh/.github`.
- No CODE_OF_CONDUCT, CODEOWNERS, FUNDING, pre-commit, Makefile, dependabot.
- `CHANGELOG.md` (0.13.x only) + `changelogs/0.1.x.md` .. `0.12.x.md`; `BENCHMARKS.md`.
- Issue forms `1_bug_report.yaml`, `2_feature_request.yaml`, `3_question.yaml`, `config.yml`
  (`blank_issues_enabled: true`). `PULL_REQUEST_TEMPLATE.md`: `## Summary`, `## Test Plan`.
- 47 workflows: `ci.yml` orchestrates `plan` -> `check-*` (fmt, lint, docs, zizmor, lock,
  generated-files) -> `test-*` -> build/bench; `release.yml` (dispatch), `publish-*`.
  `.github/automations-dispatch.json`, `secure-token-service.json`, `zizmor.yml`,
  `cargo-cooldowns.toml` (7-day), `renovate.json5` (weekly).
- `dist-workspace.toml`: cargo-dist 0.32, 18 targets, `uv`/`uvx` binaries, attestations.
- Lint: `_typos.toml`, `.prettierrc` (`proseWrap: always`), `ruff.toml`, `rustfmt.toml`,
  `clippy.toml`, `.config/nextest.toml`. `Dockerfile` (musl cross-build).
- `scripts/`: `release.sh`, `update-latest-changelog-section.py`, `transform_readme.py`,
  `generate-crate-readmes.py`, `update_schemastore.py`; each `.py` has a `.py.lock`.
- `test/ecosystem/` (23 real projects), `.python-versions` (interpreters the suite needs).

(c) Users
- `README.md` (326 lines): PyPI, pyversions, Discord badges; light/dark benchmark chart;
  Highlights; Installation (line 44: curl, PowerShell, pip, pipx, `uv self update`);
  Documentation; Features; Contributing; FAQ; Acknowledgements; License.
- Docs: `mkdocs.yml` nav Introduction / Getting started / Guides / Concepts / Reference; 81 md.
  `cargo dev generate-all` writes `docs/reference/cli.md`, `settings.md`, `environment.md`,
  `uv.schema.json` (checked by `check-generated-files.yml`).
- `python/uv/` shim locates the binary; `assets/badge/v0.json` endpoint badge.

Notable: the whole CI agent harness is committed (prompts, schemas, threat models, sandbox
profiles); agent threads persist across runs and can be resumed locally; no `pull_request_target`
at all; archived changelogs per minor series.

### 1.5 herdrdev/herdr (Rust; 3,112 files, vendored libghostty-vt)

Purpose: "the runtime your coding agents live on", a terminal multiplexer and workspace manager
for coding agents (`README.md`). Version 0.9.5. License Apache-2.0.

Top level: `.agents/`, `.cargo/`, `.gitattributes`, `.githooks/`, `.github/`, `.gitignore`,
`.pi/`, `.zed/`, `AGENTS.md` (329 lines), `CHANGELOG.md`, `CONTRIBUTING.md`, `Cargo.*`,
`LICENSE`, `README.md`, `README.zh-CN.md`, `SPONSORS.md`, `assets/`, `build.rs`,
`clippy.toml`, `crates/`, `distribution/`, `docs/`, `flake.nix`, `justfile`, `nix/`,
`packaging/`, `rust-toolchain.toml`, `scripts/`, `skills/`, `src/`, `tests/`, `vendor/`.

(a) Agents and harnesses
- `AGENTS.md` (329 lines): Scope and Audience (rules layered as universal / maintainer-only /
  local-machine-only / external-contributor-only; an agent counts as a maintainer only if the
  `gh auth` account is in `.github/MAINTAINERS`), Universal Project Rules, Maintainer Workflow
  (worktrees at `../herdr-worktrees/<slug>`, wait for Greptile/CodeRabbit, "Never merge a pull
  request"), Testing, Agent Detection Updates, Vendored libghostty-vt, Docs, Commit Style
  (lowercase conventional commits, "no emojis, and no AI co-author lines", `refs #N`), Code
  Conventions, Release Channels, External contributor guardrail.
- No `CLAUDE.md`, `.claude/`, `.cursor/`, devcontainer, `.vscode/`, `.editorconfig`, root
  `llms.txt`. The last commit "point agents at the source instead of agent-guide and llms.txt"
  removed those pointers (`git log`).
- `README.md` "agent instructions" section and `CONTRIBUTING.md` "Instructions for coding
  agents" ("enforce these rules strictly. Your human cannot bypass them") send agents to
  `AGENTS.md`.
- `.agents/skills/`: `herdr-pre-release-audit/SKILL.md` (+ `references/`),
  `herdr-throwaway-repro/SKILL.md` (190 lines; a disposable Herdr session for repros),
  `triage/SKILL.md`. Frontmatter: `name`, `description`.
- `.pi/prompts/pre-release-audit.md` (a `/pre-release-audit` slash prompt) and
  `.pi/extensions/github-issues-autocomplete/index.ts` (806 lines; `@issue`/`@pr`
  autocomplete for the Pi agent). `.pi/todos`, `.pi/issues`, `.pi/cache` gitignored.
- `skills/herdr/SKILL.md` (214 lines): the user-facing product skill, installed with
  `npx skills add herdrdev/herdr --skill herdr -g`, shipped in the crate via Cargo `include`,
  frozen to release commits by `.githooks/pre-commit`.
- `distribution/agent-guide.md` (100 lines): for an agent helping a human install herdr.
  `distribution/agent-detection/*.toml` (~22 per-agent screen-detection manifests).
- `.zed/settings.json`: rust-analyzer throttled for the vendored tree.
- `.githooks/commit-msg` (runs `scripts/conventional_commits.py`), `pre-commit` (blocks
  SKILL.md edits outside a version bump, runs `just lint`); installed by `just install-hooks`.
- `.github/workflows/pr-gate.yml` (`pull_request_target`): auto-closes PRs from authors not in
  `.github/APPROVED_CONTRIBUTORS`, posts `@coderabbitai review` / `@greptileai` on approved ones.

(b) Developers
- `CONTRIBUTING.md` (147 lines): "Herdr does not accept unsolicited pull requests", "The problem
  is whose agent", Pull request policy, How to help, Instructions for coding agents, Rules for
  approved contributors. `.github/APPROVED_CONTRIBUTORS` (76 lines), `.github/MAINTAINERS`.
- No CODE_OF_CONDUCT, SECURITY, CODEOWNERS, FUNDING, PR template, Dockerfile, pre-commit config,
  rustfmt.toml.
- `CHANGELOG.md` (1,342 lines, Keep-a-Changelog: `## Unreleased`, `## [0.9.5] - date`,
  `### Added/Changed/Fixed` with `(#issue, thanks @user)`); draft in `docs/next/CHANGELOG.md`,
  `just release-docs-check` requires them to match. `SPONSORS.md` (closed program).
- Issue forms `bug.yml` (reproducibility checkboxes), `translation.yml`, `config.yml`
  (`blank_issues_enabled: false`, two Discussions links). `.github/DISCUSSION_TEMPLATE/ideas.yml`,
  `q-a.yml`.
- Workflows: `ci.yml` (commit-subject and PR-title lint, lint+test on 3 OSes, ConPTY smoke),
  `pr-gate.yml`, `distribution.yml`, `nix.yml`, `preview.yml` (`preview-*` tags),
  `release.yml` (`v*` tags; validates source matches a published preview, builds 5 assets,
  dispatches `herdrdev/herdr-nix`, closes released issues, snapshots docs),
  `label-next-release-issues.yml`, `stale-close.yml`, `website-deploy.yml`, `windows-arm64.yml`,
  `build-artifacts-manual.yml`. `.github/dependabot.yml` monthly, grouped, 1 open PR.
- `justfile` (262 lines): test/lint/ci recipes, 7 `bench-*`, docs contract tests, `install-hooks`,
  `preview`, `release-prepare`, `release-publish`, `release`.
- `distribution/`: `install.sh`, `install.ps1`, `install.cmd`, `latest.json`/`preview.json`
  update manifests with sha256. `packaging/windows/` ConPTY. `flake.nix` + `nix/package.nix`.
- `vendor/libghostty-vt.patches.md`, `portable-pty.patches.md`: each patch records reason,
  issue, upstream PR, base commit, removal condition; `just check` verifies reverse-apply.

(c) Users
- `README.md` (85 lines): centered `assets/logo.png`, 6 monochrome badges (license, downloads,
  stars, release, Homebrew, X), hero video, tagline, 8 feature bullets, then install (curl,
  `brew install herdr`, `mise use -g herdr`, PowerShell, release binaries), docs, thanks, agent
  instructions, development, license. `README.zh-CN.md` mirrors it with an "English · 简体中文"
  switcher.
- `docs/`: `docs/next/` (unreleased drafts, mdx with `ja/`, `zh-cn/`, `api/herdr-api.schema.json`),
  `docs/preview/` (CI-owned), `docs/versions/<ver>/` (27 snapshots + `manifest.json`); the site
  is rendered from a private repo (`docs/versions/README.md`). 1,060 mdx.
- `assets/`: logo, og-card, screenshot, `sounds/done.mp3` bundled into the crate.

Notable: audience-layered `AGENTS.md` with verification conditions; agent-enforced contributor
gate mirrored by CI; two skill locations (repo maintenance vs product); docs versioned as
committed snapshots; stable release must promote an existing preview tag.

### 1.6 openai/codex (Rust + TS + Bazel; 10,084 files)

Purpose: "Codex CLI is a coding agent from OpenAI that runs locally on your computer"
(`README.md`). License Apache-2.0 + `NOTICE`.

Top level: `.bazelignore`, `.bazelrc`, `.bazelversion`, `.cargo/`, `.codespellignore`,
`.codespellrc`, `.gitattributes`, `.github/`, `.gitignore`, `.markdownlint-cli2.yaml`, `.npmrc`,
`.nvmrc`, `.prettierignore`, `.prettierrc.toml`, `.vscode/`, `.worktreeinclude`, `BUILD.bazel`,
`CHANGELOG.md` (5 lines), `LICENSE`, `MODULE.bazel(.lock)`, `NOTICE`, `README.md` (81 lines),
`SECURITY.md`, `announcement_tip.toml`, `bazel/`, `codex-cli/`, `codex-rs/`, `defs.bzl`, `docs/`,
`flake.nix`, `justfile`, `package.json`, `patches/`, `pnpm-*`, `rbe.bzl`, `ruff.toml`, `scripts/`,
`sdk/`, `third_party/`, `tools/`.

(a) Agents and harnesses
- No root `AGENTS.md`, no `CLAUDE.md`. `.gitignore:33-35` ignores `CLAUDE.md`, `.claude/`,
  `AGENTS.override.md` ("# cli tools"), so personal agent files never land in the repo.
- Three scoped `AGENTS.md`: `codex-rs/code-mode-host/AGENTS.md` (3 lines: "Do not use timeouts
  or sleeps to synchronize tests"), `codex-rs/exec-server/src/sandbox_integrity/AGENTS.md`
  (43 lines: a reviewer scope contract listing accepted false positives and negatives),
  `codex-rs/tui/src/bottom_pane/AGENTS.md` (12 lines: keep module docs in sync with state
  machines).
- `docs/agents_md.md` is a 3-line link to the public AGENTS.md guide.
- `.github/codex/home/config.toml` (`model = "gpt-5.1"`) and `.github/codex/labels/*.md`
  (label-triggered prompt templates incl. a 139-line `codex-rust-review.md` rubric; no workflow
  references them now).
- Workflows with `openai/codex-action`: `issue-labeler.yml`, `issue-deduplicator.yml`,
  `issue-translator.yml`.
- `.vscode/settings.json` (clippy on save; TOML array reordering off because order in
  `~/.codex/config.toml` is significant), `launch.json`, `extensions.json`.
- `.worktreeinclude` (1 line, `user.bazelrc`): gitignored file copied into new worktrees.
- `announcement_tip.toml`: in-app announcements by version regex and date window.
- Product data, not repo guidance: `codex-rs/skills/src/assets/samples/*/SKILL.md` (5),
  `codex-rs/message-board-mcp/plugin/.mcp.json`, `codex-rs/core/*_prompt.md`.

(b) Developers
- `docs/contributing.md` (39 lines): "**We do not accept external code contributions or pull
  requests.**", bug reports, feature requests, Community values (links Contributor Covenant),
  Security. `docs/CLA.md` + `.github/workflows/cla.yml`. No PR template, no CODE_OF_CONDUCT file.
- `SECURITY.md` (17 lines): Bugcrowd. `CHANGELOG.md`: link to Releases plus an Unreleased list.
- `.github/CODEOWNERS` (17 lines): core team owns core crates, signing, `rust-release.yml`,
  CODEOWNERS itself.
- Issue forms numbered to sort: `1-codex-app.yml`, `2-extension.yml`, `3-cli.yml`,
  `4-bug-report.yml`, `5-feature-request.yml`, `6-docs-issue.yml`; no `config.yml`.
- `.github/workflows/README.md` (37 lines) explains the split: Bazel is the PR gate, `rust-ci`
  stays small, `rust-ci-full` runs post-merge. 30 workflows: `blocking-ci.yml`,
  `postmerge-ci.yml`, reusable `bazel.yml`, `rust-ci*.yml`, `cargo-deny.yml`, `codespell.yml`,
  `blob-size-policy.yml` (allowlist `.github/blob-size-allowlist.txt`), `repo-checks.yml`
  (Python scripts that verify the TUI does not import core, manifest inheritance, clippy parity),
  `rust-release.yml` (`rust-v*` tags: build, sign, notarize, npm, DotSlash, winget),
  `python-sdk-release.yml`, `cla.yml`, `close-stale-contributor-prs.yml` (daily).
- `.github/dependabot.yaml` weekly with 7-day cooldown. `pnpm-workspace.yaml`:
  `minimumReleaseAge: 10080`, `trustPolicy: no-downgrade`.
- `justfile` (205 lines, `working-directory := "codex-rs"`, cross-platform through
  `scripts/just-shell.py`): `codex`, `fmt`, `fix`, `clippy`, `install`, `test` (nextest),
  `bench*`, `bazel-*`, `write-*-schema`, `argument-comment-lint`.
- Lint: `.codespellrc`, `.markdownlint-cli2.yaml`, `.prettierrc.toml`, `ruff.toml`,
  `codex-rs/rustfmt.toml`, `clippy.toml`, `deny.toml`, `.config/nextest.toml`, custom
  `tools/argument-comment-lint/`. No pre-commit, no FUNDING.
- `scripts/install/install.sh` + `install.ps1` with `test_install_sh.py`;
  `scripts/build_codex_package.py`, `stage_npm_packages.py`, `build_winget_package.py`.

(c) Users
- `README.md` (81 lines, no H1, no badges): centered title, hero `.github/codex-cli-splash.png`,
  Quickstart first (curl, PowerShell, `npm install -g @openai/codex`, `brew install --cask
  codex`, release binaries in `<details>`), "Using Codex with your ChatGPT plan", Docs (links to
  developers.openai.com, `docs/contributing.md`, `docs/install.md`, `docs/open-source-fund.md`).
- `docs/` (15 md, 206 lines total): mostly 3-line redirect stubs to the docs site;
  `install.md` (65 lines) and `contributing.md`, `CLA.md`, `open-source-fund.md` have content.
- Packaging: `codex-cli/package.json` (`@openai/codex`, bin launcher), `sdk/typescript`,
  `sdk/python` (`openai-codex`), `sdk/python-runtime`, DotSlash, winget.

Notable: scoped AGENTS.md next to the code; personal agent files gitignored; architecture
boundaries as CI scripts; a workflow README that explains the CI strategy; blob-size policy;
`.worktreeinclude`.

### 1.7 simonw/llm (Python, setuptools; 122 files)

Purpose: "A CLI tool and Python library for interacting with OpenAI, Anthropic's Claude, Google's
Gemini ... and dozens of other Large Language Models" (`README.md:32`). Version 0.37.1. License
Apache-2.0.

Top level: `.github/`, `.gitignore`, `.readthedocs.yaml`, `AGENTS.md`, `Justfile`, `LICENSE`,
`MANIFEST.in`, `README.md`, `docs/`, `llm/`, `mypy.ini`, `pyproject.toml`, `pytest.ini`,
`ruff.toml`, `tests/`.

(a) Agents and harnesses
- `AGENTS.md` (24 lines): "Setting up a development environment" (`pip install -e '.[test]'`,
  `pytest`) and "Building the documentation". It is stale: `pyproject.toml` has no `test` extra;
  dev deps are in `[dependency-groups] dev` and CI uses `pip install . --group dev`
  (`.github/workflows/test.yml`); `docs/contributing.md` uses `uv run pytest`.
- Nothing else: no `CLAUDE.md`, `.claude/`, `.cursor/`, skills, `llms.txt`, devcontainer,
  `.editorconfig`.

(b) Developers
- `docs/contributing.md` (66 lines, not at root): Contributing, recorded HTTP cassettes
  (pytest-recording + syrupy), Debugging tricks, Documentation, Release process (update
  `docs/changelog.md`, bump `pyproject.toml`, `just cog`, create a GitHub release ->
  `publish.yml`, then run the Homebrew tap workflow by hand).
- No CODE_OF_CONDUCT, SECURITY, CODEOWNERS, issue templates, PR template, pre-commit.
- `docs/changelog.md` (1,254 lines): `(v0_37_1)=` MyST label then `## 0.37.1 (2026-11-03)`,
  `###` subsections for big releases, bullets link PRs and thank contributors.
- Workflows: `test.yml` (3 OSes x Python 3.11-3.15; `cog --check` on docs; black, mypy, ruff;
  installs real plugins and runs `tests/test-llm-load-plugins.sh`; `python -m build`),
  `publish.yml` (`release: created`; `test` job then `deploy` with `environment: release`,
  `id-token: write`, `pypa/gh-action-pypi-publish` with no token = trusted publishing),
  `cog.yml` (same-repo PRs: run `cog -r` and commit "Ran cog"), `stable-docs.yml` (keeps a
  `stable` branch at the last release; `!stable-docs` in a commit message cherry-picks docs).
- `.github/dependabot.yml` (pip daily, grouped), `.github/FUNDING.yml` (`github: [simonw]`).
- `Justfile`: `default` (test+lint), `test`, `lint` (black, cog --check, mypy, ruff), `cog`,
  `docs` (sphinx-autobuild), `fix`, `push` (test+lint then `git push`). All via `uv run`.
- `ruff.toml`, `mypy.ini`, `pytest.ini`, `[tool.black]` in `pyproject.toml`. `MANIFEST.in`:
  `global-exclude tests/*`. `.readthedocs.yaml` (pdf and epub too).

(c) Users
- `README.md` (410 lines) is generated: one cog block runs `sphinx-build -M markdown ./docs` and
  pastes `docs/index.md` with links rewritten to `https://llm.datasette.io/en/stable/...`
  (`docs/conf.py` `markdown_http_base`). Badges: repo, PyPI, changelog, tests, license, Discord,
  Homebrew. Headings: `# LLM`, `## Quick start` (pip, brew, pipx, `uv tool install`),
  `## Project news`, `## Contents` (the full docs TOC).
- Docs: Sphinx + furo + MyST (`docs/conf.py`), 33 md, hosted on Read the Docs. `docs/help.md`
  (1,276 lines) embeds every `--help` via cog; `docs/logging.md` embeds the SQLite schema;
  `docs/plugins/` (directory, hooks, tutorial, and the tutorial plugin's source in
  `docs/plugins/llm-markov/`).
- Plugins: pluggy entry-point group `llm` (`llm/plugins.py`, `llm/hookspecs.py`); `py.typed`.

Notable: README generated from docs; `--help` output and schemas kept in sync by cog and checked
in CI; two-layer cog enforcement (bot commit for same-repo PRs, `--check` for forks); OIDC trusted
publishing gated by a full test matrix; a `stable` docs branch.

### 1.8 Aider-AI/aider (Python, setuptools_scm; ~685 files)

Purpose: "AI Pair Programming in Your Terminal" (`README.md:6`). Package `aider-chat`. License
Apache-2.0 (`LICENSE.txt`).

Top level: `.dockerignore`, `.flake8`, `.github/`, `.gitignore`, `.pre-commit-config.yaml`,
`CNAME`, `CONTRIBUTING.md`, `HISTORY.md`, `LICENSE.txt`, `MANIFEST.in`, `README.md`, `aider/`
(package, with the Jekyll site inside at `aider/website/`), `benchmark/`, `docker/`,
`pyproject.toml`, `pytest.ini`, `requirements.txt`, `requirements/`, `scripts/`, `tests/`.

(a) Agents and harnesses
- None: no AGENTS.md, CLAUDE.md, CONVENTIONS.md, `.cursor`, `.claude/`, `llms.txt`,
  devcontainer, `.vscode`, `.editorconfig`. `.aider*` is gitignored (`.gitignore:5`).
- Dogfooding is measured instead: `scripts/blame.py:98` counts commits whose subject starts
  with `aider:` or carry `co-authored-by: aider`; `aider/website/_data/blame.yml` stores per
  release counts; `HISTORY.md` ends each release with "Aider wrote N% of the code in this
  release"; `README.md:35` shows a "Singularity 88%" badge.

(b) Developers
- `CONTRIBUTING.md` (241 lines): Bug Reports, LLM Benchmark Results, Pull Requests, Licensing
  (an Individual CLA, line 37), Setting up a Development Environment, Coding Standards ("No
  Type Hints", Managing Dependencies, Pre-commit Hooks).
- No CODE_OF_CONDUCT, SECURITY, CODEOWNERS, PR template, dependabot.
- `HISTORY.md` (1,533 lines): `### main branch` then `### Aider vX.Y.Z`; written by aider itself
  via `scripts/update-history.py` (runs `aider --model gpt-5.5` with the git log and diff).
- One issue form `.github/ISSUE_TEMPLATE/issue.yml` (20 lines: "Question or bug report"); no
  config.yml.
- Workflows: `release.yml` (`v*` tag: build + twine with a token), `docker-release.yml`
  (multi-arch, `aider` and `aider-full`), `docker-build-test.yml`, `ubuntu-tests.yml`,
  `windows-tests.yml` (3.10-3.14), `check_pypi_version.yml` + `windows_check_pypi_version.yml`
  (daily `pip install aider-chat` smoke test), `pages.yml` (Jekyll build, deploy, then
  `linkchecker` against aider.chat), `pre-commit.yml`, `issues.yml` (cron every 12h runs
  `scripts/issues.py --yes`, a triage bot that closes duplicates and stale issues).
- `scripts/versionbump.py` (checks main/clean/synced, writes `__version__`, tags, pushes, then
  bumps to `.dev`). `.pre-commit-config.yaml`: isort, black, flake8, codespell.
- `requirements/*.in` compiled with `uv pip compile` against `requirements/common-constraints.txt`
  (`scripts/pip-compile.sh`). `docker/Dockerfile` with targets `aider` and `aider-full`.
- `benchmark/`: Exercism/polyglot harness run in Docker (`benchmark/README.md`).

(c) Users
- `README.md` (180 lines): logo SVG, H1, animated `screencast.svg`, 5 cog-generated badges
  (stars, PyPI installs, tokens/week, OpenRouter rank, Singularity), `## Features` (9 H3 with
  icons), `## Getting Started` (line 103: `python -m pip install aider-install && aider-install`),
  `## More Information` (Documentation; Community), `## Kind Words From Users` (~25 quotes).
- Docs: Jekyll + just-the-docs in `aider/website/` (142 md, 30 blog posts), served at aider.chat
  (`CNAME`, `pages.yml`). Install page lists `aider-install`, curl/PowerShell one-liners
  (vendored `aider/website/install.sh`, 1,694 lines), `uv tool install`, pipx, Docker.
- `aider/website/docs/usage/conventions.md` documents the user-side CONVENTIONS.md feature.

Notable: self-authorship metric; changelog written by the tool; cog-synced docs; docs tree inside
the package for the `/help` RAG feature; post-release install smoke tests; a plain-Python
scheduled issue bot.

### 1.9 stablyai/orca (TypeScript, Electron, pnpm; ~39,917 files)

Purpose: "The AI Orchestrator for 100x builders. Run Claude Code, Codex, and any other coding
agent in parallel, each in its own worktree" (`README.md:19-20`). v1.4.214. License MIT
(Lovecast Inc.).

Top level: `.claude/settings.json`, `.gitattributes`, `.github/` (73 workflows), `.husky/`,
`.mcp.json`, `.oxfmtrc.json`, `.oxlintrc.json`, `AGENTS.md`, `Casks/`, `LICENSE`, `README.md`,
`cloud/`, `components.json`, `config/`, `docs/`, `electron.vite.config.ts`, `examples/`,
`mobile/`, `native/`, `opencode.json`, `orca.yaml`, `package.json`, `pnpm-*`, `resources/`,
`skill-guides/`, `skill-stubs/`, `skills/`, `src/`, `tests/`, `tsconfig.json`,
`vite.web.config.ts`.

(a) Agents and harnesses
- `AGENTS.md` (66 lines): Useful Commands, Don't Poll the CI (`gh run watch`), Repo Rules ("Run
  `pnpm check:changed` ... right before every push. Never `--no-verify`"), Design System,
  Electron UI Validation (`ORCA_BACKGROUND_LAUNCH=1`, never steal focus), Code Style (reuse
  first, avoid comments, no `helpers`/`utils` file names), First Class Citizens, Footguns.
  "**Do not add tests by default.**" Links out to `docs/agents-md-refs/` (5 files:
  `component-fixtures.md`, `cross-platform-support.md`, `git-workflow.md`,
  `macos-daemon-tcc-attribution.md`, `test-antipatterns.md`).
- Nested: `tests/AGENTS.md` (19 lines), `tests/e2e/AGENTS.md` (40), `src/main/daemon/AGENTS.md`
  (50).
- `.claude/settings.json` (11 lines): local marketplace from `./config/agent-plugins`, enables
  `orca-typescript@orca-agent-plugins` (a repo-local TypeScript LSP plugin), disables
  `typescript-lsp@claude-plugins-official`. No committed skills/commands/hooks under `.claude/`.
- `.mcp.json` (9 lines): one stdio server `orca-component-fixtures`
  (`config/scripts/component-fixtures/fixtures-mcp-server.mjs`) that renders and screenshots UI
  fixtures for agents.
- `opencode.json` (26 lines): OpenCode permissions (ask on `*.env`, external dirs, doom loops)
  and the same custom LSP. `orca.yaml` (4 lines): the project's own workspace setup recipe.
- `skills/` (11 `SKILL.md`, 43-62 lines each; frontmatter `name`, folded `description`) are
  generated stubs from `skill-stubs/` + `_shared/cli-resolution.md`; they resolve the right
  executable then run `orca skills get <name>` to load the version-matched guide from
  `skill-guides/` (bundled into the CLI; digests in `resources/skills/released-digests.json`).
- No `CLAUDE.md`, `.cursor`, copilot instructions, `llms.txt`, devcontainer, `.vscode`.
- `.husky/pre-commit`: `pnpm exec lint-staged`. AI review: `.github/workflows/pullfrog.yml`.

(b) Developers
- `.github/CONTRIBUTING.md` (289 lines): Before You Start, Local Setup (dev profiles, parallel
  instances), Branch Naming, Before Opening a PR, Pull Requests, Release Process, Release
  Channels. `.github/CODEOWNERS` (locales, `/cloud/`).
- No CODE_OF_CONDUCT, SECURITY, CHANGELOG, FUNDING, renovate. `config/dependency-security.md`.
- Issue forms `bug_report.yml`, `feature_request.yml`, `other.yml`, `config.yml`
  (`blank_issues_enabled: false`). `.github/pull_request_template.md` (64 lines): ELI5, What
  Changed, Why, Linked Issue, Visual Proof (before/after required), Testing, Risk, AI Disclosure,
  Review, Agent skill upstream boundary, Checklist.
- `.github/dependabot.yml`: npm monthly, limited to one package. `pnpm-workspace.yaml`
  `minimumReleaseAge: 4320`.
- 73 workflows: `pr.yml` main gate, many PR-time e2e/benchmark/contract jobs, `release-cut.yml`
  (dispatch; computes version, tags, builds, publishes), `homebrew-bump.yml` (bumps `Casks/`),
  `readme-downloads-badge.yml` (cron renders `docs/assets/readme-downloads.svg`),
  `issue-os-labeler.yaml`, cache warmers. `.github/scripts/check-root-directory-entries.mjs`
  blocks new root entries unless allowlisted.
- `config/electron-builder.config.cjs`, `electron-updater` from GitHub releases, SignPath for
  Windows. `Casks/orca.rb` + `orca@rc.rb`: the repo doubles as its Homebrew tap.
- Lint: `.oxlintrc.json` (229 lines), `.oxfmtrc.json`, `config/oxlint-anti-slop.json`,
  ast-grep `config/sgconfig.yml`, `knip.json`, ~25 `config/*-baseline.txt` ratchets enforced by
  `check:*-ratchet` scripts in `package.json` (212 scripts).

(c) Users
- `README.md` (321 lines): badges (stars, self-rendered downloads SVG, MIT, Discord, X,
  platforms), logo, hero `docs/assets/readme-hero.jpg`, "Download Orca" link at line 23, Features
  (13 H3 with animated webp), Supported Agents (30+ chips), Install (line 260: dmg/exe/AppImage,
  `brew install --cask stablyai/orca/orca`, AUR, App Store, APK), Community, Developing, Signed
  Builds, License. 8 translations in `docs/readme/README.*.md`.
- Docs: `docs/site/` (Next.js + Fumadocs, Vercel), `docs/reference/` (plugin API),
  `docs/STYLEGUIDE.md`, design docs; 59 md under `docs/`.
- `examples/plugins/` (7 sample plugins, each with `orca-plugin.json`).

Notable: three-layer skill distribution that stays version-matched; a root-entry allowlist in
CI; one repo-local LSP served to two harnesses; an MCP server for UI fixtures; ratchet baselines
and an anti-slop lint plugin; a PR template with AI disclosure and visual proof.

### 1.10 sst/opencode (TypeScript, Bun monorepo; 11,394 files)

Purpose: "The open source AI coding agent." (`README.md`). Default branch `dev`. License MIT.

Top level: `.github/`, `.husky/`, `.opencode/`, `.vscode/`, `.zed/`, `.editorconfig`,
`.gitattributes`, `.gitleaksignore`, `.oxlintrc.json`, `.prettierignore`, `AGENTS.md`,
`CHANGELOG.md`, `CONTRIBUTING.md`, `LICENSE`, `README.md` + 21 `README.<lang>.md`,
`SECURITY.md`, `bun.lock`, `bunfig.toml`, `flake.nix`, `infra/`, `install` (492-line installer),
`nix/`, `package.json`, `packages/` (35), `patches/`, `salesforce/`, `script/`, `sdks/vscode/`,
`services/`, `specs/v2/`, `sst.config.ts`, `strobe.json`, `tsconfig.json`, `turbo.json`.

(a) Agents and harnesses
- `AGENTS.md` (216 lines, no H1): Live TUI Testing, Live Desktop Diagnostics, TUI Stories, TUI
  Theme Tokens, Branch Names (3 words, no `feat/`), Commits and PR Titles, Style Guide (no
  `else`, no destructuring, "Never alias imports", avoid `any` and try/catch), Testing, Checks
  (`bun run check`; "Never run `tsc` directly"), Session Core. User-facing PRs must carry a
  looping SVG under `### Visual` for the desktop "What's new" dialog.
- 17 nested `AGENTS.md` (684 lines total), e.g. `packages/app/AGENTS.md` (154),
  `packages/core/src/tool/AGENTS.md` (61), `services/site/src/docs/AGENTS.md` (42).
- `.opencode/` (dogfood config): `opencode.jsonc`, `agent/translator.md` (918 lines) +
  `glossary/*.md` (18 locales), `command/` (`ai-deps`, `commit`, `issues`, `learn` = "Extract
  non-obvious learnings from session to AGENTS.md files", `rmslop`, `spellcheck`, `translate`),
  `skills/*/SKILL.md` (8: `app-e2e-tests`, `component-tests`, `effect`, `opencode-dev`,
  `rtl-aware-development`, `tui-tests`, `unit-tests`, `sample-skill`; test skills cite CI by
  file:line), `tool/github-pr-search.ts`.
- `specs/v2/` (7 files): ownership README, current contracts (`session.md`, `tools.md`), decision
  records (`event-stream-architecture.md`, `provider-policy.md`, ...).
- No `CLAUDE.md`, `.claude/`, `.cursor`. `.vscode/*.example.json`, `.zed/settings.json`,
  `.editorconfig`, `.husky/pre-push` (Bun version check, `bun run check`).
- llms.txt generated at runtime: `services/site/src/routes/llms.txt.ts`, `llms-full.txt.ts`.
- AI in CI: `bot-docs-locale.yml` runs `opencode run --agent docs` with `"*": "deny"` permissions
  except read/edit/glob/task to translate docs.

(b) Developers
- `CONTRIBUTING.md` (112 lines): accepted change types, "UI and core product features require
  design review", "Long, AI-generated PR descriptions and issues may be ignored", link issues,
  conventional titles. `SECURITY.md` (47 lines): threat model (No Sandbox, Server Mode, Out of
  Scope), GitHub advisory then `security@anoma.ly`. No CODE_OF_CONDUCT.
- `CHANGELOG.md` (1,330 lines): `## vX.Y.Z — date`, `### Highlights`, per-area `#### Improvements`
  / `#### Bug fixes`. Also served by `services/changelog`.
- `.github/CODEOWNERS` (`/.github/` to `@anomalyco/releasers`, "the release security
  boundary"), `.github/TEAM_MEMBERS`. Issue forms `bug-report.yml`, `feature-request.yml`,
  `config.yml` (`blank_issues_enabled: false`, Discord). `pull_request_template.md` (36 lines:
  Issue, Type, What, How verified, Visual, Screenshots, Checklist).
- 22 workflows: `check.yml`, `check-test.yml`, `check-docs.yml`, `check-nix.yml`,
  `check-bot-scope.yml` (a bot branch may change only `nix/hashes.json`), `bot-nix-hashes.yml`,
  `bot-docs-locale.yml`, `deploy*.yml` (SST/Cloudflare), `release.yml` (plan, tag, build, sign,
  attest, publish npm/homebrew/aur/winget/docker/GitHub/discord), `release-dry-run.yml`,
  `nightly-beta.yml`, `triage-close-issues.yml`, `triage-close-prs.yml`,
  `triage-compliance-close.yml` (30 min), `triage-contributor.yml`, `triage-pr-standards.yml`
  (title regex, template compliance).
- No dependabot/renovate; `bunfig.toml` `exact = true`, `minimumReleaseAge = 259200`.
  `.github/release/*.sh` (25 scripts). `.gitleaksignore`.
- Lint: `.oxlintrc.json` loads a vendored anti-slop plugin (`script/oxlint/anti-slop/UPSTREAM.md`),
  ast-grep rules in `script/ast-grep/` with tests, `script/lint-changed.ts` (touched files must be
  fully clean). Root `test` script exits 1; `bunfig.toml` `[test] root = "./do-not-run-tests-from-root"`.

(c) Users
- `README.md` (114 lines, H3s only): Discord, npm, build badges; light/dark logo `<picture>`;
  screenshot; a 22-link language bar; Installation first (curl `opencode.ai/v2/install`, npm,
  brew tap, pacman/paru, mise, nix, desktop installers), Desktop App, Agents, Documentation,
  Contributing, Building on OpenCode.
- Docs: `services/site/src/docs/content/` (69 mdx, custom SolidStart MDX pipeline, served at
  `/v2/docs`); older Starlight tree in `packages/web/src/content/docs/` with 17 locale folders.
- `sdks/vscode/` extension; `packages/cli/Dockerfile`.

Notable: tests blocked at the root; test know-how in skills citing CI lines; a `/learn` command
that writes to nested AGENTS.md; anti-slop lint with provenance; bot auto-merge restricted by
scope; PR SVGs shown in the product.

### 1.11 NousResearch/hermes-agent (Python + TS; ~22,610 files)

Purpose: "The self-improving AI agent built by Nous Research" (`README.md:19`). Package
`hermes-agent`, version placeholder `0.0.0`. License MIT.

Top level (abridged): `.coderabbit.yaml`, `.env.example` (546 lines), `.envrc`,
`.gitattributes`, `.github/` (45 workflows), `.hadolint.yaml`, `.mailmap`, `.nvmrc`,
`.prettierrc`, `.python-version`, `AGENTS.md`, `CONTRIBUTING.md` + `.es`, `Dockerfile` (584
lines), `LICENSE`, `README.md` + `.es`/`.ur-pk`/`.zh-CN`, `SECURITY.md` + `.es`, `SOUL.md`,
`acp_adapter/`, `agent/`, `apps/`, `assets/`, `cli.py`, `contributors/`, `cron/`, `docker/`,
`evals/`, `flake.nix`, `gateway/`, `hermes_cli/`, `hermes_state.py` + 62 `hermes_state_*.py`,
`justfile`, `lefthook.yml`, `locales/`, `optional-mcps/`, `optional-skills/`, `plugin-catalog/`,
`plugins/`, `pm/`, `providers/`, `pyproject.toml` (835 lines), `ruff.toml`, `scripts/`,
`setup-hermes.sh`, `skills/`, `tests/`, `tests-js/`, `tools/`, `tui_gateway/`, `ui-tui/`,
`uv.lock`, `web/`, `website/`.

(a) Agents and harnesses
- `AGENTS.md` (169 lines): "hub: what applies everywhere, then a routing table". H2s: What
  Hermes Is, Contribution rubric, Development Environment, Project Structure (facade + siblings),
  Rules that apply everywhere (two invariants: "Per-conversation prompt caching is sacred", "The
  core is a narrow waist"; a footprint ladder extend -> CLI+skill -> gated tool -> plugin -> MCP
  -> core tool; `scripts/run_tests.sh`, never bare pytest; size caps), Routing Table.
- 14 area `AGENTS.md` (14-222 lines, among them `agent/`, `cron/`, `gateway/`, `hermes_cli/`,
  `hermes_platform/`, `plugins/`, `pm/`, `skills/`, `tests/`, `tools/`, `tui_gateway/`, `web/`,
  `apps/desktop/src/`) plus `gateway/platforms/ADDING_A_PLATFORM.md` (445 lines). Size is
  enforced by `scripts/ci/check_agents_md_size.py`: root <= 12k chars, each root-to-area chain
  <= 30,720 chars.
- `SOUL.md`: the default agent persona, one line. `.coderabbit.yaml`: turns the org AI reviewer
  off with the reason in comments; summon with `@coderabbitai review`.
- No `CLAUDE.md`, `.claude/`, `.cursor/`, `llms.txt`, devcontainer, `.vscode`, `.editorconfig`.
- `skills/` (44 SKILL.md in 12 categories; frontmatter `name`, `description`, `version`,
  `author`, `license`, `platforms`, `metadata.hermes.{tags,related_skills,category}`),
  `optional-skills/` (142, "not activated by default"), `optional-mcps/` (66 `manifest.yaml`,
  "Presence in this directory = approval"), `plugin-catalog/` (~1,063 YAML, exact SHA pins,
  rules in `plugin-catalog/README.md` mirrored into docs and checked by
  `tests/website/test_catalog_rules_mirror.py`).
- `.envrc` (direnv `use flake`), `lefthook.yml` (pre-commit ruff + ESLint), `scripts/check
  --install-hook`. No workflow runs an AI agent.

(b) Developers
- `CONTRIBUTING.md` (1,044 lines): Priorities, Search First, Skill or Tool?, Plugins ship
  standalone, Submitting to the Catalog, Setup, Structure, Architecture, Code Style, Adding a
  Tool/Skill/Theme, Cross-Platform, Security (dependency pinning), PR Process.
- `SECURITY.md` (335 lines): Reporting (advisories or `security@nousresearch.com`), Trust Model,
  Scope, Deployment Hardening, Disclosure. No CODE_OF_CONDUCT.
- No CHANGELOG file; `scripts/release.py generate_changelog()` builds notes from categorized
  commits (`website/docs/developer-guide/stable-releases.md`).
- `contributors/emails/` (~2,323 one-file-per-email -> login mappings, no merge conflicts),
  `contributors/reattributed.tsv`, `.mailmap` (109 lines). `.github/CODEOWNERS` (66 lines; core
  team owns `.github/`, `scripts/ci/`, and the committed prompt surface
  `tests/fixtures/prompt_surface/`).
- Issue forms `bug_report.yml` (162 lines), `feature_request.yml`, `setup_help.yml`, `config.yml`
  (`blank_issues_enabled: true`, 4 links). `PULL_REQUEST_TEMPLATE.md` (76 lines, with a "For New
  Skills" section).
- 45 workflows mapped in `.github/workflows/README.md` (603 lines): `ci.yaml` fans out to
  reusable `lint.yml`, `tests.yml`, `tests-os.yml`, `js-tests.yml`, `rust-tests.yml`,
  `repo-guards.yml`, `catalog-tests.yml`, `docs-site-checks.yml`; many install/desktop e2e;
  `osv-scanner.yml`; `canary-release.yml`, `stable-release*.yml`, `docker.yml`, `deploy-site.yml`.
  `.github/dependabot.yml` github-actions only. `.github/blob-size-allowlist.txt` + 500 KiB check.
- `ruff.toml` (473 lines, `banned-api` forbids raw `pm.uv` imports), `.hadolint.yaml` (each
  ignore justified), `justfile` (lint recipes), `scripts/check` (local mirror of CI lint),
  `scripts/code_health/` size and complexity ratchet.
- `Dockerfile` (digest-pinned debian, SQLite from source), `docker-compose.yml`, `docker/`
  (s6 services). `flake.nix` + `nix/` (NixOS and Home Manager modules).

(c) Users
- `README.md` (243 lines): for-the-badge shields (Docs, Discord, MIT, Nous, 3 language badges),
  `assets/banner.png`, feature table, Quick Install (line 35: curl, PowerShell, MSIX, Termux APT
  repo), Getting Started, Nous Portal, CLI vs Messaging, Documentation (15-row table),
  Migrating, Contributing, Community, License. Translations cross-link unevenly.
- Docs: Docusaurus 3 in `website/` (436 md/mdx + 265 zh-Hans), `developer-guide/` holds the
  long-form area docs `AGENTS.md` points to.
- `setup-hermes.sh` ("THE dev-environment entry point", no pip fallback), `scripts/install.sh`
  / `.ps1`, custom `pm/` package manager, Docker, Nix.

Notable: router AGENTS.md with a CI-enforced size budget; facade-plus-siblings file layout with a
ratchet; one-file-per-contributor mapping; presence-equals-approval catalogs; committed prompt
surface under CODEOWNERS; local mirror of CI lint.

### 1.12 block/goose (Rust workspace + Electron; ~2,547 files)

Purpose: "your native open source AI agent — desktop app, CLI, and API — for code, workflows, and
everything in between" (`README.md`); part of AAIF at the Linux Foundation. Toolchain 1.99.0
(`rust-toolchain.toml`), Hermit-pinned tools (`bin/hermit.hcl`). License Apache-2.0.

Top level: `.blox/`, `.cargo/`, `.devcontainer/`, `.github/`, `.goosehints`, `.intersect/`,
`AGENTS.md`, `CLAUDE.md`, `BUILDING_DOCKER.md`, `BUILDING_LINUX.md`, `RISCV_SETUP.md`,
`CUSTOM_DISTROS.md`, `GOVERNANCE.md`, `MAINTAINERS.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`,
`CONTRIBUTING.md`, `I18N.md`, `MERGE_FIXES.md` (branch notes left on main), `RELEASE.md`,
`RELEASE_CHECKLIST.md`, `release-plz.toml`, `Cargo.*`, `clippy.toml`, `deny.toml`,
`Dockerfile`, `Justfile` (500 lines), `flake.nix`, `download_cli.sh`/`.ps1`,
`test_acp_client.py` (stray), `bin/`, `buzz/`, `crates/` (15), `documentation/`, `evals/`,
`examples/`, `oidc-proxy/`, `scripts/`, `services/`, `ui/`, `workflow_recipes/`.

(a) Agents and harnesses
- `AGENTS.md` (131 lines): Contribution Workflow (implement an issue only when its project-board
  Status is "Ready"), MCP Server Directory, GitHub Communication ("keep comments short"), Setup
  (`source bin/activate-hermit`), Commands (Build/Test/Lint/Format/UI; "Run these only if the
  user has asked you to build/test your changes"), Structure, Development Loop, Rules, Code
  Quality, Never ("Never: Overwrite a live binary in place ... macOS SIGKILLs running
  processes"), Entry Points (`crates/goose-cli/src/main.rs`, `ui/desktop/src/main.ts`).
- `CLAUDE.md` (1 line): `@AGENTS.md`; repeated as `documentation/CLAUDE.md` ->
  `documentation/AGENTS.md` (32 lines: "goose" is always lowercase; MCP Registry rule).
- `.goosehints` (18 lines, goose's native context file) is stale: it names `goose-bench` and
  `goose-server` crates that no longer exist and tells to `just generate-openapi`, while
  `AGENTS.md` says "Never: Recreate `ui/desktop/src/api`". Nested `documentation/.goosehints`,
  `ui/desktop/.goosehints` (85 lines).
- `.github/copilot-instructions.md` (101 lines): rules for Copilot review: "Only comment when you
  have HIGH CONFIDENCE (>80%)", lists what CI already checks so the reviewer skips it.
- `.devcontainer/devcontainer.json` + `Dockerfile` (`mcr.microsoft.com/devcontainers/rust:1`,
  apt deps, rust-analyzer, `postCreateCommand: cargo build`).
- `.blox/workstation.yaml` (internal run target), `.intersect/intersect-config.yaml`
  (`PR_REVIEW: true`, external review bot). Not present: `.claude/`, `.cursor*`, `.vscode/`,
  `.editorconfig`, `.mcp.json`.
- `documentation/static/llms.txt` (58 lines): a static index of docs pages for LLMs.
- `evals/harbor/.agents/skills/compare-tasks/SKILL.md` (227 lines), a nested maintainer skill.
- `workflow_recipes/release_risk_check/recipe.yaml` (116 lines): a goose recipe that scores PRs
  HIGH/MEDIUM/LOW with `release_risk_report.py` then asks an LLM to review risky ones;
  referenced by `RELEASE_CHECKLIST.md`.
- AI in CI: `goose-release-notes.yml` runs `goose run --recipe` after a release to write release
  notes and post to Discord; `pr-smoke-test.yml` and `model-toolcall-conformance.yml` run live
  providers. AI review comes from Codex (`CONTRIBUTING.md` "AI Code Reviews"), Copilot and
  Intersect.

(b) Developers
- `CONTRIBUTING.md` (363 lines): Issue Workflow, LLM Provider Integrations, From Issue to PR, AI
  Code Reviews (answer every Codex comment), "We'll close any vibe coded submissions",
  Development Setup, Conventional Commits.
- `CODE_OF_CONDUCT.md` (Contributor Covenant 3.0). `SECURITY.md` (15 lines): a prompt-injection
  CAUTION block, GitHub private reporting, escalation to the AAIF governance committee.
- `GOVERNANCE.md` (199 lines: Contributors / Maintainers / Core Maintainers, consensus,
  nomination, succession), `MAINTAINERS.md` (3 lists of handles).
- `RELEASE.md` (weekly Tuesday cron opens a version-bump PR, merge creates `release/<V>`,
  `git tag v<V>` triggers `release.yml` and auto-creates the next patch branch),
  `RELEASE_CHECKLIST.md`, `release-plz.toml` (workspace `release = false`; only the "gdk" version
  group is published to crates.io with `gdk-v{{version}}` tags). No root CHANGELOG; per-crate
  `crates/goose-sdk/CHANGELOG.md` etc.; app release notes are AI-generated into GitHub Releases.
- `.github/CODEOWNERS` (2 lines: `* @aaif-goose/goose-maintainers`). Issue templates are
  Markdown: `bug_report.md`, `feature_request.md`, `config.yml` (`blank_issues_enabled: false`);
  `.github/DISCUSSION_TEMPLATE/qa.yml`. `pull_request_template.md` (Summary, Testing, Related
  Issues, Screenshots).
- 39 workflows: `ci.yml` (fmt, test, clippy, desktop lint), `mcp-conformance.yml`,
  `cargo-deny.yml`, `cargo-machete.yml`, `scorecard.yml` (OpenSSF), build/bundle reusables,
  the release chain (`minor-release.yaml`, `create-version-bump-pr.yaml`,
  `create-release-branch.yaml`, `release.yml`, `patch-release.yaml`, `canary.yml`),
  `publish-docker.yml`, `publish-npm.yml` (`@aaif/goose-acp`), `gdk-release*.yml`,
  `deploy-docs-and-extensions.yml`, `pr-website-preview.yml`, `dependabot-auto-merge.yml`,
  `quarantine.yml` (auto-closes PRs from `vars.QUARANTINED_USERS`), `stale.yml`, `take.yml`.
- `.github/dependabot.yml` (npm, cargo, actions weekly). `deny.toml` (each ignored advisory has
  a reason). `Justfile` (~70 recipes: checks, release builds, `run-ui`, ACP schema generation,
  version bumps, `tag-push`, `release-notes`). No pre-commit, no FUNDING.
- `oidc-proxy/`: a Cloudflare Worker that trades Actions OIDC tokens for an API key, so CI
  stores no provider secrets.

(c) Users
- `README.md` (63 lines): no logo, badges (license, Discord, CI, LF Insights, Repology,
  Trendshift), H1 goose, Get started (desktop download + `curl .../download_cli.sh | bash`),
  Quick links, Need help?, humor, community links.
- Docs: Docusaurus in `documentation/` (306 md/mdx, 114 blog posts), site goose-docs.ai;
  `documentation/static/servers.json` legacy MCP directory.
- Install: `download_cli.sh` (macOS/Linux/Windows/Termux, variant env vars), Homebrew cask and
  formula, release assets (`.deb`, `.rpm`, `.flatpak`, NSIS), npm `@aaif/goose-acp`, Docker,
  Nix, GDK on crates.io/Maven/PyPI.
- `examples/mcp-wiki/`, `examples/plugins/hello-hooks/`; `services/ask-ai-bot/` (Discord bot);
  `buzz/` (issues mirrored to Nostr).

Notable: one instruction file for many harness names; a Copilot review file that lists what CI
already checks; a release pipeline described as an ASCII flow that self-spawns the next branch;
the project dogfoods itself for release risk and release notes; the library subset released
separately; in-repo Hermit toolchain pins; two stray files on main (`MERGE_FIXES.md`,
`test_acp_client.py`).

### 1.13 openclaw/openclaw (TypeScript ESM, pnpm; ~64,810 files)

Purpose: "an open-source AI assistant that runs on your own computer and meets you in the
channels you already use" (`README.md:18`). Package `openclaw` v2026.11.1 (CalVer). License MIT
(OpenClaw Foundation).

Top level: `.agents/` (54 maintainer skills + `setup`/`resume`), `.claude/`, `.github/` (122
workflows), `.openclaw/worktree-profiles/`, `.vscode/`, `.ci-policy.md`, `.crabbox.yaml`,
`.env.example`, `.gitattributes`, `.oxlintrc.json`, `.oxfmtrc.jsonc`, `.semgrepignore`,
`.pre-commit-config.yaml`, `AGENTS.md`, `CHANGELOG.md` + `CHANGELOG/`, `CONTRIBUTING.md`,
`SECURITY.md`, `VISION.md`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, `README.md`, `appcast*.xml`
(Sparkle), `apps/`, `config/`, `crates/`, `custodian-skills/`, `deploy/`, `Dockerfile`,
`docker-compose.yml`, `fly.toml`, `render.yaml`, `docs/`, `examples/`, `extensions/` (182
plugins), `git-hooks/`, `openclaw.mjs` + runtime `*.mjs`, `package.json` (762 scripts),
`packages/` (25), `patches/`, `qa/`, `scripts/` (~3,171 files), `security/`, `skills/` (50),
`src/`, `taxonomy.yaml`, `test/`, `tools/`, `ui/`.

(a) Agents and harnesses
- `AGENTS.md` (121 lines, 19,732 chars). Line 3: "Keep this file under 20,000 characters, the
  size OpenClaw loads whole. Put long rules in the owning guide and leave a one-line pointer
  here." H2s: Choose good compromises, Design priorities, Working agreement, Execution
  discipline, One owner complete cutover, Runtime and code safeguards, Product and validation,
  Authority and safety, Read when relevant. It says "Read nearest scoped `AGENTS.md`" (line 17),
  "no agent-attribution trailers", and deep-links to `.agents/skills/*/SKILL.md#anchor`.
- 26 scoped `AGENTS.md` (`scripts/`, `ui/`, `docs/`, `extensions/`, `src/plugin-sdk/`,
  `src/agents/`, `src/gateway/`, `apps/{macos,ios,android}/`, `test/` (3 lines),
  `extensions/telegram/`...).
- No `CLAUDE.md` (`.gitattributes:2` still lists `CLAUDE.md -text`). `.claude/settings.json`: a
  SessionStart hook `node scripts/worktree-setup.mjs source`; `.claude/skills` is a symlink to
  `../.agents/skills`, so Claude Code and other harnesses share one skill tree.
- `.agents/setup`, `.agents/resume`: toolchain bootstrap scripts. `.agents/skills/` (54:
  `openclaw-pr-maintainer`, `openclaw-testing`, `release-openclaw-*`, `telegram-e2e-userbot`,
  `security-triage`, `pr-simplify`, `technical-documentation`...), frontmatter `name` +
  `description`.
- Three skill tiers: `skills/` (50 end-user skills; frontmatter adds `homepage`,
  `metadata.openclaw.{emoji,install}`), `custodian-skills/` (4 operator playbooks loaded at
  runtime, `src/skills/loading/workspace-skill-sources.ts:154`), `.agents/skills/` (maintainers).
- `.openclaw/worktree-profiles/gateway`: a directory list for sparse worktrees
  (`docs/concepts/managed-worktrees.md`). `.github/instructions/copilot.instructions.md` (64
  lines). `VISION.md` (163 lines) "owns product scope" per AGENTS.md. `taxonomy.yaml` (11,881
  lines) is a maturity scorecard, not labels. No `.cursor`, devcontainer, `.editorconfig`,
  `llms.txt`; instead docs pages carry `summary`/`read_when` frontmatter and `pnpm docs:list`
  renders `docs/docs_map.md`.
- AI in CI, all `openai/codex-action`: `docs-agent.yml` (after green CI on main, prompt
  `.github/codex/prompts/docs-agent.md`: "update existing docs only when they are stale"),
  `dated-todo-sweep.yml`, `maturity-scorecard.yml`, `release-validation-skill-runner.yml`.
  External bots: ClawSweeper (`clawsweeper-dispatch.yml`), Barnacle (`stale.yml`,
  `auto-response.yml`), `actions/labeler` with 1,035 lines of path rules (`.github/labeler.yml`).

(b) Developers
- `CONTRIBUTING.md` (284 lines): Quick Links, Maintainers, How to Contribute, Issue/PR/Contact
  Routing, PR Limits, Before You PR, Security-sensitive changes, Local commit hook, "AI/Vibe-Coded
  PRs Welcome!" ("No AI-assistance label or disclosure is required", line 216), Current Focus &
  Roadmap. No CODE_OF_CONDUCT.
- `SECURITY.md` (397 lines): private advisory or `security@openclaw.ai`, trust.openclaw.ai, no
  bounty; Security Posture, Runtime Requirements, Security Scanning. `security/opengrep/rules/
  ghsa-*/` turns each fixed advisory into a lint rule with fixtures.
- `CHANGELOG.md` (148 lines) is only an index (`<!-- openclaw:split-changelog -->`);
  `CHANGELOG/<ver>.md` (139 files) are generated mirrors of `docs/releases/<ver>.md` with a
  digest header; scripts `changelog:split`, `changelog:from-docs`, `changelog:check`.
- `.github/CODEOWNERS` (35 lines, "Hard security tier": secops owns CODEOWNERS, SECURITY.md,
  CodeQL, dependabot, zizmor). Issue forms `bug_report.yml`, `feature_request.yml`,
  `docs_bug_report.yml`, `config.yml` (`blank_issues_enabled: false`, community links).
  `pull_request_template.md` (62 lines: What Problem This Solves, User Impact, Why, Evidence).
- 122 workflows: core CI (`ci.yml`, testbox variants), security (`codeql*.yml` with 24 configs,
  `opengrep-precise*.yml`, `security-review.yml`, `dependency-audit`), dispatch-driven releases
  (`openclaw-release-*`, `openclaw-npm-release`, `full-release-*`), plugins, native apps, Docker,
  docs (`docs.yml`, `docs-agent`, `docs-external-links`), QA proofs (`mantis-*`), triage bots.
  `.github/zizmor.yml`, `.github/actionlint.yaml`; every `pull_request_target` carries an inline
  `# zizmor: ignore[...]` reason. `.github/dependabot.yml` (146 lines; npm, actions, docker,
  gradle, swift).
- `.pre-commit-config.yaml` (117 lines: whitespace, large files, shellcheck, actionlint, zizmor,
  ruff, oxlint, oxfmt, swiftlint, detect-private-key, pnpm-audit). `git-hooks/pre-commit` ->
  `scripts/pre-commit/guard-staged-content.mjs`. `config/*-baseline.txt` ratchets.
- `Dockerfile`, `docker-compose.yml`, `fly.toml`, `render.yaml`, `deploy/`. No FUNDING (donors
  listed in README).

(c) Users
- `README.md` (331 lines, 113 KB, mostly a contributor wall after line 138): light/dark banner,
  badges (CI, npm, Node, MIT, Discord), Install first at line 24 (`curl .../install.sh | bash`,
  PowerShell, `npm install -g openclaw@latest`), Quick start (`openclaw onboard`), How it fits
  together, Security, Documentation (goal-to-link table), Development, Governance, Community,
  Donors, Contributors, License.
- Docs: `docs/` (1,427 md, Mintlify-shaped `docs.json`), rendered by the separate openclaw/docs
  repo; 30 top-level dirs.
- Install: npm, installer scripts synced to openclaw.ai, Docker, native apps (`apps/`).
- `extensions/<name>/` layout, e.g. `extensions/brave/`: `openclaw.plugin.json` (id, categories,
  activation, setup envVars, uiHints, contracts), `package.json` with an `openclaw` block
  (install specs, `minHostVersion`, release flags), `index.ts`, `*-contract-api.ts`, `assets/`,
  `src/` with tests, `README.md`. Rule from `extensions/AGENTS.md`: "Bundled plugins. Same
  boundary as third-party plugins", imports limited to `openclaw/plugin-sdk/*`.

Notable: a self-capped AGENTS.md; one symlinked skill tree for all harnesses; three skill tiers;
changelog generated from docs; a docs agent in CI; advisories become lint rules; declarative
plugin manifests with one-to-one path labels.

### 1.14 mattpocock/skills (Markdown skills + a Claude Code plugin; 183 files)

Purpose: "Skills for Real Engineers. Straight from my .agents directory." (`gh api`
description); "My agent skills that I use every day to do real engineering - not vibe coding"
(`README.md`). Plugin `mattpocock-skills` v1.3.2 (`.claude-plugin/plugin.json`). License MIT.
316k stars.

Top level: `.agents/` (`adr/`, `install-block.md`, `invocation.md`, `writing-docs.md`),
`.changeset/`, `.claude-plugin/` (`plugin.json`, `marketplace.json`), `.github/`
(`ISSUE_TEMPLATE/`, 3 workflows), `.gitignore` (`node_modules`, `.claude`), `.out-of-scope/`
(9 rejection records), `AGENTS.md`, `CHANGELOG.md`, `CLAUDE.md`, `CONTRIBUTING.md`,
`GLOSSARY.md`, `LICENSE`, `README.md` (258 lines), `SCOPE.md`, `docs/` (`agents/`,
`engineering/`, `productivity/`), `package.json`, `scripts/` (3), `skills/` (buckets
`engineering/`, `productivity/`, `misc/`, `in-progress/`, `deprecated/`).

(a) Agents and harnesses
- `CLAUDE.md` (33 lines), with `AGENTS.md` as a symlink to it (one source, two names):
  the bucket rules (promoted buckets must appear in `README.md` and in `plugin.json`'s `skills`
  array; non-promoted must not), install wording copied from `.agents/install-block.md`, `claude
  plugin validate . --strict` after touching a manifest, bucket `README.md` lists, docs page
  per promoted skill (`docs/<bucket>/<skill>.md` following `.agents/writing-docs.md`),
  user-invoked vs model-invoked (`.agents/invocation.md`), `ask-matt` as the router that must
  stay in sync, `scripts/link-skills.sh`, "No em-dashes anywhere in this repo's prose", and
  "Every skill that dispatches a subagent says to start it with a fresh context window". It
  ends with its own `## Agent skills` / `### Triage labels` block pointing to
  `docs/agents/triage-labels.md` and `SCOPE.md`.
- `.agents/invocation.md` (26 lines): user-invoked = `disable-model-invocation: true` in
  `SKILL.md` plus `policy.allow_implicit_invocation: false` in `agents/openai.yaml`;
  dependencies are "Call the Skill tool with ..." instructions, one skill per call.
- `.agents/install-block.md` (121 lines): the canonical install wording per harness (Claude Code
  from `claude-plugins-official`, Codex/Copilot/VS Code from the repo's own marketplace, Gemini
  copies, everyone else skills.sh), with a table of which routes self-update and sources dated
  2026-10-08.
- `.agents/writing-docs.md` (96 lines): the docs-page template (What it does, When to reach for
  it, Prerequisites, free-form middle, Common questions, It's working if); absolute links only.
- `.agents/adr/0001-explicit-setup-pointer-only-for-hard-dependencies.md` (hard-dependency
  skills `to-tickets`, `to-spec`, `triage` tell the user to run `/setup-matt-pocock-skills`;
  soft ones only mention "the project's domain glossary") and
  `0002-ship-as-a-claude-code-plugin.md` (53 lines, with dated updates 2026-08-05, 10-07, 10-08:
  Codex now accepts a `skills` array and falls back to `.claude-plugin/`; symlinks are dropped on
  install).
- `skills/<bucket>/<name>/SKILL.md` + `agents/openai.yaml` (`interface.display_name`,
  `short_description`) for every skill; promoted buckets hold 20 engineering + 7 productivity
  skills; `skills/engineering/README.md` groups them User-invoked / Model-invoked.
- The `setup-matt-pocock-skills` skill (`skills/engineering/setup-matt-pocock-skills/SKILL.md`,
  120 lines) scaffolds a consumer repo: it explores `AGENTS.md`/`CLAUDE.md`, `GLOSSARY.md` (and
  "the legacy `GLOSSARY.md`", offering `git mv`), `docs/adr/`, `docs/agents/`, `.scratch/`; then
  writes an `## Agent skills` block (Issue tracker / Triage labels / Domain docs) and
  `docs/agents/{issue-tracker,triage-labels,domain}.md` from seed templates
  (`issue-tracker-github.md` with a "Pull requests as a triage surface" flag defaulted off and a
  "Wayfinding operations" section; `triage-labels.md` with the five roles `needs-triage`,
  `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`; `domain.md` with the
  single-context tree `GLOSSARY.md` + `docs/adr/`). It creates missing labels with `gh label
  create`.
- `.gitignore` ignores `.claude` (no committed Claude settings). No `.cursor`, devcontainer,
  `llms.txt`, MCP config.

(b) Developers
- `CONTRIBUTING.md` (25 lines): a routing table (bug -> `bug.yml`, change -> `idea.yml`,
  question -> Discussions Q&A, new skill -> Discussions Ideas after reading `.out-of-scope/`),
  "Pull requests are open to collaborators only", and rules for "Issues written with AI" (one
  problem per issue, short, repro first, no pasted specs, "Not your project's issues").
- `SCOPE.md` (35 lines): the bar (observed failure + fits the philosophy), per-bucket policy
  (`misc/` frozen, new skills closed), "Already decided" list of `.out-of-scope/*.md`, and the
  `needs-info` 14-day rule. `.out-of-scope/<concept>.md` (9 files, 11-28 lines) each record one
  rejected concept, why, and "Prior requests" by issue number (e.g.
  `harness-name-collisions.md` cites #423, #483, #857, #1019, #1037).
- `GLOSSARY.md` (30 lines): the repo's own domain terms (Issue tracker, buckets...).
- No SECURITY, CODE_OF_CONDUCT, CODEOWNERS, PR template (PRs are closed to outsiders),
  dependabot, pre-commit, lint config.
- Issue forms: `bug.yml` (62 lines; labels `[bug, needs-triage]`; fields Skill, Version or
  commit, Harness and version, Model and effort, What happened, What you expected; required
  checkboxes "one problem", "searched duplicates"), `idea.yml` (labels `[enhancement,
  needs-triage]`; a required "I've read `SCOPE.md`" checkbox), `config.yml`
  (`blank_issues_enabled: false`; 4 contact links to Discussions and `SCOPE.md`).
- Workflows: `triage-label.yml` (on issue opened: `gh issue edit --add-label needs-triage`, so
  nothing skips the queue), `needs-info.yml` (daily `actions/stale@v10` scoped to
  `only-issue-labels: needs-info`, closes after 14 days as `not_planned`, re-adds `needs-triage`
  on reply), `release.yml` (on push to main: `changesets/action@v1` opens a "chore: version
  skills" PR; `npm run version` runs `changeset version` then
  `scripts/sync-plugin-version.mjs` to copy the version into `plugin.json`).
- `CHANGELOG.md` (374 lines) generated by `@changesets/changelog-github`: `## 1.3.2` / `### Patch
  Changes` with PR, commit and issue links. `.changeset/*.md` hold pending entries.
- `package.json` (`private: true`, scripts `changeset`, `version`, `check-plugin-version`).
  `scripts/link-skills.sh` (symlinks promoted + in-progress skills into `~/.claude/skills` and
  `~/.agents/skills`; marked "dev-only ... not a supported installer"), `list-skills.sh`.

(c) Users
- `README.md` (258 lines): light/dark `<picture>` banner, one skills.sh badge, H1 "Skills For
  Real Engineers", newsletter link, `## Installation (30-second setup)` (per-harness `<details>`
  blocks copied from the install block, then "Run `/setup-matt-pocock-skills`"), `## Why These
  Skills Exist` (4 problems), `## Reference` (Engineering, Productivity; every skill name links
  to its `SKILL.md`).
- `LICENSE`: MIT. Docs: `docs/engineering/*.md` and `docs/productivity/*.md` (27 pages, no H1,
  absolute links), published at `aihero.dev/skills-<name>`; `docs/agents/triage-labels.md` is the
  repo's own setup output.
- Distribution: Claude Code plugin from the official marketplace (`.claude-plugin/plugin.json`
  lists the 27 promoted skill paths), the repo's own `marketplace.json` for Codex/Copilot/VS
  Code, skills.sh for the rest.

What hage has from this repo: the `## Agent skills` block in `hage:AGENTS.md` with Issue
tracker / Triage labels / Domain docs; `hage:docs/agents/issue-tracker.md` (72 lines, including
"Pull requests as a triage surface"), `triage-labels.md` (15 lines, the five canonical roles),
`domain.md` (51 lines); the five triage labels plus `wayfinder:*` labels created in the tracker
(`gh label list`); `hage:docs/adr/` with `status:` frontmatter (the `domain-modeling` ADR
format); a note in `.scratch/` (not in the public tree) that records the move from a
local-markdown tracker to GitHub; `hage:docs/research/` notes with a provenance header (the
`research` skill's output); a `teaching/` folder (not in the public tree) with mission, resource
and learning-record files (the `teach` skill's formats). What hage does not have: `GLOSSARY.md`
(hage keeps the legacy name `GLOSSARY.md`, which
the current setup skill offers to `git mv`); `SCOPE.md` and `.out-of-scope/`; the
`needs-triage` and `needs-info` workflows; issue forms that apply `needs-triage`; a
`CONTRIBUTING.md` with the "Issues written with AI" rules; ADRs for repo-level decisions under
`.agents/adr/` (hage's four ADRs are product decisions only).

Notable: `SCOPE.md` + `.out-of-scope/` as a public, citable rejection log; a one-line install
block that is the single source for README, docs and changesets; `agents/openai.yaml` beside
every `SKILL.md` for a second harness; a changesets-driven version PR that also syncs the plugin
manifest; a two-workflow triage queue (`needs-triage` on open, `needs-info` auto-close).

---

## 2. Cross-repo patterns

Counts are over the 14 repos. "Most" means 8 or more.

### 2.1 The de-facto standard (most repos)

- A root `README.md` with: badges (12/14; codex has none), a hero or logo image (11/14), install
  within the first two sections (14/14), a link to an external docs site (12/14) and a community
  link (Discord in 10/14). Length 60-450 lines except nanobot (933) and openclaw (331 lines but
  113 KB of contributor wall). Evidence: section 1 (c) of each repo.
- `LICENSE` at the root (14/14; MIT 7, Apache-2.0 5, dual 1, proprietary 1).
- `CONTRIBUTING.md` (13/14; not claude-code). Root in 10, `.github/` in orca, `docs/` in llm
  and codex. Every one says what PRs are accepted; 4 restrict or refuse external PRs (herdr,
  codex, mattpocock, opencode "design review").
- Root `AGENTS.md` (11/14: nanobot, ruff, uv, herdr, llm, orca, opencode, hermes, openclaw,
  goose, mattpocock). Codex has only scoped ones and gitignores personal files; claude-code has
  a `CLAUDE.md` with distinct content; aider has nothing. Lengths: 24-329 lines; the median is
  about 120. The shape in the best ones is a hub: a few universal rules plus a routing table
  to scoped docs (nanobot `.agent/`, hermes 14 area files, openclaw 26, orca
  `docs/agents-md-refs/`, opencode 17).
- `CLAUDE.md` where present is a pointer: `@AGENTS.md` in ruff and goose (mattpocock makes
  `AGENTS.md` a symlink to `CLAUDE.md`). Codex and mattpocock gitignore `.claude`; codex also gitignores `CLAUDE.md`.
- YAML issue forms in `.github/ISSUE_TEMPLATE/` (12/14; goose uses Markdown, llm has none), with
  `config.yml` (11/14), `blank_issues_enabled: false` in 8 (nanobot, claude-code, herdr, orca,
  opencode, openclaw, goose, mattpocock) and `true` in 3 (ruff, uv, hermes).
- CI on push and PR in `.github/workflows/` (13/14; mattpocock has triage-only workflows). The
  minimum is one `ci.yml` with lint + test (llm `test.yml`, aider `ubuntu-tests.yml`).
- Scheduled issue hygiene: stale/needs-info closers in 8 (claude-code, herdr, aider, opencode,
  codex, openclaw, goose, mattpocock).
- A one-line install (`curl ... | sh` or `uv tool install`/`npm i -g`) in 13/14 (mattpocock is
  a plugin install).
- `.gitattributes` with `* text=auto eol=lf` or similar (10/14).
- Dependency automation: dependabot (llm, herdr, codex, orca, hermes, goose, openclaw) or
  Renovate (ruff, uv); 9/14.
- A changelog of some kind (11/14): hand-written Keep-a-Changelog (herdr), per-series files
  (ruff, uv), generated from PRs or docs (ruff rooster, mattpocock changesets, openclaw from
  docs, opencode), hand-written notes (claude-code, llm, aider, codex pointer). Nanobot, hermes
  and orca have none.

### 2.2 What only the best do

- **A committed CI agent harness**: uv `agents/` (prompts, JSON output schemas, sandbox
  permission profiles, threat models, hooks) and `.github/workflows/issue-triage.yml ->
  reproduce-bug.yml -> fix-bug.yml`; openclaw `.github/codex/prompts/` with a docs agent that
  runs after green CI; claude-code `.claude/commands/*.md` run from Actions with a constrained
  `scripts/gh.sh`.
- **Security policy for agents in CI enforced by a linter**: claude-code `CLAUDE.md` +
  `.github/scripts/check_workflow_hardening.py` + `.github/egress-firewall.yaml`; uv
  `AGENTS.md` forbids `pull_request_target` and `.github/automations-dispatch.json` replaces it;
  openclaw's inline `# zizmor: ignore[...]` reasons; `zizmor.yml` in ruff, uv, openclaw.
- **Threat models as files agents read**: ruff `.agents/references/*-threat-model.md`, uv
  `agents/references/threat-model.md`; opencode's `SECURITY.md` is itself a threat model.
- **Size-capped, routed AGENTS.md**: openclaw (20k chars, self-stated at `AGENTS.md:3`),
  hermes (`scripts/ci/check_agents_md_size.py`: root <= 12k, chain <= 30,720).
- **One skill tree for several harnesses**: ruff `.agents/` + `.claude/settings.json`
  `extraKnownMarketplaces`; openclaw `.claude/skills -> ../.agents/skills`; mattpocock
  `agents/openai.yaml` beside each `SKILL.md`.
- **A public scope and rejection log**: mattpocock `SCOPE.md` + `.out-of-scope/*.md` with prior
  issue numbers; herdr `CONTRIBUTING.md` "does not accept unsolicited pull requests"; codex
  `docs/contributing.md`.
- **Generated artifacts checked in CI**: llm cog (`--help` output, schemas, README from docs,
  `.github/workflows/cog.yml`); uv/ruff `cargo dev generate-all` + `check-generated-files.yml`;
  openclaw `changelog:check`; mattpocock `check-plugin-version`.
- **Repo-structure guards**: orca `check-root-directory-entries.mjs` (root allowlist); codex
  `blob-size-policy.yml`; nanobot `tests/architecture/test_import_boundaries.py`; codex
  `.github/scripts/verify_tui_core_boundary.py`; hermes `check_agents_md_size.py`.
- **Supply-chain cooldowns**: uv `cargo-cooldowns.toml` and ruff `exclude-newer = "P7D"`; codex
  `minimumReleaseAge: 10080`; orca `4320`; opencode `259200` + `exact = true`.
- **Release gated on a full matrix with OIDC trusted publishing**: llm `publish.yml`
  (`environment: release`, `id-token: write`, no token).
- **Explaining the CI strategy in a README**: codex `.github/workflows/README.md`; hermes
  `.github/workflows/README.md` (603 lines); nanobot `docs/ci.md`.
- **Dogfooding visibly**: aider's "Aider wrote N%" (`scripts/blame.py`); goose's release-risk
  recipe and AI release notes; opencode's `.opencode/` and `/learn`; herdr's `.pi/` extension.

### 2.3 Noise (present in big repos, not worth copying now)

- Workflow sprawl (orca 73, openclaw 122, hermes 45, uv 47) that only pays off with many
  platforms and native apps.
- Contributor walls and star-history images in the README (openclaw, orca, nanobot), 21 README
  translations (opencode), WeChat QR codes (nanobot `COMMUNICATION.md`).
- Nix flakes (herdr, codex, opencode, hermes, goose) and Bazel (codex) for a Python app.
- Sparkle appcasts, Homebrew casks in-repo, winget, AUR, DotSlash (desktop distribution).
- Ratchet baselines (orca ~25 files, openclaw `config/*-baseline.txt`) before there is debt.
- Stray files left on main (goose `MERGE_FIXES.md`, `test_acp_client.py`; opencode
  `screenshot-uk.png` unreferenced; codex `.github/codex/labels/` unreferenced; goose
  `.goosehints` stale; llm `AGENTS.md` stale). The lesson is to keep the root small and lint
  it, not to add files.
- `CODE_OF_CONDUCT.md`: in-repo in 1/14 (goose), org-level for astral; codex links the
  Covenant from `docs/contributing.md`. It is a GitHub-health checkbox, not a norm here.


### 2.4 Additions from the other candidates

- **A product skill for the user's agents.** herdr ships `skills/herdr/SKILL.md` ("Requires
  HERDR_ENV=1"; "the installed binary is the authority for command syntax": `herdr --help`),
  links it from the README, and freezes it to release commits with `.githooks/pre-commit`. orca
  ships `skills/orca-cli/SKILL.md` as a stub that loads the version-matched guide from the
  installed CLI. A tool that agents drive ships the skill as part of the product.
- **Three models for outside PRs.** Closed: codex `docs/contributing.md`, herdr
  `CONTRIBUTING.md` + `.github/workflows/pr-gate.yml` + `.github/APPROVED_CONTRIBUTORS`,
  mattpocock "Pull requests are open to collaborators only". Issue-gated: goose (board status
  Ready), orca (Linked Issue required). Policy-gated: uv and ruff ("Use of AI" +
  `ai-policy.yml`). The best also instruct the contributor's agent: herdr's "External
  contributor guardrail" in `AGENTS.md`, mattpocock's "Issues written with AI".
- **Agent files layered by audience.** herdr `AGENTS.md` "Scope and Audience": universal rules
  for every agent, maintainer rules only when the `gh` account is in `.github/MAINTAINERS`,
  local-machine rules only on that machine, and a guardrail for outside contributors.
- **No conversation in public text.** uv `AGENTS.md`: "DO NOT leak our conversation, prompt, or
  iteration history into code comments, pull request descriptions". ruff `AGENTS.md` has the
  same rule under "Writing for human readers".

---

## 3. Gap analysis for hage

| Item | Standard (section 2) | hage now | Gap |
|---|---|---|---|
| Copyright holder | the license names a holder who owns the code | all 1,174 commits and `hage:app/pyproject.toml` `authors` use the owner's work email address | **Blocker.** Confirm the holder before the LICENSE goes in |
| Local data in tracked files | public repos scan for leaks (opencode `.gitleaksignore`, codex and hermes blob-size policies) | 26 tracked files contain a local home path, the work address or the employer name (for example `docs/research/agent-notes.md`, `app/tests/test_discovery.py`, `teaching/lessons/`) | **Blocker.** Scrub the tree and scan the history |
| Root README | 14/14 | none; `hage:app/README.md` is the user README (3,074 lines) | The repo page on GitHub is empty. No peer README is longer than 933 lines (nanobot) |
| LICENSE | 14/14 | none; no `license` field in `hage:app/pyproject.toml` | Missing; the owner wants MIT |
| Description, topics | 13/13 public repos have a description; 12 have topics | none | Missing |
| `AGENTS.md` | 11/14; a hub with a routing table | `hage:AGENTS.md` (45 lines) routes to `hage:docs/agents/*.md` (7 files) | Good shape. Missing what uv, ruff, orca, goose and opencode put first: the build, test and lint commands and a code map. Durable rules (commit references as `(#N)`, no amend on shared `main`, merge in an own worktree) live only in the owner's private agent memory, so an agent in a fresh clone does not see them |
| `CLAUDE.md` | a pointer (ruff, goose) or a symlink (mattpocock) | `@AGENTS.md` | Matches |
| Scoped `AGENTS.md` | 6/14 | none; `hage:app/src/hage/extensions/README.md` holds the import boundary rule | Optional; harnesses load `AGENTS.md` files on their own, but not a README |
| Glossary and ADRs | rare; mattpocock uses `GLOSSARY.md` + `docs/adr/` | `hage:GLOSSARY.md` (811 lines) + 4 ADRs | Ahead. The name `GLOSSARY.md` is the legacy name in the current mattpocock setup skill, which offers a `git mv` |
| Scope and rejections | mattpocock `SCOPE.md` + `.out-of-scope/` | none; `hage:docs/agents/triage-labels.md` ends with the setup template's last line, not a scope pointer | Missing. The `/triage` skill reads and writes `.out-of-scope/` |
| Repo skills | `.agents/skills/` (ruff, herdr, openclaw) | `hage:.claude/skills/verify/` | Claude-only path. hage drives five agents |
| Product skill | herdr, orca | none | Missing |
| CONTRIBUTING | 13/14 | none | Missing |
| SECURITY | 8/14 in the repo | none | Missing. hage owns a unix socket, a local web server, hook shims and stored permission payloads |
| Issue forms, PR template | 12/14, 7/14 | none; the labels exist (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`, `wayfinder:*`, `effort:*`) | Missing. Nothing applies or expires the labels |
| CI | 13/14 | none; `hage:app/tests/` deselects real-agent tests by default | Missing, and cheap |
| Lint config, task runner | 12/14, 5/14 `justfile` | no `[tool.ruff]`; ruff runs ad hoc; no `justfile` | Missing |
| Dependency bot | 9/14 | none | Missing |
| CHANGELOG, releases | 11/14 | none; version 0.1.0; no tags | Missing |
| Packaging | the manifest is at the root in 13/14; codex keeps its workspace in `codex-rs/` | `hage:app/pyproject.toml`; install needs a clone or `#subdirectory=app` | Not a blocker. Fix it with docs or a root workspace, not a move |
| User docs | a site or a `docs/` tree (12/14) | `hage:docs/` is agent-facing; user docs live in `hage:app/README.md` | Split later |
| Untracked local notes | codex ignores personal agent files | `KNOWLEDGE.md`, `app/KNOWLEDGE.md` untracked but not ignored | A `git add -A` publishes them |
| Planning folders | none in the 14 | `hage:.scratch/` (29 files), `hage:app/prototypes/`, `hage:teaching/` | Decide per folder before going public |
| mattpocock setup | — | `## Agent skills` block, `docs/agents/{issue-tracker,triage-labels,domain}.md`, labels | Present. `docs/agents/issue-tracker.md` says "(private)", which is false after the flip |

---

## 4. Recommendations

P0: do now, while the repo is private. P1: do before the repo goes public. P2: do later. Write
all new prose in ASD-STE100. Many agent sessions commit to `main` in parallel, so make each
item a small, separate commit. Do the items that touch many files (a format pass, a rename) in
one commit at a quiet time.

### P0: now

0. **Confirm the copyright holder.** Ask the employer's open-source or IP owner if hage can be
   published under MIT with the owner as holder. Record the answer in
   `docs/adr/0005-license-and-ownership.md`. Do this before item 1.
1. **`LICENSE`** (root): MIT, `Copyright (c) 2026 <holder>`. In `app/pyproject.toml` add
   `license = "MIT"` and `license-files = ["LICENSE"]`, with `app/LICENSE` as a copy or symlink
   of the root file: the build packages from `app/`, so the path must be inside it. Run
   `uv build` and look in the wheel. Model: `mattpocock_skills/LICENSE`.
2. **`README.md`** (root, 80-150 lines). Pitch line, screenshot of `hage web`, five value
   bullets, supported agents table, Install (3 commands), Quick start, Docs (links to
   `app/README.md`, `docs/`, `GLOSSARY.md`, `docs/adr/`), "For coding agents" (read `AGENTS.md`
   before changes and `CONTRIBUTING.md` before issues or PRs), Development, License. Keep
   `app/README.md` as the full guide. Extend the README rule in `AGENTS.md`: change the root
   README when a headline fact changes. Models: `herdrdev_herdr/README.md` (85 lines),
   `openai_codex/README.md` (81 lines).
3. **Repo metadata.** `gh repo edit maxxhuang/hage --description "Create, prompt, monitor and
   manage coding-agent sessions, grouped by task." --add-topic
   coding-agents,claude-code,codex,acp,agent-orchestration,cli,python`.
4. **`.github/workflows/ci.yml`**: on push to `main` and on PRs. `permissions: contents: read`.
   Pin `actions/checkout` and `astral-sh/setup-uv` by SHA. Steps: `uv sync --directory app`,
   ruff check, ruff format check, `uv run --directory app pytest -q` (the markers keep
   real-agent tests out). CI on push is the only automatic check for parallel commits to
   `main`. Model: `simonw_llm/.github/workflows/test.yml`.
5. **`[tool.ruff]`** in `app/pyproject.toml` (`target-version = "py314"`, a small rule set) and
   `ruff` in the dev group. Do the first format pass as one commit at a quiet time, and add its
   SHA to `.git-blame-ignore-revs` (ruff). Model: `HKUDS_nanobot/pyproject.toml`.
6. **`justfile`** (root): `test`, `test-real` (`HAGE_REAL_AGENTS=1`), `lint`, `fmt`, `scan`,
   `check` (lint + test + scan). Each recipe uses `uv --directory app`. Model:
   `simonw_llm/Justfile`.
7. **`AGENTS.md`**: add `## Commands` at the top (the `just` recipes, the pytest markers, "use
   the `verify` skill, never the live `~/.hage` daemon") and `## Layout` (`app/src/hage/`,
   `extensions/<id>/`, `tests/`, `docs/`). Copy the durable rules from private agent memory into
   it: refer to issues as `(#N)`, never with a close keyword; do not amend on shared `main`;
   merge in an own worktree. Add uv's rule: do not put conversation or prompt history in code
   comments, commit messages or PR text. Keep the file under 100 lines. Models:
   `astral-sh_uv/AGENTS.md`, `block_goose/AGENTS.md` "Commands" and "Entry Points".
8. **Scoped agent files**: `app/src/hage/extensions/AGENTS.md` (the import boundary rule and
   links to `docs/agents/adding-*.md`) and `app/tests/AGENTS.md` (points to `REAL_AGENTS.md`).
   Model: `openclaw_openclaw/extensions/AGENTS.md`.
9. **`.gitignore`**: add `KNOWLEDGE.md` and `app/KNOWLEDGE.md`.
10. **Leak guard**: `scripts/check-private-paths.sh` fails when a tracked file matches a home
    path, the work address or the employer name, outside an allow-list. Run it in `just check`
    and in CI. Start with the 26 current files on the allow-list, so the count cannot grow
    while the scrub is open.

### P1: before going public

1. **Scrub and history.** Fix the 26 files and empty the allow-list. Scan the history with
   `gitleaks git` and a `git log -p --all` grep for the same patterns. Then choose one: (A)
   rewrite the history with `git filter-repo` (`--mailmap`, `--replace-text`); or (B) publish a
   fresh repo from one squashed snapshot and keep this repo private as the archive. B is safer.
   Both break the commit-SHA citations in `docs/research/` provenance headers and in issues, so
   add `docs/research/README.md` ("historical notes; SHAs refer to the private archive").
2. **Author identity.** Set `user.email` for this repo to the GitHub noreply address, change
   `authors` in `app/pyproject.toml`, and add `.mailmap`.
3. **Decide what is public.** Keep `GLOSSARY.md`, `docs/adr/`, `docs/agents/`, `docs/explainers/`,
   `docs/testing/`, `teaching/`, and `docs/research/` after the scrub. Move `.scratch/` to
   `docs/archive/` with a README, or untrack it. Keep `app/prototypes/` with its README.
4. **`SECURITY.md`**: report through GitHub private vulnerability reporting. Threat model in
   hage terms: the daemon socket is user-only; permission payloads and asks are stored verbatim
   in `*.db`; `hage web` binds to 127.0.0.1; hook shims run inside agent processes; extensions
   load in the daemon. Out of scope: what an agent does inside its own permissions. You can
   draft it now; it has effect only after the flip. Model: `sst_opencode/SECURITY.md`.
5. **`CONTRIBUTING.md`** (60-120 lines): how hage is built (issues are the source of truth, map
   #1, the labels); report a bug (form, `hage doctor` output with paths removed); propose a
   change (Discussions); PRs (only for issues marked ready, link `(#N)`, attach `verify`
   proof); Use of AI (allowed, you own the result, name the agent and model); "Issues written
   with AI" (copy from `mattpocock_skills/CONTRIBUTING.md`); instructions for coding agents (do
   not open feature issues or unsolicited PRs). Mirror the agent part in `AGENTS.md` as an
   audience-scoped section, so the owner's own sessions skip it (herdr "Scope and Audience").
6. **`SCOPE.md` + `.out-of-scope/`**: the bar (an observed failure in a real hage session, and a
   fit with map #1 and the ADRs), "Already decided" links, and the needs-info rule. Seed
   `.out-of-scope/` from decisions already made. Replace the last line of
   `docs/agents/triage-labels.md` with "Judge every issue against SCOPE.md". Remove "(private)"
   from `docs/agents/issue-tracker.md` at the flip. Model: `mattpocock_skills/SCOPE.md`.
7. **Issue forms and PR template**: `.github/ISSUE_TEMPLATE/bug.yml` (labels `[bug,
   needs-triage]`; hage version, OS, agent and version, `hage doctor` output, steps),
   `feature.yml` (labels `[enhancement, needs-triage]`, "I read SCOPE.md" checkbox),
   `config.yml` (`blank_issues_enabled: false`, links to Discussions and `SCOPE.md`), and
   `.github/pull_request_template.md` (Summary, Issue `(#N)`, Proof, Test plan, Agent and
   model). Models: `mattpocock_skills/.github/ISSUE_TEMPLATE/`,
   `astral-sh_uv/.github/PULL_REQUEST_TEMPLATE.md`.
8. **Triage workflows**: `triage-label.yml` and `needs-info.yml` from
   `mattpocock_skills/.github/workflows/`. Exempt issues with a `wayfinder:*` or `effort:*`
   label, because planning shares the tracker.
9. **Skills for every harness**: `git mv .claude/skills .agents/skills`, then a symlink
   `.claude/skills -> ../.agents/skills` (openclaw), with the `.gitignore` exception changed to
   match. Add `agents/openai.yaml` beside `verify/SKILL.md`. Decide if `verify` is user-invoked
   only; if so, set `disable-model-invocation: true` and `policy.allow_implicit_invocation:
   false` together (`mattpocock_skills/.agents/invocation.md`). Test in a fresh worktree.
10. **Product skill `skills/hage/SKILL.md`**: description "Use when the user mentions hage or
    asks to create, prompt, watch or answer coding-agent sessions through hage." A precondition
    check, "`hage --help` is the authority for syntax", and 5-8 recipes (list, new session for a
    task, prompt, wait, answer an ask). Link it from the README. Models:
    `herdrdev_herdr/skills/herdr/SKILL.md`, `stablyai_orca/skills/orca-cli/SKILL.md`.
11. **`CHANGELOG.md` and release**: one Keep-a-Changelog file, written at release time only, so
    parallel commits do not conflict on it (herdr: feature PRs do not touch it). First tag
    `v0.1.0`. `.github/workflows/release.yml` on `v*` tags: `just check`, `uv build --directory
    app`, `gh release create`, and PyPI trusted publishing (`id-token: write`, environment
    `release`, no token) after the `hage` name is reserved. Model:
    `simonw_llm/.github/workflows/publish.yml`.
12. **Dependencies and workflow hygiene**: `.github/dependabot.yml` (`uv` in `/app`,
    `github-actions` in `/`, monthly, grouped, 1 open PR; model
    `herdrdev_herdr/.github/dependabot.yml`). Pin every action by SHA, set top-level
    `permissions: {}`, never use `pull_request_target`, and add zizmor and actionlint.
13. **Repo settings at the flip**: private vulnerability reporting, secret scanning with push
    protection, Discussions, and a ruleset that requires CI on `main` (direct owner pushes stay
    allowed).

### P2: later

1. **Split `app/README.md`** into `docs/` pages (install, usage, configuration, extensions,
   tasks, foreign sessions, web, permissions) with `docs/README.md` as the index, and change the
   README rule in `AGENTS.md` in the same change. Make it a ticket. Model:
   `HKUDS_nanobot/docs/README.md`.
2. **Generated CLI reference**: `docs/reference/cli.md` from `hage --help` with cog, and a
   `cog --check` step in CI. Model: `simonw_llm/docs/help.md`.
3. **Docs site**: mkdocs-material with the `llmstxt` plugin. Model: `astral-sh_uv/mkdocs.yml`.
4. **Rename `GLOSSARY.md` to `GLOSSARY.md`** in one quiet commit, with `docs/agents/domain.md`
   and the `AGENTS.md` line, if the owner wants the current mattpocock name.
5. **Install without a clone**: publish to PyPI (P1.11), or add a root `pyproject.toml` uv
   workspace with `members = ["app"]`. Move the package to the root only if both fail.
6. **Threat models for agents**: `.agents/references/threat-model.md`, read by review skills
   and linked from `SECURITY.md`. Model: `astral-sh_ruff/.agents/references/`.
7. **Size cap for `AGENTS.md`** checked in CI. Model:
   `nousresearch_hermes-agent/scripts/ci/check_agents_md_size.py`.
8. **ADRs for repo decisions** (`app/` layout, untracked `knowledge/`, planning in issues, STE
   prose). Model: `mattpocock_skills/.agents/adr/`.
9. **`CODE_OF_CONDUCT.md`** when outside contributors arrive; **`CODEOWNERS`** when a second
   maintainer joins; **CI agents** for triage when issue volume exists (model
   `astral-sh_uv/agents/`).

### Target tree (after P1)

```
hage/
├── .agents/skills/verify/         # SKILL.md, agents/openai.yaml, features/, scripts/
├── .claude/skills -> ../.agents/skills
├── .github/
│   ├── ISSUE_TEMPLATE/            # bug.yml, feature.yml, config.yml
│   ├── workflows/                 # ci.yml, release.yml, triage-label.yml, needs-info.yml
│   ├── dependabot.yml
│   └── pull_request_template.md
├── .out-of-scope/                 # one file per rejected concept
├── app/                           # the Python package, unchanged
│   ├── LICENSE                    # copy or symlink of ../LICENSE
│   ├── README.md                  # full user guide (split in P2)
│   ├── pyproject.toml             # + license, [tool.ruff], authors
│   ├── src/hage/extensions/AGENTS.md
│   └── tests/AGENTS.md
├── docs/
│   ├── adr/                       # + 0005-license-and-ownership.md
│   ├── agents/
│   ├── archive/                   # .scratch/, if kept
│   ├── explainers/
│   ├── research/                  # scrubbed, + README.md
│   └── testing/
├── scripts/check-private-paths.sh
├── skills/hage/SKILL.md           # product skill
├── teaching/
├── .git-blame-ignore-revs
├── .gitignore
├── .mailmap
├── AGENTS.md                      # Commands, Layout, routing; < 100 lines
├── CHANGELOG.md
├── CLAUDE.md                      # @AGENTS.md
├── GLOSSARY.md
├── CONTRIBUTING.md
├── LICENSE                        # MIT
├── README.md                      # landing page
├── SCOPE.md
├── SECURITY.md
└── justfile
```

Local-only, unchanged: `knowledge/`, `KNOWLEDGE.md`, `app/KNOWLEDGE.md`, `.verify-evidence/`,
`.hage/`, `*.db`, `.claude/*` except `skills`.

---

## 5. Decisions for the owner

1. **Copyright holder** (P0.0): the owner, or the employer.
2. **History** (P1.1): rewrite this repo, or publish a fresh squashed repo.
3. **Outside PRs** (P1.5): closed (codex, herdr, mattpocock), issue-gated (goose, orca), or open
   with an AI policy (uv, ruff). This report recommends issue-gated.
4. **Public folders** (P1.3): `.scratch/`, `app/prototypes/`, `teaching/`, `docs/research/`.
5. **`verify` invocation** (P1.9): user-invoked only, or model-invoked.
6. **`GLOSSARY.md` name** (P2.4): keep, or rename to `GLOSSARY.md`.
7. **Package location** (P2.5): keep `app/` (recommended), add a root workspace, or move.

---

## 6. Other repos worth studying

Each was checked with `gh api` on 2026-11-06 (stars, license). None was cloned.

- `agentsmd/agents.md` (25k, MIT): the AGENTS.md specification and examples.
- `astral-sh/.github`: org-level `AI_POLICY.md`, `SECURITY.md` and `CODE_OF_CONDUCT.md` that uv
  and ruff point to; a ready AI-contribution policy to adapt.
- `anthropics/claude-plugins-official` (46k, Apache-2.0): the plugin layout that claude-code's
  marketplace and mattpocock point to; read it if hage ships its skills as a plugin.
- `agentclientprotocol/agent-client-protocol` (4.6k, Apache-2.0): hage depends on ACP; spec,
  schema and SDK release layout.
- `obra/superpowers` (313k, MIT): the other very large skills repo; compare with mattpocock.
- `manaflow-ai/cmux` (29k): a terminal app for running many coding agents; a direct peer of
  herdr and hage.
- `charmbracelet/crush` (29k): a terminal coding agent with a small README and a release flow.
- `humanlayer/humanlayer` (13k, Apache-2.0): agent orchestration with published agent commands.
- `google-gemini/gemini-cli` (109k, Apache-2.0): `GEMINI.md`, governance and a large `.github/`
  for a vendor agent CLI.
- `batrachianai/toad` (3.5k, AGPL-3.0): an ACP client in Python; see
  `hage:docs/research/acp-terminal-clients.md`.
- `coder/agentapi` (1.5k, MIT, **archived**): an HTTP API over several coding agents; the
  nearest functional neighbour of the hage daemon, small enough to read whole.
- `pydantic/pydantic-ai` (21k, MIT) and `Textualize/textual` (38k, MIT): modern Python repos
  with mkdocs, release flows and changelog discipline.
- `simonw/datasette` (11.5k, Apache-2.0): the older sibling of `llm`; plugin docs, cog, release
  checklist.
- `cli/cli` (47k, MIT): GitHub's CLI; contributor docs, generated manual, release automation.
- `zizmorcore/zizmor` (6.9k, MIT), `gitleaks/gitleaks` (31k, MIT), `ossf/scorecard` (5.8k,
  Apache-2.0): the tools for workflow security, the scrub, and a hygiene checklist.

---

## 7. How this report was made

- **Contract**: one task file gave four runners the same artifact, sections and hage facts. The
  14 repos were shallow-cloned and read only; nothing in them was run.
- **Runners**: opus, fable, sonnet and haiku. Each studied all 14 repos from the local clones.
  The 14th repo (mattpocock/skills) arrived late; opus and haiku covered it in an addendum.
- **Cross-judge**: fable, blind to the authors, spot-checked 27-45 claims per report against
  the clones and hage. Scores out of 30: fable 29, opus 24, sonnet 23, haiku 21. False claims
  found: fable 4 of 45, opus 7 of 40, sonnet 8 of 27, haiku 8 of 30.
- **Base**: the fable report, for accuracy and depth. Sections 1 and 2 are its text with the
  judge's fixes: orca 73 workflows, opencode 22, hermes 45 workflows and 62 `hermes_state_*.py`
  files and 14 area `AGENTS.md` files, and mattpocock `AGENTS.md` as a symlink to `CLAUDE.md`
  (only opus had this right).
- **Grafts**: from opus, the copyright check, the product skill, the three PR models, keeping
  `app/`, the triage-label fixes and the workflow exemptions. From sonnet, moving durable rules
  from private memory into `AGENTS.md`, the A-or-B history choice and its effect on SHA
  citations, and the license-path note for `uv_build`. From haiku, the leak guard at P0, the
  decision list and `app/tests/AGENTS.md`.
- **Rejected from the base**: moving `app/` to the root (P1 in fable; here P2 and only as a
  last option), renaming `GLOSSARY.md` at P0 (here P2), and `SECURITY.md` at P0 (here P1).
  Pre-commit hooks were left out: CI catches the same problems, and hooks slow down parallel
  agent sessions.
- **Checked during the merge**: the 26 matching tracked files (`git grep`), `app/README.md`
  3,074 lines, the mattpocock symlink, and that the repos in section 6 exist.
