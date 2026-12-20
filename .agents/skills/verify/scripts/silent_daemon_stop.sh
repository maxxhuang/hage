#!/bin/sh
# Done check for hage #941. Needs HV_ROOT (from `vh up`) and VH. Exit 0 when a stop of a daemon
# that does not answer ends with no signal, and a stop after it answers again ends the daemon.
set -u
. "$HV_ROOT/instance.env"
kill -STOP "$DAEMON_PID"
echo "daemon $DAEMON_PID paused: $(ps -o stat= -p "$DAEMON_PID")"
start=$(date +%s)
timeout 30 "$VH" hage daemon stop
code=$?
echo "stop of the paused daemon: exit $code after $(($(date +%s) - start)) s"
held=$(lsof -t "$HAGE_HOME_DIR/daemon.lock")
echo "lsof -t daemon.lock prints: $held"
kill -CONT "$DAEMON_PID"
[ "$code" = 1 ] || { echo "FAIL: exit $code, not 1"; exit 1; }
[ ! -e "$HAGE_HOME_DIR/daemon.stopped" ] || { echo "FAIL: daemon.stopped written"; exit 1; }
[ "$held" = "$DAEMON_PID" ] || { echo "FAIL: lsof did not name the daemon"; exit 1; }
timeout 60 "$VH" hage daemon stop || { echo "FAIL: stop after SIGCONT"; exit 1; }
kill -0 "$DAEMON_PID" 2>/dev/null && { echo "FAIL: daemon still runs"; exit 1; }
echo "daemon $DAEMON_PID ended after it answered again"
