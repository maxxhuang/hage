// Lanes message wires (#656): <port> <chrome profile dir> <out dir> <prefix>.
// Swimlanes at 1600 px (both cards in view: a wire), at 1000 px (a card scrolled out of its row: no
// wire), scrolled back, then the toolbar's Message wires: Hide.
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
const size = (width) => send("Emulation.setDeviceMetricsOverride", {width, height: 1000, deviceScaleFactor: 1, mobile: false});
const report = {};
const read = async (step) => {
  report[step] = await evalJs(`(() => ({
    wires: document.querySelector('.lanebar [data-choice=wires] select')?.value,
    kept: localStorage.getItem('hage.lanes.wires'),
    layers: document.querySelectorAll('.ext-lanes .lwires').length,
    drawn: [...document.querySelectorAll('.ext-lanes .lwires .xwire')].map((w) => [w.dataset.from, w.dataset.to, w.querySelector('.xwire-bead')?.textContent]),
    cards: [...document.querySelectorAll('.ext-lanes .lcard')].map((c) => {
      const r = c.getBoundingClientRect(), s = c.closest('.row, .lanes.columns, .lanes.matrix').getBoundingClientRect(), mx = r.left + r.width / 2;
      return {session: c.dataset.session, middle: Math.round(mx), scroller: [Math.round(s.left), Math.round(s.right)], inView: mx >= s.left && mx <= s.right};
    }),
  }))()`);
  console.log(step, JSON.stringify(report[step]));
};
const scrollRows = (to) => evalJs(`(() => { for (const r of document.querySelectorAll('.ext-lanes .row')) r.scrollLeft = ${to}; return true; })()`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await size(1600);
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(3000);
  await evalJs(`(() => { localStorage.setItem('hage.lanes.layout', 'swimlanes'); localStorage.removeItem('hage.lanes.wires'); return true; })()`);
  await send("Page.reload");
  await sleep(7000);
  await read("wide");
  await shot("wide");
  await size(1000);
  await sleep(1500);
  await scrollRows(0);
  await sleep(800);
  await read("narrow");
  await shot("narrow");
  await scrollRows(100000);
  await sleep(800);
  await read("narrow-scrolled");
  await shot("narrow-scrolled");
  await size(1600);
  await sleep(1500);
  await evalJs(`(() => { const s = document.querySelector('.lanebar [data-choice=wires] select');
    s.value = 'hide'; s.dispatchEvent(new Event('change')); return true; })()`);
  await sleep(800);
  await read("hide");
  await shot("hide");
} finally {
  writeFileSync(`${outDir}/${prefix}-report.json`, JSON.stringify(report, null, 2));
  ws.close();
  chrome.kill();
}
