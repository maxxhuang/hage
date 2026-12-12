// The agent-message card: open it from a wire bead, A+ twice, More, a resize; facts as JSON, shots in <out>.
// node agent_messages_card_shots.mjs <port> <chrome profile dir> <out dir>
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir] = process.argv.slice(2);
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
const ev = async (expression) => { const r = (await send("Runtime.evaluate", {expression, returnByValue: true})).result; return r?.result?.value ?? r?.exceptionDetails?.exception?.description; };
const shot = async (name) => { const r = await send("Page.captureScreenshot", {format: "png"}); writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, "base64")); console.log("shot", name); };
const click = async (x, y) => { for (const type of ["mouseMoved","mousePressed","mouseReleased"]) await send("Input.dispatchMouseEvent", {type, x, y, button: "left", clickCount: 1}); };
const J = (o) => console.log(JSON.stringify(o));
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(6000);
  console.log("wires:", await ev(`document.querySelectorAll('.xwire').length`), "pressable:", await ev(`document.querySelectorAll('.xwire.xpress').length`));
  const pos = await ev(`(()=>{const w=document.querySelector('.xwire-bead');if(!w)return null;const r=w.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2,txt:w.textContent}})()`);
  console.log("bead", JSON.stringify(pos));
  await click(pos.x, pos.y); await sleep(1500);
  console.log("popover:", await ev(`!!document.querySelector('.xlayer-popover .am-card')`));
  await ev(`document.querySelector('.am-card')?.scrollIntoView?.()`);
  await shot("card-1-open");
  const facts = `(()=>{const cs=(e)=>getComputedStyle(e);const o=(e)=>e&&({oy:cs(e).overflowY,sh:e.scrollHeight,ch:e.clientHeight});
    const c=document.querySelector('.am-card');const p=document.querySelector('.xlayer-popover');
    const mores=[...document.querySelectorAll('.am-more')].filter(b=>!b.hidden&&cs(b).display!=='none');
    return {popover:o(p),card:o(c),texts:[...document.querySelectorAll('.am-text')].map(o),resize:cs(c).resize,cardFont:cs(c).fontSize,
     headSticky:cs(document.querySelector('.am-cardh')).position,moreVisible:mores.length,moreText:mores.map(b=>b.textContent),
     title:document.querySelector('.am-cardt')?.textContent,folds:document.querySelectorAll('.am-fold').length,amSize:c.style.getPropertyValue('--am-size')||cs(c).getPropertyValue('--am-size')}})()`;
  J(await ev(`JSON.stringify(${facts})`).then(JSON.parse));
  const btn = async (txt) => ev(`(()=>{const b=[...document.querySelectorAll('.am-size')].find(b=>b.textContent===${JSON.stringify(txt)});const r=b.getBoundingClientRect();return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2})})()`).then(JSON.parse);
  for (let i = 0; i < 2; i++) { const b = await btn("A+"); await click(b.x, b.y); await sleep(700); }
  J({afterAplus: await ev(`JSON.stringify({size:getComputedStyle(document.querySelector('.am-card')).getPropertyValue('--am-size'),textFont:getComputedStyle(document.querySelector('.am-text')).fontSize,ls:localStorage.getItem('hage.agent-messages.cardSize')})`).then(JSON.parse)});
  await shot("card-2-aplus");
  const mp = await ev(`(()=>{const b=[...document.querySelectorAll('.am-more')].find(b=>!b.hidden);b.scrollIntoView({block:'center'});const r=b.getBoundingClientRect();return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2})})()`).then(JSON.parse);
  await click(mp.x, mp.y); await sleep(800);
  J({afterMore: await ev(`JSON.stringify({folds:document.querySelectorAll('.am-fold').length,btn:[...document.querySelectorAll('.am-more')].filter(b=>!b.hidden).map(b=>b.textContent)})`).then(JSON.parse)});
  await shot("card-3-more");
  await ev(`(()=>{const c=document.querySelector('.am-card');c.style.width='700px';c.style.height='250px';})()`);
  await sleep(500);
  await ev(`document.querySelector('.am-card').scrollTop=100`);
  const before = await ev(`document.querySelector('.am-card').scrollTop`);
  await sleep(4000);
  J({resizeSmall: await ev(`JSON.stringify({w:document.querySelector('.am-card').style.width,h:document.querySelector('.am-card').style.height,sh:document.querySelector('.am-card').scrollHeight,scrollBefore:${before},scrollAfter:document.querySelector('.am-card').scrollTop})`).then(JSON.parse)});
  await ev(`(()=>{const c=document.querySelector('.am-card');c.style.height='600px';})()`);
  await sleep(4000);
  J({resize600: await ev(`JSON.stringify({w:document.querySelector('.am-card').style.width,h:document.querySelector('.am-card').style.height})`).then(JSON.parse)});
  await shot("card-4-resized");
} finally { ws.close(); chrome.kill("SIGTERM"); }
