#!/usr/bin/env bash
# The model-picker states that only JS unit tests showed before (#928): the spawn picker's stale,
# failed and agy no-effort states, agy's live picker before and after its respawn, and the pane
# popover. Shots and <prefix>.json reads in <out dir>, the agy argv and config in agy-respawn.txt.
# Start the instance with the fake agy's model list:
#   eval "$("$VH" up --env FAKE_AGY_MODELS=<copy of app/tests/fixtures/models/agy-models.txt>)"
# picker_states.sh <out dir>
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
VH="$here/vh"
out=$1
: "${HV_ROOT:?eval the output of vh up first}"
. "$HV_ROOT/instance.env"
list=$(sed -n 's/^FAKE_AGY_MODELS=//p' "$HV_ROOT/extra.env")
[[ -n "$list" && -f "$list" ]] || { echo "picker_states: start the instance with --env FAKE_AGY_MODELS=<file>" >&2; exit 2; }
trap '[[ -f "$list.off" ]] && mv "$list.off" "$list"' EXIT
mkdir -p "$HV_ROOT/work" "$out"
C=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name ps-codex | tail -1)
A=$("$VH" hage new --agent agy --cwd "$HV_ROOT/work" --name ps-agy | tail -1)
"$VH" hage prompt "$C" echo:hi > /dev/null
"$VH" hage prompt "$A" echo:hi > /dev/null
steps() { timeout 180 node "$here/page_steps.mjs" "$PORT" "$(mktemp -d)" "$out" "$@"; }
sheet='settings.spawnForm="sheet"; closeLivePick(); closeSpawn(); openSpawn({kind:"fleet"}); 1'
said='document.querySelector("#spawn .mp-status")?.textContent'
form='JSON.stringify({status:'"$said"', model:[...document.querySelectorAll("#spawn select[aria-label=model] option")].map(o=>(o.selected?"*":"")+o.textContent),
  effortControls:document.querySelectorAll("#spawn .mp-seg button, #spawn select[aria-label=effort]").length})'
pop="closeLivePick(); ui.picked=null; pick(\"$A\"); setTimeout(()=>[...document.querySelectorAll(\".ch button.agpick\")].find(b=>b.offsetParent).click(), 1200); 1"
popRead='JSON.stringify({readOnly:livePick?.readOnly ?? null, title:document.querySelector("#livepick .lp-title")?.textContent.trim(),
  model:[...document.querySelectorAll("#livepick select[aria-label=model] option")].map(o=>(o.selected?"*":"")+o.textContent),
  effortControls:document.querySelectorAll("#livepick .mp-seg button").length, said:document.querySelector("#livepick .lp-said")?.textContent,
  note:document.querySelector("#livepick .lp-note")?.textContent, rows:[...document.querySelectorAll("#livepick .mp-brow")].map(r=>r.textContent)})'

# The page clock runs 25 h ahead, so the codex list the daemon read at its start is a day old.
steps ps1 nav:/ \
  "read:clock:(()=>{const now=Date.now.bind(Date); Date.now=()=>now()+25*3600e3; return new Date(Date.now()).toISOString()})()" \
  "read:open:$sheet" "click:#spawn [data-pick=agents] button|codex" wait:1500 "read:spawn-stale:$form" shot:spawn-stale \
  nav:/ "read:open:$sheet" "click:#spawn [data-pick=agents] button|agy" wait:1500 "read:spawn-agy:$form" shot:spawn-agy-no-effort \
  "read:open-pop:$pop" wait:2500 "read:agy-before:$popRead" \
  "read:choose:(()=>{const s=document.querySelector('#livepick select[aria-label=model]'); s.value='gemini-4-carbon-high'; s.dispatchEvent(new Event('change')); return s.value})()" \
  wait:1500 "read:agy-picked:$popRead" shot:live-agy-picked

"$VH" hage prompt "$A" echo:after-respawn > /dev/null
{ echo "# the fake agy's spawns of $A (argv), then hage config"
  grep -F "\"$A\"" "$HV_ROOT/fake-agy.jsonl" | python3 -c 'import json, sys; [print(json.loads(l)["argv"]) for l in sys.stdin]'
  "$VH" hage config "$A"; } > "$out/agy-respawn.txt"

# The pane row is the codex row with runsIn set to "pane" in the page: verify never starts Herdr.
mv "$list" "$list.off"
steps ps2 nav:/ "read:open-pop:$pop" wait:2500 "read:agy-after:$popRead" shot:live-agy-after-respawn \
  "read:pane:closeLivePick(); openLivePick({...fleet.list.sessions.find(s=>s.sessionId===\"$C\"), runsIn:\"pane\", drives:false}, {clientX:500, clientY:120}); 1" \
  wait:1500 "read:pane-popover:$popRead" shot:pane-popover \
  "read:open:$sheet" "click:#spawn [data-pick=agents] button|agy" wait:1500 "click:#spawn .mp-refresh" wait:4000 \
  "read:spawn-failed:$form" shot:spawn-failed
