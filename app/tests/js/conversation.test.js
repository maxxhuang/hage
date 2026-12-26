"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const Conversation = require("../../src/hage/web/static/conversation.js");

const alive = {drives: true, liveness: "alive"};

test("the tab shows Toad only for a session hage drives", () => {
  assert.deepEqual(Conversation.says(alive, null, "idle"), {text: "Starting Toad…", busy: true});
  assert.equal(Conversation.says(alive, {starting: true}, "turn").busy, true);
  const failed = Conversation.says(alive, {error: "Toad did not serve within 60 s"}, "idle");
  assert.equal(failed.retry, true);
  assert.match(failed.text, /within 60 s/);
  assert.equal(Conversation.says(alive, {url: "/conversation/k/"}, "idle"), null);
});

// The daemon lists a session as driven when a resume starts; its agent is ready only when
// the row is alive, and a view can attach only then.
test("the panel shows the tab it was put on while that tab is shown; else Activity", () => {
  assert.equal(Conversation.tabToShow(undefined, ["msg.messages"]), "activity");
  assert.equal(Conversation.tabToShow("conversation", []), "conversation");
  assert.equal(Conversation.tabToShow("msg.messages", ["a.notes", "msg.messages"]), "msg.messages");
  assert.equal(Conversation.tabToShow("msg.messages", ["a.notes"]), "activity");
});

test("an open Conversation stays on Conversation when another session is picked", () => {
  assert.equal(Conversation.tabForNext("conversation", undefined), "conversation");
  assert.equal(Conversation.tabForNext("activity", undefined), undefined);
  assert.equal(Conversation.tabForNext("msg.messages", undefined), undefined);
  assert.equal(Conversation.tabForNext(null, undefined), undefined);
  // A tab put on that session before, Activity included, wins.
  assert.equal(Conversation.tabForNext("conversation", "msg.messages"), "msg.messages");
  assert.equal(Conversation.tabForNext("conversation", "activity"), "activity");
});

test("Toad waits until a resumed session is alive", () => {
  const resuming = {drives: true, liveness: "unknown"};
  assert.equal(Conversation.ready(resuming), false);
  assert.equal(Conversation.ready(alive), true);
  assert.equal(Conversation.ready({drives: false, liveness: "alive"}), false);
  assert.deepEqual(Conversation.says(resuming, null, "idle"), {text: "Resuming…", busy: true});
});

test("a session hage can resume gets a Resume button, and no prompt is sent", () => {
  const said = Conversation.says({drives: false}, null, "exited");
  assert.equal(said.resume, true);
  assert.match(said.text, /no prompt is sent/);
  assert.deepEqual(Conversation.says({drives: false}, null, "resuming"), {text: "Resuming…", busy: true});
  const refused = Conversation.says({drives: false}, null, "exited", "running in a terminal: Take over or Fork into hage");
  assert.equal(refused.resume, true);
  assert.match(refused.text, /Resume refused: running in a terminal/);
});

test("a session hage cannot resume says why, with no button", () => {
  for (const mode of ["terminal", "unready", "cannot", "stopping"]) {
    const said = Conversation.says({drives: false}, null, mode);
    assert.equal(said.resume, undefined, mode);
    assert.match(said.text, /does not drive/, mode);
    assert.equal(said.handOver, mode === "terminal" ? true : undefined, mode);
  }
});

test("a session hage cannot resume gives the daemon's reason on the tab", () => {
  const reason = "is not in hage's OpenCode store, so hage cannot resume it";
  const said = Conversation.says({drives: false, notResumableReason: reason}, null, "unready");
  assert.match(said.text, /It is not in hage's OpenCode store, so hage cannot resume it\.$/);
  assert.match(Conversation.says({drives: false}, null, "unready").text, /nothing to resume yet/);
});

test("a session live in a terminal offers its hand-over buttons on the tab, not below it", () => {
  const said = Conversation.says({drives: false}, null, "terminal");
  assert.equal(said.handOver, true);
  // The buttons say what the row offers: the text offers nothing a row may not have.
  assert.doesNotMatch(said.text, /Take it over|fork/i);
  assert.doesNotMatch(said.text, /below/);
});

test("a drag on an edge or a corner changes only its sides, kept inside the limits", () => {
  const from = {w: 980, h: 640}, room = {w: 1600, h: 900};
  const r = (dx, dy, edge) => Conversation.resized(from, dx, dy, edge, room);
  assert.deepEqual(r(100, -50, "se"), {w: 1080, h: 590, x: 0, y: 0});
  assert.deepEqual(r(100, -50, "e"), {w: 1080, h: 640, x: 0, y: 0});
  assert.deepEqual(r(100, -50, "s"), {w: 980, h: 590, x: 0, y: 0});
  // A left or top edge moves with the pointer; the opposite edge stays where it was.
  assert.deepEqual(r(-100, 0, "w"), {w: 1080, h: 640, x: -100, y: 0});
  assert.deepEqual(r(0, -60, "n"), {w: 980, h: 700, x: 0, y: -60});
  assert.deepEqual(r(-100, -60, "nw"), {w: 1080, h: 700, x: -100, y: -60});
  assert.deepEqual(r(100, -60, "ne"), {w: 1080, h: 700, x: 0, y: -60});
  assert.deepEqual(r(-100, 60, "sw"), {w: 1080, h: 700, x: -100, y: 0});
  // At a limit the edge stops, and so does the move.
  assert.deepEqual(r(-2000, 2000, "se"), {w: 400, h: 900, x: 0, y: 0});
  assert.deepEqual(r(2000, 2000, "nw"), {w: 400, h: 200, x: 580, y: 440});
});

test("a height-only drag keeps the saved width when the room is narrower; an e or w drag clamps it", () => {
  const from = {w: 980, h: 640}, room = {w: 934, h: 900};
  const r = (dx, dy, edge) => Conversation.resized(from, dx, dy, edge, room);
  assert.deepEqual(r(0, -50, "n"), {w: 980, h: 690, x: 0, y: -50});
  assert.deepEqual(r(0, 50, "s"), {w: 980, h: 690, x: 0, y: 0});
  assert.deepEqual(r(20, 0, "e"), {w: 934, h: 640, x: 0, y: 0});
  assert.deepEqual(r(-20, 0, "w"), {w: 934, h: 640, x: 0, y: 0});
});

test("a size kept by this browser wins over the setting; a bad one falls back to it", () => {
  const setting = {convWidth: "980", convHeight: "640"};
  assert.deepEqual(Conversation.size(null, setting), {w: 980, h: 640});
  assert.deepEqual(Conversation.size('{"w": 1200, "h": 700}', setting), {w: 1200, h: 700});
  assert.deepEqual(Conversation.size("not json", setting), {w: 980, h: 640});
  assert.deepEqual(Conversation.size('{"w": "x"}', setting), {w: 980, h: 640});
});

test("the frame's address carries the font size", () => {
  assert.equal(Conversation.frameUrl("/conversation/k/", "14"), "/conversation/k/?fontsize=14");
});

test("only a plain Shift+Enter becomes a new line in Toad; every other Enter stays", () => {
  const key = (over) => ({key: "Enter", shiftKey: true, ctrlKey: false, altKey: false, metaKey: false, isComposing: false, ...over});
  assert.equal(Conversation.newLineKey(key({})), true);
  assert.equal(Conversation.newLineKey(key({shiftKey: false})), false);
  assert.equal(Conversation.newLineKey(key({ctrlKey: true})), false);
  assert.equal(Conversation.newLineKey(key({altKey: true})), false);
  assert.equal(Conversation.newLineKey(key({metaKey: true})), false);
  assert.equal(Conversation.newLineKey(key({isComposing: true})), false);
  assert.equal(Conversation.newLineKey(key({key: "a"})), false);
});

test("Auto closes from Toad with Shift+Esc on macOS and Windows, Ctrl+Esc elsewhere", () => {
  assert.equal(Conversation.closeModifier("auto", "macOS"), "shift");
  assert.equal(Conversation.closeModifier("auto", "MacIntel"), "shift");
  assert.equal(Conversation.closeModifier("auto", "Windows"), "shift");
  assert.equal(Conversation.closeModifier("auto", "Win32"), "shift");
  assert.equal(Conversation.closeModifier("auto", "Linux x86_64"), "ctrl");
  assert.equal(Conversation.closeModifier("auto", "Chrome OS"), "ctrl");
  assert.equal(Conversation.closeModifier("auto", undefined), "ctrl");
  assert.equal(Conversation.closeModifier("alt", "macOS"), "alt");
  assert.equal(Conversation.closeModifier("off", "macOS"), null);
});

test("only Esc with the chosen modifier alone closes the panel from Toad; a plain Esc stays Toad's", () => {
  const key = (over) => ({key: "Escape", shiftKey: false, ctrlKey: false, altKey: false, metaKey: false, ...over});
  assert.equal(Conversation.closeKey(key({shiftKey: true}), "shift"), true);
  assert.equal(Conversation.closeKey(key({ctrlKey: true}), "ctrl"), true);
  assert.equal(Conversation.closeKey(key({altKey: true}), "alt"), true);
  assert.equal(Conversation.closeKey(key({}), "shift"), false);
  assert.equal(Conversation.closeKey(key({ctrlKey: true}), "shift"), false);
  assert.equal(Conversation.closeKey(key({shiftKey: true, ctrlKey: true}), "shift"), false);
  assert.equal(Conversation.closeKey(key({shiftKey: true, metaKey: true}), "shift"), false);
  assert.equal(Conversation.closeKey(key({shiftKey: true, key: "Enter"}), "shift"), false);
  assert.equal(Conversation.closeKey(key({shiftKey: true}), null), false);
});

test("the bridge's reply names the frames a tab must end, by view, never the one on show", () => {
  const frames = [{sid: "a", view: "va"}, {sid: "b", view: "vb"}];
  assert.deepEqual(Conversation.dropped([{view: "va", reason: "evicted-count"}], frames, "b"), [["a", "evicted-count"]]);
  assert.deepEqual(Conversation.dropped([{view: "vb", reason: "evicted-pressure"}], frames, "b"), []);
  assert.deepEqual(Conversation.dropped([{view: "gone", reason: "evicted-expiry"}], frames, null), []);
  assert.deepEqual(Conversation.dropped(undefined, frames, null), []);
});

test("a Conversation view's key is the one in its address", () => {
  assert.equal(Conversation.viewKey("/conversation/abc_-9/"), "abc_-9");
  assert.equal(Conversation.viewKey(null), null);
});

test("the views a browser tab reports are the ones with a Toad, by key, with the view on show", () => {
  const frames = [{sid: "a", view: "va", host: {}}, {sid: "b", view: "vb", starting: true}, {sid: "c", view: "vc", host: {}}];
  assert.deepEqual(Conversation.report("tab-1", frames, "va"),
    {tab: "tab-1", shown: "va", views: [{sid: "a", view: "va"}, {sid: "c", view: "vc"}]});
});

test("a tab's report names its Toad screen in cells, so that a refill starts at that size (#744)", () => {
  const frames = [{sid: "a", view: "va", host: {}}];
  assert.deepEqual(Conversation.report("tab-1", frames, "va", {width: 120, height: 40}),
    {tab: "tab-1", shown: "va", views: [{sid: "a", view: "va"}], size: {width: 120, height: 40}});
  assert.deepEqual(Conversation.screen({w: 900, h: 600}, {w: 7, h: 15}), {width: 128, height: 40});
  assert.deepEqual(Conversation.screen({w: 10, h: 10000}, {w: 7, h: 15}), {width: 20, height: 200});
});

test("Toad gets the keyboard when a conversation comes into view, not on every redraw", () => {
  assert.equal(Conversation.takesFocus(null, "s_1"), true);
  assert.equal(Conversation.takesFocus("s_2", "s_1"), true);
  assert.equal(Conversation.takesFocus("s_1", "s_1"), false);
  assert.equal(Conversation.takesFocus("s_1", null), false);
});

test("a go that keeps the keyboard on the page stops Toad taking it when that conversation comes into view", () => {
  assert.equal(Conversation.takesFocus(null, "s_1", "s_1"), false);
  assert.equal(Conversation.takesFocus(null, "s_1", "s_2"), true);
});

test("a kept size wider than the room starts the drag at the width on show, so the edge moves at once", () => {
  const r = Conversation.resized({w: 1500, h: 640}, -20, 0, "w", {w: 844, h: 740});
  assert.deepEqual(r, {w: 844, h: 640, x: 0, y: 0});
  assert.equal(Conversation.resized({w: 1500, h: 640}, 50, 0, "w", {w: 844, h: 740}).w, 794);
});

// Toad lays its whole screen out again at each new size: a frame resized on each spring step flickers.
test("the frame keeps its size while the panel springs in, and scales with it", () => {
  const springing = Conversation.hostBox({left: 10, top: 20, width: 900, height: 576}, 1000, 640, "0.5");
  assert.deepEqual(springing, {left: "10px", top: "20px", width: "1000px", height: "640px",
    transform: "scale(0.9)", opacity: "0.5"});
  const still = Conversation.hostBox({left: 10, top: 20, width: 1000.2, height: 640}, 1000, 640, "1");
  assert.equal(still.transform, "");
  assert.equal(still.opacity, "");
  assert.equal(still.width, "1000px");
});

test("a shown Toad offers the other history, and a Toad not shown offers none", () => {
  assert.equal(Conversation.history(null), null);
  assert.equal(Conversation.history({starting: true}), null);
  assert.equal(Conversation.history({error: "no Toad"}), null);
  const cut = Conversation.history({url: "/conversation/k/"});
  assert.equal(cut.label, "Full history");
  assert.equal(cut.fullHistory, true);
  const full = Conversation.history({url: "/conversation/k/", fullHistory: true});
  assert.equal(full.label, "From latest compaction");
  assert.equal(full.fullHistory, false);
});

test("the Conversation tab keeps only the end sections of hage extensions under the header and the asks", () => {
  const node = (cls, at) => ({cls, dataset: {at}, classList: {contains: (c) => cls.split(" ").includes(c)}});
  // Sections at `activity` are in the facts list, which the tab drops; those at `actions` belong to the Activity tab.
  const facts = node("facts"), first = node("xsection", "end"), second = node("xsection", "end");
  const action = node("xsection", "actions"), activity = node("xsection-dt");
  const status = node("ch"), asks = node("asks");
  assert.deepEqual(Conversation.head(status, asks, {children: [action, first, facts, activity, second]}), [status, asks, first, second]);
  assert.deepEqual(Conversation.head(status, asks, {children: [facts, action]}), [status, asks]);
});

test("a section with toggle is hidden on the Conversation tab until opened", () => {
  const sec = (key, toggle) => ({classList: {contains: (c) => c === "xsection"}, dataset: {at: "end", ext: "a", key, ...(toggle ? {toggle: "1"} : {})}, hidden: false});
  const list = sec("list", true), plain = sec("plain", false), status = {}, asks = {};
  const run = (opened) => { Conversation.head(status, asks, {children: [list, plain]}, new Set(opened)); return [list.hidden, plain.hidden]; };
  assert.deepEqual(run([]), [true, false]);
  assert.deepEqual(run(["a.list"]), [false, false]);
  assert.deepEqual(Conversation.head(status, asks, {children: [list, plain]}), [status, asks, list, plain]);
});

test("a toggle button says Show or Hide, with the count, and is disabled only when closed at 0", () => {
  const list = [{id: "a.list", label: "artifacts", count: 2}, {id: "a.none", label: "notes", count: 0}];
  assert.deepEqual(Conversation.toggles(list, new Set()), [
    {id: "a.list", text: "Show artifacts", count: 2, disabled: false}, {id: "a.none", text: "Show notes", count: 0, disabled: true}]);
  assert.equal(Conversation.toggles(list, new Set(["a.list"]))[0].text, "Hide artifacts");
  assert.deepEqual(Conversation.toggles(list, new Set(["a.none"]))[1], {id: "a.none", text: "Hide notes", count: 0, disabled: false});
});

test("a view that ends starts again, unless it ended right after it loaded", () => {
  assert.equal(Conversation.afterEnd(0, 60e3), null);
  assert.match(Conversation.afterEnd(0, 2e3).error, /right after it started/);
});

// #560: one lifecycle for a Toad view, which later preview, retention and replay tickets read.
test("a view is loading until Toad says it takes input, parked while another shows, failed or disposed", () => {
  const shown = "a";
  assert.equal(Conversation.viewState(undefined, shown), "disposed");
  assert.equal(Conversation.viewState({sid: "a", phase: "disposed"}, shown), "disposed");
  assert.equal(Conversation.viewState({sid: "a", starting: true}, shown), "loading");
  assert.equal(Conversation.viewState({sid: "a", url: "/c/k/"}, shown), "loading");
  assert.equal(Conversation.viewState({sid: "a", url: "/c/k/", phase: "ready"}, shown), "ready");
  assert.equal(Conversation.viewState({sid: "b", url: "/c/k/", phase: "ready", host: {}}, shown), "parked");
  assert.equal(Conversation.viewState({sid: "b", url: "/c/k/", phase: "loading", host: {}}, shown), "parked");
  assert.equal(Conversation.viewState({sid: "a", error: "no Toad"}, shown), "failed");
  assert.equal(Conversation.viewState({sid: "a", url: "/c/k/", phase: "failed", host: {}}, shown), "failed");
});

test("only a loading view moves: to ready or failed as its page says; a failed view waits for Try again", () => {
  assert.equal(Conversation.advance("loading", "connecting"), "loading");
  assert.equal(Conversation.advance("loading", "loading"), "loading");
  assert.equal(Conversation.advance("loading", "ready"), "ready");
  assert.equal(Conversation.advance("loading", "failed"), "failed");
  assert.equal(Conversation.advance("loading", "closed"), "loading");
  assert.equal(Conversation.advance("failed", "ready"), "failed");
  assert.equal(Conversation.advance("ready", "loading"), "ready");
  assert.equal(Conversation.advance("ready", "failed"), "ready");
  assert.equal(Conversation.advance("disposed", "ready"), "disposed");
});

test("a view's state decides its status line, its cover and its recent text", () => {
  const failed = {sid: "a", url: "/c/k/", phase: "failed", reason: "late", host: {}};
  assert.equal(Conversation.viewState(failed, "a"), "failed");
  assert.equal(Conversation.covered(failed), false);
  assert.equal(Conversation.wantsRecent(failed, null), false);
  assert.equal(Conversation.loading({sid: "a", url: "/c/k/", phase: "disposed"}), null);
  assert.equal(Conversation.covered({sid: "a", url: "/c/k/", phase: "disposed"}), false);
  assert.equal(Conversation.covered({sid: "a", url: "/c/k/", phase: "loading"}), true);
});

test("each new selection gets a new generation, so a late reply for an earlier one is ignored", () => {
  const first = Conversation.select({sid: null, gen: 0}, "a");
  assert.deepEqual(first, {sid: "a", gen: 1});
  assert.equal(Conversation.select(first, "a"), first);
  const second = Conversation.select(first, "b"), back = Conversation.select(second, "a");
  assert.deepEqual(back, {sid: "a", gen: 3});
  assert.equal(Conversation.current(back, first), false);
  assert.equal(Conversation.current(back, {sid: "a", gen: 3}), true);
  assert.equal(Conversation.current(back, null), false);
});

test("a loading view says so and names a held draft; a failed one offers Try again; a ready one says nothing", () => {
  assert.equal(Conversation.loading({url: "/c/k/", phase: "ready"}), null);
  const plain = Conversation.loading({url: "/c/k/", phase: "loading"});
  assert.equal(plain.busy, true);
  assert.match(plain.text, /Loading Toad; typed text waits/);
  const held = Conversation.loading({url: "/c/k/", phase: "loading", draft: "two\nlines"});
  assert.match(held.text, /9 characters held/);
  assert.match(held.text, /not sent/);
  const failed = Conversation.loading({url: "/c/k/", phase: "failed", reason: "refused", draft: "x"});
  assert.equal(failed.retry, true);
  assert.match(failed.text, /refused/);
  assert.match(failed.text, /1 character held/);
  assert.equal(Conversation.loading({starting: true}), null);
});

// #562: recent text while a Toad view loads.
const sel = {sid: "a", gen: 4};
const loadingA = {sid: "a", url: "/c/k/", phase: "loading"};
const shownRecent = (frame, recent) => ({frame, sid: "a", token: sel, phase: "shown", recent});

test("a loading view asks for recent text once; a ready, failed or new frame decides again", () => {
  assert.equal(Conversation.wantsRecent(loadingA, null), true);
  assert.equal(Conversation.wantsRecent({sid: "a", starting: true}, null), true);
  assert.equal(Conversation.wantsRecent(loadingA, {frame: loadingA}), false);
  assert.equal(Conversation.wantsRecent({...loadingA}, {frame: loadingA}), true);
  assert.equal(Conversation.wantsRecent({...loadingA, phase: "ready"}, null), false);
  assert.equal(Conversation.wantsRecent({...loadingA, phase: "failed"}, null), false);
  assert.equal(Conversation.wantsRecent({sid: "a", error: "no Toad"}, null), false);
  assert.equal(Conversation.wantsRecent(null, null), false);
});

test("recent text shows only for its own session, selection and loading frame", () => {
  const p = shownRecent(loadingA, {text: "hi", cut: false, prompt: null, working: false});
  assert.equal(Conversation.recentView(p, loadingA, sel).text, "hi");
  assert.equal(Conversation.recentView(p, loadingA, {sid: "a", gen: 5}), null);
  assert.equal(Conversation.recentView(p, loadingA, {sid: "b", gen: 4}), null);
  assert.equal(Conversation.recentView({...p, sid: "b"}, {...loadingA, sid: "b"}, {sid: "b", gen: 4}), null);
  assert.equal(Conversation.recentView(p, {...loadingA, phase: "ready"}, sel), null);
  assert.equal(Conversation.recentView({...p, phase: "reading"}, loadingA, sel), null);
  assert.equal(Conversation.recentView(null, loadingA, sel), null);
});

test("recent text says it is not the whole conversation, and what it leaves out", () => {
  const v = Conversation.recentView(shownRecent(loadingA, {text: "tail", cut: true, prompt: "fix it", working: true}), loadingA, sel);
  assert.match(v.note, /not the whole conversation/);
  assert.equal(v.prompt, "fix it");
  assert.equal(v.text, "tail");
  assert.match(v.note, /earlier/);
  assert.match(v.note, /still working/);
  const plain = Conversation.recentView(shownRecent(loadingA, {text: "t", cut: false, prompt: null, working: false}), loadingA, sel);
  assert.doesNotMatch(plain.note, /earlier|still working/);
});

test("the status line carries the recent note, after the loading text or the slot's own words", () => {
  const recent = {note: "Recent text, read only."};
  assert.equal(Conversation.loading({url: "/c/k/", phase: "loading", draft: "ab"}, recent).text,
    "Loading Toad; typed text waits for it. 2 characters held, not sent. Recent text, read only.");
  assert.deepEqual(Conversation.loading({starting: true}, recent, {text: "Starting Toad…", busy: true}),
    {text: "Starting Toad… Recent text, read only.", busy: true});
  assert.equal(Conversation.loading({url: "/c/k/", phase: "failed", reason: "refused"}, null).retry, true);
});

// The tree of what toadMarkdown builds: [tag, props, ...kids], a kid a string or a tree.
const node = (tag, props, ...kids) => ({tag, props, kids});
function tree({tag, props, kids}) {
  const flat = [];
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    if (typeof kid === "string" && typeof flat.at(-1) === "string") flat[flat.length - 1] += kid;
    else flat.push(typeof kid === "string" ? kid : tree(kid));
  }
  return [tag, props, ...flat];
}
const toad = (text, fences) => Conversation.toadMarkdown(text, node, fences).map(tree);

test("a reply shows as Toad's Markdown: paragraph lines join, each block in its own element", () => {
  const reply = [
    "## Summary", "The **build** passed and", "`just check` is *green*.", "",
    "- one", "  wraps on", "  - nested", "- two", "",
    "9. nine", "10. ten", "",
    "> quoted", "> on two lines", "",
    "```js", "const a = 1;", "  indented", "```", "",
    "---", "A [link](https://example.com) and ~~gone~~.",
  ].join("\n");
  assert.deepEqual(toad(reply), [
    ["h2", {}, "Summary"],
    ["p", {}, "The ", ["strong", {}, "build"], " passed and ", ["code", {}, "just check"], " is ", ["em", {}, "green"], "."],
    ["ul", {}, ["li", {}, ["div", {}, "one wraps on", ["ul", {}, ["li", {}, ["div", {}, "nested"]]]]], ["li", {}, ["div", {}, "two"]]],
    // Toad right-aligns "N. " one cell wider than the widest: "  9. ", " 10. ".
    ["ol", {style: "counter-reset:toad-item 8;--mark:5"}, ["li", {}, ["div", {}, "nine"]], ["li", {}, ["div", {}, "ten"]]],
    ["blockquote", {}, ["p", {}, "quoted on two lines"]],
    ["pre", {}, ["code", {}, "const a = 1;\n  indented"]],
    ["hr", {}],
    ["p", {}, "A ", ["span", {class: "toad-link"}, "link"], " and ", ["del", {}, "gone"], "."],
  ]);
  assert.equal(Conversation.recentView(shownRecent(loadingA, {text: "a\nb", cut: false, prompt: null, working: false}), loadingA, sel).text, "a\nb");
});

test("no HTML in a reply runs: it shows as text, and no link, image or handler is built", () => {
  const reply = '<img src=x onerror="alert(1)"> <script>alert(2)</script>\n\n[a](javascript:alert(3)) [b](https://e.com) ![c](/x.png)';
  const tags = new Set(), props = new Set(), text = [];
  const walk = (n) => {
    if (typeof n === "string") return void text.push(n);
    tags.add(n[0]);
    Object.keys(n[1]).forEach((k) => props.add(k));
    n.slice(2).forEach(walk);
  };
  toad(reply).forEach(walk);
  assert.deepEqual([...tags].sort(), ["p", "span"]);
  assert.deepEqual([...props], ["class"]);
  assert.equal(text.join(""), '<img src=x onerror="alert(1)"> <script>alert(2)</script>a b c');
});

// A token's colour (and background, for the classes that have one) from the Toad theme.
const tok = (cls, styles) => ({...(styles ? {class: styles} : {}), style: `color:var(--toad-tok-${cls});background:var(--toad-tok-${cls}-bg,none)`});

test("a fence takes the token classes hage read for it, as Toad colours its language", () => {
  const fences = [{code: "def f():\n    return 1", spans: [[0, 3, "k", ""], [4, 5, "nf", "u"], [13, 19, "k", ""], [20, 21, "m", "bi"]]}];
  assert.deepEqual(toad("```python\ndef f():\n    return 1\n\n```", fences), [
    ["pre", {}, ["code", {}, ["span", tok("k"), "def"], " ", ["span", tok("nf", "tok-u"), "f"], "():\n    ",
      ["span", tok("k"), "return"], " ", ["span", tok("m", "tok-b tok-i"), "1"]]],
  ]);
  // Inline code with the same text is not a fence.
  assert.deepEqual(toad("`def f():`", [{code: "def f():", spans: [[0, 3, "k", ""]]}]), [["p", {}, ["code", {}, "def f():"]]]);
});

test("a fence with no token classes, or with classes that do not fit its text, is plain", () => {
  const plain = [["pre", {}, ["code", {}, "x = 1"]]];
  assert.deepEqual(toad("```\nx = 1\n```"), plain);
  assert.deepEqual(toad("```\nx = 1\n```", [{code: "y = 2", spans: [[0, 1, "n", ""]]}]), plain);
  for (const bad of [[0, 9, "n", ""], [2, 1, "n", ""], [0, 1, "n;x", ""], [0, 1, "n", "z"], ["0", 1, "n", ""]]) {
    assert.deepEqual(toad("```\nx = 1\n```", [{code: "x = 1", spans: [bad]}]), plain, JSON.stringify(bad));
  }
  assert.deepEqual(toad("```\nx = 1\n```", [{code: "x = 1", spans: [[0, 3, "n", ""], [2, 3, "o", ""]]}]), plain);
});

test("an H1 is centred on whole cells: it carries its width in cells", () => {
  assert.deepEqual(toad("# Hello **you** `x`"), [["h1", {style: "--cells:11"}, "Hello ", ["strong", {}, "you"], " ", ["code", {}, "x"]]]);
});

test("the recent text's cell is xterm.js's: advance floored and height raised to device pixels", () => {
  assert.deepEqual(Conversation.cell(9.6, 21, 1), {w: 9, h: 21});
  assert.deepEqual(Conversation.cell(9.6, 21, 2), {w: 9.5, h: 21});
  assert.deepEqual(Conversation.cell(9.6, 21.1, 1), {w: 9, h: 22});
});

test("the Toad theme's colours become the recent text's --toad-* variables; nothing else does", () => {
  assert.deepEqual(Conversation.toadVars({bg: "#2e3440", "prompt-bg": "#3a4453"}),
    [["--toad-bg", "#2e3440"], ["--toad-prompt-bg", "#3a4453"]]);
  assert.deepEqual(Conversation.toadVars({bg: "red;x:1", "a b": "#000000", fg: "#abc"}), []);
  assert.deepEqual(Conversation.toadVars(undefined), []);
});

test("no assistant text and a failed read say so, and Toad still starts", () => {
  const none = Conversation.recentView({frame: loadingA, sid: "a", token: sel, phase: "none"}, loadingA, sel);
  assert.equal(none.text, null);
  assert.match(none.note, /no assistant text/i);
  const failed = Conversation.recentView({frame: loadingA, sid: "a", token: sel, phase: "failed", message: "HTTP 502"}, loadingA, sel);
  assert.equal(failed.text, null);
  assert.match(failed.note, /HTTP 502/);
  assert.match(failed.note, /Toad still starts/);
});

test("the frame stays covered while its view loads, and shows once ready or failed", () => {
  assert.equal(Conversation.covered(loadingA), true);
  assert.equal(Conversation.covered({...loadingA, phase: "ready"}), false);
  assert.equal(Conversation.covered({...loadingA, phase: "failed"}), false);
  assert.equal(Conversation.covered({sid: "a", starting: true}), false);
});

test("a traced frame's URL names its open; an untraced one does not (#742)", () => {
  assert.equal(Conversation.frameUrl("/conversation/k/", "14", "0123456789ab"), "/conversation/k/?fontsize=14&hageOpen=0123456789ab");
  assert.equal(Conversation.frameUrl("/conversation/k/", "14", null), "/conversation/k/?fontsize=14");
});

test("an open says why its view was cold", () => {
  assert.equal(Conversation.coldReason(null, undefined, false, "navigate"), "new-tab");
  assert.equal(Conversation.coldReason(null, undefined, false, "reload"), "reload");
  assert.equal(Conversation.coldReason(null, "evicted-pressure", false, "navigate"), "evicted-pressure");
  assert.equal(Conversation.coldReason(null, "ended", false, "reload"), "ended");
  assert.equal(Conversation.coldReason({phase: "failed"}, undefined, false, "navigate"), "failed");
  assert.equal(Conversation.coldReason({error: "no Toad"}, undefined, false, "navigate"), "failed");
  assert.equal(Conversation.coldReason({phase: "ready", fullHistory: false}, undefined, true, "navigate"), "full-history");
});

// The page scripts as the browser loads them, in a vm. The open's wait timer is kept for the test to fire.
const STATIC = path.join(__dirname, "../../src/hage/web/static");
const stub = () => new Proxy(function () {}, {
  get: (t, k) => (k === Symbol.toPrimitive ? () => "" : k === "then" ? undefined : k in t ? t[k] : (t[k] = stub())),
  apply: () => stub(), construct: () => stub(), set: (t, k, v) => ((t[k] = v), true)});
const noop = () => {};
const element = (extra = {}) => ({style: {setProperty: noop}, dataset: {}, classList: {add: noop, remove: noop, toggle: noop, contains: () => false},
  append: noop, prepend: noop, remove: noop, appendChild: noop, insertBefore: noop, setAttribute: noop, removeAttribute: noop,
  addEventListener: noop, removeEventListener: noop, querySelector: () => null, querySelectorAll: () => [], children: [], childNodes: [],
  getBoundingClientRect: () => ({left: 0, top: 0, width: 100, height: 100}), offsetWidth: 100, offsetHeight: 100, offsetLeft: 0, offsetTop: 0,
  focus: noop, blur: noop, value: "", textContent: "", ...extra});

// A cold open of one driven session, whose Toad answers with `reply`. The panel draws alone: the
// extension halves that `render` needs are not loaded here.
function openPage(reply) {
  const posts = [], timers = [], loads = [];
  let iframe = null;
  const fetch = async (url, init) => {
    posts.push({url, body: init?.body ? JSON.parse(init.body) : null});
    return {ok: true, status: 200, json: async () => ({result: url === "/api/conversation" ? reply : {}})};
  };
  class FontFace { load() { return Promise.resolve(this); } }
  const hole = element(), panel = element({hidden: false, dataset: {key: "s_live0001"}, querySelector: () => hole});
  const ctx = {document: stub(), AbortController, FontFace, devicePixelRatio: 1, console, URLSearchParams, URL, innerWidth: 1200, innerHeight: 800,
    scrollX: 0, scrollY: 0, performance: {getEntriesByType: () => [{type: "navigate"}], timeOrigin: 0, now: () => 0},
    setTimeout: (fn, ms) => (timers.push({fn, ms}), timers.length), setInterval: () => 0, clearTimeout: noop, clearInterval: noop,
    requestAnimationFrame: () => 0, fetch, localStorage: {getItem: () => null, setItem: noop, removeItem: noop},
    location: stub(), navigator: stub(), matchMedia: () => stub(), getComputedStyle: () => stub(), addEventListener: noop,
    EventSource: stub(), ResizeObserver: stub(), MutationObserver: stub(), IntersectionObserver: stub()};
  ctx.window = ctx.self = ctx;
  vm.createContext(ctx);
  for (const [, src] of fs.readFileSync(path.join(STATIC, "fleet.html"), "utf8").matchAll(/<script src="\/static\/([^"]+)"/g)) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, src), "utf8"), ctx, {filename: src});
  }
  const doc = new Proxy({querySelector: () => panel, getElementById: () => panel, body: element(), documentElement: element(),
    createElement: (tag) => {
      const el = element({tagName: tag, addEventListener: (type, fn) => type === "load" && loads.push(fn)});
      if (tag === "iframe") iframe = el;
      return el;
    }, createTextNode: (text) => element({textContent: text}), addEventListener: noop},
  {get: (t, k) => (k in t ? t[k] : stub())});
  ctx.document = doc;
  const run = (code) => vm.runInContext(code, ctx);
  const settle = async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); };
  run("halvesReady = true; render = () => {};");
  const sessions = [{sessionId: "s_live0001", agent: "codex", cwd: "/w", runsIn: "hage", drives: true, liveness: "alive", config: {}, heldConfig: {}}];
  run(`fleet = {list: ${JSON.stringify({sessions, tasks: [], herdr: true})}, asks: {asks: []}}`);
  run(`pick("s_live0001", {}); showTab("s_live0001", "conversation"); openPicked(false);`);
  return {
    timers, settle,
    traces: () => posts.filter((p) => p.url === "/api/conversation/trace").map((p) => p.body),
    drawPanel: () => run("placeCtx();"),
    // The Toad page loads and the view takes input, as a late view does: its load listener runs.
    takeInput: (hageView) => {
      iframe.contentWindow = {hageView, addEventListener: noop, removeEventListener: noop};
      for (const fn of loads) fn();
    },
  };
}

test("a cold open that never takes input sends one failed trace record when its wait ends", async () => {
  const page = openPage({url: "/conversation/k/", trace: {openId: "0123456789ab", boot: "b1"}});
  await page.settle();
  page.drawPanel();
  await page.settle();
  const waits = page.timers.filter((t) => t.ms === 90e3);
  assert.equal(waits.length, 1);
  waits[0].fn();
  await page.settle();
  assert.deepEqual(page.traces().map(({openId, outcome, reason}) => ({openId, outcome, reason})),
    [{openId: "0123456789ab", outcome: "failed", reason: "new-tab"}]);
});

test("a view that takes input after its wait failed sends a ready record too, once (#1186)", async () => {
  const page = openPage({url: "/conversation/k/", trace: {openId: "0123456789ab", boot: "b1"}});
  await page.settle();
  page.drawPanel();
  await page.settle();
  page.timers.filter((t) => t.ms === 90e3)[0].fn();
  await page.settle();
  const listeners = [];
  const hageView = {phase: "ready", draft: "", reason: "", trace: {marks: {firstKey: 97.5}}, seed() {}, on: (fn) => listeners.push(fn)};
  page.takeInput(hageView);
  await page.settle();
  for (const changed of listeners) changed();
  await page.settle();
  assert.deepEqual(page.traces().map(({openId, outcome, reason}) => ({openId, outcome, reason})),
    [{openId: "0123456789ab", outcome: "failed", reason: "new-tab"},
      {openId: "0123456789ab", outcome: "ready", reason: "new-tab"}]);
});
