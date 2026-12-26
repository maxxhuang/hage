"use strict";
// A small DOM for the web tests: the node properties and methods that the page scripts and keep.js use.
// `doc.activeElement` is the focused node, read through each node's `ownerDocument`.

const doc = {activeElement: null};

class FakeNode {
  constructor(tag, attrs = {}, {text = "", kids = [], ...props} = {}) {
    this.tagName = tag.toUpperCase();
    this.attrs = {...attrs};
    this.dataset = {};
    this.style = {};
    this.text = text;
    this.childNodes = [];
    this.parentNode = null;
    this.detached = 0;
    this.ownerDocument = doc;
    Object.assign(this, props);
    for (const k of kids) this.insertBefore(k, null);
  }
  get tag() { return this.tagName.toLowerCase(); }
  get nodeName() { return this.tagName; }
  get kids() { return this.childNodes; }
  get parent() { return this.parentNode; }
  get textContent() { return this.text; }
  set textContent(value) { this.text = value; }
  get attributes() { return Object.entries(this.attrs).map(([name, value]) => ({name, value})); }
  get classList() {
    const names = String(this.attrs.class || "").split(" ");
    return {contains: (c) => names.includes(c)};
  }
  insertBefore(kid, ref) {
    if (kid.parentNode) kid.remove();
    kid.parentNode = this;
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at < 0) this.childNodes.push(kid);
    else this.childNodes.splice(at, 0, kid);
  }
  append(...nodes) { for (const n of nodes) this.insertBefore(n, null); }
  replaceChildren(...nodes) {
    for (const k of this.childNodes) k.parentNode = null;
    this.childNodes = [];
    this.append(...nodes);
  }
  remove() {
    if (!this.parentNode) return;
    this.parentNode.childNodes = this.parentNode.childNodes.filter((k) => k !== this);
    this.parentNode = null;
    this.detached += 1;
  }
  replaceWith(node) {
    this.parentNode.insertBefore(node, this);
    this.remove();
  }
  after(node) {
    const parent = this.parentNode;
    node.remove();
    parent.insertBefore(node, parent.childNodes[parent.childNodes.indexOf(this) + 1] ?? null);
  }
  addEventListener() {}
  hasAttribute(name) { return name in this.attrs; }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
    if (name.startsWith("data-")) this.dataset[name.slice(5)] = String(value);
  }
  removeAttribute(name) { delete this.attrs[name]; }
  matches(sel) {
    if (sel.startsWith(".")) return this.classList.contains(sel.slice(1));
    if (sel.startsWith("[")) return this.hasAttribute(sel.slice(1, -1));
    return sel.split(", ").includes(this.tag);
  }
  descendants() { return this.childNodes.flatMap((k) => [k, ...k.descendants()]); }
  querySelectorAll(sel) { return this.descendants().filter((k) => k.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
  cloneNode() { return new FakeNode(this.tagName, this.attrs, {text: this.text}); }
  isEqualNode(other) {
    if (!other || other.tagName !== this.tagName || other.text !== this.text) return false;
    const keys = Object.keys(this.attrs), theirs = Object.keys(other.attrs);
    if (keys.length !== theirs.length || keys.some((k) => this.attrs[k] !== other.attrs[k])) return false;
    return this.childNodes.length === other.childNodes.length
      && this.childNodes.every((k, i) => k.isEqualNode(other.childNodes[i]));
  }
}

module.exports = {FakeNode, doc};
