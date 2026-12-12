"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const AskSteps = require("../../src/hage/web/static/ask-steps.js");

const QS = [{question: "Colour?"}, {question: "Size?"}, {question: "Shape?"}];
const answers = (o) => (q) => o[q.question] || "";

test("only an ask with two or more questions steps", () => {
  assert.equal(AskSteps.stepped(QS.slice(0, 1)), false);
  assert.equal(AskSteps.stepped(QS.slice(0, 2)), true);
});

test("Back and Next move one step, and the last question leads to Review", () => {
  const v = (s) => AskSteps.view(QS, answers({}), s);
  assert.deepEqual([v(0).back, v(0).next, v(0).nextLabel], [null, 1, "Next ›"]);
  assert.deepEqual([v(2).back, v(2).next, v(2).nextLabel], [1, 3, "Review ›"]);
  assert.deepEqual([v(3).review, v(3).back, v(3).next], [true, 2, null]);
  assert.equal(v(9).at, 3);
  assert.equal(v(-1).at, 0);
});

test("Send is only on Review, and only when every question has an answer", () => {
  const some = answers({"Colour?": "Blue", "Size?": "Large"});
  const all = answers({"Colour?": "Blue", "Size?": "Large", "Shape?": "Round"});
  assert.equal(AskSteps.view(QS, all, 2).canSend, false);
  assert.equal(AskSteps.view(QS, some, 3).canSend, false);
  assert.equal(AskSteps.view(QS, some, 3).blank, 1);
  assert.equal(AskSteps.view(QS, all, 3).canSend, true);
});

test("Review lists each question with its answer, or none, and the step that changes it", () => {
  const v = AskSteps.view(QS, answers({"Colour?": "Blue", "Shape?": "Round, a note"}), 3);
  assert.deepEqual(v.rows, [
    {step: 0, question: "1. Colour?", answer: "Blue"},
    {step: 1, question: "2. Size?", answer: null},
    {step: 2, question: "3. Shape?", answer: "Round, a note"},
  ]);
});

test("a segment per question and one for Review; answered ones are done", () => {
  const v = AskSteps.view(QS, answers({"Size?": "Large"}), 1);
  assert.deepEqual(v.segments.map((s) => [s.step, s.done, s.here]),
    [[0, false, false], [1, true, true], [2, false, false], [3, false, false]]);
  assert.equal(v.segments[3].title, "Review");
});
