"use strict";
// The model catalogs of the agents the fleet shows (#615), so a model reads as the name its
// agent gives it on every surface. One `agent.models` reply per agent, read on the poll: once,
// again while the daemon refreshes it, and again after a minute. No DOM here: tests run it
// under node.

const Catalogs = (() => {
  const AGAIN_AFTER_MS = 60_000;
  const cats = new Map();   // agent -> {data: the reply, at: when it was read}
  const reading = new Set();
  let version = 0;

  const get = (agent) => cats.get(agent)?.data || null;

  // The agents whose catalog is read now.
  const due = (agents, now) => [...new Set(agents)].filter((agent) => {
    const had = cats.get(agent);
    return !reading.has(agent) && (!had || had.data?.refreshing || now - had.at > AGAIN_AFTER_MS);
  });

  // Reads what is due; true when a catalog came in. A failed read keeps the last reply and
  // waits a minute: the spawn form reports the error.
  async function refresh(agents, call, now = Date.now()) {
    let came = false;
    await Promise.all(due(agents, now).map(async (agent) => {
      reading.add(agent);
      try {
        cats.set(agent, {data: await call("agent.models", {agent}), at: now});
        version += 1;
        came = true;
      } catch {
        cats.set(agent, {data: get(agent), at: now});
      } finally {
        reading.delete(agent);
      }
    }));
    return came;
  }

  return {get, due, refresh, version: () => version};
})();

if (typeof module !== "undefined") module.exports = Catalogs;
