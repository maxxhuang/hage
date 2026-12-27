// Lanes Card details (#639): <port> <chrome profile dir> <out dir> <prefix>.
// Shots Lanes at Full and at Plain, then presses the eraser bead of a Full card with real mouse events.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix] = process.argv.slice(2);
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
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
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
    details: document.querySelector('.lanebar [data-choice=details] select')?.value,
    kept: localStorage.getItem('hage.lanes.details'),
    cards: [...document.querySelectorAll('.ext-lanes .lcard')].map((c) => ({session: c.dataset.session, w: Math.round(c.getBoundingClientRect().width),
      picked: c.classList.contains('picked'), beads: c.querySelectorAll('.xmark[data-mark=clear]').length, badges: c.querySelectorAll('.xbadge').length,
      start: c.querySelectorAll('.xmark[data-mark=start]').length})),
  }))()`);
  console.log(step, JSON.stringify(report[step]));
};
const choose = (value) => evalJs(`(() => { const s = document.querySelector('.lanebar [data-choice=details] select');
  s.value = '${value}'; s.dispatchEvent(new Event('change')); return true; })()`);
const mouse = (type, x, y) => send("Input.dispatchMouseEvent", {type, x, y, button: "left", clickCount: 1, pointerType: "mouse"});
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(7000);
  await read("full");
  await shot("full");
  const at = await evalJs(`(() => { const b = document.querySelector('.ext-lanes .lcard .xmark[data-mark=clear] circle.xmark-seat');
    if (!b) return null; const r = b.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
  report.beadAt = at;
  if (at) {
    await mouse("mouseMoved", at.x, at.y); await sleep(400);
    await shot("bead-hover");
    await mouse("mousePressed", at.x, at.y); await mouse("mouseReleased", at.x, at.y);
    await sleep(2500);
    await read("after-bead-press");
    await shot("after-bead-press");
  }
  await choose("plain"); await sleep(500);
  await read("plain");
  await shot("plain");
  await send("Page.reload"); await sleep(7000);
  await read("after-reload");
  writeFileSync(`${outDir}/${prefix}.json`, JSON.stringify(report, null, 1));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
