// The Schedules page with agent rows (#1111):
//   node scheduler_shot.mjs <port> <chrome profile dir> <out prefix>
// Makes the page's session.list show the instance's /tmp folders. Waits for the page to read, shoots the table (<prefix>-table.png), opens the agent row whose text
// has "walk-every" (else the first) and shoots again (<prefix>-row.png). Prints one JSON with the
// text of each agent row and of the open inspector's facts.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, prefix] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1440,800", "about:blank"]);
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
const js = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true})).result?.result?.value;
const shot = async (name) => writeFileSync(`${prefix}-${name}.png`, Buffer.from((await send("Page.captureScreenshot", {format: "png"})).result.data, "base64"));
await send("Page.enable"); await send("Runtime.enable");
// The instance's work folders are under /tmp, which session.list hides unless asked: the page asks nothing.
await send("Page.addScriptToEvaluateOnNewDocument", {source: `(() => { const show = (t) => { try { const b = JSON.parse(t); if (b.method === "session.list") { b.params = {...b.params, tempCwd: "show"}; return JSON.stringify(b); } } catch {} return t; }; const send = WebSocket.prototype.send; WebSocket.prototype.send = function (d) { return send.call(this, typeof d === "string" ? show(d) : d); }; const f = window.fetch; window.fetch = (u, o) => (o && typeof o.body === "string" ? f(u, {...o, body: show(o.body)}) : f(u, o)); })()`});
await send("Emulation.setDeviceMetricsOverride", {width: 1440, height: 800, deviceScaleFactor: 1, mobile: false});
await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=scheduler.schedules`});
await sleep(8000);
const out = {rows: await js(`[...document.querySelectorAll("tr.sc-agent")].map((r) => r.textContent)`)};
await shot("table");
const at = await js(`(() => { const rows = [...document.querySelectorAll("tr.sc-agent")]; const el = rows.find((r) => r.textContent.includes("walk-every")) || rows[0]; if (!el) return null; const r = el.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
if (at) {
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
    await send("Input.dispatchMouseEvent", {type, x: at.x, y: at.y, button: type === "mouseMoved" ? "none" : "left", clickCount: type === "mouseMoved" ? 0 : 1});
  }
  await sleep(1500);
  out.facts = await js(`(document.querySelector(".sc-insp .sc-dl") || {}).textContent || null`);
  await shot("row");
}
console.log(JSON.stringify(out));
process.exit(0);
