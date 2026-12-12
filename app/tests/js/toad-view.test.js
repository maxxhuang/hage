"use strict";
// The script hage web puts in a Toad page: it holds typed input until Toad takes it (#560).
const test = require("node:test");
const assert = require("node:assert/strict");
const ToadView = require("../../src/hage/web/static/toad-view.js");

const open = (url) => JSON.stringify(["open_url", {url, new_tab: false}]);

test("Toad's open_url to a #hage: fragment is a signal; any other message is not", () => {
  assert.deepEqual(ToadView.signal(open("#hage:ready")), {ready: true});
  assert.deepEqual(ToadView.signal(open("#hage:failed?reason=refused%20by%20test")), {failed: "refused by test"});
  assert.equal(ToadView.signal(open("hage:ready")), null);
  assert.equal(ToadView.signal(open("https://example.com/")), null);
  assert.equal(ToadView.signal(JSON.stringify(["pong", "1"])), null);
  assert.equal(ToadView.signal("not json"), null);
  assert.equal(ToadView.signal(new ArrayBuffer(4)), null);
});

const key = (k, mods = {}) => ({key: k, shiftKey: false, ctrlKey: false, altKey: false, metaKey: false, isComposing: false, ...mods});

test("a key on no text field before Toad is ready edits the held draft; Enter never sends it", () => {
  let draft = "";
  for (const k of [..."héllo", "Backspace", "Backspace"]) draft = ToadView.keyed(draft, key(k), false);
  assert.equal(draft, "hél");
  assert.equal(ToadView.keyed(draft, key("Enter"), false), "hél");
  assert.equal(ToadView.keyed(draft, key("Enter", {shiftKey: true}), false), "hél\n");
  assert.equal(ToadView.keyed(draft, key("j", {ctrlKey: true}), false), "hél\n");
  assert.equal(ToadView.keyed(draft, key("ArrowLeft"), false), "hél");
  assert.equal(ToadView.keyed(draft, key("v", {metaKey: true}), false), "hél");
  assert.equal(ToadView.keyed(draft, key("c", {ctrlKey: true}), false), "hél");
  assert.equal(ToadView.keyed("a😀", key("Backspace"), false), "a");
  assert.equal(ToadView.keyed("a", key("b", {isComposing: true}), false), "a");
});

test("in a text field the text comes from its input events, not from the keys", () => {
  assert.equal(ToadView.keyed("a", key("b"), true), "a");
  assert.equal(ToadView.keyed("ab", key("Backspace"), true), "a");
  assert.equal(ToadView.inserted("a", {inputType: "insertText", data: "bc"}), "abc");
  assert.equal(ToadView.inserted("a", {inputType: "insertCompositionText", data: "x"}), "a");
  assert.equal(ToadView.inserted("a", {inputType: "deleteContentBackward", data: null}), "a");
});

test("a held draft goes into Toad's prompt as keys with no Enter, so no line of it is sent", () => {
  assert.equal(ToadView.asKeys("one\ntwo"), "one\ntwo");
  assert.equal(ToadView.asKeys("one\r\ntwo\rthree"), "one\ntwo\nthree");
  assert.equal(ToadView.asKeys("a\tb"), "a    b");
});

test("a traced view's socket carries its open id, so hage web can hand it to Toad (#742)", () => {
  assert.equal(ToadView.openOf("?fontsize=14&hageOpen=0123456789ab"), "0123456789ab");
  assert.equal(ToadView.openOf("?fontsize=14"), null);
  assert.equal(ToadView.openOf("?hageOpen=../../x"), null);
  assert.equal(ToadView.traceUrl("ws://h/conversation/k/ws?width=80&height=24", "0123456789ab"),
    "ws://h/conversation/k/ws?width=80&height=24&hageOpen=0123456789ab");
  assert.equal(ToadView.traceUrl("ws://h/ws", "0123456789ab"), "ws://h/ws?hageOpen=0123456789ab");
  assert.equal(ToadView.traceUrl("ws://h/ws?width=80", null), "ws://h/ws?width=80");
});
