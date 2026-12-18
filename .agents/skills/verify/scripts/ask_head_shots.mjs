// An ask in the Conversation head is in sight: node ask_head_shots.mjs <port> <chrome profile dir>
//   <out dir> <WxH> <plate text> <kind: steps|permission> [view: constellation|ledger].
// Writes <kind>-<view>-<WxH>-<step>.png and <kind>-<view>-<WxH>.json; exits 1 when a check fails.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, size, plate, kind, view = "constellation"] = process.argv.slice(2);
const VIEWS = {constellation: {path: "/", pick: "g.leafg"}, ledger: {path: "/?view=ledger.ledger", pick: "tr"}};
if (!["steps", "permission"].includes(kind) || !VIEWS[view]) { console.error("kind: steps or permission; view: constellation or ledger"); process.exit(2); }
const [W, H] = size.split("x").map(Number);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", `--window-size=${W},${H}`, "about:blank"]);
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
const js = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description);
  return r.result?.result?.value;
};
const mouse = (type, x, y) => send("Input.dispatchMouseEvent", {type, x, y, button: type === "mouseMoved" ? "none" : "left", clickCount: type === "mouseMoved" ? 0 : 1});
async function tap(sel, text) {
  const p = await js(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(sel)})].find((e) => e.textContent.includes(${JSON.stringify(text)}));
    if (!el) return null; el.scrollIntoView({block: "nearest"}); const r = el.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
  if (!p) throw new Error(`nothing to click: ${sel} ${text}`);
  await mouse("mouseMoved", p.x, p.y); await sleep(80);
  await mouse("mousePressed", p.x, p.y); await sleep(80); await mouse("mouseReleased", p.x, p.y);
  await sleep(1200);
}
// The wide panel can run under the Assistant rail (#895), where a mouse press lands on the rail.
async function clickUnderRail(sel) {
  await js(`document.querySelector(${JSON.stringify(sel)}).click()`);
  await sleep(1200);
}
const MEASURE = `(() => {
  const head = document.querySelector(".ctx .cbody.conv-head"), hr = head.getBoundingClientRect();
  const box = (el) => { const b = el?.getBoundingClientRect(); return b && {top: Math.round(b.top), bottom: Math.round(b.bottom)}; };
  const seen = (el) => { const b = el?.getBoundingClientRect(); return !!b && b.height > 0 && b.top >= hr.top - 1 && b.bottom <= hr.bottom + 1; };
  const ask = head.querySelector(".ask"), ans = [...head.querySelectorAll(".ask .filing.answers")].pop(), ab = ans?.getBoundingClientRect();
  const rows = [...head.querySelectorAll(".qreview .qrow")];
  const flex = (el) => el && getComputedStyle(el).flex;
  return {viewport: innerHeight, panelClass: document.querySelector(".ctx")?.className, headFlex: flex(head),
    slotFlex: flex(document.querySelector(".ctx .conv-slot")), head: {...box(head), client: head.clientHeight, scroll: head.scrollHeight, scrollTop: Math.round(head.scrollTop)},
    slot: box(document.querySelector(".ctx .conv-slot")), panel: box(document.querySelector(".ctx")),
    step: head.querySelector(".qstepof")?.textContent ?? null,
    question: box(head.querySelector(".qform fieldset")), questionInSight: seen(head.querySelector(".qform fieldset")),
    answers: box(ans), answersInSight: seen(ans), askInSight: seen(ask),
    rows: rows.length, rowsUnderButtons: rows.filter((r) => { const b = r.getBoundingClientRect(); return ab && b.bottom > ab.top + 1 && b.top < ab.bottom - 1; })
      .map((r) => r.querySelector(".qq")?.textContent),
    lastRowInSight: rows.length ? seen(rows.at(-1)) : null};
})()`;
const out = {size, kind, view}, failures = [];
const check = (ok, what) => { if (!ok) failures.push(what); };
const shoot = async (step) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${kind}-${view}-${size}-${step}.png`, Buffer.from(r.result.data, "base64"));
  out[step] = await js(MEASURE);
  console.log(step, JSON.stringify(out[step]));
  return out[step];
};
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: W, height: H, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}${VIEWS[view].path}`});
  await sleep(6000);
  await tap(VIEWS[view].pick, plate);
  await tap(".ctx .ctabs button", "Conversation");
  await sleep(1500);
  const m = await shoot("open");
  if (kind === "permission") {
    check(m.answersInSight, "open: the permission ask's buttons are not in sight");
  } else {
    check(m.questionInSight, "open: the current question is not in sight");
    check(m.answersInSight, "open: the stepper's buttons are not in sight");
    check(m.question && m.answers && m.question.bottom <= m.answers.top, "open: the buttons cover the question");
    for (let i = 0; i < 20 && !(await js(`!!document.querySelector(".ctx .conv-head .qreview")`)); i++) {
      await js(`document.querySelector(".ctx .conv-head .qform fieldset input")?.click()`);
      await sleep(300);
      await clickUnderRail(".ctx .conv-head .qform .filing.answers button.fill");
    }
    const r = await shoot("review");
    check(r.rows > 0, "review: no Review rows");
    check(r.rowsUnderButtons.length === 0, `review: rows under the buttons: ${r.rowsUnderButtons.join(", ")}`);
    await js(`(() => { const h = document.querySelector(".ctx .cbody.conv-head"); h.scrollTop = h.scrollHeight; })()`);
    await sleep(400);
    const e = await shoot("review-end");
    check(e.rowsUnderButtons.length === 0, `review end: rows under the buttons: ${e.rowsUnderButtons.join(", ")}`);
    check(e.lastRowInSight, "review end: the last row is not in sight");
    check(e.answersInSight, "review end: the buttons are not in sight");
  }
} catch (error) {
  failures.push(String(error));
}
out.failures = failures;
writeFileSync(`${outDir}/${kind}-${view}-${size}.json`, JSON.stringify(out, null, 2));
console.log(failures.length ? `FAIL ${failures.join("; ")}` : "PASS");
ws.close(); chrome.kill();
process.exit(failures.length ? 1 : 0);
