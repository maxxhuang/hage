// Press Show and Keep on the artifacts view, with a PNG at each step: <port> <chrome profile dir> <out dir>.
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
const textOf = () => evalJs(`document.querySelector('.ext-artifacts')?.innerText`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=artifacts.list`});
  await sleep(5000);
  await shot("am-4-view-hidden-line");
  console.log("A:", JSON.stringify(await textOf()));
  console.log("click Show:", await evalJs(`(()=>{const b=document.querySelector('.art-hid-show');b?.click();return b?.textContent})()`));
  await sleep(2000);
  await shot("am-5-view-hidden-listed");
  console.log("B:", JSON.stringify(await textOf()));
  console.log("click Keep:", await evalJs(`(()=>{const r=document.querySelector('tr.art-hidden');const b=[...r.querySelectorAll('button')].find(x=>x.textContent==='Keep');b.click();return r.innerText})()`));
  await sleep(2500);
  await shot("am-6-view-after-keep");
  console.log("C:", JSON.stringify(await textOf()));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
