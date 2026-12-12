"use strict";
// The Assistant Desk's words and moves (#499): what it says first, a card's line, j/k, and what comes next.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const MODEL = path.join(__dirname, "../../src/hage/extensions/assistant/desk-model.js");
const load = () => import(MODEL);

const item = (id, kind, more = {}) => ({id, sessionId: `s_${id}`, kind, seenAt: null, ...more});
const titles = {s_a: "deploy to prod", s_d: "fix the flaky test", s_o: "keys", s_p: "push"};
const titleOf = (sid) => titles[sid];

test("the Desk speaks first: how many wait, by kind in rank order", async () => {
  const {opening} = await load();
  assert.equal(opening([item("a", "ask"), item("d", "decision"), item("p", "decision"), item("o", "offer")]),
    "4 things wait: 1 ask, 2 decisions, 1 offer.");
  assert.equal(opening([item("o", "offer")]), "1 thing waits: 1 offer.");
  assert.equal(opening([]), "Nothing waits on you.");
  assert.equal(opening([item("o", "offer"), item("r", "result"), item("q", "result")]),
    "3 things wait: 1 offer, 2 results.");
});

test("a card comes into the conversation with a line that names its kind and session, and says when it was seen", async () => {
  const {cardLine} = await load();
  assert.equal(cardLine(item("d", "decision"), "First: ", titleOf), "First: the decision in fix the flaky test.");
  assert.equal(cardLine(item("o", "offer", {seenAt: 5}), "Next: ", titleOf), "Next: the offer in keys (seen).");
  assert.equal(cardLine(item("a", "ask", {seenAt: 5}), "Back: ", titleOf), "Back: the ask in deploy to prod.");
});

test("j and k step through the queue and wrap; an item that left starts again at the top", async () => {
  const {step} = await load();
  const q = [item("a", "ask"), item("d", "decision"), item("o", "offer")];
  assert.equal(step(q, "d", 1), "o");
  assert.equal(step(q, "o", 1), "a");
  assert.equal(step(q, "a", -1), "o");
  assert.equal(step(q, "gone", 1), "a");
  assert.equal(step([], "a", 1), null);
});

test("after an item leaves, the one now at its place comes next, or the last one", async () => {
  const {nextAt} = await load();
  const q = [item("a", "ask"), item("o", "offer")];
  assert.equal(nextAt(q, 1), "o");
  assert.equal(nextAt(q, 5), "o");
  assert.equal(nextAt([], 0), null);
});
