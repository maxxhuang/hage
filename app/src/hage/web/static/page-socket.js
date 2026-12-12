"use strict";
// The page socket (#839): one WebSocket per page for rpc calls, the extension events and journal
// follows. A browser keeps six HTTP connections per host for all tabs and the Toad frame together;
// held polls and streams no longer take them. While no socket is ready, callers use the HTTP routes.
// A call in flight when the socket closes fails as `bridge-gone` and is never sent again: a prompt
// must not run twice.

const PageSocket = (() => {
  const BACKOFF_MS = [500, 1000, 2000, 5000, 10000];
  // The close code of a refusal: another origin, or a token from before hage web ran again.
  const REFUSED = 1008;

  const gone = () => Object.assign(new Error("hage web is not answering"), {kind: "bridge-gone"});

  // The error `request()` in fleet.js throws for this HTTP status and body.
  function failure(status, body) {
    if (status === 403) return gone();
    const said = body || {};
    const message = said.message || said.detail || `HTTP ${status}`;
    return Object.assign(new Error(message), {kind: said.error || "http", code: said.code, data: said.data});
  }

  function create({url, token, WebSocket: Socket, later = setTimeout}) {
    let ws = null, ready = false, tries = 0, lastId = 0;
    const calls = new Map();    // id → {resolve, reject}
    const follows = new Map();  // follow id → onLine
    const readyFns = new Set();
    let events = null;          // {onEvent, done}

    function connect() {
      const sock = new Socket(url);
      ws = sock;
      sock.onopen = () => sock.send(JSON.stringify({token}));
      sock.onmessage = (m) => { if (sock === ws) receive(m.data); };
      sock.onclose = (e) => closed(sock, e?.code);
    }

    function receive(data) {
      let said;
      try { said = JSON.parse(data); } catch { return; }
      if (said.ready) {
        ready = true;
        tries = 0;
        for (const fn of [...readyFns]) fn();
        return;
      }
      if (said.id !== undefined) {
        const waiting = calls.get(said.id);
        calls.delete(said.id);
        if (said.status === undefined) waiting?.resolve(said.result);
        else waiting?.reject(failure(said.status, said.body));
        return;
      }
      if (said.follow !== undefined) {
        const onLine = follows.get(said.follow);
        const line = said.line || {};
        if (line.end || line.error) follows.delete(said.follow);
        onLine?.(line);
        return;
      }
      // An `/api/events` line; an error line is its last.
      if (!events) return;
      const now = events;
      if (said.error) events = null;
      now.onEvent(said);
      if (said.error) now.done();
    }

    function closed(sock, code) {
      if (sock !== ws) return;
      ws = null;
      ready = false;
      const failed = [...calls.values()];
      calls.clear();
      for (const waiting of failed) waiting.reject(gone());
      const ended = [...follows.values()];
      follows.clear();
      for (const onLine of ended) onLine({error: "bridge-gone", message: "the stream broke"});
      if (events) { const now = events; events = null; now.done(); }
      // A refused page stays on HTTP, whose 403 reloads it.
      if (code !== REFUSED) later(connect, BACKOFF_MS[Math.min(tries++, BACKOFF_MS.length - 1)]);
    }

    const send = (message) => ws.send(JSON.stringify(message));

    // Only while `isReady()`: the caller uses HTTP otherwise.
    function call(method, params) {
      if (!ready) return Promise.reject(gone());
      const id = ++lastId;
      return new Promise((resolve, reject) => {
        calls.set(id, {resolve, reject});
        send({id, method, params});
      });
    }

    // The extension events until the socket closes or the daemon goes (its error line).
    function followEvents(onEvent) {
      if (!ready) return Promise.reject(gone());
      if (events) events.done();
      return new Promise((done) => {
        events = {onEvent, done};
        send({subscribe: "events"});
      });
    }

    // `session.journal`: as `ExtHost.followJournal`, each line and then its `{end}` or `{error}`.
    function follow(params, onLine) {
      if (!ready) { onLine({error: "bridge-gone", message: "the stream broke"}); return () => {}; }
      const id = ++lastId;
      follows.set(id, onLine);
      send({follow: id, sessionId: params.sessionId || "", since: params.since || 0, lastTurn: Boolean(params.lastTurn)});
      return () => {
        if (follows.delete(id) && ready) send({unfollow: id});
      };
    }

    function whenReady(fn) {
      readyFns.add(fn);
      return () => readyFns.delete(fn);
    }

    connect();
    return {isReady: () => ready, call, followEvents, follow, whenReady};
  }

  return {create, failure, BACKOFF_MS};
})();

if (typeof module !== "undefined") module.exports = PageSocket;
