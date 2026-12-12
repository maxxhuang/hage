// Rail, strip and Desk for a Result to review: <port> <chrome profile dir> <out dir> <prefix>.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix] = process.argv.slice(2);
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
  writeFileSync(`${outDir}/${prefix}-${name}.png`, Buffer.from(r.result.data, "base64"));
  console.log("shot", `${prefix}-${name}`);
};
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(7000);
  console.log("rail tiers:", JSON.stringify(await evalJs(`[...document.querySelectorAll('.ai-tier, [class*=ai-tier] h3, .ai-th')].map(e=>e.innerText)`)));
  console.log("rail rows:", JSON.stringify(await evalJs(`[...document.querySelectorAll('li[data-id]')].map(e=>({id:e.dataset.id,cls:e.className,text:e.innerText}))`)));
  await shot("rail");
  console.log("collapse:", await evalJs(`(()=>{const b=document.querySelector('.ai-toggle');b?.click();return !!b})()`));
  await sleep(1500);
  console.log("strip kinds:", JSON.stringify(await evalJs(`[...document.querySelectorAll('.ai-strip-k')].map(e=>({cls:e.className,title:e.title,text:e.innerText}))`)));
  await shot("strip");
  await evalJs(`document.querySelector('.ai-toggle')?.click()`);
  await sleep(1000);
  console.log("desk button:", await evalJs(`(()=>{const b=[...document.querySelectorAll('button.xstatus.xpress')].find(x=>x.textContent.startsWith('Assistant ·'));b?.click();return b?.textContent})()`));
  await sleep(3000);
  console.log("desk msg:", JSON.stringify(await evalJs(`[...document.querySelectorAll('.ai-desk .ai-msg')].map(e=>e.innerText)`)));
  console.log("desk card:", JSON.stringify(await evalJs(`document.querySelector('.ai-card.live')?.innerText`)));
  await shot("desk");
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
