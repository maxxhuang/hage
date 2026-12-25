"use strict";
// The model and effort pick of the spawn form (#594) and of a live session's popover (#597), over
// an agent's model catalog as `agent.models` replies it. "Agent default" and "Default" send
// nothing at a spawn and null on a live session. A typed id is sent as typed, unchecked.

const ModelPick = (() => {
  const STALE_AFTER = 24 * 3600;

  const blank = () => ({model: null, effort: null, typed: "", typing: false});

  const shortId = (id) => (id || "").split("/").pop();
  // The name the agent gives a model, else null. A catalog labels a model with its own id when
  // the agent names none (pi does, for every model), and no surface appends the id to a name.
  function name(cat, id) {
    const m = id ? cat?.models.find((m) => m.id === id) : null;
    return m?.label && m.label !== m.id ? m.label : null;
  }
  // What a model reads as: its name, else its short id, as before a catalog named it.
  const reads = (cat, id) => name(cat, id) || shortId(id);
  const defaultModel = (cat) => cat?.models.find((m) => m.default) || null;

  // The model the spawn names, or null for Agent default.
  function chosen(cat, pick) {
    const typed = pick.typing ? pick.typed.trim() : "";
    const id = typed || pick.model;
    return {id, typed: Boolean(typed), entry: id ? cat?.models.find((m) => m.id === id) || null : null};
  }

  // `axis: false`: the agent has no effort of its own (agy's ids carry it). `none`: this model
  // has no effort setting. `unsure`: the model's efforts are not known, so the agent's union.
  function efforts(cat, pick) {
    const out = (list, def = null, unsure = false) =>
      ({axis: true, list, def, unsure, none: !list.length, unlisted: pick.effort && !list.includes(pick.effort) ? pick.effort : null});
    if (!cat?.efforts.length) return {axis: false, list: [], def: null, unsure: false, none: true, unlisted: null};
    const ch = chosen(cat, pick);
    if (!ch.id) {
      const d = defaultModel(cat);
      return d?.efforts ? out(d.efforts, d.defaultEffort) : out(cat.efforts, d?.defaultEffort || null);
    }
    if (!ch.entry || ch.entry.efforts === null) return out(cat.efforts, ch.entry?.defaultEffort || null, true);
    return out(ch.entry.efforts, ch.entry.defaultEffort);
  }

  function effortOf(cat, pick) {
    const e = efforts(cat, pick);
    return e.axis && pick.effort && e.list.includes(pick.effort) ? pick.effort : null;
  }

  function config(cat, pick) {
    const out = {}, ch = chosen(cat, pick), effort = effortOf(cat, pick);
    if (ch.id) out.model = ch.id;
    if (effort) out.effort = effort;
    return Object.keys(out).length ? out : null;
  }

  // A new model keeps the effort only when it offers it.
  function withModel(cat, pick, id) {
    const next = {...pick, model: id || null, typed: "", typing: false};
    if (!next.effort || !cat || efforts(cat, next).list.includes(next.effort)) return {pick: next, note: null};
    return {pick: {...next, effort: null}, note: `${next.effort} is not offered here: back to Default.`};
  }

  function label(cat, pick) {
    const ch = chosen(cat, pick), effort = effortOf(cat, pick);
    if (!ch.id && !effort) return "";
    return [ch.id ? reads(cat, ch.id) + (ch.typed ? " ✎" : "") : "default", effort].filter(Boolean).join(" · ");
  }

  // A live session with no known default keeps its model until hage states the config again.
  // `title` is the full text a fork's select shows on hover while Default is picked; null otherwise.
  function defaultOption(cat, parentModel = null, live = false) {
    if (parentModel) {
      const parent = reads(cat, parentModel);
      return {text: `Default (parent: ${parent})`, title: `Agent default (parent's model: ${parent})`};
    }
    const d = defaultModel(cat);
    const text = d ? `Agent default (${reads(cat, d.id)})` : live ? "Agent default (applies at next resume)" : "Agent default";
    return {text, title: null};
  }

  const fromConfig = (config) => ({...blank(), model: config?.model || null, effort: config?.effort || null});

  // What `session.setConfig` gets to go from `stated` to `next`, or null for no change.
  function changes(stated, next) {
    const out = {};
    for (const key of ["model", "effort"]) {
      const was = stated?.[key] || null, now = next?.[key] || null;
      if (was !== now) out[key] = now;
    }
    return Object.keys(out).length ? out : null;
  }

  // With no model, a stated config means the agent's default; a report means it named none.
  const pair = (model, effort, reported = false, cat = null) =>
    [model ? reads(cat, model) : effort ? (reported ? "model not reported" : "default") : null, effort].filter(Boolean).join(" · ");
  const marked = (cat) => ({model: (v) => (v ? reads(cat, v) : "agent default"), effort: (v) => v || "default effort"});

  // The panel header's agent icon: a `ShownModel.of` value, and what a mark names. A pane or
  // foreign session (`reportOnly`) has no stated value to fall back on.
  function shownLabel(agent, shown, reportOnly = false, cat = null) {
    const text = pair(shown.model, shown.effort, reportOnly, cat) || (reportOnly ? "not reported yet" : "agent default");
    const target = Object.entries(shown.target || {}).map(([k, v]) => marked(cat)[k](v));
    const mark = shown.mark && target.length ? ` · ${shown.mark}: ${target.join(" · ")}` : "";
    return `${agent} · ${text}${mark}`;
  }

  function reportedText(reported, now, cat = null) {
    if (!reported?.model && !reported?.effort) return null;
    return [pair(reported.model, reported.effort, true, cat), reported.at ? ago(reported.at, now) : null].filter(Boolean).join(" · ");
  }

  const effortWord = (e, effort) => effort || (e.def ? `Default (${e.def})` : "Default");

  function ago(ts, now) {
    const secs = Math.max(0, now - ts), d = Math.floor(secs / 86400), hr = Math.floor(secs / 3600), min = Math.round(secs / 60);
    return d >= 1 ? `${d} d ago` : hr >= 1 ? `${hr} h ago` : min >= 1 ? `${min} min ago` : "just now";
  }

  function status(cat, now) {
    if (!cat) return {kind: "loading", text: "reading the model list…"};
    const asOf = cat.refreshedAt ? ago(cat.refreshedAt, now) : null;
    if (cat.refreshing) return {kind: "refreshing", text: "refreshing…" + (asOf ? ` the list is as of ${asOf}` : "")};
    if (cat.lastError) return {kind: "failed", text: `Last refresh failed: ${cat.lastError}.` + (asOf ? ` The list is as of ${asOf}.` : "")};
    if (!cat.models.length) return {kind: "empty", text: "No models known yet"};
    if (now - cat.refreshedAt > STALE_AFTER) return {kind: "stale", text: `as of ${asOf} · from ${cat.source}`};
    return {kind: "fresh", text: `from ${cat.source} · ${asOf}`};
  }

  return {blank, chosen, efforts, config, withModel, label, defaultOption, fromConfig, changes, shownLabel, reportedText, effortWord, status, shortId, name};
})();

if (typeof module !== "undefined") module.exports = ModelPick;
