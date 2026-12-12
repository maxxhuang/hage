// Markdown images and relative links in the viewer pane (#505): press report.md, list its images
// and links, then press its link to spec.md: <port> <chrome profile dir> <out dir>.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1500,950", "about:blank"]);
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
const evalJs = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result?.result?.value;
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, "base64"));
  console.log("shot", name);
};
const size = (width, height) => send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: false});
// A press on the row whose name is `name`, in the view or the open window.
const pressRow = (name, scope = ".ext-artifacts") => evalJs(`(()=>{const r=[...document.querySelectorAll('${scope} tr.art-row')]
  .find(x=>x.querySelector('.art-value')?.textContent===${JSON.stringify(name)});if(!r)return 'no row';r.click();return 'ok'})()`);
const pane = () => evalJs(`(()=>{const p=document.querySelector('.art-viewing .art-pane');if(!p)return null;
  return {head:p.querySelector('.art-pane-head')?.innerText,body:p.querySelector('.art-pane-body')?.innerText.slice(0,160),
  img:p.querySelector('img')?.naturalWidth??null,frame:p.querySelector('iframe')?.src??null,scripts:p.querySelectorAll('script').length}})()`);
const setLayout = (layout) => evalJs(`fetch('/api/rpc',{method:'POST',headers:{'content-type':'application/json',
  'X-Hage-Token':document.querySelector('meta[name=hage-token]').content},
  body:JSON.stringify({method:'settings.set',params:{extensions:{artifacts:{layout:'${layout}'}}}})}).then(r=>r.status)`);
// Rows of one folder are a group row: open each group.
const openGroups = async () => {
  console.log("groups:", await evalJs(`[...document.querySelectorAll('.art-disclose[aria-expanded=false]')].map(b=>(b.click(),1)).length`));
  await sleep(800);
};
const md = () => evalJs(`(()=>{const p=document.querySelector('.art-viewing .art-pane');if(!p)return null;
  return {name:p.querySelector('.art-pane-name')?.textContent,
  imgs:[...p.querySelectorAll('.art-md img')].map(i=>({alt:i.alt,loaded:i.complete&&i.naturalWidth>0,w:i.naturalWidth})),
  links:[...p.querySelectorAll('.art-md a')].map(a=>[a.textContent,a.getAttribute('href')]),
  text:p.querySelector('.art-pane-body')?.innerText.slice(0,400)}})()`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await size(1500, 950);
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=artifacts.list`});
  await sleep(5000);
  await openGroups();
  console.log("report.md", await pressRow("report.md"));
  await sleep(1500);
  await shot("md-1-report");
  console.log(JSON.stringify(await md(), null, 1));
  console.log("follow:", await evalJs(`(()=>{const a=[...document.querySelectorAll('.art-viewing .art-md a')].find(x=>x.textContent==='the spec');if(!a)return 'no link';a.click();return location.href})()`));
  await sleep(1500);
  await shot("md-2-followed-spec");
  console.log(JSON.stringify(await md(), null, 1));
  console.log("location after:", await evalJs("location.href"));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
