// Lanes card look (#629): <port> <chrome profile dir> <out dir> [prefix]. Exits 1 on any miss.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix = "card-look"] = process.argv.slice(2);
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
  const r = await send("Runtime.evaluate", {expression, returnByValue: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || "page error");
  return r.result?.result?.value;
};

const MEASURE = String.raw`(() => {
  const root = document.querySelector(".ext-lanes");
  const px = (v) => parseFloat(v) || 0;
  const probe = document.createElement("div"); probe.style.background = "var(--card)"; root.append(probe);
  const card = getComputedStyle(probe).backgroundColor; probe.remove();
  const LONG = "a forgotten parent whose name runs on and on ".repeat(6);
  const make = (cls) => {
    const el = document.createElement("div"); el.className = cls; el.dataset.probe = "1";
    el.append(Object.assign(document.createElement("div"), {className: "nm", textContent: LONG}));
    return el;
  };
  const fam = root.querySelector(".fam"), grp = fam.closest(".tgrp, td.cell");
  const groupBefore = grp.getBoundingClientRect().width;
  const ghost = make("lghost"), bare = make("lcard");
  fam.parentElement.insertBefore(ghost, fam);
  fam.parentElement.append(bare);
  const groupAfter = grp.getBoundingClientRect().width;
  const items = [...root.querySelectorAll(".lcard, .lghost")].map((el) => {
    const p = el.parentElement, cs = getComputedStyle(el), ps = getComputedStyle(p);
    const room = p.getBoundingClientRect().width - px(ps.paddingLeft) - px(ps.paddingRight) - px(ps.borderLeftWidth) - px(ps.borderRightWidth);
    const lifts = (cs.boxShadow.match(/-?[\d.]+px -?[\d.]+px -?[\d.]+px/g) || []).filter((s) => s.split(" ").some((v) => parseFloat(v) !== 0));
    return {kind: el.classList.contains("lghost") ? "ghost" : el.classList.contains("kid") ? "kid" : "card",
      node: Boolean(el.querySelector("svg.view-node")), probe: el.dataset.probe === "1",
      width: Math.round(el.getBoundingClientRect().width), room: Math.round(room),
      backdrop: cs.backdropFilter, lifts, background: cs.backgroundColor, radius: cs.borderTopLeftRadius};
  });
  ghost.remove(); bare.remove();
  return {theme: document.documentElement.dataset.theme, card, groupBefore: Math.round(groupBefore), groupAfter: Math.round(groupAfter), items};
})()`;

const base = `http://127.0.0.1:${port}`;
const token = /name="hage-token" content="([^"]*)"/.exec(await (await fetch(`${base}/`)).text())[1];
const setTheme = (theme) => fetch(`${base}/api/settings`, {method: "PUT", body: JSON.stringify({theme}),
  headers: {"X-Hage-Token": token, "Content-Type": "application/json"}}).then((r) => { if (!r.ok) throw new Error(`settings ${r.status}`); });
const themeNow = () => evalJs("document.documentElement.dataset.theme");
const viewport = (height) => send("Emulation.setDeviceMetricsOverride", {width: 1440, height, deviceScaleFactor: 1, mobile: false});
const report = {}, misses = [];
const miss = (kind, where, text) => misses.push({kind, text: `${where}: ${kind} ${text}`});
const themeBefore = (await (await fetch(`${base}/api/settings`, {headers: {"X-Hage-Token": token}})).json()).result.theme;
await viewport(900);
for (const theme of ["light", "dark"]) {
  await setTheme(theme);
  for (const layout of ["columns", "swimlanes", "matrix"]) {
    await send("Page.navigate", {url: `${base}/?view=lanes.lanes`});
    await sleep(3000);
    await evalJs(`localStorage.setItem("hage.lanes.layout", ${JSON.stringify(layout)}); localStorage.setItem("hage.window", "all")`);
    await send("Page.navigate", {url: `${base}/?view=lanes.lanes`});
    await sleep(6000);
    const r = await evalJs(MEASURE);
    const view = `${layout}-${theme}`;
    if (r.theme !== theme) miss("theme", view, `the page reads ${r.theme}`);
    report[view] = r;
    if (!r.items.some((i) => i.kind !== "ghost" && i.node)) miss("cards", view, "none with a session node on the page");
    if (r.groupAfter - r.groupBefore > 1) miss("group", view, `the long probes widen it from ${r.groupBefore} to ${r.groupAfter}`);
    for (const [n, i] of r.items.entries()) {
      const item = `${view} #${n} ${i.probe ? "probe-" : ""}${i.kind}${i.node ? "+node" : ""}`;
      if (layout === "columns" && Math.abs(i.width - i.room) > 1) miss("width", item, `${i.width}, its box gives ${i.room}`);
      if (i.kind === "ghost") continue;
      if (i.backdrop !== "none") miss("backdrop-filter", item, i.backdrop);
      if (i.lifts.length) miss("shadow", item, i.lifts.join(", "));
      if (i.background !== r.card) miss("background", item, `${i.background}, var(--card) is ${r.card}`);
      if (i.radius !== "12px") miss("radius", item, i.radius);
    }
    if (layout === "columns") {
      const height = await evalJs(`(() => {
        const lanes = [...document.querySelectorAll(".ext-lanes .lane")];
        const long = lanes.reduce((a, b) => b.querySelectorAll(".lcard").length > a.querySelectorAll(".lcard").length ? b : a);
        long.scrollIntoView({inline: "start", block: "start"});
        return Math.ceil(long.getBoundingClientRect().bottom + scrollY + 24);
      })()`);
      await viewport(Math.max(900, height));
      await sleep(1500);
      const shot = await send("Page.captureScreenshot", {format: "png"});
      const shotTheme = await themeNow();
      if (shotTheme !== theme) miss("theme", `${view} shot`, shotTheme);
      writeFileSync(`${outDir}/${prefix}-columns-${theme}.png`, Buffer.from(shot.result.data, "base64"));
      await viewport(900);
    }
  }
}
await setTheme(themeBefore);
writeFileSync(`${outDir}/${prefix}.json`, JSON.stringify(report, null, 2));
for (const [k, r] of Object.entries(report)) {
  console.log(k, `group ${r.groupBefore}->${r.groupAfter}`, "widths",
    r.items.map((i) => `${i.probe ? "probe-" : ""}${i.kind}${i.node ? "+node" : ""}:${i.width}/${i.room}`).join(" "));
}
const kinds = {};
for (const {kind} of misses) kinds[kind] = (kinds[kind] || 0) + 1;
console.log(misses.length ? `FAIL ${misses.length} miss(es) ${JSON.stringify(kinds)}; first ones:\n${misses.slice(0, 8).map((m) => m.text).join("\n")}`
  : "PASS: every lane card fills its column and lies flat");
process.exit(misses.length ? 1 : 0);
