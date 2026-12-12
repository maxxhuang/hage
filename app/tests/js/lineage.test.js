"use strict";
// Run: node --test app/tests/js/*.test.js  (test_web_spots.py runs it with the Python suite)
const test = require("node:test");
const assert = require("node:assert/strict");
const Lineage = require("../../src/hage/web/static/lineage.js");

let clock = 0;
const s = (id, more = {}) => ({sessionId: id, createdAt: ++clock, parentId: null, ...more});
const ids = (rows) => rows.map((x) => x.sessionId);

test("a session whose parent was forgotten is a root", () => {
  const ix = Lineage.index([s("a"), s("b", {parentId: "gone"})]);
  assert.equal(Lineage.parent(ix, ix.byId.get("b")), null);
  assert.equal(Lineage.root(ix, ix.byId.get("b")).sessionId, "b");
});

const GONE = {sessionId: "s_gone1234", name: "planner", description: "plans the sprint", agent: "claude", cwd: "/src/hage"};
const LOST = {sessionId: "s_lost5678"};

test("a row's missing references: a forgotten parent and a deleted task, each a reference with the saved label (#331)", () => {
  const task = {taskId: "t_old", name: "old task", description: null};
  assert.deepEqual(Lineage.missing(s("a", {missingParent: GONE, missingTask: task})),
    [{ref: "parent", id: "s_gone1234", label: GONE}, {ref: "task", id: "t_old", label: task}]);
  assert.deepEqual(Lineage.missing(s("b")), []);
  assert.deepEqual(Lineage.missing(s("c", {parentId: "gone", missingParent: null})), []);
});

test("one ghost per forgotten parent, with the rows that name it in creation order (#331)", () => {
  const rows = [s("late", {parentId: "s_gone1234", missingParent: GONE, createdAt: 9}), s("own"),
    s("early", {parentId: "s_gone1234", missingParent: GONE, createdAt: 2}), s("lone", {parentId: "s_lost5678", missingParent: LOST})];
  const ghosts = Lineage.ghosts(rows);
  assert.deepEqual(ghosts.map((g) => [g.ref, g.id, ids(g.rows)]), [["parent", "s_gone1234", ["early", "late"]], ["parent", "s_lost5678", ["lone"]]]);
  assert.equal(ghosts[0].label, GONE);
  assert.deepEqual(Lineage.ghosts([s("own")]), []);
});

test("a ghost's words: the saved name, else the description, else the id; a legacy label has only the id (#331)", () => {
  const ghost = (label) => Lineage.ghosts([s("k", {parentId: label.sessionId, missingParent: label})])[0];
  assert.deepEqual(Lineage.words(ghost(GONE)), {title: "planner", says: "forgotten parent · gone1234",
    hint: "planner\nplans the sprint\nforgotten parent · gone1234 · claude · /src/hage\nA reference only: not a session to open."});
  assert.equal(Lineage.words(ghost({sessionId: "s_gone1234", description: "plans the sprint"})).title, "plans the sprint");
  assert.deepEqual(Lineage.words(ghost(LOST)), {title: "lost5678", says: "forgotten parent · lost5678",
    hint: "lost5678\nforgotten parent · lost5678\nA reference only: not a session to open."});
});

test("children are ordered by when they were made, and lineage nests to any depth", () => {
  const rows = [s("root"), s("late", {parentId: "root", createdAt: 50}), s("early", {parentId: "root", createdAt: 10}),
    s("grand", {parentId: "early"})];
  const ix = Lineage.index(rows);
  assert.deepEqual(ids(Lineage.kids(ix, "root")), ["early", "late"]);
  assert.deepEqual(ids(Lineage.descendants(ix, "root")), ["early", "grand", "late"]);
  assert.equal(Lineage.root(ix, ix.byId.get("grand")).sessionId, "root");
});

test("children folded: a fork, a live child of an ended parent, or a child that waits on you stands alone (#571, §13)", () => {
  const rows = [s("p", {liveness: "exited"}), s("fork", {parentId: "p", forked: true, liveness: "exited"}),
    s("live", {parentId: "p", liveness: "alive"}), s("done", {parentId: "p", liveness: "exited"}),
    s("asks", {parentId: "p", liveness: "exited", waits: true}), s("q", {liveness: "alive"}),
    s("busy", {parentId: "q", liveness: "alive"}), s("orphan", {parentId: "gone", forked: true})];
  const ix = Lineage.index(rows), waiting = (x) => Boolean(x.waits);
  const alone = rows.filter((x) => Lineage.alone(ix, x, waiting)).map((x) => x.sessionId);
  assert.deepEqual(alone, ["fork", "live", "asks"]);
});

test("an ancestor of a shown session is drawn too, and is marked pulled in", () => {
  const rows = [s("old", {archived: true}), s("kid", {parentId: "old"}), s("lone", {archived: true}),
    s("far", {stale: true}), s("farkid", {parentId: "far", stale: true}), s("farleaf", {parentId: "farkid"})];
  const ix = Lineage.index(rows);
  const own = (x) => !x.archived && !x.stale;
  const drawn = Lineage.drawn(ix, rows, own);
  assert.deepEqual(ids(drawn.rows), ["old", "kid", "far", "farkid", "farleaf"]);
  assert.deepEqual([...drawn.pulled].sort(), ["far", "farkid", "old"]);
});

test("a task's directory is its launch directory, else its first root, else its latest session's", () => {
  const sessions = [s("a", {taskId: "t", cwd: "/old", lastActivityAt: 10}), s("b", {taskId: "t", cwd: "/new", lastActivityAt: 20}),
    s("c", {taskId: "u", cwd: "/other", lastActivityAt: 30})];
  assert.equal(Lineage.taskDir({taskId: "t", launchCwd: "/launch", roots: ["/root"]}, sessions).cwd, "/launch");
  assert.equal(Lineage.taskDir({taskId: "t", launchCwd: null, roots: ["/root", "/r2"]}, sessions).cwd, "/root");
  const latest = Lineage.taskDir({taskId: "t", launchCwd: null, roots: []}, sessions);
  assert.equal(latest.cwd, "/new");
  assert.equal(latest.sessionId, "b");
  assert.equal(Lineage.taskDir({taskId: "v", launchCwd: null, roots: []}, sessions), null);
  assert.equal(Lineage.taskDir(null, sessions), null);
});

// Every plate 100 x 50 at scale 1, so each spot can be worked by hand.
const tree = (rows) => {
  const ix = Lineage.index(rows);
  return {ix, geo: {sc: 1, size: () => ({w: 100, h: 50}), kids: (x) => Lineage.kids(ix, x.sessionId),
    waiting: (x) => Boolean(x.waits), badgeWidth: () => 60, spot: () => null, trayOpen: false}};
};
const spots = (B) => B.items.map((i) => [i.row?.sessionId ?? (i.ghost ? "ghost" : "badge"), i.dx, i.dy]);

test("stack: each child hangs under its parent, one indent deeper, on an elbow", () => {
  const {ix, geo} = tree([s("r"), s("c", {parentId: "r"}), s("g", {parentId: "c"})]);
  const B = Lineage.block("stack", ix.byId.get("r"), geo);
  assert.deepEqual([B.w, B.h], [152, 166]);
  assert.deepEqual(spots(B), [["r", -26, -58], ["c", 0, 0], ["g", 26, 58]]);
  assert.deepEqual(B.edges.map((e) => [e.a.row.sessionId, e.b.row.sessionId, e.elbow]).sort(), [["c", "g", true], ["r", "c", true]]);
});

test("a block whose root names a forgotten parent carries the ghost above the root, in every style (#331)", () => {
  const ref = {ref: "parent", id: "s_gone1234", label: GONE};
  const {ix, geo} = tree([s("r", {parentId: "s_gone1234", missingParent: GONE})]);
  const withGhost = {...geo, ghost: () => ref};
  const stack = Lineage.block("stack", ix.byId.get("r"), withGhost);
  assert.equal(stack.h, 100, "root 50 + gap 16 + ghost 34");
  assert.deepEqual(spots(stack), [["r", 0, 25], ["ghost", 0, -33]]);
  assert.equal(stack.items[1].ghost, ref);
  assert.deepEqual([stack.items[1].w, stack.items[1].h], [100, 34]);
  const orbit = Lineage.block("orbit", ix.byId.get("r"), withGhost);
  assert.deepEqual([orbit.w, orbit.h], [100, 150]);
  assert.deepEqual(spots(orbit), [["r", 0, 0], ["ghost", 0, -58]]);
  assert.deepEqual(spots(Lineage.block("stack", ix.byId.get("r"), geo)), [["r", 0, 0]], "no ghost without one");
});

test("a ghost edge runs from the ghost's foot to the top of the child, from wherever each is now (#668)", () => {
  const ghost = {x: 0, y: 0, w: 100, h: 34}, child = {x: 60, y: 100, w: 100, h: 50};
  assert.equal(Lineage.ghostPath(ghost, child), "M0 17 C0 46 60 46 60 75");
  assert.equal(Lineage.ghostPath(ghost, child, [0, 0], [10, 20]), "M0 17 C0 56 70 56 70 95", "the child dragged");
  assert.equal(Lineage.ghostPath(ghost, child, [-20, 10], [0, 0]), "M-20 27 C-20 51 60 51 60 75", "the ghost's block dragged");
});

test("branch: the children stand right of the parent, which is centred on them", () => {
  const {ix, geo} = tree([s("r"), s("k1", {parentId: "r"}), s("k2", {parentId: "r"})]);
  const B = Lineage.block("branch", ix.byId.get("r"), geo);
  assert.deepEqual([B.w, B.h], [246, 110]);
  assert.deepEqual(spots(B), [["r", -73, 0], ["k1", 73, -30], ["k2", 73, 30]]);
  assert.ok(B.edges.every((e) => !e.elbow));
});

test("tray: a folded tray is a badge under the parent that counts its whole tree", () => {
  const {ix, geo} = tree([s("r"), s("c", {parentId: "r"}), s("g", {parentId: "c", waits: true})]);
  const B = Lineage.block("tray", ix.byId.get("r"), geo);
  const badge = B.items.find((i) => i.badge);
  assert.deepEqual(badge.badge, {root: "r", n: 2, open: false, sig: true});
  assert.deepEqual([badge.l, badge.t, badge.w, badge.h], [40, 53, 60, 18]);
  assert.equal(B.items.length, 2);
  assert.equal(B.h, 71);
});

test("tray: an open tray lists the tree as one-line rows, indented by depth", () => {
  const {ix, geo} = tree([s("r"), s("c", {parentId: "r"}), s("g", {parentId: "c"})]);
  const B = Lineage.block("tray", ix.byId.get("r"), {...geo, trayOpen: true});
  const chips = B.items.filter((i) => i.chip).map((i) => [i.row.sessionId, i.l, i.t, i.w, i.h, i.depth]);
  assert.deepEqual(chips, [["c", 10, 76, 90, 24, 1], ["g", 24, 104, 76, 24, 2]]);
  assert.equal(B.h, 128);
});

test("orbit: the block is the parent, grown to hold where its tree sits round it", () => {
  const {ix, geo} = tree([s("r"), s("c", {parentId: "r"}), s("g", {parentId: "c"})]);
  const at = {c: [300, 0], g: [0, -100]};
  const B = Lineage.block("orbit", ix.byId.get("r"), {...geo, spot: (id) => at[id] || null});
  assert.ok(B.orbit);
  assert.deepEqual(spots(B), [["r", 0, 0]]);
  assert.deepEqual([B.w, B.h], [700, 250]);
});

test("orbit: a child with no spot takes the nearest free one facing away from the parent's parent", () => {
  const parent = {w: 100, h: 50}, kid = {w: 100, h: 50};
  assert.deepEqual(Lineage.orbitSpot(0, 0, parent, kid, 0, [], 1), {x: 130, y: 0, w: 100, h: 50});
  const taken = Lineage.orbitSpot(0, 0, parent, kid, 0, [{x: 130, y: 0, w: 100, h: 50}], 1);
  assert.ok(Math.abs(taken.x - 130) * 2 >= 220 || Math.abs(taken.y) * 2 >= 70, JSON.stringify(taken));
});
