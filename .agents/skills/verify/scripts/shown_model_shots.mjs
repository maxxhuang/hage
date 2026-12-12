// The shown model in hage web (#600): the panel header's agent icon label (plain, applying,
// next turn), the node icon's tooltip, the live popover's head, and a fork's Agent default.
// Facts as JSON, shots in <out>.
// node shown_model_shots.mjs <port> <chrome profile dir> <out dir> <light|dark> <plain id> <applying id> <held id>
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, theme = "light", plain, applying, held] = process.argv.slice(2);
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
const facts = (tag) => ev(`JSON.stringify({
  chd:[...document.querySelectorAll('.ch .chd')].filter(e=>e.offsetParent).map(e=>e.textContent),
  agpick:[...document.querySelectorAll('.ch button.agpick')].filter(e=>e.offsetParent).map(e=>e.title),
  lpTitle:document.querySelector('#livepick:not([hidden]) .lp-title')?.textContent.trim() ?? null})`).then((s) => console.log(tag, s));
const openPanel = async (sid) => { await ev(`closeLivePick(); ui.picked=null; pick(${JSON.stringify(sid)})`); await sleep(1200); };
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  if (theme === "dark") await send("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(6000);
  console.log("theme", await ev(`(settings.theme=${JSON.stringify(theme)}, document.documentElement.dataset.theme=${JSON.stringify(theme)})`));
  console.log("node-tooltips", await ev(`JSON.stringify([...document.querySelectorAll('g.leafg')].map(g=>[g.dataset.key, g.querySelector('.agicon > title')?.textContent]))`));
  await shot(`sm-${theme}-fleet`);
  for (const [key, sid] of [["plain", plain], ["applying", applying], ["held", held]]) {
    await openPanel(sid);
    await facts(key);
    if (key !== "plain") { await press(".ch button.agpick"); await sleep(1200); await facts(`${key}-popover`); }
    if (key === "applying" || (key === "held" && theme === "light")) await shot(`sm-${theme}-${key}`);
  }
  await ev(`closeLivePick(); ui.picked=null; openSpawn({kind:"session", parentId:${JSON.stringify(applying)}}, {clientX:500, clientY:120})`);
  await sleep(1500);
  console.log("fork", await ev(`JSON.stringify({start: spawning?.start,
    agentDefault:[...document.querySelectorAll('select[aria-label=model] option')].filter(o=>o.offsetParent!==null||true).map(o=>o.textContent)[0]})`));
  // The fake codex's rollout is not readable, so the form offers no fork: set the start by hand.
  if (await ev(`spawning?.start`) !== "fork") {
    await ev(`spawning.start="fork"; drawSpawn()`); await sleep(800);
    console.log("fork (start set by hand)", await ev(`JSON.stringify({start: spawning.start,
      agentDefault:[...document.querySelectorAll('select[aria-label=model] option')].map(o=>o.textContent)[0]})`));
  }
  if (theme === "light") await shot(`sm-${theme}-fork`);
} finally { ws.close(); chrome.kill("SIGTERM"); }
