// Corner anchor (#1217): <port> <chrome profile dir> <out dir> <prefix>.
// Needs a parent `lead` with a child `review` (start blank), `pick` with a loose end, and a local extension
// that gives the children twelve top-left marks `gA`..`gL` (order 5) and sets `window.__pressed` on a press.
// Drives real mouse events in the Constellation and in the Lanes at Full, and writes a shot and a JSON report.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1500,1000", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const base = new URL(wsUrl);
const targets = await (await fetch(`http://${base.host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const js = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result?.result?.value;
const shot = async (name, clip) => {
  const r = await send("Page.captureScreenshot", {format: "png", ...(clip ? {clip: {...clip, scale: 3}} : {})});
  writeFileSync(`${outDir}/${prefix}-${name}.png`, Buffer.from(r.result.data, "base64"));
  console.log("shot", `${prefix}-${name}`);
};
const mouse = (type, x, y) => send("Input.dispatchMouseEvent", {type, x, y, button: type === "mouseMoved" ? "none" : "left", clickCount: 1, pointerType: "mouse"});
const key = (k) => send("Input.dispatchKeyEvent", {type: "keyDown", key: k, code: k, windowsVirtualKeyCode: 27}).then(() => send("Input.dispatchKeyEvent", {type: "keyUp", key: k, code: k, windowsVirtualKeyCode: 27}));
// The centre of the first element of `sel` that is drawn (not display:none), after it is scrolled into view.
const centre = (sel, scroll = false) => js(`(() => { for (const el of document.querySelectorAll(${JSON.stringify(sel)})) {
  const r = el.getBoundingClientRect(); if (!r.width) continue;
  ${scroll ? "el.scrollIntoView({block: 'center', inline: 'center'}); const q = el.getBoundingClientRect(); return {x: q.x + q.width / 2, y: q.y + q.height / 2, w: q.width};" : "return {x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width};"} } return null; })()`);
const state = (sid, corner) => js(`(() => { const c = document.querySelector('.xcorner[data-sid="${sid}"][data-corner="${corner}"]'); if (!c) return null;
  const vis = (g) => [...c.querySelectorAll(g + ' .xmark')].filter((m) => m.getBoundingClientRect().width).map((m) => m.dataset.mark || '+' + m.dataset.more);
  return {cls: c.getAttribute('class'), collapsed: vis('.xcol'), expanded: vis('.xexp')}; })()`);
const card = () => js(`(() => { const c = document.getElementById('card'); return c && !c.hidden ? c.textContent : null; })()`);
const report = {};
const sid = (name) => js(`(async () => { const r = await fetch('/api/rpc', {method: 'POST', headers: {'content-type': 'application/json', 'X-Hage-Token': document.querySelector('meta[name=hage-token]').content},
  body: JSON.stringify({method: 'session.list', params: {tempCwd: 'show'}})}); return (await r.json()).result.sessions.find((s) => s.name === ${JSON.stringify(name)})?.sessionId; })()`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1500, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(7000);
  const review = await sid("review"), pick = await sid("pick2");
  report.sessions = {review, pick};
  const closed = await centre(`.xcorner[data-sid="${review}"][data-corner="top-left"] .xcol .xmark[data-mark=gA] circle`, true);
  report.closed = await state(review, "top-left");
  await shot("constellation");
  // Hover the first mark: the row opens over the border, and the mark under the pointer does not move or grow.
  await mouse("mouseMoved", closed.x - 30, closed.y - 30); await sleep(200);
  await mouse("mouseMoved", closed.x, closed.y); await sleep(500);
  report.hoverA = {state: await state(review, "top-left"), card: await card()};
  const open = await centre(`.xcorner[data-sid="${review}"][data-corner="top-left"] .xexp .xmark[data-mark=gA] circle`);
  report.sameSpot = {closed, open};
  await shot("hover-a", {x: closed.x - 40, y: closed.y - 40, width: 420, height: 90});
  // A far mark of the expanded row, past the collapsed row's end: its own card.
  const far = await centre(`.xcorner[data-sid="${review}"][data-corner="top-left"] .xexp .xmark[data-mark=gL] circle`);
  await mouse("mouseMoved", open.x + 60, open.y); await mouse("mouseMoved", far.x, far.y); await sleep(500);
  report.hoverL = {state: await state(review, "top-left"), card: await card()};
  await shot("hover-far", {x: closed.x - 40, y: closed.y - 40, width: 420, height: 90});
  // Off the corner: the row closes.
  await mouse("mouseMoved", far.x, far.y + 150); await sleep(400);
  report.after = await state(review, "top-left");
  // A press on +N pins; off the corner it stays; Esc closes.
  const more = await centre(`.xcorner[data-sid="${review}"][data-corner="top-left"] .xcol .xmore circle`);
  await mouse("mousePressed", more.x, more.y); await mouse("mouseReleased", more.x, more.y); await sleep(600);
  await mouse("mouseMoved", more.x + 300, more.y + 200); await sleep(500);
  report.pinned = await state(review, "top-left");
  await shot("pinned");
  await key("Escape"); await sleep(600);
  report.escaped = await state(review, "top-left");
  // Pin again, then press outside the corner.
  await mouse("mouseMoved", more.x + 300, more.y + 200); await sleep(300);
  await mouse("mousePressed", more.x, more.y); await mouse("mouseReleased", more.x, more.y); await sleep(600);
  report.pinnedAgain = (await state(review, "top-left")).cls;
  await mouse("mousePressed", more.x + 400, more.y + 300); await mouse("mouseReleased", more.x + 400, more.y + 300); await sleep(600);
  report.outside = (await state(review, "top-left")).cls;
  // A press on a mark goes to its extension, not to a drag of the node.
  const g2 = await centre(`.xcorner[data-sid="${review}"][data-corner="top-left"] .xcol .xmark[data-mark=gB] circle`);
  const before = await centre(`.xcorner[data-sid="${review}"][data-corner="top-left"] .xcol .xmark[data-mark=gB] circle`);
  await mouse("mouseMoved", g2.x, g2.y); await sleep(200);
  await mouse("mousePressed", g2.x, g2.y); await mouse("mouseMoved", g2.x + 30, g2.y + 30); await mouse("mouseReleased", g2.x + 30, g2.y + 30); await sleep(500);
  const afterPress = await centre(`.xcorner[data-sid="${review}"][data-corner="top-left"] .xcol .xmark[data-mark=gB] circle`);
  report.markPress = {pressed: await js("window.__pressed || null"), moved: [before.x, before.y, afterPress.x, afterPress.y]};
  // The clear bead of `pick`, top-right: its card, then a press wipes the loose end.
  const bead = await centre(`.xcorner[data-sid="${pick}"][data-corner="top-right"] .xmark[data-mark=clear] circle`, true);
  if (bead) {
    await mouse("mouseMoved", bead.x, bead.y); await sleep(500);
    report.clearCard = await card();
    await shot("clear-hover", {x: bead.x - 60, y: bead.y - 30, width: 300, height: 120});
    await mouse("mousePressed", bead.x, bead.y); await mouse("mouseReleased", bead.x, bead.y); await sleep(3000);
    report.clearAfter = await state(pick, "top-right");
  }
  // The start mark: its card names the parent.
  const start = await centre(`.xcorner[data-sid="${review}"][data-corner="top-left"] .xcol .xmark[data-mark=start] circle`, true);
  await mouse("mouseMoved", start.x, start.y); await sleep(500);
  report.startCard = await card();
  await shot("start-hover", {x: start.x - 40, y: start.y - 40, width: 480, height: 150});
  // Lanes at Full: the same marks.
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(7000);
  report.lanes = await js(`[...document.querySelectorAll('.ext-lanes .lcard .xcorner')].map((c) => [c.dataset.sid, c.dataset.corner, c.querySelectorAll('.xcol .xmark').length])`);
  await shot("lanes");
  const lstart = await centre(`.ext-lanes .xcorner[data-sid="${review}"][data-corner="top-left"] .xcol .xmark[data-mark=start] circle`, true);
  if (lstart) {
    await mouse("mouseMoved", lstart.x + 200, lstart.y + 100); await sleep(300);
    await mouse("mouseMoved", lstart.x, lstart.y); await sleep(600);
    report.lanesStartCard = await card();
    await shot("lanes-start-hover", {x: lstart.x - 40, y: lstart.y - 40, width: 480, height: 150});
  }
  // The Ledger at Full: the same corner marks.
  await js("localStorage.setItem('hage.ledger.details', 'full')");
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=ledger.ledger`});
  await sleep(7000);
  report.ledger = await js(`[...document.querySelectorAll('.xcorner')].map((c) => [c.dataset.sid, c.dataset.corner, c.querySelectorAll('.xcol .xmark').length])`);
  await shot("ledger");
} finally {
  writeFileSync(`${outDir}/${prefix}-report.json`, JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  ws.close(); chrome.kill();
}
