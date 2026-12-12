// The live model popover (#597) on a session panel's header: an idle codex session (apply), a busy
// one (held for the next turn), an agy session (read only), and Esc / an outside click to close.
// Facts as JSON, shots in <out>.
// node live_pick_shots.mjs <port> <chrome profile dir> <out dir> <light|dark> <idle id> <busy id> <agy id>
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, theme = "light", idle, busy, agy] = process.argv.slice(2);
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
// A real click on the first visible element that matches `sel` and whose text matches `text`.
const press = async (sel, text = null) => {
  const at = JSON.parse(await ev(`(()=>{const b=[...document.querySelectorAll(${JSON.stringify(sel)})].filter(b=>b.offsetParent)
    .find(b=>${text === null ? "true" : `b.textContent.trim()===${JSON.stringify(text)}`});
    if(!b)return 'null';const r=b.getBoundingClientRect();return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2})})()`));
  if (!at) throw new Error(`nothing to press: ${sel} ${text}`);
  await click(at.x, at.y); await sleep(500);
};
const choose = (label, value) => ev(`(()=>{const s=document.querySelector('#livepick select[aria-label=${label}]');s.value=${JSON.stringify(value)};s.dispatchEvent(new Event('change'));return s.value})()`);
const state = (tag) => ev(`JSON.stringify({open:!document.getElementById('livepick').hidden,
  title:document.querySelector('#livepick .lp-title')?.textContent.trim(),
  model:[...document.querySelectorAll('#livepick select[aria-label=model] option')].map(o=>(o.selected?'*':'')+o.textContent),
  effort:[...document.querySelectorAll('#livepick .mp-seg button')].map(b=>(b.classList.contains('on')||b.getAttribute('aria-pressed')==='true'?'*':'')+b.textContent),
  said:document.querySelector('#livepick .lp-said')?.textContent, note:document.querySelector('#livepick .lp-note')?.textContent,
  stated:[...document.querySelectorAll('#livepick .mp-brow')].map(r=>r.textContent),
  chd:[...document.querySelectorAll('.ch .chd')].filter(e=>e.offsetParent).map(e=>e.textContent),
  agpick:[...document.querySelectorAll('.ch button.agpick')].filter(e=>e.offsetParent).map(e=>e.title)})`).then((s) => console.log(tag, s));
const openPanel = async (sid) => { await ev(`ui.picked=null; pick(${JSON.stringify(sid)})`); await sleep(1200); };
const openPop = async (sid) => { await openPanel(sid); await press(".ch button.agpick"); await sleep(1200); };
const SHOTS = theme === "dark" ? ["agy", "busy"] : ["idle", "busy"];
const maybeShot = (key) => SHOTS.includes(key) ? shot(`lp-${theme}-${key}`) : null;
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  if (theme === "dark") await send("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(6000);
  console.log("theme", await ev(`(settings.theme=${JSON.stringify(theme)}, document.documentElement.dataset.theme=${JSON.stringify(theme)})`));

  await openPop(idle);
  await state("idle-open");
  if (theme === "light") {
    await choose("model", "gpt-6.1-sol"); await sleep(1000);
    await state("idle-after-sol");
  }
  await maybeShot("idle");

  await openPop(busy);
  await state("busy-open");
  await press("#livepick .mp-seg button", "medium"); await sleep(1000);
  await state("busy-after-medium");
  await maybeShot("busy");

  await openPop(agy);
  await state("agy-open");
  await maybeShot("agy");

  await send("Input.dispatchKeyEvent", {type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27});
  await send("Input.dispatchKeyEvent", {type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27});
  await sleep(400);
  console.log("after-esc", await ev(`JSON.stringify({open:!document.getElementById('livepick').hidden, panel:ui.picked})`));
  await press(".ch button.agpick"); await sleep(800);
  console.log("reopen", await ev(`JSON.stringify({open:!document.getElementById('livepick').hidden})`));
  await click(5, 890); await sleep(400);
  console.log("after-outside-click", await ev(`JSON.stringify({open:!document.getElementById('livepick').hidden})`));
} finally { ws.close(); chrome.kill("SIGTERM"); }
