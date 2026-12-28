#!/bin/bash
# corner_wrap_shots.mjs (#1220) in every view, Lanes layout, page layout and theme that matters, each in a fresh Chrome profile:
#   bash corner_wrap_all.sh <port> <out dir>      (VH and HV_ROOT exported; the instance has the sessions of corner_wrap_setup.sh)
# Writes <out dir>/<run>-report.json, <run>.out and the shots, and <out dir>/report.json with each run's summary and the totals.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
port="$1"; out="$2"
mkdir -p "$out"
run() {
  local name="$1"; shift
  env "$@" node "$here/corner_wrap_shots.mjs" "$port" "$HV_ROOT/chrome-$name" "$out" "$name" > "$out/$name.out" 2>&1
  echo "$name exit $?"
}
for layout in glass panes focus; do
  run "constellation-$layout-light" VIEW=constellation LAYOUT=$layout THEME=light
  run "ledger-$layout-light" VIEW=ledger LAYOUT=$layout THEME=light
  run "lanes-columns-$layout-light" VIEW=lanes LANES=columns LAYOUT=$layout THEME=light
done
for lanes in swimlanes matrix; do run "lanes-$lanes-glass-light" VIEW=lanes LANES=$lanes LAYOUT=glass THEME=light; done
run "constellation-glass-dark" VIEW=constellation LAYOUT=glass THEME=dark
run "ledger-glass-dark" VIEW=ledger LAYOUT=glass THEME=dark
for lanes in columns swimlanes matrix; do run "lanes-$lanes-glass-dark" VIEW=lanes LANES=$lanes LAYOUT=glass THEME=dark; done
node -e '
const fs = require("fs"), dir = process.argv[1];
const runs = {}, total = {hiddenSeats: 0, offscreenSeats: 0, rowsChecked: 0, rowsNotOpen: 0, rowsNotInWindow: 0, pageErrors: 0};
for (const f of fs.readdirSync(dir).filter((x) => x.endsWith("-report.json")).sort()) {
  const r = JSON.parse(fs.readFileSync(`${dir}/${f}`, "utf8")), s = r.summary || {};
  runs[f.replace("-report.json", "")] = {...s, pageErrors: r.pageErrors ?? null, pin: r.pin && {scroll: r.pin.scroll, resize: r.pin.resize, sizeUp: r.pin.sizeUp, afterEsc: r.pin.afterEsc},
    clearBead: r.clearBead?.afterPress, pressThenPanel: r.pressThenPanel && {afterPress: r.pressThenPanel.afterPress, afterPanel: r.pressThenPanel.afterPanel}, strip: r.strip, ledgerLast: r.ledgerLast && {closed: r.ledgerLast.closed, open: r.ledgerLast.open?.room, hiddenSeats: r.ledgerLast.open?.hiddenSeats}, shapes: r.shapes};
  for (const k of Object.keys(total)) total[k] += (k === "pageErrors" ? r.pageErrors : s[k]) || 0;
}
fs.writeFileSync(`${dir}/report.json`, JSON.stringify({total, runs}, null, 2));
console.log(JSON.stringify(total));
' "$out"
