"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const ScrollKeep = require("../../src/hage/web/static/scroll-keep.js");

// tag("div.cbody", {key}, ...children): enough of an element for the walk.
function tag(sig, opts = {}, ...children) {
  const [tagName, ...classes] = sig.split(".");
  const el = {tagName: tagName.toUpperCase(), className: classes.join(" "), dataset: opts.key ? {key: opts.key} : {},
    children, scrollTop: 0, scrollLeft: 0};
  return el;
}

function panel() {
  return tag("div", {},
    tag("div.bar"),
    tag("div.cbody", {},
      tag("dl.facts", {}, tag("dt"), tag("dd"), tag("dt"), tag("dd.prose"))));
}
const prose = (p) => p.children[1].children[0].children[3];
const cbody = (p) => p.children[1];

test("a redraw gives each scrolled frame its place back", () => {
  const before = panel();
  prose(before).scrollTop = 163;
  cbody(before).scrollTop = 337;
  const kept = ScrollKeep.take(before);
  const after = panel();
  ScrollKeep.give(after, kept);
  assert.equal(prose(after).scrollTop, 163);
  assert.equal(cbody(after).scrollTop, 337);
});

test("a frame under another key starts at the top", () => {
  const row = (sid) => tag("tbody", {}, tag("tr", {key: sid}, tag("div.cbody")));
  const before = row("s_a");
  before.children[0].children[0].scrollTop = 200;
  const after = row("s_b");
  ScrollKeep.give(after, ScrollKeep.take(before));
  assert.equal(after.children[0].children[0].scrollTop, 0);
});

test("a row added before a frame of another kind does not move its place", () => {
  const list = (...rows) => tag("div", {}, ...rows, tag("div.feed"));
  const before = list(tag("p"));
  before.children[1].scrollTop = 90;
  const after = list(tag("p"), tag("p"));
  ScrollKeep.give(after, ScrollKeep.take(before));
  assert.equal(after.children[2].scrollTop, 90);
});

test("a frame not scrolled is left alone", () => {
  const after = panel();
  prose(after).scrollTop = 40;
  ScrollKeep.give(after, ScrollKeep.take(panel()));
  assert.equal(prose(after).scrollTop, 40);
});
