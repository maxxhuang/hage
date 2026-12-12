// Lanes groups (#635): <port> <chrome profile dir> <out dir> <prefix> <lane> <moved group> <target group>.
// Collapses a group with its chevron, drags <moved> by its grip onto the top half of <target> in
// <lane> with real mouse and drag events, then reloads to prove the order and the fold are kept.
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
    lanes: Object.fromEntries([...document.querySelectorAll('.ext-lanes section.lane')].map((l) => [l.dataset.lane,
      [...l.querySelectorAll('.tgrp')].map((g) => ({group: g.dataset.group, shut: g.classList.contains('shut'),
        head: g.querySelector('h3').innerText.replace(/\\s+/g, ' '), sum: g.querySelector('.sum')?.innerText ?? null,
        cards: g.querySelectorAll('.lcard').length}))])),
    kept: Object.fromEntries(Object.keys(localStorage).filter((k) => /^hage\\.lanes\\.(order|collapsed|scope|fold)/.test(k))
      .map((k) => [k, localStorage.getItem(k)])),
  }))()`);
  console.log(step, JSON.stringify(report[step]));
};
const sel = (g) => `.ext-lanes section.lane[data-lane="${lane}"] .tgrp[data-group="${g}"]`;
const centre = (css) => evalJs(`(() => { const r = document.querySelector(${JSON.stringify(css)}).getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2, top: r.top}; })()`);
const mouse = (type, p, extra = {}) => send("Input.dispatchMouseEvent", {type, x: p.x, y: p.y, button: "left", clickCount: 1, ...extra});
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(7000);
  await read("default");
  await shot("default");

  // Collapse the target group with a real click on its chevron.
  const chev = await centre(`${sel(target)} h3 .chev`);
  await mouse("mousePressed", chev); await mouse("mouseReleased", chev);
  await sleep(400);
  await read("collapsed");

  // A real drag: press on the grip, move (Chrome starts the drag and hands it to us), then the
  // drag events over the top half of the target, the drop, and the release.
  await send("Input.setInterceptDrags", {enabled: true});
  const grip = await centre(`${sel(moved)} h3 .grip`);
  const to = await centre(sel(target));
  const at = {x: to.x, y: to.top + 4};
  await mouse("mouseMoved", grip, {button: "none"});
  await mouse("mousePressed", grip);
  await mouse("mouseMoved", {x: grip.x, y: grip.y + 12});
  await sleep(200);
  const intercepted = events.find((e) => e.method === "Input.dragIntercepted");
  report.dragIntercepted = Boolean(intercepted);
  if (!intercepted) throw new Error("no drag started from the grip");
  const data = intercepted.params.data;
  await send("Input.dispatchDragEvent", {type: "dragEnter", x: at.x, y: at.y, data});
  await send("Input.dispatchDragEvent", {type: "dragOver", x: at.x, y: at.y, data});
  await sleep(100);
  report.dropMark = await evalJs(`document.querySelector(${JSON.stringify(sel(target))}).className`);
  await shot("drag-over");
  await send("Input.dispatchDragEvent", {type: "drop", x: at.x, y: at.y, data});
  await mouse("mouseReleased", at);
  await send("Input.setInterceptDrags", {enabled: false});
  await sleep(600);
  await read("dragged");
  await shot("dragged");

  await send("Page.reload"); await sleep(7000);
  await read("after-reload");
  await shot("after-reload");
  writeFileSync(`${outDir}/${prefix}.json`, JSON.stringify(report, null, 1));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
