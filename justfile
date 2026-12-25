set positional-arguments

# `python -m ruff` runs the ruff of app's dev group, not one on PATH.
ruff := "uv run --directory app python -m ruff"

default:
    @just --list

# The default suite: real-agent and ask-lifecycle tests stay out.
test *args:
    uv run --directory app pytest -q -n 4 "$@"

# The default suite without the slow Toad subprocess tests.
test-fast *args:
    uv run --directory app pytest -q -n 4 -m "not slow" "$@"

# Run a single JS test file under app/tests/js/<name>.test.js.
test-js name *args:
    node --test --test-force-exit --test-timeout=60000 "app/tests/js/{{name}}.test.js" "$@"

# Every JS test file, as the CI Node job runs them.
test-js-all:
    cd app && node --test "tests/js/*.test.js"

# Also run the tests that drive real agent binaries (time and model usage).
test-real *args:
    HAGE_REAL_AGENTS=1 uv run --directory app pytest -q "$@"

lint:
    {{ruff}} check .
    {{ruff}} format --check .

fmt:
    {{ruff}} format .
    {{ruff}} check --fix .

# The private-data leak guard.
scan:
    sh scripts/check-private-paths.sh

shellcheck:
    shellcheck install.sh

check: lint shellcheck test test-js-all scan
    just concern-lint

# Pin the newest uv (or --version X) in install.sh, with the SHA-256 of its installer.
bump-uv *args:
    python3 scripts/bump-uv.py "$@"

# The cross-cutting concerns that a diff touches (docs/agents/cross-cutting-concerns.md). Base defaults to main.
concerns *args:
    python3 scripts/concerns.py "$@"

# The advisory hazard lint on added lines (scripts/concern_lint.py): prints hits, never fails.
concern-lint *args:
    python3 scripts/concern_lint.py "$@"

# Cut a release (docs/agents/releasing.md): the first run drafts CHANGELOG.md, the second commits and tags. Pushes nothing.
release version:
    python3 scripts/release.py release "{{version}}"

# The Session ask accuracy checks (#576): copy|request|asks OUT. Real model calls; OUT outside the repo.
ask-accuracy *args:
    uv run --directory app python ../scripts/session-ask-accuracy.py "$@"

# Prepare the ask-lifecycle scratch home and print the one-time sign-in steps (app/tests/REAL_AGENTS.md).
ask-lifecycle-home *args:
    python3 app/tests/ask_lifecycle_home.py "$@"

# Rewrite app/src/hage/toad_themes.json from the Toad that hage pins (`hage.toad.PACKAGE`).
toad-themes:
    uvx --from "$(uv run --directory app python -c 'from hage.toad import PACKAGE; print(PACKAGE)')" python scripts/toad-themes.py
