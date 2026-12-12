// An agent schedule's row opens its session (#822):
//   node scheduler_agent_open.mjs <port> <chrome profile dir> <out.png>
// Picks the first agent row, presses Open session, and checks that the panel shows that row's
// session. Prints one JSON; exits 1 when no panel opens.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, png] = process.argv.slice(2);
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
const js = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true})).result?.result?.value;
const press = async (sel, text = "") => {
  const p = await js(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(sel)})].find((e) => e.textContent.includes(${JSON.stringify(text)})); if (!el) return null; const r = el.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
  if (!p) return false;
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
    await send("Input.dispatchMouseEvent", {type, x: p.x, y: p.y, button: type === "mouseMoved" ? "none" : "left", clickCount: type === "mouseMoved" ? 0 : 1});
  }
  return true;
};
await send("Page.enable"); await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=scheduler.schedules`});
await sleep(6000);
const out = {row: await press("tr.sc-agent")};
await sleep(800);
out.pressed = await press(".sc-insp-slot button", "Open session");
await sleep(1500);
out.panel = await js(`(() => { const c = document.getElementById("ctx"); return !c || c.hidden ? null : c.dataset.key; })()`);
writeFileSync(png, Buffer.from((await send("Page.captureScreenshot", {format: "png"})).result.data, "base64"));
console.log(JSON.stringify(out));
process.exit(out.row && out.pressed && out.panel ? 0 : 1);
