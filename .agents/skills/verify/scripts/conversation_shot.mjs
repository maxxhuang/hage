// The Conversation tab's Toad once its replay is shown: its rows as text and a screenshot.
// node conversation_shot.mjs <port> <session id> <chrome profile dir> <out file stem>
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, session, chromeDir, stem] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1200,900", "about:blank"]);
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
const evalJs = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result?.result?.value;
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${stem}.${name}.png`, Buffer.from(r.result.data, "base64"));
  console.log("shot", name);
};
const rows = () => evalJs(`[...document.querySelectorAll('.xterm-rows > div')].map(r => r.textContent)`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1200, height: 900, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(4000);
  const url = await evalJs(`fetch('/api/conversation', {method: 'POST', headers: {'Content-Type': 'application/json',
    'X-Hage-Token': document.querySelector('meta[name=hage-token]').content},
    body: JSON.stringify({sessionId: ${JSON.stringify(session)}})}).then(r => r.json()).then(j => j.result?.url || JSON.stringify(j))`);
  await send("Page.navigate", {url: `http://127.0.0.1:${port}${url}`});
  let shown = [];
  for (let i = 0; i < 60; i++) {
    await sleep(1000);
    shown = await rows() || [];
    if (shown.some((t) => t.includes("live from here"))) break;
  }
  writeFileSync(`${stem}.rows.txt`, shown.filter((t) => t.trim()).join("\n") + "\n");
  await shot("conversation");
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
