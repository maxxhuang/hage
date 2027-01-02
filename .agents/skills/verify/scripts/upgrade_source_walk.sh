#!/bin/bash
# The source steps of ../features/upgrade.md and the drain steps of ../features/update.md, on a
# scratch source install: a copy of this worktree on `main`, a bare origin, a checkout installed
# with `uv tool install --editable`, and a peer clone that pushes. It starts its own `vh up`, runs
# the steps in the order given, stops the scratch daemon and web, and ends with `vh down`.
#
# usage, from the worktree root: upgrade_source_walk.sh <outdir> <step>...
#   steps: Source (first; the others need it), UpdateDrain, SourceDependencies, NoDaemon,
#   NoDaemonViaStop, StoppedHealthy, SourceFailure (last: its broken commit stays on origin/main),
#   Unmanaged.
# Each check prints PASS or FAIL and goes to <outdir>/results.txt. The first install needs PyPI for
# the dependencies; every `hage update` runs with UV_NO_INDEX=1. It keeps the scratch folder
# (/tmp/hv-upgrade.*) for a look; remove it after.
set -u
WT=$(git rev-parse --show-toplevel); OUT=$1; shift
mkdir -p "$OUT"
VH="$WT/.agents/skills/verify/scripts/vh"
cd "$WT" || exit 2
eval "$("$VH" up 2>"$OUT/vh-up.err")" || { echo "vh up failed"; cat "$OUT/vh-up.err"; exit 2; }
EVIDENCE=$(sed -n "s/^EVIDENCE=//p" "$HV_ROOT/instance.env")
S=$(mktemp -d /tmp/hv-upgrade.XXXXXX)
echo "scratch $S  HV_ROOT $HV_ROOT" | tee "$OUT/scratch.txt"
TOOLPATH="$(dirname "$(command -v uv)"):$(dirname "$(command -v git)")"
mkdir -p "$S/home" "$S/h" "$S/tools" "$S/tbin" "$S/uvcache" "$S/npm"
run() {
  env -i PATH="$S/tbin:$TOOLPATH:/usr/bin:/bin:/usr/sbin:/sbin" HOME="$S/home" HAGE_HOME="$S/h" \
    UV_TOOL_DIR="$S/tools" UV_TOOL_BIN_DIR="$S/tbin" UV_CACHE_DIR="$S/uvcache" npm_config_prefix="$S/npm" \
    HAGE_INFERENCE=off HAGE_NOTIFY=off HAGE_NO_UPDATE_CHECK=1 FAKE_CODEX_HOME="$S/home/.codex" \
    HAGE_CODEX="$HV_ROOT/bin/codex" HAGE_AGY="$HV_ROOT/bin/agy" "$@"
}
G() { git -c user.name=t -c user.email=t@t "$@"; }
RESULTS="$OUT/results.txt"; : > "$RESULTS"
step() { echo; echo "======== $1"; }
cmd() { echo "\$ ${*}"; "$@"; local rc=$?; echo "[exit $rc]"; return $rc; }
check() { if [ "$2" = ok ]; then echo "PASS $1" | tee -a "$RESULTS"; else echo "FAIL $1" | tee -a "$RESULTS"; fi; }
grepout() { grep -qF -- "$2" "$1" && echo ok || echo no; }
daemon_pid() { lsof -t "$S/h/daemon.lock" 2>/dev/null | head -1; }
VENV_PY="$S/tools/hage/bin/python"

Source() {
  step Source
  rsync -aL --exclude .venv --exclude .git --exclude .verify-evidence --exclude node_modules "$WT/" "$S/src/"
  (cd "$S/src" && git init -q -b main && git add -A && G commit -qm base)
  git clone -q --bare "$S/src" "$S/origin.git"
  git clone -q "$S/origin.git" "$S/checkout"
  git clone -q "$S/origin.git" "$S/peer"
  cmd run uv tool install --editable "$S/checkout/app" > "$OUT/source-install.txt" 2>&1; tail -3 "$OUT/source-install.txt"
  cmd run "$S/tbin/hage" ls > "$OUT/source-ls.txt" 2>&1; tail -3 "$OUT/source-ls.txt"
  PID0=$(daemon_pid); echo "daemon pid $PID0"
  (cd "$S/peer" && sed -i '' -E 's/^version = "([0-9.]+)"/version = "\1.post1"/' app/pyproject.toml && G commit -qam "version bump" && git push -q origin main)
  NEWSHA=$(git -C "$S/peer" rev-parse HEAD)
  run env UV_NO_INDEX=1 "$S/tbin/hage" update > "$OUT/source-update.txt" 2>&1; rc=$?; echo "[update exit $rc]"; cat "$OUT/source-update.txt"
  check "Source: pulled main" "$(grepout "$OUT/source-update.txt" 'pulled main')"
  check "Source: reinstalled for a changed pyproject.toml" "$(grepout "$OUT/source-update.txt" 'reinstalled for a changed pyproject.toml')"
  run "$S/tbin/hage" --version > "$OUT/source-version.txt" 2>&1; cat "$OUT/source-version.txt"
  check "Source: version source, main@${NEWSHA:0:7}" "$(grep -q "source, main@${NEWSHA:0:7}" "$OUT/source-version.txt" && echo ok)"
}

SourceFailure() {
  step "Source failure"
  BEFORE=$(git -C "$S/checkout" rev-parse HEAD)
  (cd "$S/peer" && git pull -q && { echo 'raise SystemExit("broken at import (walk)")'; cat app/src/hage/__main__.py; } > m.tmp && mv m.tmp app/src/hage/__main__.py && G commit -qam "broken at import" && git push -q origin main)
  run env UV_NO_INDEX=1 "$S/tbin/hage" update > "$OUT/failure-update.txt" 2>&1; rc=$?; echo "[update exit $rc]"; cat "$OUT/failure-update.txt"
  check "Source failure: exit 1" "$([ $rc = 1 ] && echo ok)"
  check "Source failure: hage stays stopped" "$(grepout "$OUT/failure-update.txt" 'hage stays stopped')"
  RESET=$(grep -o 'git -C [^ ]* reset --hard [0-9a-f]*' "$OUT/failure-update.txt" | head -1)
  echo "printed: $RESET"; [ -n "$RESET" ] && cmd run $RESET
  check "Source failure: reset restores the checkout" "$([ "$(git -C "$S/checkout" rev-parse HEAD)" = "$BEFORE" ] && echo ok)"
  echo "origin/main now: $(git -C "$S/origin.git" log --oneline -1 main)"
}

SourceDependencies() {
  step "Source dependencies"
  echo "daemon pid now: '$(daemon_pid)'"
  git -C "$S/checkout" fetch -q; echo "checkout behind origin/main by: $(git -C "$S/checkout" rev-list --count HEAD..origin/main)"
  cmd run uv pip uninstall --python "$VENV_PY" websockets
  run env UV_NO_INDEX=1 "$S/tbin/hage" update --check > "$OUT/deps-check1.txt" 2>&1; rc=$?; echo "[check exit $rc]"; cat "$OUT/deps-check1.txt"
  check "Source dependencies: --check exit 1" "$([ $rc = 1 ] && echo ok)"
  check "Source dependencies: --check websockets missing" "$(grepout "$OUT/deps-check1.txt" 'dependencies out of date: websockets missing')"
  run timeout 20 "$S/tbin/hage" web > "$OUT/deps-web.txt" 2>&1; rc=$?; echo "[web exit $rc]"; cat "$OUT/deps-web.txt"
  check "Source dependencies: hage web one line, no traceback" "$([ "$(wc -l < "$OUT/deps-web.txt")" -eq 1 ] && grep -q 'run `hage update`' "$OUT/deps-web.txt" && ! grep -q Traceback "$OUT/deps-web.txt" && echo ok)"
  run env UV_NO_INDEX=1 "$S/tbin/hage" update > "$OUT/deps-update.txt" 2>&1; rc=$?; echo "[update exit $rc]"; cat "$OUT/deps-update.txt"
  check "Source dependencies: update exit 0" "$([ $rc = 0 ] && echo ok)"
  check "Source dependencies: main is up to date; reinstalled for dependencies out of date" "$(grepout "$OUT/deps-update.txt" 'main is up to date; reinstalled for dependencies out of date')"
  check "Source dependencies: no pulled main" "$(grep -q 'pulled main' "$OUT/deps-update.txt" || echo ok)"
  run env UV_NO_INDEX=1 "$S/tbin/hage" update --check > "$OUT/deps-check2.txt" 2>&1; rc=$?; echo "[check exit $rc]"; cat "$OUT/deps-check2.txt"
  check "Source dependencies: --check exit 0 after" "$([ $rc = 0 ] && echo ok)"
  check "Source dependencies: websockets installed again" "$(run uv pip show --python "$VENV_PY" websockets >/dev/null 2>&1 && echo ok)"
  echo "daemon pid after: '$(daemon_pid)'"
}

NoDaemon() {
  step "No daemon"
  cmd run uv pip uninstall --python "$VENV_PY" websockets
  P=$(daemon_pid); echo "daemon pid: '$P'"
  if [ -n "$P" ] && lsof -p "$P" | grep -q "$S"; then cmd kill "$P"; for _ in $(seq 20); do kill -0 "$P" 2>/dev/null || break; sleep 0.5; done; fi
  run env UV_NO_INDEX=1 "$S/tbin/hage" update > "$OUT/nodaemon-update.txt" 2>&1; rc=$?; echo "[update exit $rc]"; cat "$OUT/nodaemon-update.txt"
  check "No daemon: started the daemon with the new code" "$(grepout "$OUT/nodaemon-update.txt" 'hage started the daemon with the new code.')"
  P2=$(daemon_pid); echo "new daemon pid: '$P2'"
  check "No daemon: new daemon pid" "$([ -n "$P2" ] && [ "$P2" != "$P" ] && echo ok)"
}

NoDaemonViaStop() {
  step "No daemon, stopped with hage daemon stop"
  cmd run uv pip uninstall --python "$VENV_PY" websockets
  P=$(daemon_pid); echo "daemon pid: '$P'"
  run "$S/tbin/hage" daemon stop > "$OUT/viastop-stop.txt" 2>&1; echo "[daemon stop exit $?]"; cat "$OUT/viastop-stop.txt"
  for f in "$S/h"/*stop*; do [ -e "$f" ] && echo "mark file: ${f##*/}"; done
  run env UV_NO_INDEX=1 "$S/tbin/hage" update > "$OUT/viastop-update.txt" 2>&1; rc=$?; echo "[update exit $rc]"; cat "$OUT/viastop-update.txt"
  check "No daemon via stop: exit 1, installed, the daemon did not start" "$([ $rc = 1 ] && grep -q 'the new code is installed, but the daemon did not start' "$OUT/viastop-update.txt" && echo ok)"
  check "No daemon via stop: the stop mark stays" "$([ -e "$S/h/daemon.stopped" ] && echo ok)"
  run "$S/tbin/hage" daemon start > "$OUT/viastop-start.txt" 2>&1; echo "[daemon start exit $?]"; cat "$OUT/viastop-start.txt"
}

StoppedHealthy() {
  step "Stopped with hage daemon stop, dependencies healthy"
  (cd "$S/peer" && echo "stopped-healthy" >> README.md && G commit -qam "readme line" && git push -q origin main)
  run "$S/tbin/hage" daemon stop > "$OUT/stopped-stop.txt" 2>&1; echo "[daemon stop exit $?]"; cat "$OUT/stopped-stop.txt"
  run env UV_NO_INDEX=1 "$S/tbin/hage" update > "$OUT/stopped-update.txt" 2>&1; rc=$?; echo "[update exit $rc]"; cat "$OUT/stopped-update.txt"
  check "Stopped, healthy: exit 1 with the stop text" "$([ $rc = 1 ] && grep -qF 'the daemon was stopped with `hage daemon stop`; run `hage daemon start`' "$OUT/stopped-update.txt" && echo ok)"
  check "Stopped, healthy: nothing pulled" "$(grep -q 'pulled main' "$OUT/stopped-update.txt" || echo ok)"
  check "Stopped, healthy: the stop mark stays" "$([ -e "$S/h/daemon.stopped" ] && echo ok)"
  run "$S/tbin/hage" daemon start > "$OUT/stopped-start.txt" 2>&1; echo "[daemon start exit $?]"; cat "$OUT/stopped-start.txt"
}

UpdateDrain() {
  step "Update drain"
  H="$S/tbin/hage"; CK="$S/checkout"; mkdir -p "$S/work"
  run "$H" ls > /dev/null 2>&1
  WP=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
  run "$H" web --port $WP > "$OUT/web.out" 2>&1 &
  sleep 4
  ID=$(run "$H" new --agent codex --cwd "$S/work" --name up-demo 2>/dev/null | grep '^s_' | head -1); echo "S=$ID"
  run "$H" prompt "$ID" slow > "$OUT/slow.out" 2>&1 &
  sleep 3; touch "$CK/app/src/hage/version_check.py"
  run env UV_NO_INDEX=1 "$H" update > "$OUT/update.out" 2>&1 & UP=$!
  sleep 6; cat "$OUT/update.out"
  check "Drain: waiting line" "$(grepout "$OUT/update.out" 'Waiting for 1 session to finish: up-demo (turn running)')"
  run "$H" prompt "$ID" "echo:held one" > "$OUT/held.txt" 2>&1; echo "[held exit $?]"; cat "$OUT/held.txt"
  check "Drain: held" "$(grepout "$OUT/held.txt" 'held: hage is updating')"
  run "$H" watch "$ID" --no-follow 2>&1 | grep -c 'held one' | sed 's/^/held one lines before cancel: /'
  run "$H" cancel "$ID" > /dev/null 2>&1
  wait $UP; rc=$?; echo "[update exit $rc]"; cat "$OUT/update.out"
  check "Drain: restarted, exit 0" "$([ $rc = 0 ] && grep -q 'hage restarted with the new code' "$OUT/update.out" && echo ok)"
  sleep 3; run "$H" ls --temp 2>&1 | grep up-demo
  run "$H" watch "$ID" --no-follow > "$OUT/after-watch.txt" 2>&1; tail -8 "$OUT/after-watch.txt"
  check "Drain: held one sent after restart" "$(grepout "$OUT/after-watch.txt" 'held one')"
  echo "web URL lines: $(grep -c '^http://127.0.0.1:' "$OUT/web.out")"
  step "Update --now"
  run "$H" prompt "$ID" slow > "$OUT/slow2.out" 2>&1 &
  sleep 3; touch "$CK/app/src/hage/version_check.py"
  run env UV_NO_INDEX=1 "$H" update --now < /dev/null > "$OUT/now-noterm.txt" 2>&1; rc=$?; echo "[exit $rc]"; cat "$OUT/now-noterm.txt"
  check "Now: no terminal refused" "$([ $rc = 1 ] && grep -q 'Add --yes to cut them. Nothing changed.' "$OUT/now-noterm.txt" && echo ok)"
  run env UV_NO_INDEX=1 "$H" update --now --yes > "$OUT/now.txt" 2>&1; rc=$?; echo "[exit $rc]"; cat "$OUT/now.txt"
  check "Now: cut line" "$(grepout "$OUT/now.txt" 'stopping now: 1 turn will be cut and not sent again.')"
  sleep 3; run "$H" ls --temp 2>&1 | grep up-demo
  echo "slow turns in watch: $(run "$H" watch "$ID" --no-follow 2>&1 | grep -c '(cli) slow')"
  step "Update check states"
  run env UV_NO_INDEX=1 "$H" update --check > "$OUT/check-clean.txt" 2>&1; echo "[exit $?]"; cat "$OUT/check-clean.txt"
  echo x >> "$CK/app/README.md"
  run env UV_NO_INDEX=1 "$H" update --check > "$OUT/check-dirty.txt" 2>&1; echo "[exit $?]"; cat "$OUT/check-dirty.txt"
  check "Check: pull skipped tracked changes" "$(grepout "$OUT/check-dirty.txt" 'pull: skipped, the checkout has tracked changes')"
  git -C "$CK" checkout -q app/README.md
  touch "$CK/app/src/hage/version_check.py"
  run "$H" ls > "$OUT/mismatch-ls.txt" 2>&1; grep -i 'code changed' "$OUT/mismatch-ls.txt"
  run env UV_NO_INDEX=1 "$H" update --check > "$OUT/check-mismatch.txt" 2>&1; echo "[exit $?]"; cat "$OUT/check-mismatch.txt"
  P1=$(daemon_pid); run env UV_NO_INDEX=1 "$H" update > "$OUT/mismatch-update.txt" 2>&1; echo "[exit $?]"; cat "$OUT/mismatch-update.txt"; P2=$(daemon_pid); echo "pid $P1 -> $P2"
  run env UV_NO_INDEX=1 "$H" update > "$OUT/uptodate.txt" 2>&1; echo "[exit $?]"; cat "$OUT/uptodate.txt"; echo "pid now $(daemon_pid)"
  check "Up to date" "$(grepout "$OUT/uptodate.txt" 'hage is up to date')"
  WEBP=$(lsof -t -iTCP:$WP -sTCP:LISTEN 2>/dev/null | head -1); if [ -n "$WEBP" ] && ps -o command= -p "$WEBP" | grep -q "$S"; then kill "$WEBP"; echo "stopped scratch web $WEBP"; fi
}

Unmanaged() {
  step Unmanaged
  "$VH" record upgrade-unmanaged "$VH" hage update > "$OUT/unmanaged.txt" 2>&1; cat "$OUT/unmanaged.txt"
  check "Unmanaged: exit 1 and not installed by uv" "$(grep -q 'not installed by uv' "$OUT/unmanaged.txt" && grep -q '^\[exit 1\]' "$OUT/unmanaged.txt" && echo ok)"
}

for s in "$@"; do "$s"; done

step cleanup
P=$(daemon_pid)
if [ -n "$P" ] && lsof -p "$P" | grep -q "$S/h"; then kill "$P"; echo "stopped scratch daemon $P"; fi
cp -R "$EVIDENCE" "$OUT/vh-evidence" 2>/dev/null
"$VH" down > "$OUT/vh-down.txt" 2>&1; echo "vh down exit $?"
echo "scratch kept at $S"
echo; echo "== RESULTS"; cat "$RESULTS"
