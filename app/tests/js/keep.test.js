"use strict";
// Run: node --test app/tests/js/keep.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const Keep = require("../../src/hage/web/static/keep.js");

// ---------------------------------------------------------------- a small fake DOM

const doc = {activeElement: null};

class Fake {
  constructor(tag, attrs = {}, {text = "", kids = [], ...props} = {}) {
    this.tagName = tag.toUpperCase();
    this.attrs = {...attrs};
    this.text = text;
    this.childNodes = [];
    this.parentNode = null;
    this.detached = 0;
    this.ownerDocument = doc;
    Object.assign(this, props);
    for (const k of kids) this.insertBefore(k, null);
  }
  insertBefore(kid, ref) {
    if (kid.parentNode) kid.remove();
    kid.parentNode = this;
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at < 0) this.childNodes.push(kid);
    else this.childNodes.splice(at, 0, kid);
  }
  remove() {
    if (!this.parentNode) return;
    this.parentNode.childNodes = this.parentNode.childNodes.filter((k) => k !== this);
    this.parentNode = null;
    this.detached += 1;
  }
  descendants() {
    return this.childNodes.flatMap((k) => [k, ...k.descendants()]);
  }
  get nodeName() { return this.tagName; }
  get attributes() { return Object.entries(this.attrs).map(([name, value]) => ({name, value})); }
  hasAttribute(name) { return name in this.attrs; }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  removeAttribute(name) { delete this.attrs[name]; }
  matches(sel) {
    return sel.split(", ").includes(this.tagName.toLowerCase());
  }
  get classList() {
    const names = String(this.attrs.class || "").split(" ");
    return {contains: (c) => names.includes(c)};
  }
  cloneNode() {
    return new Fake(this.tagName, this.attrs, {text: this.text});
  }
  querySelectorAll(sel) {
    return this.descendants().filter((k) => k.matches(sel));
  }
  isEqualNode(other) {
    if (!other || other.tagName !== this.tagName || other.text !== this.text) return false;
    const keys = Object.keys(this.attrs), theirs = Object.keys(other.attrs);
    if (keys.length !== theirs.length || keys.some((k) => this.attrs[k] !== other.attrs[k])) return false;
    return this.childNodes.length === other.childNodes.length
      && this.childNodes.every((k, i) => k.isEqualNode(other.childNodes[i]));
  }
}

const el = (tag, attrs, opts) => new Fake(tag, attrs, opts);
// `defaultValue` is the value attribute, as in the DOM; `value` is what is typed or set.
const input = (attrs, value = attrs.value ?? "") => new Fake("input", attrs, {value, defaultValue: attrs.value ?? ""});
const focus = (node) => { doc.activeElement = node; };
const blur = () => { doc.activeElement = null; };

// ---------------------------------------------------------------- the rule

test("an equal new element is dropped, and the old one stays in its place", () => {
  const parent = el("div", {}, {kids: [el("p", {class: "a"}, {text: "hi"})]});
  const old = parent.childNodes[0];
  const fresh = el("p", {class: "a"}, {text: "hi"});
  Keep.place(parent, [fresh]);
  assert.deepEqual(parent.childNodes, [old]);
  assert.equal(old.detached, 0);
  assert.equal(fresh.parentNode, null);
});

test("a changed element takes the old one's place, and the old one leaves", () => {
  const parent = el("div", {}, {kids: [el("p", {}, {text: "1 run"}), el("p", {}, {text: "tail"})]});
  const old = parent.childNodes[0], tail = parent.childNodes[1];
  const fresh = el("p", {}, {text: "2 runs"});
  Keep.place(parent, [fresh, el("p", {}, {text: "tail"})]);
  assert.equal(parent.childNodes[0], fresh);
  assert.equal(old.parentNode, null);
  assert.equal(parent.childNodes[1], tail);
  assert.equal(tail.detached, 0);
});

test("a kept element is never taken out and added again when a kid comes before it", () => {
  const parent = el("div", {}, {kids: [el("p", {}, {text: "a"}), el("p", {}, {text: "b"})]});
  const [a, b] = parent.childNodes;
  Keep.place(parent, [el("h2", {}, {text: "new"}), a, b]);
  assert.deepEqual(parent.childNodes.map((k) => k.tagName), ["H2", "P", "P"]);
  assert.equal(a.detached, 0);
  assert.equal(b.detached, 0);
});

test("a kid already in the page is kept as it is, even when its old neighbour goes", () => {
  const mount = el("section", {class: "ext"});
  const parent = el("div", {}, {kids: [el("p", {}, {text: "x"}), mount]});
  Keep.place(parent, [mount, el("p", {}, {text: "x"})]);
  assert.equal(mount.detached, 0);
  assert.deepEqual(parent.childNodes.map((k) => k.tagName), ["SECTION", "P"]);
});

test("a focused input is replaced, not kept, though it looks the same", () => {
  const parent = el("div", {}, {kids: [input({type: "text", value: "dr"})]});
  const old = parent.childNodes[0];
  focus(old);
  const fresh = input({type: "text", value: "dr"});
  Keep.place(parent, [fresh]);
  blur();
  assert.equal(parent.childNodes[0], fresh);
  assert.equal(old.parentNode, null);
});

test("an edited input is replaced: its typed value is not in the comparison", () => {
  const parent = el("div", {}, {kids: [input({type: "text", value: "old"}, "typed")]});
  const old = parent.childNodes[0];
  const fresh = input({type: "text", value: "old"});
  Keep.place(parent, [fresh]);
  assert.equal(parent.childNodes[0], fresh);
  assert.equal(old.parentNode, null);
});

test("a fresh input whose value differs from the old one's is replaced", () => {
  const parent = el("div", {}, {kids: [input({type: "text"})]});
  const old = parent.childNodes[0];
  const fresh = input({type: "text"}, "set by the page");
  Keep.place(parent, [fresh]);
  assert.equal(parent.childNodes[0], fresh);
  assert.equal(old.parentNode, null);
});

test("nested lists and empty kids are placed in order, and gone kids leave", () => {
  const gone = el("p", {}, {text: "gone"});
  const parent = el("div", {}, {kids: [gone, el("i", {}, {text: "keep"})]});
  const keep = parent.childNodes[1];
  Keep.place(parent, [null, [el("b", {}, {text: "first"})], false, [keep]]);
  assert.deepEqual(parent.childNodes.map((k) => k.tagName), ["B", "I"]);
  assert.equal(parent.childNodes[1], keep);
  assert.equal(gone.parentNode, null);
});

test("a range clamped to its min is kept while its value is the fresh kid's", () => {
  const range = (value) => input({type: "range", min: "1.15", value: "1.1"}, value);
  const parent = el("div", {}, {kids: [range("1.15")]});
  const old = parent.childNodes[0];
  Keep.place(parent, [range("1.15")]);
  assert.equal(parent.childNodes[0], old);
  assert.equal(old.detached, 0);
});

test("a textarea whose value the page set is kept while it shows the same value", () => {
  const parent = el("div", {}, {kids: [el("textarea", {class: "tools"}, {value: "a, b"})]});
  const old = parent.childNodes[0];
  Keep.place(parent, [el("textarea", {class: "tools"}, {value: "a, b"})]);
  assert.equal(parent.childNodes[0], old);
  assert.equal(old.detached, 0);
});

// ---------------------------------------------------------------- a container brought up in place

const isBox = (node) => node.matches("div");

test("a morphable container keeps its element and takes the redraw's attributes", () => {
  const parent = el("div", {}, {kids: [el("div", {class: "box", style: "--hue:1"}, {kids: [el("p", {}, {text: "a"})]})]});
  const old = parent.childNodes[0];
  const fresh = el("div", {class: "box", style: "--hue:2"}, {kids: [el("p", {}, {text: "a"})]});
  Keep.place(parent, [Keep.morph(old, fresh, isBox)]);
  assert.equal(parent.childNodes[0], old);
  assert.equal(old.attrs.style, "--hue:2");
  assert.equal(fresh.parentNode, null);
});

test("a morphed container keeps a child equal to the redraw's, and only the changed child is replaced", () => {
  const plate = el("p", {class: "plate"}, {text: "codex"});
  const other = el("p", {class: "other"}, {text: "old"});
  const parent = el("div", {}, {kids: [plate, other]});
  const fresh = el("div", {}, {kids: [el("p", {class: "plate"}, {text: "codex"}), el("p", {class: "other"}, {text: "new"})]});
  const out = Keep.morph(parent, fresh, isBox);
  assert.equal(out, parent);
  assert.equal(parent.childNodes[0], plate, "the equal child is the same element");
  assert.equal(parent.childNodes[1].text, "new");
  assert.equal(other.parentNode, null);
});

test("a morphable container's child that is gone leaves, and a new one comes in order", () => {
  const first = el("p", {}, {text: "first"});
  const gone = el("p", {}, {text: "gone"});
  const parent = el("div", {}, {kids: [first, gone]});
  const fresh = el("div", {}, {kids: [el("p", {}, {text: "first"}), el("i", {}, {text: "added"})]});
  Keep.morph(parent, fresh, isBox);
  assert.deepEqual(parent.childNodes.map((k) => k.tagName), ["P", "I"]);
  assert.equal(parent.childNodes[0], first);
  assert.equal(gone.parentNode, null);
});

test("a container that is not morphable, or a different tag, is the redraw's own element", () => {
  const old = el("p", {}, {text: "old"});
  const fresh = el("p", {}, {text: "new"});
  assert.equal(Keep.morph(old, fresh, isBox), fresh);
  assert.equal(Keep.morph(el("div", {}), fresh, isBox), fresh);
  assert.equal(Keep.morph(null, fresh, isBox), fresh);
});

// ---------------------------------------------------------------- refresh: a list, each kid morphed in place

const bar = (...kids) => el("div", {class: "bar"}, {kids});

test("an equal kid stays, and a box of the same markup keeps its own kids", () => {
  const parent = el("div", {}, {kids: [bar(el("button", {class: "tab"}, {text: "Activity"}))]});
  const old = parent.childNodes[0], tab = old.childNodes[0];
  Keep.refresh(parent, [bar(el("button", {class: "tab"}, {text: "Activity"}))], isBox);
  assert.equal(parent.childNodes[0], old);
  assert.equal(old.childNodes[0], tab);
  assert.equal(tab.detached, 0);
});

test("a changed kid inside a kept box is replaced alone; its neighbours stay", () => {
  const parent = el("div", {}, {kids: [bar(el("span", {}, {text: "1 min ago"}), el("button", {class: "tab"}, {text: "Activity"}))]});
  const old = parent.childNodes[0], [span, tab] = old.childNodes;
  Keep.refresh(parent, [bar(el("span", {}, {text: "2 min ago"}), el("button", {class: "tab"}, {text: "Activity"}))], isBox);
  assert.equal(parent.childNodes[0], old);
  assert.equal(old.childNodes[1], tab);
  assert.equal(tab.detached, 0);
  assert.equal(span.parentNode, null);
});

test("a button is never morphed: a changed one is the redraw's own element", () => {
  const parent = el("div", {}, {kids: [bar(el("button", {class: "tab on"}, {text: "Activity"}))]});
  const old = parent.childNodes[0].childNodes[0];
  const fresh = el("button", {class: "tab"}, {text: "Activity"});
  Keep.refresh(parent, [bar(fresh)], isBox);
  assert.equal(parent.childNodes[0].childNodes[0], fresh);
  assert.equal(old.parentNode, null);
});

test("a mount is placed as it is, and a plain box is never morphed into it", () => {
  const isPlain = (node) => node.matches("div") && !node.classList.contains("xmount");
  const plain = el("div", {class: "slot"}, {kids: [el("p", {}, {text: "old"})]});
  const parent = el("div", {}, {kids: [plain]});
  const mount = el("div", {class: "xmount xmount-section ext-x"}, {kids: [el("p", {}, {text: "ext"})]});
  const inner = mount.childNodes[0];
  Keep.refresh(parent, [mount], isPlain);
  assert.equal(parent.childNodes[0], mount);
  assert.equal(mount.childNodes[0], inner);
  assert.equal(plain.parentNode, null);
});

test("an input inside a kept box is kept only when it is the same, as in place", () => {
  const parent = el("div", {}, {kids: [bar(input({type: "text", value: "dr"}))]});
  const shell = parent.childNodes[0], box = shell.childNodes[0];
  Keep.refresh(parent, [bar(input({type: "text", value: "dr"}))], isBox);
  assert.equal(shell.childNodes[0], box);
  Keep.refresh(parent, [bar(input({type: "text", value: "other"}))], isBox);
  assert.notEqual(shell.childNodes[0], box);
  assert.equal(box.parentNode, null);
});

test("an input inside a kept box is replaced when its .value differs, though its attributes are the same", () => {
  const parent = el("div", {}, {kids: [bar(input({type: "text", value: "dr"}))]});
  const shell = parent.childNodes[0], box = shell.childNodes[0];
  Keep.refresh(parent, [bar(input({type: "text", value: "dr"}, "set by the page"))], isBox);
  assert.notEqual(shell.childNodes[0], box);
  assert.equal(box.parentNode, null);
});

test("a morphed container's focused input is replaced, as in place", () => {
  const field = input({type: "text", value: "dr"});
  const parent = el("div", {}, {kids: [bar(field)]});
  const shell = parent.childNodes[0], box = shell.childNodes[0];
  focus(field);
  Keep.refresh(parent, [bar(input({type: "text", value: "dr"}))], isBox);
  blur();
  assert.notEqual(shell.childNodes[0], box);
  assert.equal(field.parentNode, null);
});

// ---------------------------------------------------------------- a keyed kid is matched to the old child with its key

const byKey = (node) => node.attrs["data-key"];
const row = (key, ...kids) => el("tr", {"data-key": key}, {kids});

test("a keyed kid takes the old child with its key, so a row that moved is kept", () => {
  const a = row("a", el("td", {}, {text: "a"})), b = row("b", el("td", {}, {text: "b"}));
  const parent = el("tbody", {}, {kids: [a, b]});
  Keep.place(parent, [row("b", el("td", {}, {text: "b"})), row("a", el("td", {}, {text: "a"}))], byKey);
  assert.deepEqual(parent.childNodes.map((k) => k.attrs["data-key"]), ["b", "a"]);
  assert.equal(parent.childNodes[0], b);
  assert.equal(parent.childNodes[1], a);
  assert.equal(a.detached, 0);
});

test("a keyed kid that is new is placed, and a keyed old child with no kid leaves", () => {
  const gone = row("gone", el("td", {}, {text: "x"}));
  const parent = el("tbody", {}, {kids: [gone]});
  const fresh = row("new", el("td", {}, {text: "y"}));
  Keep.place(parent, [fresh], byKey);
  assert.deepEqual(parent.childNodes, [fresh]);
  assert.equal(gone.parentNode, null);
});

test("a keyed kid with a focused control in its row is replaced, though the row is the same", () => {
  const select = el("select", {class: "x"}, {text: ""});
  const r = row("a", select);
  const parent = el("tbody", {}, {kids: [r]});
  focus(select);
  Keep.place(parent, [row("a", el("select", {class: "x"}))], byKey);
  blur();
  assert.notEqual(parent.childNodes[0], r);
  assert.equal(r.parentNode, null);
});

test("two kids with one key take the one old child once; the second is placed", () => {
  const a = row("a");
  const parent = el("tbody", {}, {kids: [a]});
  const first = row("a"), second = row("a");
  Keep.place(parent, [first, second], byKey);
  assert.equal(parent.childNodes[0], a);
  assert.equal(parent.childNodes[1], second);
  assert.equal(first.parentNode, null);
});

test("a kid without a key is placed as it is, and an old child without a key is never matched to it", () => {
  const plain = el("p", {}, {text: "x"});
  const parent = el("tbody", {}, {kids: [plain]});
  const fresh = el("p", {}, {text: "x"});
  Keep.place(parent, [fresh], byKey);
  assert.equal(parent.childNodes[0], fresh);
  assert.equal(plain.parentNode, null);
});

// fleet.js runs in the page, not under node: its panel rule is read from the source.
const panelPart = new Function(`return ${require("node:fs").readFileSync(
  require("node:path").join(__dirname, "../../src/hage/web/static/fleet.js"), "utf8")
  .match(/const panelPart = (\(el\) => [\s\S]*?);\n/)[1]}`)();

test("a panel redraw never brings a resize grip up as a part: the grip's drag would take the part's presses", () => {
  const part = (tag, attrs, opts = {}) => el(tag, attrs, {nodeType: 1, ...opts});
  const grip = part("div", {class: "conv-grip conv-grip-n", "data-edge": "n"});
  const ctx = part("div", {id: "ctx"}, {kids: [part("div", {class: "bar"}), part("div", {class: "cbody"}), grip]});
  const slot = part("div", {class: "conv-slot conv-said"}, {kids: [part("button", {class: "act"}, {text: "Model & effort"})]});
  Keep.refresh(ctx, [part("div", {class: "bar"}), part("div", {class: "cbody conv-head"}), slot], panelPart);
  assert.equal(ctx.childNodes[2], slot);
  assert.equal(grip.parentNode, null);
});
