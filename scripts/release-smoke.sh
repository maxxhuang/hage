#!/usr/bin/env bash
# One step of .github/workflows/release-smoke.yml (#696): `release-smoke.sh <step>`.
# It runs on a GitHub-hosted runner only: it installs a launchd job or a systemd user unit.
set -euo pipefail

SMOKE_DIR="${RUNNER_TEMP:?}/smoke"
LOG="${RUNNER_TEMP}/hage-output.log"
HOME_DIR="${HAGE_HOME:-$HOME/.hage}"
PORT=8765
SESSION=smoke
OS="$(uname -s)"

log() { printf '%s\n' "$*" | tee -a "$LOG"; }
fail() { echo "::error::$*" >&2; exit 1; }
run() { log "+ $*"; "$@" 2>&1 | tee -a "$LOG"; }

pid_of() { # daemon | web
  if [ "$OS" = Darwin ]; then
    launchctl print "gui/$(id -u)/com.hage.$1" 2>/dev/null | awk '$1 == "pid" {print $3}'
  else
    systemctl --user show -p MainPID --value "hage-$1.service"
  fi
}

wait_for() { # SECONDS DESCRIPTION COMMAND...
  local limit=$1 what=$2 i
  shift 2
  for ((i = 0; i < limit; i++)); do
    if "$@" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  fail "timed out after ${limit} s: $what"
}

rpc() { # METHOD -> the JSON answer of hage web
  local token
  token="$(curl -sf "http://127.0.0.1:$PORT/" | sed -n 's/.*name="hage-token" content="\([^"]*\)".*/\1/p' | head -1)"
  [ -n "$token" ] || fail "hage web gave no token"
  curl -sf -H "X-Hage-Token: $token" -H "Content-Type: application/json" \
    -d "{\"method\":\"$1\",\"params\":{}}" "http://127.0.0.1:$PORT/api/rpc"
}

has_pid() { local p; p="$(pid_of "$1")"; [ -n "$p" ] && [ "$p" != 0 ]; }
has_web_notice() { [ -n "$(web_notice)" ]; }
web_installed() { # every running hage web runs the installed code
  hage web status --json 2>&1 | tee -a "$LOG" | python3 -c 'import json,sys; r=json.load(sys.stdin)["running"]; sys.exit(0 if r and all(x["matchesInstalled"] for x in r) else 1)'
}

web_notice() {
  rpc session.list | python3 -c 'import json,sys; n=json.load(sys.stdin)["result"].get("updateNotice"); print(n["text"] if n else "")'
}

install_check() {
  command -v hage >/dev/null || fail "hage is not on PATH"
  local want=${SMOKE_EXPECT_VERSION:-}
  local out
  out="$(hage --version 2>&1 | tee -a "$LOG")"
  grep -Fq "(release)" <<<"$out" || fail "hage --version has no (release): $out"
  if [ -n "$want" ]; then
    grep -Fq "hage $want " <<<"$out" || fail "hage --version is not $want: $out"
  fi
}

doctor() {
  local status=0
  hage doctor 2>&1 | tee -a "$LOG" || status=$?
  [ "$status" -le 1 ] || fail "hage doctor exited $status"
  if grep -F "failed to load" "$LOG"; then fail "an extension failed to load; the lines above name it"; fi
}

fake_agent() {
  mkdir -p "$SMOKE_DIR/bin" "$SMOKE_DIR/work"
  cat >"$SMOKE_DIR/bin/codex" <<EOF
#!/bin/sh
export FAKE_CODEX_HOME="$HOME/.codex"
exec python3 "$GITHUB_WORKSPACE/app/tests/fake_codex.py" "\$@"
EOF
  chmod +x "$SMOKE_DIR/bin/codex"
  echo "HAGE_CODEX=$SMOKE_DIR/bin/codex" >>"$GITHUB_ENV"
}

stop_hand_started() {
  hage daemon stop 2>&1 | tee -a "$LOG" || true
  hage web stop 2>&1 | tee -a "$LOG" || true
  rm -f "$HOME_DIR/daemon.stopped" "$HOME_DIR/web.stopped"
}

linux_units() {
  local bin unitdir
  bin="$(command -v hage)"
  unitdir="$HOME/.config/systemd/user"
  mkdir -p "$unitdir"
  cat >"$unitdir/hage-daemon.service" <<EOF
[Unit]
Description=hage daemon

[Service]
ExecStart=$bin daemon
Environment=HAGE_CODEX=$HAGE_CODEX
Environment=PATH=$PATH
Restart=always

[Install]
WantedBy=default.target
EOF
  cat >"$unitdir/hage-web.service" <<EOF
[Unit]
Description=hage web
After=hage-daemon.service

[Service]
ExecStart=$bin web --port $PORT
Environment=HAGE_CODEX=$HAGE_CODEX
Environment=PATH=$PATH
Restart=always

[Install]
WantedBy=default.target
EOF
}

supervisor() {
  stop_hand_started
  if [ "$OS" = Darwin ]; then
    run hage daemon install
    run hage web install
  else
    sudo loginctl enable-linger "$USER"
    XDG_RUNTIME_DIR="/run/user/$(id -u)"
    export XDG_RUNTIME_DIR
    echo "XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR" >>"$GITHUB_ENV"
    wait_for 30 "the systemd user manager" systemctl --user is-system-running --wait
    linux_units
    systemctl --user daemon-reload
    systemctl --user enable --now hage-daemon.service hage-web.service
  fi
  wait_for 60 "hage web answers" curl -sf "http://127.0.0.1:$PORT/"
  wait_for 30 "the daemon has a supervisor PID" has_pid daemon
  wait_for 30 "the web has a supervisor PID" has_pid web
  local status
  status="$(hage daemon status 2>&1 | tee -a "$LOG")"
  if [ "$OS" = Darwin ]; then grep -Fqi "launchd" <<<"$status" || fail "the daemon is not owned by launchd"; else grep -Fqi "systemd" <<<"$status" || fail "the daemon is not owned by systemd"; fi
  log "daemon pid $(pid_of daemon), web pid $(pid_of web)"
}

reply_is() {
  local text=$1
  hage watch "$SESSION" --no-follow >"$SMOKE_DIR/watch.txt" 2>&1 || true
  grep -Fxq "$text" "$SMOKE_DIR/watch.txt"
}

drive() {
  hage new --agent codex --cwd "$SMOKE_DIR/work" --name "$SESSION" 2>&1 | tee -a "$LOG"
  run hage prompt "$SESSION" "echo:smoke-one"
  reply_is smoke-one || { cat "$SMOKE_DIR/watch.txt"; fail "the session did not answer smoke-one"; }
}

check_plan() {
  local status=0
  hage update --check 2>&1 | tee -a "$LOG" || status=$?
  [ "$status" = "${SMOKE_CHECK_EXIT:-1}" ] || fail "hage update --check exited $status, not ${SMOKE_CHECK_EXIT:-1}"
}

notices() {
  local report
  report="$(hage doctor 2>&1 || true)"
  printf '%s\n' "$report" >>"$LOG"
  grep -F "is available" <<<"$report" || fail "hage doctor has no update notice"
  wait_for 40 "the web shows the update notice" has_web_notice
  log "web notice: $(web_notice)"
  local out="$SMOKE_DIR/cli-notice.txt"
  if [ "$OS" = Darwin ]; then script -q "$out" hage ls </dev/null >/dev/null; else script -qec "hage ls" "$out" </dev/null >/dev/null; fi
  grep -F "is available" "$out" | tee -a "$LOG" || fail "the CLI printed no update notice on a terminal"
}

update() {
  local old_daemon old_web before out="$SMOKE_DIR/update.txt"
  old_daemon="$(pid_of daemon)"
  old_web="$(pid_of web)"
  before="$(hage --version)"
  : >"$SMOKE_DIR/busy.txt"
  hage prompt "$SESSION" "run:sleep 20" >"$SMOKE_DIR/busy.txt" 2>&1 &
  local busy=$!
  sleep 5
  local status=0
  hage update --yes 2>&1 | tee "$out" | tee -a "$LOG" || status=$?
  wait "$busy" || true
  [ "$status" = 0 ] || fail "hage update --yes exited $status"
  grep -Fq "Waiting for 1 session" "$out" || fail "hage update did not wait for the busy session"
  grep -Fq "hage restarted with the new code" "$out" || fail "hage update did not restart hage"
  local after
  after="$(hage --version)"
  log "version: $before -> $after"
  [ "$before" != "$after" ] || fail "the version did not change"
  SMOKE_EXPECT_VERSION='' install_check
  [ "$(pid_of daemon)" != "$old_daemon" ] || fail "the daemon PID did not change ($old_daemon)"
  hage daemon status 2>&1 | tee -a "$LOG" | grep -F "matches the installed hage" >/dev/null || fail "the daemon does not run the installed code"
  if [ "$OS" = Darwin ]; then
    [ "$(pid_of web)" != "$old_web" ] || fail "the web PID did not change ($old_web)"
  fi
  wait_for 60 "hage web answers" curl -sf "http://127.0.0.1:$PORT/"
  wait_for 30 "every hage web runs the installed code" web_installed
  hage ls 2>&1 | tee -a "$LOG" | grep -F "$SESSION" >/dev/null || fail "the session is gone after the update"
  local i
  for i in 1 2 3 4 5 6; do
    if hage prompt "$SESSION" "echo:smoke-two" 2>&1 | tee -a "$LOG" >/dev/null && reply_is smoke-two; then return 0; fi
    sleep 5
  done
  fail "the session did not answer smoke-two after the update"
}

collect() {
  mkdir -p "$SMOKE_DIR/artifacts"
  cp "$LOG" "$SMOKE_DIR/artifacts/" 2>/dev/null || true
  cp "$SMOKE_DIR"/*.txt "$SMOKE_DIR/artifacts/" 2>/dev/null || true
  local f
  for f in "$HOME_DIR"/*.log "$HOME_DIR"/*.stderr "$HOME_DIR"/update-check.json; do
    [ -f "$f" ] && cp "$f" "$SMOKE_DIR/artifacts/" || true
  done
  if [ "$OS" = Linux ]; then
    journalctl --user --no-pager >"$SMOKE_DIR/artifacts/journal-user.txt" 2>&1 || true
  fi
}

uninstall() {
  hage uninstall --yes 2>&1 | tee -a "$LOG"
}

step=${1:?step}
shift
case "$step" in
  install-check | doctor | fake-agent | supervisor | drive | check-plan | notices | update | collect | uninstall)
    "${step//-/_}" "$@" ;;
  *) fail "unknown step $step" ;;
esac
