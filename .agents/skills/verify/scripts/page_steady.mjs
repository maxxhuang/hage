// The hage web page holds still under the pointer (#824, #832). One region per run:
//   node page_steady.mjs <port> <chrome profile dir> <region> [row name]
// Regions: header (top bar: Settings, a filter, the View toggle), panel (the session panel, after a
// pick), ledger (a Ledger row), lanes (a Lanes card), constellation (a plate), schedules (a Schedules
// row and state chip; the row name is the 4th argument, default "nightly").
// Per target, over HOVER_MS (20000; 0 skips it): counts how often the element under the pointer is
// replaced with the same text (a same-text replacement is the hover flicker), and how often an
// ancestor leaves the page and comes back (moved). A replacement with new text is a real change and
// is only reported. Then presses the target N (20) times, each held HOLD ms (250), and counts the
// clicks that land on the element that took the press (or its clickable ancestor).
// Prints one JSON; exits 1 when anything was replaced or moved, or a click was lost.
import {launchChrome} from "./chrome.mjs";
const [port, chromeDir, region, rowName = "nightly"] = process.argv.slice(2);
const HOVER_MS = Number(process.env.HOVER_MS ?? 20000), N = Number(process.env.N || 20), HOLD = Number(process.env.HOLD || 250);
const CLICKABLE = "button, a, tr, g.leafg, .card, .sc-chip, .sc-row, [role=button]";
const REGIONS = {
  header: {path: "/", targets: [["Settings", "button", "Settings"], ["last day", "button", "last day"], ["Constellation", "button", "Constellation"]]},
  panel: {path: "/", pick: ["g.leafg", "codex"], targets: [["Activity", "#ctx button", "Activity"], ["Schedules", "#ctx button", "Schedules"], ["Messages", "#ctx button", "Messages"]]},
  ledger: {path: "/?view=ledger.ledger", targets: [["row", "tr", "codex"]]},
  lanes: {path: "/?view=lanes.lanes", targets: [["card", ".lcard", "codex"]]},
  constellation: {path: "/", targets: [["plate", "g.leafg", "codex"]]},
  schedules: {path: "/?view=scheduler.schedules", targets: [["row", "tr.sc-row", rowName], ["state chip", "button.sc-chip", "Asleep"]]},
};
const spec = REGIONS[region];
if (!spec) { console.error(`region must be one of: ${Object.keys(REGIONS).join(", ")}`); process.exit(2); }
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1440,900", "about:blank"]);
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
const js = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description);
  return r.result?.result?.value;
};
const mouse = (type, x, y) => send("Input.dispatchMouseEvent", {type, x, y, button: type === "mouseMoved" ? "none" : "left", clickCount: type === "mouseMoved" ? 0 : 1});
const centre = (sel, text) => js(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(sel)})].find((e) => e.textContent.includes(${JSON.stringify(text)})); if (!el) return null; const r = el.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
async function tap(sel, text) {
  const p = await centre(sel, text);
  if (!p) return false;
  await mouse("mouseMoved", p.x, p.y); await sleep(100);
  await mouse("mousePressed", p.x, p.y); await sleep(HOLD); await mouse("mouseReleased", p.x, p.y);
  await sleep(1500);
  return true;
}
const out = {region};
let bad = false;
await send("Page.enable"); await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
await send("Page.navigate", {url: `http://127.0.0.1:${port}${spec.path}`});
await sleep(6000);
if (spec.pick && !(await tap(...spec.pick))) { out.pick = "not found"; bad = true; }
await js(`(() => { window.__press = null; window.__clicks = 0;
  addEventListener("pointerdown", (e) => { window.__press = e.target; }, true);
  addEventListener("click", (e) => { const p = window.__press; window.__press = null;
    if (p && (p === e.target || p.contains(e.target) || p.closest(${JSON.stringify(CLICKABLE)}) === e.target)) window.__clicks++; }, true); })()`);
for (const [name, sel, text] of spec.targets) {
  const p = await centre(sel, text);
  if (!p) { out[name] = "not found"; bad = true; continue; }
  if (HOVER_MS > 0) {
    await mouse("mouseMoved", p.x, p.y);
    out[name] = {hover: await js(`new Promise((res) => {
      // The element that carries the text: a text-less part (a chip's background) is judged by its owner.
      const owner = (n) => { let m = n; while (m && !m.textContent.trim() && m.parentElement) m = m.parentElement; return m; };
      let el = document.elementFromPoint(${p.x}, ${p.y}), replaced = 0, changed = 0;
      const chain = []; for (let n = el; n; n = n.parentElement) chain.push(n);
      const left = new Set();
      const mo = new MutationObserver((ms) => { for (const m of ms) for (const r of m.removedNodes) if (chain.includes(r)) left.add(r); });
      mo.observe(document, {childList: true, subtree: true});
      const t = setInterval(() => {
        const now = document.elementFromPoint(${p.x}, ${p.y});
        if (now === el) return;
        if (owner(now) !== owner(el)) { if (owner(now)?.textContent === owner(el)?.textContent) replaced++; else changed++; }
        el = now;
      }, 20);
      setTimeout(() => { clearInterval(t); mo.disconnect(); res({replaced, changed, ancestorsMoved: [...left].filter((n) => n.isConnected).length}); }, ${HOVER_MS});
    })`)};
    if (out[name].hover.replaced || out[name].hover.ancestorsMoved) bad = true;
  }
  await js("window.__clicks = 0");
  for (let i = 0; i < N; i++) {
    const q = await centre(sel, text);
    if (!q) break;
    await mouse("mouseMoved", q.x, q.y); await sleep(100 + Math.random() * 400);
    await mouse("mousePressed", q.x, q.y); await sleep(HOLD); await mouse("mouseReleased", q.x, q.y);
    await sleep(100);
  }
  const got = await js("window.__clicks");
  out[name] = {...(typeof out[name] === "object" ? out[name] : {}), presses: `${got}/${N}`};
  if (got !== N) bad = true;
}
console.log(JSON.stringify(out));
chrome.kill("SIGTERM");
process.exit(bad ? 1 : 0);
