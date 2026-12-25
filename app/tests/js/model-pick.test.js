"use strict";
// The spawn form's model and effort pick (#594): what it offers from an agent's model catalog
// (the `agent.models` reply), what it sends in `session.new`'s `config`, and how it reads.
const test = require("node:test");
const assert = require("node:assert/strict");
const ModelPick = require("../../src/hage/web/static/model-pick.js");

const NOW = 1_800_000_000;

const codex = {agent: "codex", source: "codex model/list", refreshedAt: NOW - 40 * 60, refreshing: false,
  lastError: null, efforts: ["low", "medium", "high", "max"],
  models: [
    {id: "gpt-6", label: "GPT-6", default: true, efforts: ["low", "medium", "high"], defaultEffort: "medium"},
    {id: "gpt-6-astra", label: "GPT-6 Astra", default: false, efforts: ["medium", "high", "max"], defaultEffort: "high"},
    {id: "gpt-6-mini", label: "GPT-6 mini", default: false, efforts: null, defaultEffort: null},
    {id: "gpt-6-plain", label: "GPT-6 plain", default: false, efforts: null, defaultEffort: "medium"},
    {id: "gpt-6-flat", label: "GPT-6 flat", default: false, efforts: [], defaultEffort: null}]};

const agy = {agent: "agy", source: "agy models", refreshedAt: NOW - 60, refreshing: false, lastError: null, efforts: [],
  models: [{id: "gemini-4-argon-high", label: "gemini-4-argon-high", default: false, efforts: null, defaultEffort: null},
    {id: "gemini-4-argon-low", label: "gemini-4-argon-low", default: false, efforts: null, defaultEffort: null}]};

const empty = {agent: "claude", source: null, refreshedAt: null, refreshing: false, lastError: null, efforts: [], models: []};

const pick = (over = {}) => ({...ModelPick.blank(), ...over});

test("nothing picked sends no config at all", () => {
  assert.equal(ModelPick.config(codex, ModelPick.blank()), null);
});

test("only the picked keys are sent", () => {
  assert.deepEqual(ModelPick.config(codex, pick({model: "gpt-6-astra"})), {model: "gpt-6-astra"});
  assert.deepEqual(ModelPick.config(codex, pick({effort: "high"})), {effort: "high"});
  assert.deepEqual(ModelPick.config(codex, pick({model: "gpt-6-astra", effort: "max"})), {model: "gpt-6-astra", effort: "max"});
});

test("a typed id is sent as typed and wins over the list row", () => {
  assert.deepEqual(ModelPick.config(codex, pick({model: "gpt-6", typing: true, typed: " my-model "})), {model: "my-model"});
  assert.deepEqual(ModelPick.config(agy, pick({typing: true, typed: "gemini-4-argon"})), {model: "gemini-4-argon"});
});

test("a typed id that is shut away again is not sent", () => {
  assert.equal(ModelPick.config(codex, pick({typing: false, typed: "my-model"})), null);
});

test("Agent default offers the default model's efforts, with its default effort", () => {
  assert.deepEqual(ModelPick.efforts(codex, ModelPick.blank()),
    {axis: true, list: ["low", "medium", "high"], def: "medium", unsure: false, none: false, unlisted: null});
});

test("Agent default with no known default offers the agent's union", () => {
  const noDefault = {...codex, models: codex.models.map((m) => ({...m, default: false}))};
  assert.deepEqual(ModelPick.efforts(noDefault, ModelPick.blank()).list, ["low", "medium", "high", "max"]);
  assert.equal(ModelPick.efforts(noDefault, ModelPick.blank()).def, null);
});

test("a picked model offers its own efforts", () => {
  const e = ModelPick.efforts(codex, pick({model: "gpt-6-astra"}));
  assert.deepEqual([e.list, e.def, e.unsure], [["medium", "high", "max"], "high", false]);
});

test("a model whose efforts are not known, or a typed id, offers the union, marked unsure", () => {
  for (const p of [pick({model: "gpt-6-mini"}), pick({typing: true, typed: "other"})]) {
    const e = ModelPick.efforts(codex, p);
    assert.deepEqual([e.list, e.unsure], [["low", "medium", "high", "max"], true]);
  }
});

test("a model with unknown efforts still names its default effort when the catalog has it", () => {
  assert.equal(ModelPick.effortWord(ModelPick.efforts(codex, pick({model: "gpt-6-plain"})), null), "Default (medium)");
});

test("a model with no effort setting offers none and sends none", () => {
  const p = pick({model: "gpt-6-flat", effort: "high"});
  assert.equal(ModelPick.efforts(codex, p).none, true);
  assert.deepEqual(ModelPick.config(codex, p), {model: "gpt-6-flat"});
});

test("an effort the list does not offer is unlisted, and only then (#615)", () => {
  assert.equal(ModelPick.efforts(codex, pick({model: "gpt-6", effort: "max"})).unlisted, "max");
  assert.equal(ModelPick.efforts(codex, pick({model: "gpt-6-astra", effort: "max"})).unlisted, null);
  assert.equal(ModelPick.efforts(codex, pick({model: "gpt-6"})).unlisted, null);
});

test("agy has no effort control: its ids carry the effort", () => {
  assert.equal(ModelPick.efforts(agy, ModelPick.blank()).axis, false);
  assert.deepEqual(ModelPick.config(agy, pick({model: "gemini-4-argon-high", effort: "high"})), {model: "gemini-4-argon-high"});
});

test("a model change drops an effort the new model does not offer, and says so", () => {
  const {pick: p, note} = ModelPick.withModel(codex, pick({effort: "low"}), "gpt-6-astra");
  assert.equal(p.effort, null);
  assert.match(note, /low/);
  assert.equal(ModelPick.withModel(codex, pick({effort: "high"}), "gpt-6-astra").pick.effort, "high");
});

test("the agent button reads the pick, a model by the name its agent gives it", () => {
  assert.equal(ModelPick.label(codex, pick({model: "gpt-6-astra", effort: "max"})), "GPT-6 Astra · max");
  assert.equal(ModelPick.label(codex, pick({effort: "low"})), "default · low");
  assert.equal(ModelPick.label(codex, pick({typing: true, typed: "x/my-model"})), "my-model ✎");
  assert.equal(ModelPick.label(codex, ModelPick.blank()), "");
});

test("the Agent default option names the default model when the catalog knows it", () => {
  assert.equal(ModelPick.defaultOption(codex).text, "Agent default (GPT-6)");
  assert.equal(ModelPick.defaultOption(empty).text, "Agent default");
  assert.equal(ModelPick.defaultOption(null).text, "Agent default");
});

test("a fork's Default option names the parent's model in a short label", () => {
  assert.equal(ModelPick.defaultOption(codex, "gpt-6-astra").text, "Default (parent: GPT-6 Astra)");
  assert.equal(ModelPick.defaultOption(codex, "openai/gpt-7").text, "Default (parent: gpt-7)");
});

test("a fork's Default option keeps the full text as its hover title", () => {
  assert.equal(ModelPick.defaultOption(codex, "gpt-6-astra").title, "Agent default (parent's model: GPT-6 Astra)");
  assert.equal(ModelPick.defaultOption(codex, "openai/gpt-7").title, "Agent default (parent's model: gpt-7)");
  assert.equal(ModelPick.defaultOption(codex, null).title, null);
});

// #615: the name the agent gives the model, or the short id when it gives none. Never the id after the name.
test("a model's name is the catalog label the agent gives it, and null when the label is its own id", () => {
  assert.equal(ModelPick.name(codex, "gpt-6-astra"), "GPT-6 Astra");
  assert.equal(ModelPick.name(agy, "gemini-4-argon-high"), null);
  assert.equal(ModelPick.name(codex, "openai/gpt-7"), null);
  assert.equal(ModelPick.name(null, "gpt-6"), null);
  assert.equal(ModelPick.name(codex, null), null);
});

test("the effort's Default names the default effort when known", () => {
  assert.equal(ModelPick.effortWord(ModelPick.efforts(codex, ModelPick.blank()), null), "Default (medium)");
  assert.equal(ModelPick.effortWord(ModelPick.efforts(codex, pick({model: "gpt-6-mini"})), null), "Default");
  assert.equal(ModelPick.effortWord(ModelPick.efforts(codex, ModelPick.blank()), "high"), "high");
});

test("the catalog state line: fresh, stale, refreshing, failed, empty", () => {
  assert.deepEqual(ModelPick.status(codex, NOW), {kind: "fresh", text: "from codex model/list · 40 min ago"});
  assert.deepEqual(ModelPick.status({...codex, refreshedAt: NOW - 3 * 86400}, NOW),
    {kind: "stale", text: "as of 3 d ago · from codex model/list"});
  assert.deepEqual(ModelPick.status({...codex, refreshing: true}, NOW),
    {kind: "refreshing", text: "refreshing… the list is as of 40 min ago"});
  assert.deepEqual(ModelPick.status({...codex, lastError: "timed out after 30 s"}, NOW),
    {kind: "failed", text: "Last refresh failed: timed out after 30 s. The list is as of 40 min ago."});
  assert.deepEqual(ModelPick.status(empty, NOW), {kind: "empty", text: "No models known yet"});
  assert.deepEqual(ModelPick.status(null, NOW), {kind: "loading", text: "reading the model list…"});
});

test("a catalog just under a day old is not stale", () => {
  assert.equal(ModelPick.status({...codex, refreshedAt: NOW - 86400 + 60}, NOW).kind, "fresh");
});

// The live popover on the panel header (#597).
test("a live session's stated config is the pick the popover starts from", () => {
  assert.deepEqual(ModelPick.fromConfig({model: "gpt-6-astra", effort: "max"}), pick({model: "gpt-6-astra", effort: "max"}));
  assert.deepEqual(ModelPick.fromConfig({}), ModelPick.blank());
  assert.deepEqual(ModelPick.fromConfig(null), ModelPick.blank());
});

test("a live change sends only what differs from the stated config; null is the agent's default", () => {
  assert.deepEqual(ModelPick.changes({model: "gpt-6"}, {model: "gpt-6-astra"}), {model: "gpt-6-astra"});
  assert.deepEqual(ModelPick.changes({model: "gpt-6", effort: "low"}, {model: "gpt-6"}), {effort: null});
  assert.deepEqual(ModelPick.changes({effort: "low"}, null), {effort: null});
  assert.equal(ModelPick.changes({model: "gpt-6"}, {model: "gpt-6"}), null);
  assert.equal(ModelPick.changes({}, null), null);
});

test("a live session's Agent default says it waits for a resume when the catalog knows no default", () => {
  assert.equal(ModelPick.defaultOption(empty, null, true).text, "Agent default (applies at next resume)");
  assert.equal(ModelPick.defaultOption(null, null, true).text, "Agent default (applies at next resume)");
  assert.equal(ModelPick.defaultOption(codex, null, true).text, "Agent default (GPT-6)");
});

const shown = (model, effort, mark = null, target = {}) => ({model, effort, mark, target});

test("the panel icon reads the shown model and effort", () => {
  assert.equal(ModelPick.shownLabel("claude", shown("claude-opus-5-5", "high")), "claude · claude-opus-5-5 · high");
  assert.equal(ModelPick.shownLabel("codex", shown("openai/gpt-6", null)), "codex · gpt-6");
  assert.equal(ModelPick.shownLabel("codex", shown(null, "low")), "codex · default · low");
  assert.equal(ModelPick.shownLabel("claude", shown(null, null)), "claude · agent default");
});

// The five real catalogs' shapes (#615): a bare alias with a name, a vendor-prefixed id with
// its own id as its label (pi), and an agy id with no effort of its own.
const claude = {...empty, models: [{id: "opus", label: "Opus 5.5", default: true, efforts: ["low", "high"], defaultEffort: "high"},
  {id: "claude-opus-5", label: "Opus 5", default: false, efforts: ["low", "high"], defaultEffort: "high"}]};
const pi = {...empty, agent: "pi", models: [{id: "openai/gpt-5", label: "openai/gpt-5", default: true, efforts: ["medium"], defaultEffort: "medium"}]};

test("with its agent's catalog, the panel icon reads a model's name, and keeps the short id where the agent names none", () => {
  assert.equal(ModelPick.shownLabel("claude", shown("opus", "high"), false, claude), "claude · Opus 5.5 · high");
  assert.equal(ModelPick.shownLabel("claude", shown("claude-opus-5", "high"), false, claude), "claude · Opus 5 · high");
  assert.equal(ModelPick.shownLabel("pi", shown("openai/gpt-5", "medium"), false, pi), "pi · gpt-5 · medium");
  assert.equal(ModelPick.shownLabel("agy", shown("gemini-4-argon-high", null), false, agy), "agy · gemini-4-argon-high");
  assert.equal(ModelPick.shownLabel("claude", shown("opus", "high", "next turn", {model: "claude-opus-5"}), false, claude),
    "claude · Opus 5.5 · high · next turn: Opus 5");
  assert.equal(ModelPick.reportedText({model: "opus", effort: "high", at: NOW - 120}, NOW, claude), "Opus 5.5 · high · 2 min ago");
});

test("a pane or foreign session with no report reads as not reported", () => {
  assert.equal(ModelPick.shownLabel("claude", shown(null, null), true), "claude · not reported yet");
  assert.equal(ModelPick.shownLabel("pi", shown(null, "high"), true), "pi · model not reported · high");
});

test("the panel icon marks a change that applies, waits for the next turn, or did not take", () => {
  assert.equal(ModelPick.shownLabel("claude", shown("opus", "high", "applying", {model: "sonnet"})),
    "claude · opus · high · applying: sonnet");
  assert.equal(ModelPick.shownLabel("claude", shown("opus", "high", "next turn", {model: "sonnet", effort: null})),
    "claude · opus · high · next turn: sonnet · default effort");
  assert.equal(ModelPick.shownLabel("claude", shown("opus", "high", "next turn", {model: null})),
    "claude · opus · high · next turn: agent default");
  assert.equal(ModelPick.shownLabel("codex", shown("gpt-6", "high", "stated", {effort: "max"})),
    "codex · gpt-6 · high · stated: max");
});

test("the reported model reads with its age", () => {
  assert.equal(ModelPick.reportedText({model: "claude-opus-5-5", effort: "high", at: NOW - 120}, NOW), "claude-opus-5-5 · high · 2 min ago");
  assert.equal(ModelPick.reportedText({model: "opus", effort: null, at: null}, NOW), "opus");
  assert.equal(ModelPick.reportedText(null, NOW), null);
  assert.equal(ModelPick.reportedText({model: null, effort: "high", at: null}, NOW), "model not reported · high");
});
