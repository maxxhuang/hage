// Drive one hage web page through a list of steps in headless Chrome:
//   node page_steps.mjs <port> <chrome profile dir> <out dir> <prefix> <step>...
// Steps: nav:<path> (then 6 s), wait:<ms>, shot:<name>, read:<name>:<js expression>,
// click:<css>[|<text>] (the first match whose text contains <text>), type:<css>:<text> (focus,
// set, input event), press:<css>[|<text>] (a real mouse press at the first match, as `click:`
// finds it, for a handler that needs pointer events), key:<key> (Escape, Enter, …), chord:<mod+…+key> (meta+k, shift+ctrl+x),
// size:<width>x<height>.
// Writes <prefix>-<name>.png per shot and <prefix>.json with every read; exits 1 when a click or
// type finds nothing.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix, ...steps] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1440,900", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const evalJs = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  return r.result?.exceptionDetails ? {error: r.result.exceptionDetails.exception?.description} : r.result?.result?.value;
};
const report = {};
let failed = false;
const until = (s, sep) => { const i = s.indexOf(sep); return i < 0 ? [s, ""] : [s.slice(0, i), s.slice(i + 1)]; };
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
  for (const step of steps) {
    const [kind, rest] = until(step, ":");
    if (kind === "nav") { await send("Page.navigate", {url: `http://127.0.0.1:${port}${rest}`}); await sleep(6000); }
    else if (kind === "wait") await sleep(Number(rest));
    else if (kind === "size") {
      const [w, h] = rest.split("x").map(Number);
      await send("Emulation.setDeviceMetricsOverride", {width: w, height: h, deviceScaleFactor: 1, mobile: false});
      await sleep(300);
    } else if (kind === "shot") {
      const r = await send("Page.captureScreenshot", {format: "png"});
      writeFileSync(`${outDir}/${prefix}-${rest}.png`, Buffer.from(r.result.data, "base64"));
      console.log("shot", `${prefix}-${rest}`);
    } else if (kind === "read") {
      const [name, js] = until(rest, ":");
      report[name] = await evalJs(js);
      console.log("read", name, JSON.stringify(report[name]));
    } else if (kind === "click") {
      const [css, text] = until(rest, "|");
      const ok = await evalJs(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(css)})]
        .find((e) => !${JSON.stringify(text)} || e.textContent.includes(${JSON.stringify(text)}));
        if (!el) return false; el.click(); return true; })()`);
      console.log("click", step, ok);
      if (!ok) failed = true;
      await sleep(400);
    } else if (kind === "type") {
      const [css, text] = until(rest, ":");
      const ok = await evalJs(`(() => { const el = document.querySelector(${JSON.stringify(css)}); if (!el) return false;
        el.focus(); el.value = ${JSON.stringify(text)}; el.dispatchEvent(new Event("input", {bubbles: true})); return true; })()`);
      console.log("type", step, ok);
      if (!ok) failed = true;
      await sleep(400);
    } else if (kind === "press") {
      const [css, text] = until(rest, "|");
      const at = await evalJs(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(css)})]
        .find((e) => !${JSON.stringify(text)} || e.textContent.includes(${JSON.stringify(text)}));
        if (!el) return null; const r = el.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + Math.min(r.height / 2, 20)}; })()`);
      console.log("press", step, JSON.stringify(at));
      if (!at) { failed = true; continue; }
      for (const type of ["mouseMoved", "mousePressed", "mouseReleased"])
        await send("Input.dispatchMouseEvent", {type, x: at.x, y: at.y, button: type === "mouseMoved" ? "none" : "left", clickCount: type === "mouseMoved" ? 0 : 1});
      await sleep(1500);
    } else if (kind === "key") {
      for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", {type, key: rest, code: rest});
      await sleep(300);
    } else if (kind === "chord") {
      const parts = rest.toLowerCase().split("+");
      const key = parts.pop();
      const bit = {alt: 1, ctrl: 2, meta: 4, shift: 8};
      const modifiers = parts.reduce((m, p) => m | (bit[p] ?? 0), 0);
      const letter = /^[a-z]$/.test(key);
      const params = {key, code: letter ? `Key${key.toUpperCase()}` : key, modifiers};
      if (letter) params.windowsVirtualKeyCode = key.toUpperCase().charCodeAt(0);
      for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", {type, ...params});
      await sleep(300);
    } else throw new Error(`no step ${kind}`);
  }
  writeFileSync(`${outDir}/${prefix}.json`, JSON.stringify(report, null, 1));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}
process.exit(failed ? 1 : 0);
