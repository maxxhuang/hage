// Session panel beside the Assistant rail (#895): <port> <chrome profile dir> <out dir> <prefix>.
// Per window size, layout and panel place: loads /, presses the first session node with real mouse events,
// and lists each #ctx button in sight whose left or right edge is not hit-testable (under the rail or off the window).
// Then the same after a drag of the rail edge 200 px to the left, and shots with the rail collapsed, the
// Ledger's row panel and Lanes. Writes <prefix>.json and <prefix>-*.png; exits 1 when a button is covered.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix] = process.argv.slice(2);
const base = `http://127.0.0.1:${port}`;
const token = /name="hage-token" content="([^"]*)"/.exec(await (await fetch(`${base}/`)).text())[1];
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1920,1080", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const evalJs = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description);
  return r.result?.result?.value;
};
const mouse = (type, p, held = false) => send("Input.dispatchMouseEvent", {type, x: p.x, y: p.y,
  button: type === "mouseMoved" && !held ? "none" : "left", buttons: held || type === "mousePressed" ? 1 : 0,
  clickCount: type === "mouseMoved" ? 0 : 1});
const press = async (p) => { await mouse("mouseMoved", p); await sleep(500); await mouse("mousePressed", p); await mouse("mouseReleased", p); };
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${prefix}-${name}.png`, Buffer.from(r.result.data, "base64"));
};
const settings = (body) => fetch(`${base}/api/settings`, {method: "PUT", body: JSON.stringify(body),
  headers: {"X-Hage-Token": token, "Content-Type": "application/json"}}).then((r) => { if (!r.ok) throw new Error(`settings ${r.status}`); });
const size = async (w, h) => { await send("Emulation.setDeviceMetricsOverride", {width: w, height: h, deviceScaleFactor: 1, mobile: false}); await sleep(300); };
const load = async (path = "/") => { await send("Page.navigate", {url: base + path}); await sleep(6000); };
const centre = (css, text = "") => evalJs(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(css)})]
  .find((e) => e.textContent.includes(${JSON.stringify(text)})); if (!el) return null;
  const r = el.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()`);
const pick = async () => {
  for (let k = 0; k < 2; k++) {
    const p = await centre("g.leafg");
    if (!p) throw new Error("no session node");
    await press(p);
    await sleep(2500);
    if (await evalJs(`!document.getElementById("ctx").hidden`)) return;
  }
  throw new Error("the panel did not open");
};
const COVERED = `(() => { const railL = document.querySelector('.ai-rail').getBoundingClientRect().left;
  const clipped = (b, y) => { for (let a = b.parentElement; a && a.id !== 'ctx'; a = a.parentElement) {
    if (!/auto|scroll|hidden/.test(getComputedStyle(a).overflowY)) continue;
    const r = a.getBoundingClientRect(); if (y < r.top || y > r.bottom) return true; } return false; };
  const hits = (b, x, y) => { const el = document.elementFromPoint(x, y); return !!el && (el === b || b.contains(el)); };
  return [...document.querySelectorAll('#ctx button')].map(b => { const x = b.getBoundingClientRect(), y = x.top + x.height / 2;
    if (!x.width || x.bottom > innerHeight || x.top < 0 || clipped(b, y)) return null;
    return {t: b.textContent.trim().slice(0, 16) || b.getAttribute('aria-label'), l: Math.round(x.left), r: Math.round(x.right),
      railL: Math.round(railL), leftEdgeHits: x.left >= 0 && hits(b, x.left + 2, y),
      rightEdgeHits: hits(b, Math.min(x.right - 2, innerWidth - 1), y)}; })
    .filter(o => o && !(o.leftEdgeHits && o.rightEdgeHits)); })()`;
const PANEL = `(() => { const c = document.getElementById('ctx'), r = c.getBoundingClientRect();
  return {hidden: c.hidden, cls: c.className, l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width),
    railL: Math.round(document.querySelector('.ai-rail').getBoundingClientRect().left),
    xside: getComputedStyle(document.documentElement).getPropertyValue('--xside-w').trim()}; })()`;
const PLACES = [{layout: "glass", placement: "anchored"}, {layout: "glass", placement: "floating"},
  {layout: "glass", placement: "docked"}, {layout: "panes"}, {layout: "focus"}];
const label = (s) => s.placement ? `${s.layout}-${s.placement}` : s.layout;
const report = {cases: []};
let covered = 0;
const check = async (name, place) => {
  await settings(place);
  await load();
  await pick();
  const out = {name, place, panel: await evalJs(PANEL), covered: await evalJs(COVERED)};
  covered += out.covered.length;
  report.cases.push(out);
  console.log(name, JSON.stringify(out.panel), "covered", JSON.stringify(out.covered));
  await shot(name);
};
try {
  await send("Page.enable"); await send("Runtime.enable");
  for (const [w, h] of [[1440, 900], [1920, 1080]]) {
    await size(w, h);
    for (const place of PLACES) await check(`${w}-${label(place)}`, place);
  }
  await size(1440, 900);
  await settings(PLACES[0]);
  await load();
  const grip = await centre('[aria-label="resize the Assistant column"]');
  await mouse("mouseMoved", grip); await mouse("mousePressed", grip);
  for (let k = 1; k <= 10; k++) await mouse("mouseMoved", {x: grip.x - 20 * k, y: grip.y}, true);
  await mouse("mouseReleased", {x: grip.x - 200, y: grip.y});
  await sleep(1500);
  for (const place of PLACES) await check(`wide-${label(place)}`, place);
  await evalJs(`localStorage.removeItem("assistant.railWidth"); localStorage.setItem("assistant.railCollapsed", "1")`);
  for (const place of PLACES.slice(0, 2)) await check(`collapsed-${label(place)}`, place);
  await evalJs(`localStorage.setItem("assistant.railCollapsed", "0")`);
  await settings(PLACES[0]);
  await load("/?view=ledger.ledger");
  const row = await centre(".ext-ledger tr", "demo-a");
  if (row) { await press(row); await sleep(2500); }
  report.ledger = {pressedRow: Boolean(row), panel: await evalJs(`(() => { const c = document.querySelector('.ctx-inline');
    if (!c) return null; const r = c.getBoundingClientRect(); return {l: Math.round(r.left), r: Math.round(r.right)}; })()`)};
  await shot("ledger");
  await load("/?view=lanes.lanes");
  await shot("lanes");
  writeFileSync(`${outDir}/${prefix}.json`, JSON.stringify(report, null, 1));
  console.log("covered buttons:", covered);
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
process.exit(covered ? 1 : 0);
