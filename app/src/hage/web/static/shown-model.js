"use strict";
// The shown-value rule (#579): the one model and effort a session shows, from a `session.list`
// row's raw `config`, `configAt`, `reported` and `heldConfig`. A copy of `hage/shown_model.py`;
// both pass `app/tests/fixtures/shown_model.json`, so change the two and that table together.

const ShownModel = (() => {
  const KEYS = ["model", "effort"];
  const SIGN = {stated: "*", applying: ">", "next turn": ">"};

  const SNAPSHOT = /^-(\d{8}|\d{4}-\d{2}-\d{2})$/;

  const norm = (value) => value.toLowerCase().split(/[-_\s]+/).filter(Boolean).join("-");

  // The reported id is the stated id, or the stated id is an alias that is one of its `-` parts,
  // or the reported id adds a dated snapshot. Any other added part is another model.
  function same(key, stated, reported) {
    const a = norm(stated), b = norm(reported);
    if (a === b || key !== "model") return a === b;
    if (!a.includes("-") && b.split("-").includes(a)) return true;
    return b.startsWith(a) && SNAPSHOT.test(b.slice(a.length));
  }

  // agy reports a suffixed id (`gemini-4-argon-high`) as its base and its effort.
  function runs(key, stated, reported) {
    if (same(key, stated, reported[key])) return true;
    return key === "model" && !!reported.effort && same(key, stated, `${reported[key]}-${reported.effort}`);
  }

  const make = (model, effort, mark = null, target = {}) => {
    model = model ?? null;
    effort = effort ?? null;
    const value = [model, effort].filter(Boolean).join("/");
    return {model, effort, mark, target, text: value ? value + (SIGN[mark] || "") : "-"};
  };

  function of(row) {
    const config = row.config || {};
    const reported = row.reported;
    const held = row.heldConfig || {};
    const holds = Object.keys(held).length > 0;
    if (row.runsIn === "pane") return reported ? make(reported.model, reported.effort) : make(null, null);
    if (!reported) return make(config.model, config.effort, holds ? "next turn" : null, holds ? {...held} : {});
    const model = reported.model || config.model, effort = reported.effort || config.effort;
    if (holds) return make(model, effort, "next turn", {...held});
    const differ = {};
    for (const key of KEYS) {
      if (config[key] && reported[key] && !runs(key, config[key], reported)) differ[key] = config[key];
    }
    if (!Object.keys(differ).length) return make(model, effort);
    const changedAt = row.configAt ?? null, reportedAt = reported.at ?? null;
    const applying = changedAt !== null && (reportedAt === null || changedAt > reportedAt);
    return make(model, effort, applying ? "applying" : "stated", differ);
  }

  return {of};
})();

if (typeof module !== "undefined") module.exports = ShownModel;
