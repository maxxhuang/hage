"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const SettingsGroups = require("../../src/hage/web/static/settings-groups.js");

const tabs = (groups) => groups.map((g) => g.name);
const rowsOf = (groups, name) => groups.find((g) => g.name === name).rows.map((r) => [r.key, r.label]);

test("a row goes to its tab, and drops the tab's word from its name", () => {
  const groups = SettingsGroups.arrange(["historyCount", "theme", "historyStyle", "historyRead"]);
  assert.deepEqual(tabs(groups), ["Look", "Activity history"]);
  assert.deepEqual(rowsOf(groups, "Look"), [["theme", null]]);
  assert.deepEqual(rowsOf(groups, "Activity history"),
    [["historyStyle", "Style"], ["historyCount", "Entries"], ["historyRead", "Read per turn"]]);
});

test("a row no tab names goes to an Other tab at the end, so a new setting always shows", () => {
  const groups = SettingsGroups.arrange(["somethingNew", "theme"]);
  assert.deepEqual(tabs(groups), ["Look", "Other"]);
  assert.deepEqual(rowsOf(groups, "Other"), [["somethingNew", null]]);
});

test("the kept tab opens again; a tab that is gone opens the first", () => {
  const groups = SettingsGroups.arrange(["theme", "spawnForm"]);
  assert.equal(SettingsGroups.pick(groups, "new").name, "New sessions");
  assert.equal(SettingsGroups.pick(groups, "agent:omp").name, "Look");
  assert.equal(SettingsGroups.pick(groups, null).name, "Look");
});

test("what the daemon does at start has its own tab", () => {
  const groups = SettingsGroups.arrange(["theme", "resumeInterrupted"]);
  assert.deepEqual(tabs(groups), ["Look", "Daemon"]);
  assert.deepEqual(rowsOf(groups, "Daemon"), [["resumeInterrupted", "After a stop"]]);
});

test("the access level switches have their own tab, with no Never row", () => {
  const groups = SettingsGroups.arrange(["access:drive", "access:read", "access:talk", "access:organise"]);
  assert.deepEqual(tabs(groups), ["Agent access"]);
  assert.deepEqual(rowsOf(groups, "Agent access").map(([key]) => key),
    ["access:read", "access:talk", "access:organise", "access:drive"]);
});

test("Layout is the first row of Look", () => {
  const groups = SettingsGroups.arrange(["theme", "highlight", "layout"]);
  assert.deepEqual(rowsOf(groups, "Look"), [["layout", null], ["theme", null], ["highlight", null]]);
});

test("the Panel row is off, with its reason, in a layout other than Inset glass", () => {
  assert.equal(SettingsGroups.off("placement", {layout: "glass"}), null);
  assert.equal(SettingsGroups.off("placement", {layout: "panes"}), "Three panes always uses the inspector.");
  assert.equal(SettingsGroups.off("theme", {layout: "panes"}), null);
});

test("in Focus + sheet the Panel row says the sheet is always used", () => {
  assert.equal(SettingsGroups.off("placement", {layout: "focus"}), "Focus + sheet always uses the sheet.");
});

test("Fleet lines sits in the Fleet view tab, after Lineage", () => {
  const groups = SettingsGroups.arrange(["fleetLines", "lineage", "tempDirs"]);
  assert.deepEqual(rowsOf(groups, "Fleet view"), [["lineage", null], ["fleetLines", null], ["tempDirs", null]]);
});

test("the two subagent rows sit in the Fleet view tab, after Lineage", () => {
  const groups = SettingsGroups.arrange(["fleetLines", "subagentNodes", "lineage", "subagentsTree"]);
  assert.deepEqual(rowsOf(groups, "Fleet view"),
    [["lineage", null], ["subagentsTree", null], ["subagentNodes", null], ["fleetLines", null]]);
});

test("Subagent nodes is off, with its reason, while Subagents in the tree is Off", () => {
  assert.match(SettingsGroups.off("subagentNodes", {subagentsTree: "off"}), /Running, Recent or All/);
  assert.equal(SettingsGroups.off("subagentNodes", {subagentsTree: "all"}), null);
});

test("Needs you sits in the Look tab, after New activity; its key stays waitsBar", () => {
  const groups = SettingsGroups.arrange(["waitsBar", "activityHalo", "theme"]);
  assert.deepEqual(rowsOf(groups, "Look"), [["theme", null], ["activityHalo", null], ["waitsBar", "Needs you"]]);
});

test("Needs you is off, with its reason, in Three panes", () => {
  assert.match(SettingsGroups.off("waitsBar", {layout: "panes"}), /Needs you in its sidebar/);
  assert.equal(SettingsGroups.off("waitsBar", {layout: "glass"}), null);
  assert.equal(SettingsGroups.off("waitsBar", {layout: "focus"}), null);
});

test("the two skill rows sit in the Fleet view tab, after the subagent rows", () => {
  const groups = SettingsGroups.arrange(["fleetLines", "skillNodes", "skillsTree", "subagentNodes", "subagentsTree"]);
  assert.deepEqual(rowsOf(groups, "Fleet view").map(([k]) => k),
    ["subagentsTree", "subagentNodes", "skillsTree", "skillNodes", "fleetLines"]);
});

test("Skill nodes is off, with its reason, while Skills on the node is Off", () => {
  assert.match(SettingsGroups.off("skillNodes", {skillsTree: "off"}), /Recent or All/);
  assert.equal(SettingsGroups.off("skillNodes", {skillsTree: "recent"}), null);
});

test("the seven glow colour rows sit in the Look tab, after Needs you", () => {
  const groups = SettingsGroups.arrange(["glowJob", "glowResult", "glowOffer", "glowAction", "glowError", "waitsBar", "glowDecision", "glowRunning", "theme"]);
  assert.deepEqual(rowsOf(groups, "Look"), [["theme", null], ["waitsBar", "Needs you"],
    ["glowRunning", "Running glow"], ["glowDecision", "Decision glow"], ["glowError", "Error glow"],
    ["glowAction", "Action glow"], ["glowOffer", "Offer glow"], ["glowResult", "Result glow"], ["glowJob", "Job glow"]]);
});

test("the job glow row is off, with the reason, only while neither a background job nor a background subagent can light it", () => {
  const why = "The background-jobs extension is off, and Subagents in the tree is Off.";
  assert.equal(SettingsGroups.off("glowJob", {subagentsTree: "off"}, {backgroundJobs: false}), why);
  assert.equal(SettingsGroups.off("glowJob", {subagentsTree: "off"}), why);
  assert.equal(SettingsGroups.off("glowJob", {subagentsTree: "recent"}, {backgroundJobs: false}), null);
  assert.equal(SettingsGroups.off("glowJob", {subagentsTree: "off"}, {backgroundJobs: true}), null);
});

test("the Assistant's glow rows are off, with the reason, while the Assistant is off", () => {
  for (const key of ["glowDecision", "glowError", "glowAction", "glowOffer", "glowResult"]) {
    assert.equal(SettingsGroups.off(key, {}, {assistant: false}), "The Assistant is off.", key);
    assert.equal(SettingsGroups.off(key, {}), "The Assistant is off.", key);
    assert.equal(SettingsGroups.off(key, {}, {assistant: true}), null, key);
  }
  assert.equal(SettingsGroups.off("glowRunning", {}, {assistant: false}), null);
});
