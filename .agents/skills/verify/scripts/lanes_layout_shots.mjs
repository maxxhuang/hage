// Lanes layouts (#636): <port> <chrome profile dir> <out dir> <prefix> <lane> <moved group> <target group>.
// Swimlanes: collapses <target> in <lane> to a strip, opens it, drags <moved> onto the left half of
// <target>. Matrix: collapses the <target> row, drags the <moved> row onto the top half of the
// <target> row, swaps the axes with Lanes by, and reloads to prove the layout is kept. Show is set
// to everything first.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix, lane, moved, target] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1600,1000", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const base = new URL(wsUrl);
const targets = await (await fetch(`http://${base.host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map(), events = [];
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } else if (m.method) events.push(m);
});
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const evalJs = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true})).result?.result?.value;
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${prefix}-${name}.png`, Buffer.from(r.result.data, "base64"));
  console.log("shot", `${prefix}-${name}`);
};
const report = {};
const read = async (step) => {
  report[step] = await evalJs(`(() => ({
    toolbar: Object.fromEntries([...document.querySelectorAll('.lanebar .opt')].map((o) => [o.dataset.choice,
      o.querySelector('button.on')?.dataset.value ?? o.querySelector('select')?.value])),
    scopeOff: document.querySelector('.lanebar [data-choice="scope"] select')?.disabled ?? null,
    layout: document.querySelector('.ext-lanes .lanes')?.className ?? null,
    lanes: Object.fromEntries([...document.querySelectorAll('.ext-lanes section.lane')].map((l) => [l.dataset.lane,
      [...l.querySelectorAll('.tgrp')].map((g) => ({group: g.dataset.group, shut: g.classList.contains('shut'),
        strip: g.classList.contains('strip'), width: Math.round(g.getBoundingClientRect().width),
        cards: g.querySelectorAll('.lcard').length}))])),
    columns: [...document.querySelectorAll('.ext-lanes th.mhead')].map((th) => th.dataset.lane),
    rows: [...document.querySelectorAll('.ext-lanes tr.mrow')].map((r) => ({group: r.dataset.group, shut: r.classList.contains('shut'),
      cells: [...r.querySelectorAll('td.cell')].map((c) => c.querySelectorAll('.lcard').length || c.innerText.trim())})),
    cardsDrawnAsNode: [...document.querySelectorAll('.ext-lanes .lcard')].every((c) => c.querySelector('svg.view-node')),
    kept: Object.fromEntries(Object.keys(localStorage).filter((k) => /^hage\\.lanes\\./.test(k))
      .map((k) => [k, localStorage.getItem(k)])),
  }))()`);
  console.log(step, JSON.stringify(report[step]));
};
const box = (css) => evalJs(`(() => { const e = document.querySelector(${JSON.stringify(css)}); if (!e) return null;
  e.scrollIntoView({block: "nearest", inline: "nearest"}); const r = e.getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2, top: r.top, left: r.left}; })()`);
const mouse = (type, p, extra = {}) => send("Input.dispatchMouseEvent", {type, x: p.x, y: p.y, button: "left", clickCount: 1, ...extra});
const click = async (css) => {
  const p = await box(css);
  if (!p) throw new Error(`nothing at ${css}`);
  await mouse("mouseMoved", p, {button: "none"}); await mouse("mousePressed", p); await mouse("mouseReleased", p);
  await sleep(500);
};
// A real drag: press on the grip, move (Chrome starts the drag and hands it to us), then the drag
// events at `at`, the drop, and the release.
const drag = async (gripCss, targetCss, at, step) => {
  events.length = 0;
  await send("Input.setInterceptDrags", {enabled: true});
  const grip = await box(gripCss);
  await mouse("mouseMoved", grip, {button: "none"});
  await mouse("mousePressed", grip);
  await mouse("mouseMoved", {x: grip.x + 8, y: grip.y + 8});
  await sleep(200);
  const intercepted = events.find((e) => e.method === "Input.dragIntercepted");
  report[`${step}-intercepted`] = Boolean(intercepted);
  if (!intercepted) throw new Error(`no drag started from ${gripCss}`);
  const t = await box(targetCss), p = at(t), data = intercepted.params.data;
  await send("Input.dispatchDragEvent", {type: "dragEnter", x: p.x, y: p.y, data});
  await send("Input.dispatchDragEvent", {type: "dragOver", x: p.x, y: p.y, data});
  await sleep(100);
  report[`${step}-dropMark`] = await evalJs(`document.querySelector(${JSON.stringify(targetCss)}).className`);
  await send("Input.dispatchDragEvent", {type: "drop", x: p.x, y: p.y, data});
  await mouse("mouseReleased", p);
  await send("Input.setInterceptDrags", {enabled: false});
  await sleep(600);
};
const layoutButton = (v) => `.lanebar [data-choice="layout"] button[data-value="${v}"]`;
const grp = (g) => `.ext-lanes section.lane[data-lane="${lane}"] .tgrp[data-group="${g}"]`;
const row = (g) => `.ext-lanes tr.mrow[data-group="${g}"]`;
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(3000);
  // Show: everything, so an ended session (a fake codex row has no activity time) has its lane.
  await evalJs(`localStorage.setItem("hage.window", "all")`);
  await send("Page.reload"); await sleep(7000);
  await read("columns");

  await click(layoutButton("swimlanes"));
  await read("swimlanes");
  await shot("swimlanes");
  await click(`${grp(target)} h3 .chev`);
  await read("swim-collapsed");
  await shot("swim-collapsed");
  await click(`${grp(target)} h3 .nm`);
  await read("swim-opened");
  await drag(`${grp(moved)} h3 .grip`, grp(target), (t) => ({x: t.left + 6, y: t.y}), "swim-drag");
  await read("swim-dragged");

  await click(layoutButton("matrix"));
  await read("matrix");
  await shot("matrix");
  await click(`${row(target)} h3 .chev`);
  await read("matrix-collapsed");
  await drag(`${row(moved)} h3 .grip`, row(target), (t) => ({x: t.x, y: t.top + 4}), "matrix-drag");
  await read("matrix-dragged");
  await shot("matrix-dragged");
  await click('.lanebar [data-choice="by"] button[data-value="task"]');
  await read("matrix-by-task");
  await shot("matrix-by-task");

  await send("Page.reload"); await sleep(7000);
  await read("after-reload");
  writeFileSync(`${outDir}/${prefix}.json`, JSON.stringify(report, null, 1));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
