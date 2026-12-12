// The Schedules view holds still under the pointer (#821):
//   node scheduler_steady.mjs <port> <chrome profile dir> [row name]
// For a row, the New schedule button and an agent-state chip: over HOVER_MS (20000) counts how often
// the element under the pointer is replaced with the same text, or an ancestor leaves the page and
// comes back. A replacement with new text ("in 59 min") is a real change and is only reported.
// Then presses a chip and the row N (20) times, each held HOLD ms (250), and counts the clicks.
// Prints one JSON; exits 1 when anything was replaced or moved, or a click was lost.
import {launchChrome} from "./chrome.mjs";
const [port, chromeDir, rowName = "nightly"] = process.argv.slice(2);
const HOVER_MS = Number(process.env.HOVER_MS || 20000), N = Number(process.env.N || 20), HOLD = Number(process.env.HOLD || 250);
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
const out = {};
let bad = false;
await send("Page.enable"); await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=scheduler.schedules`});
await sleep(6000);
for (const [name, sel, text] of [["row", "tr.sc-row", rowName], ["newSchedule", "button", "New schedule"], ["stateChip", "button.sc-chip", "Asleep"]]) {
  const p = await centre(sel, text);
  if (!p) { out[name] = "not found"; bad = true; continue; }
  await mouse("mouseMoved", p.x, p.y);
  out[name] = await js(`new Promise((res) => {
    let el = document.elementFromPoint(${p.x}, ${p.y}), replaced = 0, changed = 0;
    const chain = []; for (let n = el; n; n = n.parentElement) chain.push(n);
    const left = new Set();
    const mo = new MutationObserver((ms) => { for (const m of ms) for (const r of m.removedNodes) if (chain.includes(r)) left.add(r); });
    mo.observe(document, {childList: true, subtree: true});
    const t = setInterval(() => {
      const now = document.elementFromPoint(${p.x}, ${p.y});
      if (now === el) return;
      if (now?.textContent === el.textContent) replaced++; else changed++;
      el = now;
    }, 20);
    // A replaced element that shows new text is a real change; one that left the page and came back was moved.
    setTimeout(() => { clearInterval(t); mo.disconnect(); res({replaced, changed, ancestorsMoved: [...left].filter((n) => n.isConnected).length}); }, ${HOVER_MS});
  })`);
  if (out[name].replaced || out[name].ancestorsMoved) bad = true;
}
await js(`(() => { window.__clicks = 0; document.addEventListener("click", () => window.__clicks++, true); })()`);
for (const [name, sel, text] of [["chipClicks", "button.sc-chip", "Asleep"], ["rowClicks", "tr.sc-row", rowName]]) {
  await js("window.__clicks = 0");
  for (let i = 0; i < N; i++) {
    const p = await centre(sel, text);
    await mouse("mouseMoved", p.x, p.y); await sleep(100 + Math.random() * 400);
    await mouse("mousePressed", p.x, p.y); await sleep(HOLD); await mouse("mouseReleased", p.x, p.y);
    await sleep(100);
  }
  const got = await js("window.__clicks");
  out[name] = `${got}/${N}`;
  if (got !== N) bad = true;
}
console.log(JSON.stringify(out));
process.exit(bad ? 1 : 0);
