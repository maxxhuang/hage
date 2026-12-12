"use strict";
// A Question ask with more than one question, one step at a time: step i is question i, and
// step n (the last) is Review, the only step that sends. Pure: questions and answers in, steps out.

const AskSteps = (() => {
  const stepped = (questions) => questions.length > 1;

  const clamp = (step, n) => Math.max(0, Math.min(n, step || 0));

  // `value(q)` is the question's answer so far, "" when it has none.
  function view(questions, value, step) {
    const n = questions.length, at = clamp(step, n);
    const blank = questions.filter((q) => !value(q)).length;
    return {
      at, n,
      review: at === n,
      back: at > 0 ? at - 1 : null,
      next: at < n ? at + 1 : null,
      nextLabel: at === n - 1 ? "Review ›" : "Next ›",
      blank,
      canSend: at === n && blank === 0,
      segments: [...questions.map((q, i) => ({step: i, title: `${i + 1}. ${q.question}`, done: !!value(q), here: i === at})),
        {step: n, title: "Review", done: false, here: at === n}],
      rows: questions.map((q, i) => ({step: i, question: `${i + 1}. ${q.question}`, answer: value(q) || null})),
    };
  }

  return {stepped, clamp, view};
})();

if (typeof module !== "undefined") module.exports = AskSteps;
