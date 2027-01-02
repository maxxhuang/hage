// The artifacts badges after a page load with no session change: <port> <chrome profile dir> <out dir>.
// Prints when each set of badges is first seen; exits 1 when a node or a hub has none after 10 s.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1400,900", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const base = new URL(wsUrl);
const targets = await (await fetch(`http://${base.host}/json`)).json();
const page = targets.find((t) => t.type === "page");
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const evalJs = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true})).result?.result?.value;
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, "base64"));
  console.log("shot", name);
};
const badges = () => evalJs(`JSON.stringify([...document.querySelectorAll('.xbadge')]
  .filter((b) => b.querySelector('title').textContent.includes('from artifacts'))
  .map((b) => (b.closest('.leafg') ? 'node ' : 'hub ') + b.querySelector('text').textContent))`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  const start = Date.now();
  let seen = "";
  while (Date.now() - start < 10000) {
    const now = await badges();
    if (now !== seen) console.log(`${((Date.now() - start) / 1000).toFixed(1)} s`, seen = now);
    await sleep(100);
  }
  await shot("artifacts-badges-at-load");
  if (!/"node /.test(seen) || !/"hub /.test(seen)) { console.log("MISSING"); process.exitCode = 1; }
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
