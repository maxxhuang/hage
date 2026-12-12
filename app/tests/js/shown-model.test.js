"use strict";
// The shown-value rule (#598, decided in #579), on the case table `hage/shown_model.py` passes.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ShownModel = require("../../src/hage/web/static/shown-model.js");
const CASES = require(path.join(__dirname, "..", "fixtures", "shown_model.json"));

for (const c of CASES) {
  test(c.name, () => {
    assert.deepEqual(ShownModel.of(c.row), c.want);
  });
}
