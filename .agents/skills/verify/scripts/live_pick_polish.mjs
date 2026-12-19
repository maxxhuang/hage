// The live popover and the composer chip (#615), on one codex session whose config holds a long
// typed model id and effort "max", which the catalog does not list. One JSON line per check; exit 1
// on any fail. Shots in <out>.
// node live_pick_polish.mjs <port> <token> <chrome profile dir> <out dir> <light|dark> <session id>
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, token, chromeDir, outDir, theme = "light", sid] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1400,900", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = ""; chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 30000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const ev = async (expression) => { const r = (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result; return r?.result?.value ?? r?.exceptionDetails?.exception?.description; };
const shot = async (name) => { const r = await send("Page.captureScreenshot", {format: "png"}); writeFileSync(`${outDir}/${name}-${theme}.png`, Buffer.from(r.result.data, "base64")); };
const click = async (x, y) => { for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", {type, x, y, button: "left", clickCount: 1}); };
const press = async (sel) => {
  const at = JSON.parse(await ev(`(()=>{const b=[...document.querySelectorAll(${JSON.stringify(sel)})].find(b=>b.offsetParent);
    if(!b)return 'null';const r=b.getBoundingClientRect();return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2})})()`));
  if (!at) throw new Error(`nothing to press: ${sel}`);
  await click(at.x, at.y); await sleep(500);
};
const rpc = async (method, params) => (await fetch(`http://127.0.0.1:${port}/api/rpc`, {method: "POST",
  headers: {"X-Hage-Token": token, "Content-Type": "application/json"}, body: JSON.stringify({method, params})})).json();
let failed = false;
const report = (name, pass, facts) => { if (!pass) failed = true; console.log(JSON.stringify({check: name, pass, ...facts})); };
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  if (theme === "dark") await send("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
  const seeded = await rpc("session.setConfig", {sessionId: sid, config: {model: "gpt-6.1-sol-extended-context-preview-2026-12", effort: "max"}});
  console.log(JSON.stringify({seed: seeded.result?.config ?? seeded}));
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(6000);
  await ev(`(settings.theme=${JSON.stringify(theme)}, document.documentElement.dataset.theme=${JSON.stringify(theme)})`);
  await ev(`ui.picked=null; pick(${JSON.stringify(sid)})`); await sleep(1500);
  await press(".ch button.agpick"); await sleep(1500);
  await shot("615-popover-open");

  const title = JSON.parse(await ev(`(()=>{const b=document.querySelector('#livepick .lp-title b'); const r=document.createRange(); r.selectNodeContents(b);
    const tops=new Set([...r.getClientRects()].map(x=>Math.round(x.top)));
    return JSON.stringify({text:b.textContent, lines:tops.size, cut:b.scrollWidth>b.clientWidth, hover:b.title===b.textContent})})()`));
  report("popover-title-one-line", title.lines === 1 && (!title.cut || title.hover), title);

  const chips = JSON.parse(await ev(`JSON.stringify([...document.querySelectorAll('#livepick .mp-seg button')].map(b=>({text:b.textContent, on:b.getAttribute('aria-checked')==='true'})))`));
  report("held-effort-chip-selected", chips.some((c) => c.on && /max/.test(c.text)), {chips});

  const changed = await rpc("session.setConfig", {sessionId: sid, config: {model: "gpt-6-luna"}});
  await sleep(5000);
  const head = await ev(`document.querySelector('#livepick .lp-title b').textContent`);
  report("popover-head-follows-poll", /GPT-6 Luna/.test(head), {setConfig: changed.result?.status, head});
  await shot("615-popover-after-poll");

  await send("Input.dispatchKeyEvent", {type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27});
  await sleep(400);
  await ev(`settings.spawnForm="composer"; openSpawn({kind:"fleet"})`); await sleep(800);
  await ev(`(()=>{const s=document.querySelector('#spawn select[aria-label=agent]');s.value="codex";s.dispatchEvent(new Event('change'))})()`); await sleep(1500);
  const chip = JSON.parse(await ev(`(()=>{const s=document.querySelector('#spawn [data-pick=mchip] select'); const c=s.cloneNode(true); c.style.maxWidth='none';
    s.parentElement.appendChild(c); const natural=Math.round(c.getBoundingClientRect().width); c.remove();
    return JSON.stringify({text:s.selectedOptions[0]?.text, shown:Math.round(s.getBoundingClientRect().width), natural})})()`));
  report("composer-model-chip-not-cut", chip.natural <= chip.shown, chip);
  await shot("615-composer");
} finally { ws.close(); chrome.kill("SIGTERM"); }
process.exit(failed ? 1 : 0);
