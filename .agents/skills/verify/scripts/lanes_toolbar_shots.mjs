// The Lanes toolbar (#634): <port> <chrome profile dir> <out dir> <prefix> [only-default].
// Reads the lanes after each toolbar choice, then reloads to prove the choices are kept per browser.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix, only] = process.argv.slice(2);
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
    toolbar: Object.fromEntries([...document.querySelectorAll('.lanebar .opt')].map((o) => [o.dataset.choice,
      o.querySelector('button.on')?.dataset.value ?? o.querySelector('select')?.value])),
    orderOff: document.querySelector('.lanebar [data-choice=order] select')?.disabled,
    lanes: [...document.querySelectorAll('.ext-lanes section.lane')].map((l) => ({lane: l.dataset.lane,
      head: l.querySelector('h2').innerText.replace(/\\s+/g, ' '), says: l.querySelector('.says')?.innerText ?? null,
      groups: [...l.querySelectorAll('.tgrp')].map((g) => ({group: g.querySelector('h3').innerText.replace(/\\s+/g, ' '),
        dot: g.querySelector('h3 i.rd')?.style.background ?? null,
        cards: [...g.querySelectorAll('.lcard')].map((c) => c.dataset.session),
        notes: [...g.querySelectorAll('.lnote, .famwhy')].map((n) => n.innerText)}))})),
    kept: Object.fromEntries(Object.keys(localStorage).filter((k) => k.startsWith('hage.lanes.')).map((k) => [k, localStorage.getItem(k)])),
  }))()`);
  console.log(step, JSON.stringify(report[step]));
};
const choose = (key, value) => evalJs(`(() => {
  const o = document.querySelector('.lanebar [data-choice=${key}]');
  const b = o.querySelector('button[data-value=${value}]');
  if (b) { b.click(); return true; }
  const s = o.querySelector('select'); s.value = '${value}'; s.dispatchEvent(new Event('change')); return true;
})()`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(7000);
  await read("default");
  await shot("default");
  if (only !== "only-default") {
    await choose("multi", "each"); await sleep(300); await read("two-kinds-each");
    await choose("by", "task"); await sleep(300); await read("by-task");
    await shot("by-task");
    await choose("by", "kind"); await choose("set", "asks"); await sleep(300); await read("asks-seven");
    await shot("asks-seven");
    await choose("set", "needs"); await choose("empty", "show"); await choose("families", "apart");
    await sleep(300); await read("needs-five-apart-show");
    await shot("needs-five");
    await send("Page.reload"); await sleep(7000);
    await read("after-reload");
  }
  writeFileSync(`${outDir}/${prefix}.json`, JSON.stringify(report, null, 1));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
