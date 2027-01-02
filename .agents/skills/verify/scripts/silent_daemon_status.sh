#!/bin/sh
# Done check for hage #1286. Needs HV_ROOT (from `vh up`) and VH. Exit 0 when `hage daemon status`
# of a daemon that does not answer ends with exit 1 and says so, and works again after SIGCONT.
set -u
. "$HV_ROOT/instance.env"
trap 'kill -CONT "$DAEMON_PID"' EXIT
kill -STOP "$DAEMON_PID"
echo "daemon $DAEMON_PID paused: $(ps -o stat= -p "$DAEMON_PID")"
start=$(date +%s)
text=$(timeout 30 "$VH" hage daemon status 2>&1)
code=$?
echo "$text"
echo "status of the paused daemon: exit $code after $(($(date +%s) - start)) s"
json=$(timeout 30 "$VH" hage daemon status --json)
json_code=$?
echo "$json"
echo "status --json of the paused daemon: exit $json_code"
kill -CONT "$DAEMON_PID"
[ "$code" = 1 ] && [ "$json_code" = 1 ] || { echo "FAIL: exits $code and $json_code, not 1"; exit 1; }
case "$text" in
  *"does not answer them within 1 s"*"lsof -t $HAGE_HOME_DIR/daemon.lock"*) ;;
  *) echo "FAIL: the text does not name the silence and the recovery"; exit 1 ;;
esac
echo "$json" | python3 -c '
import json, sys
facts = json.load(sys.stdin)
unknown = ("pid", "version", "startedAt", "codePath", "matchesInstalled", "notInstalledReason", "owner")
sys.exit(facts["running"] is not True or facts["answers"] is not False
         or any(facts[key] is not None for key in unknown))
' || { echo "FAIL: the JSON facts"; exit 1; }
timeout 30 "$VH" hage daemon status || { echo "FAIL: status after SIGCONT"; exit 1; }
