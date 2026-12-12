// The viewer pane: press each file row in the Artifacts view and in the window, in both layouts,
// with a PNG at each step: <port> <chrome profile dir> <out dir>.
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
const FILES = [["md", "plan.md"], ["text", "run.py"], ["html", "page.html"], ["svg", "chart.svg"], ["png", "shot.png"],
  ["pdf", "doc.pdf"], ["over-limit", "big.log"], ["no-viewer", "blob.bin"]];
try {
  await send("Page.enable"); await send("Runtime.enable");
  await size(1500, 950);
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=artifacts.list`});
  await sleep(4000);
  console.log("layout split:", await setLayout("split"));
  await send("Page.reload");
  await sleep(5000);
  await openGroups();
  await shot("v-0-view");
  for (const [i, [tag, name]] of FILES.entries()) {
    console.log(name, await pressRow(name));
    await sleep(tag === "pdf" ? 2500 : 1200);
    await shot(`v-${i + 1}-split-${tag}`);
    console.log(JSON.stringify(await pane()));
  }
  // The arrows follow at once (blob.bin is the first row); Esc closes the pane first.
  console.log("focus:", await evalJs(`(()=>{document.querySelector('.art-list').focus();return document.activeElement.className})()`));
  await send("Input.dispatchKeyEvent", {type: "rawKeyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40});
  await sleep(1000);
  console.log("after ArrowDown:", JSON.stringify(await pane()));
  await send("Input.dispatchKeyEvent", {type: "rawKeyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27});
  await sleep(600);
  console.log("after Esc, pane:", JSON.stringify(await pane()));
  await shot("v-9-split-esc-closed");
  // A narrow window folds the table to a rail in Split.
  await size(860, 800);
  await pressRow("plan.md");
  await sleep(1200);
  await shot("v-10-split-narrow-rail");
  await size(1500, 950);
  console.log("layout reader:", await setLayout("reader"));
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=artifacts.list`});
  await sleep(5000);
  await openGroups();
  for (const [tag, name] of [["md", "plan.md"], ["png", "shot.png"], ["pdf", "doc.pdf"]]) {
    console.log(name, await pressRow(name));
    await sleep(tag === "pdf" ? 2500 : 1200);
    await shot(`v-11-reader-${tag}`);
  }
  // The window from the session's badge, in each layout.
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(6000);
  console.log("badge:", await evalJs(`(()=>{const b=[...document.querySelectorAll('.xpress')].find(x=>/\\d+\\/\\d+/.test(x.textContent));b?.dispatchEvent(new MouseEvent('click',{bubbles:true}));return b?.textContent})()`));
  await sleep(2000);
  await openGroups();
  console.log("window row:", await pressRow("plan.md", ".xlayer"));
  await sleep(1500);
  await shot("v-12-window-reader-md");
  console.log("layout split:", await setLayout("split"));
  await send("Page.reload");
  await sleep(6000);
  await evalJs(`(()=>{const b=[...document.querySelectorAll('.xpress')].find(x=>/\\d+\\/\\d+/.test(x.textContent));b?.dispatchEvent(new MouseEvent('click',{bubbles:true}))})()`);
  await sleep(2000);
  await openGroups();
  console.log("window row:", await pressRow("shot.png", ".xlayer"));
  await sleep(1500);
  await shot("v-13-window-split-png");
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
