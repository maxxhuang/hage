// Pick a row of the artifacts view, press its Open, then show Settings → Artifacts, with a PNG at each step.
// <port> <chrome profile dir> <out dir> <step: view|settings>. Set the commands to a recorder first: Open runs them.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, step] = process.argv.slice(2);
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
const textOf = (sel) => evalJs(`document.querySelector(${JSON.stringify(sel)})?.innerText`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  if (step === "view") {
    await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=artifacts.list`});
    await sleep(5000);
    // Three files of one folder are a group row: open it.
    await evalJs(`document.querySelector('.art-disclose')?.click()`);
    await sleep(800);
    console.log("pick:", await evalJs(`(()=>{const r=[...document.querySelectorAll('tr.art-row')].find(x=>x.innerText.includes('report.md'));r.click();return r.innerText})()`));
    await sleep(800);
    await shot("open-1-row-picked");
    console.log("press Open:", await evalJs(`(()=>{const r=[...document.querySelectorAll('tr.art-row')].find(x=>x.innerText.includes('report.md'));const b=[...r.querySelectorAll('button')].find(x=>x.textContent==='Open');b.click();return b.title})()`));
    await sleep(1500);
    console.log("gone buttons:", await evalJs(`(()=>{const r=[...document.querySelectorAll('tr.art-row')].find(x=>x.innerText.includes('gone.md'));return [...r.querySelectorAll('button.art-open')].map(b=>b.textContent+'|'+b.disabled+'|'+b.title).join(', ')})()`));
    console.log("url Open:", await evalJs(`(()=>{const r=[...document.querySelectorAll('tr.art-row')].find(x=>x.querySelector('.art-c-kind')?.innerText==='url');const a=r.querySelector('.art-open');return a.tagName+' '+(a.href||'')})()`));
  } else {
    await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
    await sleep(5000);
    await evalJs(`[...document.querySelectorAll('button')].find(b=>b.textContent==='Settings').click()`);
    await sleep(800);
    await evalJs(`[...document.querySelectorAll('[role=tab]')].find(b=>b.textContent==='Artifacts').click()`);
    await sleep(800);
    await evalJs(`document.querySelector('#set-ext-artifacts-editorCommand')?.scrollIntoView({block:'center'})`);
    await sleep(500);
    await shot("open-3-settings");
    await evalJs(`(()=>{const i=document.querySelector('#set-ext-artifacts-urlCommand');i.value='  firefox -P work ';i.dispatchEvent(new Event('change'))})()`);
    await sleep(1000);
    console.log("placeholders:", await evalJs(`[...document.querySelectorAll('input.txt')].map(i=>i.id+'='+i.placeholder+'|'+i.value).join(', ')`));
  }
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
