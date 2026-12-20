"use strict";
// The tabs of the Settings panel, named for what you do. Pure: row keys in, tabs out.

const SettingsGroups = (() => {
  // [row key, its name inside the tab]; no name keeps the row's own.
  const GROUPS = [
    {id: "look", name: "Look", says: "How the page looks.",
      rows: [["layout"], ["theme"], ["highlight"], ["activityHalo"], ["waitsBar", "Needs you"],
        ["glowRunning", "Running glow"], ["glowDecision", "Decision glow"], ["glowError", "Error glow"],
        ["glowAction", "Action glow"], ["glowOffer", "Offer glow"], ["glowResult", "Result glow"], ["glowJob", "Job glow"]]},
    {id: "fleet", name: "Fleet view", says: "What the Constellation and the Ledger show.",
      rows: [["lineage"], ["subagentsTree"], ["subagentNodes"], ["skillsTree"], ["skillNodes"], ["fleetLines"], ["tempDirs"], ["textLength"]]},
    {id: "panel", name: "Session panel", says: "The panel of the session you point at or pick.",
      rows: [["placement", "Place"], ["hover"], ["terminalView"], ["toadCloseKey"], ["convWidth", "Conversation width (px)"],
        ["convHeight", "Conversation height (px)"], ["convFontSize", "Conversation font size (px)"],
        ["convKeepViews", "Kept conversations"], ["convKeepMinutes", "Keep a hidden conversation (minutes)"],
        ["convMemoryMb", "Memory for kept conversations (MiB)"]]},
    {id: "history", name: "Activity history", says: "The turns under a session's Activity.",
      rows: [["historyStyle", "Style"], ["historyCount", "Entries"], ["historyRead", "Read per turn"],
        ["journalLimitMb", "Journal limit per session (MB)"]]},
    {id: "prompt", name: "Prompting", says: "Writing to a session from this page.",
      rows: [["sendKey"], ["promptPlace"], ["convPrompt"]]},
    {id: "new", name: "New sessions", says: "Starting a session here and with hage new.",
      rows: [["defaultAgent"], ["runIn", "Run in"], ["spawnForm", "Form"]]},
    {id: "daemon", name: "Daemon", says: "What the daemon does when it starts. Kept by the daemon.",
      rows: [["resumeInterrupted", "After a stop"], ["updateCheck", "Check for updates"]]},
    {id: "access", name: "Agent access",
      says: "The hage commands that a coding-agent session may run, by access level. Never (answer an ask, forget, archive, settings, extensions) has no switch. The hop limit stops a chain of agents that answer each other. Kept by the daemon.",
      rows: [["access:read"], ["access:talk"], ["access:organise"], ["access:drive"],
        ["maxHops", "Most agent hops since the user's prompt"]]},
  ];

  // An agent's rows (`asks:<agent>`, `deadline:<agent>`) are in its adapter extension's tab.
  function arrange(keys) {
    const have = new Set(keys), named = new Set();
    const groups = GROUPS.map((g) => ({id: g.id, name: g.name, says: g.says,
      rows: g.rows.filter(([key]) => have.has(key)).map(([key, label]) => (named.add(key), {key, label: label || null}))}));
    const other = keys.filter((key) => !named.has(key)).map((key) => ({key, label: null}));
    groups.push({id: "other", name: "Other", says: "Settings that no tab names yet.", rows: other});
    return groups.filter((g) => g.rows.length);
  }

  const pick = (groups, id) => groups.find((g) => g.id === id) || groups[0];

  // A row that does not apply under the chosen settings, or with a part of hage off: why, or null.
  const ASSISTANT_OFF = (s, f) => (f.assistant ? null : "The Assistant is off.");
  const OFF = {
    placement: (s) => ({panes: "Three panes always uses the inspector.", focus: "Focus + sheet always uses the sheet."}[s.layout]
      ?? (s.layout && s.layout !== "glass" ? "Applies in the Inset glass layout only: this layout places the panel itself." : null)),
    waitsBar: (s) => (s.layout === "panes" ? "Three panes shows Needs you in its sidebar." : null),
    subagentNodes: (s) => (s.subagentsTree === "off" ? "Applies when Subagents in the tree is Running, Recent or All." : null),
    skillNodes: (s) => (s.skillsTree === "off" ? "Applies when Skills on the node is Recent or All." : null),
    // Only the Assistant's row field says that a session has a loose end (#503).
    glowDecision: ASSISTANT_OFF,
    glowError: ASSISTANT_OFF,
    glowAction: ASSISTANT_OFF,
    glowOffer: ASSISTANT_OFF,
    glowResult: ASSISTANT_OFF,
    // A running background job (#585) or background subagent (#936) lights it; hage web reads
    // the subagents only while Subagents in the tree is on.
    glowJob: (s, f) => (f.backgroundJobs || s.subagentsTree !== "off" ? null
      : "The background-jobs extension is off, and Subagents in the tree is Off."),
  };
  const off = (key, settings, facts = {}) => OFF[key]?.(settings, facts) ?? null;

  return {arrange, pick, off};
})();

if (typeof module !== "undefined") module.exports = SettingsGroups;
