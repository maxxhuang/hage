// The spawn form's model and effort picker (#594): sheet, popover and composer, a pick by clicks,
// a typed id, an empty catalog, a refresh, and a spawn that carries the pick. Facts as JSON, shots in <out>.
// node spawn_picker_shots.mjs <port> <chrome profile dir> <out dir> <work dir>
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, workDir] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1400,900", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = ""; chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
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
const ev = async (expression) => { const r = (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result; return r?.result?.value ?? r?.exceptionDetails?.exception?.description; };
const shot = async (name) => { const r = await send("Page.captureScreenshot", {format: "png"}); writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, "base64")); console.log("shot", name); };
const click = async (x, y) => { for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", {type, x, y, button: "left", clickCount: 1}); };
// A real click on the first #spawn element that matches `sel` and whose text matches `text`.
const press = async (sel, text = null) => {
  const at = JSON.parse(await ev(`(()=>{const b=[...document.querySelectorAll('#spawn ${sel}')].find(b=>${text === null ? "true" : `b.textContent.trim().includes(${JSON.stringify(text)})`});
    if(!b)return 'null';const r=b.getBoundingClientRect();return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2})})()`));
  if (!at) throw new Error(`nothing to press: ${sel} ${text}`);
  await click(at.x, at.y); await sleep(400);
};
// A select's choice as the browser reports it: the value and a change event.
const choose = (label, value) => ev(`(()=>{const s=document.querySelector('#spawn select[aria-label=${label}]');s.value=${JSON.stringify(value)};s.dispatchEvent(new Event('change'));return s.value})()`);
const state = () => ev(`JSON.stringify({agents:[...document.querySelectorAll('#spawn [data-pick=agents] button')].map(b=>b.textContent.trim()),
  model:[...document.querySelectorAll('#spawn select[aria-label=model] option')].map(o=>(o.selected?'*':'')+o.textContent),
  effort:[...document.querySelectorAll('#spawn .mp-seg button, #spawn select[aria-label=effort] option')].map(b=>(b.classList.contains('on')||b.selected?'*':'')+b.textContent),
  status:document.querySelector('#spawn .mp-status')?.textContent, config:pickConfig(spawning)})`).then((s) => console.log(s));
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(6000);

  await ev(`settings.spawnForm="sheet"; openSpawn({kind:"fleet"})`); await sleep(800);
  await press("[data-pick=agents] button", "codex"); await sleep(1200);
  await state();
  await choose("model", "gpt-6-luna"); await sleep(300);
  await press(".mp-seg button", "xhigh");
  await state();
  await shot("1-sheet-codex-picked");

  await press(".mp-typeto");
  await send("Input.insertText", {text: "gpt-7-preview"}); await sleep(300);
  await state();
  await press("[data-pick=agents] button", "claude"); await sleep(1500);
  await state();
  await shot("2-sheet-claude-empty");
  await press("[data-pick=agents] button", "codex"); await sleep(300);
  console.log("codex pick kept:"); await state();
  await press(".mp-typeto");
  await state();

  await ev(`spawning.cwd=${JSON.stringify(workDir)}; spawning.prompt="echo:picked"; drawSpawn()`);
  await press("button.fill", "Spawn"); await sleep(3000);
  console.log("after spawn:", await ev(`JSON.stringify({open:!!spawning, notice:ui.notice})`));

  await ev(`settings.spawnForm="popover"; openSpawn({kind:"fleet"}, {clientX:500, clientY:120})`); await sleep(800);
  await press("[data-pick=agents] button", "codex"); await sleep(1200);
  console.log("new form starts clean:"); await state();
  await press(".mp-refresh");
  await sleep(150);
  await state();
  await shot("3-popover-refreshing");
  await sleep(5000);
  await state();
  await ev(`closeSpawn()`);

  await ev(`settings.spawnForm="composer"; openSpawn({kind:"fleet"})`); await sleep(800);
  await choose("agent", "codex"); await sleep(1200);
  await choose("model", "gpt-plain"); await sleep(300);
  await choose("effort", "high"); await sleep(300);
  await state();
  await shot("4-composer-unsure");
  await ev(`closeSpawn(); settings.theme="dark"; document.documentElement.dataset.theme="dark"; settings.spawnForm="popover"; openSpawn({kind:"fleet"}, {clientX:500, clientY:120})`); await sleep(800);
  await press("[data-pick=agents] button", "codex"); await sleep(1200);
  await choose("model", "gpt-6.1-sol"); await sleep(200);
  await press(".mp-seg button", "high");
  await shot("5-popover-dark-picked");
} finally { ws.close(); chrome.kill("SIGTERM"); }
