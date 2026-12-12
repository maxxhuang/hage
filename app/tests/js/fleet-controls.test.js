"use strict";
// The header's controls in fleet.js, read from its source: fleet.js runs in the page, not under node.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const FLEET = fs.readFileSync(path.join(__dirname, "../../src/hage/web/static/fleet.js"), "utf8");

test("the Constellation size slider's min is no more than the default the field draws with", () => {
  const def = Number(FLEET.match(/size: \+saved\.get\("size", ([0-9.]+)\)/)[1]);
  const [min, max] = FLEET.match(/range\("size", "size", ([0-9.]+), ([0-9.]+), [0-9.]+\)/).slice(1).map(Number);
  assert.ok(def >= min && def <= max, `default ${def} in [${min}, ${max}]`);
});
