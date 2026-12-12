// The Show/Hide artifacts button on the Conversation tab, with a PNG at each step: <port> <chrome profile dir> <out dir> <session id>.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, sid] = process.argv.slice(2);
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
const S = JSON.stringify(sid);
const state = (label) => evalJs(`(()=>{
  const ch = document.querySelector('.ctx .ch'), b = document.querySelector('.ctx .ch .conv-toggle');
  const sec = document.querySelector('.ctx .xsection[data-ext="artifacts"][data-key="list"]');
  return JSON.stringify({label: ${JSON.stringify(label)}, tab: currentPanelTab(${S}), statusRowPx: ch ? Math.round(ch.getBoundingClientRect().height) : null,
    button: b ? b.textContent : null, disabled: b ? b.disabled : null, sectionHidden: sec ? sec.hidden : null,
    sectionButtons: sec ? [...sec.querySelectorAll('button')].map((x) => x.textContent).join(',') : null});
})()`);
const press = (selector) => evalJs(`(()=>{const b = document.querySelector(${JSON.stringify(selector)}); b?.click(); return b?.textContent ?? null})()`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 2000, height: 1100, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(6000);
  await evalJs(`pick(${S}); showTab(${S}, "conversation"); render(); 1`);
  await sleep(4000);
  console.log(await state("conversation"));
  await shot("toggle-1-hidden");
  await press(".ctx .ch .conv-toggle");
  await sleep(1500);
  console.log(await state("after Show"));
  await shot("toggle-2-shown");
  await evalJs(`(()=>{for (const c of document.querySelectorAll('.ctx .xsection[data-key="list"] tr.art-row input[type=checkbox]')) c.click(); return 1})()`);
  await sleep(800);
  console.log("pressed:", await evalJs(`(()=>{const b = [...document.querySelectorAll('.ctx .xsection[data-key="list"] button')].find((x) => /^Dismiss \\d/.test(x.textContent)); b?.click(); return b?.textContent ?? null})()`));
  await sleep(2500);
  console.log(await state("after Dismiss of all"));
  await shot("toggle-3-undo");
  await press(".ctx .ch .conv-toggle");
  await sleep(1000);
  console.log(await state("after Hide"));
  await evalJs(`showTab(${S}, "activity"); render(); 1`);
  await sleep(1500);
  console.log(await state("activity"));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
