#!/bin/bash
# Usage: HV_ROOT=<instance> EVIDENCE=<its evidence folder> web_stop_check.sh
# Records the exact pids of this instance's servers, proxies and apps, then stops only the
# hage web pid (TERM), and checks each recorded pid. The daemon is not touched here.
set -u
. "$HV_ROOT/instance.env"
EVD="$EVIDENCE/stop-check"
mkdir -p "$EVD"
ps -A -o pid=,ppid=,pgid=,command= > "$EVD/ps-before-stop.txt"
DAEMON=$(cat "$HV_ROOT/daemon.pid")
WEB=$(cat "$HV_ROOT/web.pid")
SERVERS=$(awk -v h="$HV_ROOT/h" 'NR==FNR{ if (index($0,h)) hp[$3]=1; next } $1==$3 && /toad acp --serve/ && ($3 in hp) {print $1}' "$EVD/ps-before-stop.txt" "$EVD/ps-before-stop.txt")
awk -v s="$(echo $SERVERS | tr ' ' ',')" -v d="$DAEMON" 'BEGIN{n=split(s,a,",");for(i=1;i<=n;i++)g[a[i]]=1} ($3 in g) && $1!=d {print $1}' "$EVD/ps-before-stop.txt" > "$EVD/exact-pids.txt"
echo "servers(pgid): $SERVERS"; echo "recorded pids: $(wc -l < "$EVD/exact-pids.txt")"
echo "web pid $WEB, daemon pid $DAEMON (not stopped here)"
kill -TERM "$WEB"
for i in $(seq 1 60); do kill -0 "$WEB" 2>/dev/null || break; sleep 1; done
echo "web alive after TERM: $(kill -0 "$WEB" 2>/dev/null && echo yes || echo no)"
SURV=0
while read -r pid; do
  if kill -0 "$pid" 2>/dev/null; then echo "ORPHAN pid $pid: $(ps -p "$pid" -o command= | cut -c1-120)"; SURV=$((SURV+1)); fi
done < "$EVD/exact-pids.txt"
echo "orphans among recorded pids: $SURV"
