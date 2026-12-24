# Tests

- The default run (`just test` from the repo root) starts no real agent. Fakes such as
  `fake_codex.py` stand in for the agent binaries.
- A test that drives a real agent binary gets the `real_agent` marker; an ask-lifecycle scenario
  gets `ask_lifecycle`. How to run them, and the variables that point to each binary, are in
  `REAL_AGENTS.md`.
- A test that starts a real installed Toad or a headless browser in a subprocess gets the `slow`
  marker, so `just test-fast` leaves it out.
- A test that starts a daemon must stop it before it ends. The `paths` fixture stops any daemon
  that still holds the test home and fails the test (#734). The default run has `HAGE_AUTOSTART=0`
  (the CLI does not start a daemon); a test that needs the CLI to start one sets it to `1`.
- Wait for a state with `waits.until` (or `until_sync`), never a fixed sleep: each file's sleep
  count in `fixed-sleeps.txt` may only go down (`test_fixed_sleeps.py`). A spy on a daemon read
  also counts reads that other extensions' threads make; count only the call under test (#960).
