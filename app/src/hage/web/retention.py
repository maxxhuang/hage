"""The memory and retention policy of the Conversation tab: what the owned Toad processes use,
which hidden views are recycled or probed, and which views end under count, age or memory pressure."""

from __future__ import annotations

import asyncio
import os
import statistics
from collections import Counter
from dataclasses import dataclass
from typing import Any, NamedTuple

from . import settings
from .views import PROBE_WINDOW, Round, View

MIB = 1024 * 1024
# The default owned Toad memory limit is a tenth of RAM, from 1 to 4 GiB.
MIN_LIMIT_MB = 1024
MAX_LIMIT_MB = 4096
# An ended view's Toad takes a moment to exit: no further view ends for pressure until then.
PRESSURE_SETTLE = 5.0

# A hidden view is recycled when its app and proxy use this many times their memory after its
# first paint (#747). The first values come from the cold-open baseline (#742).
RECYCLE_RSS = 2.0

# Hidden views are probed in rounds: every PROBE_EVERY seconds each one is repainted at the same
# moment (a resize, and the next output). A probe with no output in PROBE_TIMEOUT is lost.
PROBE_EVERY = 60.0

PROBE_TIMEOUT = 30.0

# A hidden view is recycled when the median of its last PROBE_WINDOW ratios is over RECYCLE_LATENCY.
# A round's ratio is the view's latency over the median latency of the others in that round, which
# counts as at least LATENCY_FLOOR_MS.
RECYCLE_LATENCY = 2.0
LATENCY_FLOOR_MS = 100.0
# A view gets no ratio in a round where the median latency of the others is at least
# RECYCLE_SLOW_ROUND times the quiet reference (floored at LATENCY_FLOOR_MS): a slowdown of
# the whole machine. The quiet reference is the lowest round median of the last QUIET_ROUNDS
# rounds (1 h at PROBE_EVERY), so a lasting rise in load is judged again once the window passes it.
RECYCLE_SLOW_ROUND = 2.0
QUIET_ROUNDS = 60

# A browser tab reports every few seconds (a hidden one, as its timers are slowed: once a
# minute); one silent this long has gone.
REPORT_STALE = 150.0

# A view no tab has reported, and no socket has attached to, is kept this long: its tab is about to
# show it, and another tab's report must not end it first.
FRESH = 30.0


def physical_ram_bytes() -> int:
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except OSError, ValueError:
        return 0


def ram_limit_mb(ram_bytes: int) -> int:
    """10 % of physical RAM in MiB, from 1 GiB to 4 GiB."""
    return min(max(ram_bytes // MIB // 10, MIN_LIMIT_MB), MAX_LIMIT_MB)


def memory_limit_mb(ram_bytes: int, env: str, setting: str) -> int:
    """The owned Toad memory limit in MiB: HAGE_CONV_PRESSURE_MB, else the Settings field, else
    the share of RAM."""
    for value in (env, setting):
        if value.isdigit() and int(value) > 0:
            return int(value)
    return ram_limit_mb(ram_bytes)


async def process_table() -> str | None:
    """`ps -A -o pid=,ppid=,pgid=,rss=,command=`. None when `ps` does not run, times out or exits
    non-zero, as a `ps` cut short does after some rows."""
    try:
        ps = await asyncio.create_subprocess_exec(
            "ps",
            "-ww",
            "-A",
            "-o",
            "pid=,ppid=,pgid=,rss=,command=",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(ps.communicate(), 10)
    except OSError, TimeoutError:
        return None
    if ps.returncode != 0:
        return None
    return out.decode(errors="replace")


@dataclass(frozen=True)
class Usage:
    """Resident memory in KiB of one session's Toad process group: the shared `toad --serve`,
    the Toad app textual-serve starts per socket, and each app's `hage acp-proxy`."""

    server: int
    apps: int
    proxies: int
    app_count: int
    views: int

    @property
    def total(self) -> int:
        return self.server + self.apps + self.proxies


def _owned_rows(table: str, groups: dict[int, Any]) -> list[tuple[int, int, int, int, str]]:
    """The rows of `ps -A -o pid=,ppid=,pgid=,rss=,command=` in one of this bridge's groups."""
    rows = []
    for line in table.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and all(p.isdigit() for p in parts[:4]):
            pid, ppid, pgid, rss = map(int, parts[:4])
            if pgid in groups:
                rows.append((pid, ppid, pgid, rss, parts[4]))
    return rows


def app_usage_of(table: str, groups: dict[int, tuple[str, int]]) -> dict[int, int]:
    """Resident memory in KiB of each Toad app the bridge started, with its descendants (its
    `hage acp-proxy`). Keys are the app's pid. An app is a child of its group's server."""
    rows = _owned_rows(table, groups)
    parent = {pid: (ppid, pgid) for pid, ppid, pgid, *_ in rows}
    out: dict[int, int] = {}
    for pid, _, pgid, rss, _ in rows:
        if pid == pgid:
            continue
        root = pid
        while (ppid := parent.get(root, (None, None))[0]) is not None and ppid != pgid:
            root = ppid
        out[root] = out.get(root, 0) + rss
    return out


def usage_of(table: str, groups: dict[int, tuple[str, int]]) -> dict[str, Usage]:
    """`table` is `ps -A -o pid=,ppid=,pgid=,rss=,command=`; `groups` maps the process group of
    each server this bridge started to its session and number of views. Toad names its processes
    `toad acp --serve` and `toad`; a proxy's descendants count as proxy, an app's as app."""
    rows = _owned_rows(table, groups)
    proxies = {pid for pid, *_, command in rows if "acp-proxy" in command}
    parent = {pid: ppid for pid, ppid, *_ in rows}

    def under_proxy(pid: int) -> bool:
        while pid in parent:
            if pid in proxies:
                return True
            pid = parent[pid]
        return False

    found: dict[int, dict[str, int]] = {}
    for pid, ppid, pgid, rss, _ in rows:
        u = found.setdefault(pgid, {"server": 0, "apps": 0, "proxies": 0, "app_count": 0})
        if pid == pgid:
            u["server"] += rss
        elif under_proxy(pid):
            u["proxies"] += rss
        else:
            u["apps"] += rss
            u["app_count"] += ppid == pgid
    return {groups[pgid][0]: Usage(**u, views=groups[pgid][1]) for pgid, u in found.items()}


class Live(NamedTuple):
    """A view as `pressure` sees it: its key, its session and its eviction rank (`View.rank`)."""

    key: str
    session: str
    rank: Any


def pressure(live: list[Live], keep: set[str], usage: dict[str, Usage], limit: int) -> list[str]:
    """Which views end, the first in rank order (see `View.rank`), so that the owned Toad memory
    falls to `limit` KiB. `live` is (view key, session, rank) of each view; `keep` are the views
    that stay (on show, or not yet settled). A server in its idle grace stops by itself, so it
    does not count. A kept view stays even when the limit cannot be met: it is a trigger, not a
    bound."""
    used = sum(u.total for u in usage.values() if u.views)
    if used <= limit:
        return []
    count = Counter(sid for _, sid, _ in live)
    out = []
    for key, sid, _ in sorted((v for v in live if v[0] not in keep), key=lambda v: v[2]):
        if used <= limit:
            break
        u = usage.get(sid)
        if u is None:
            continue
        cost = (u.apps + u.proxies) // max(u.app_count, 1)
        count[sid] -= 1
        if count[sid] == 0:
            cost += u.server
        used -= cost
        out.append(key)
    return out


def _mb(kib: int) -> int:
    return round(kib / 1024)


class Retention:
    """The policy methods of `Conversations`."""

    async def _owned(self) -> tuple[dict[str, Usage], dict[int, int]] | None:
        """The memory of each session's Toad group that this bridge owns (see `usage_of`), and of
        each view's app (`app_usage_of`). None when the process table could not be read."""
        groups = {
            s.process.pid: (s.session_id, len(s.views)) for s in self._served() if not s.stopping
        }
        if not groups:
            return {}, {}
        table = await self.measure()
        if table is None:
            return None
        return usage_of(table, groups), app_usage_of(table, groups)

    async def _age_out(self, view: View) -> None:
        """A hidden view's tab may be gone for good, with no report to count the views again. So
        the parked views are counted once that silence is REPORT_STALE, and the full count runs
        when the age limit is up."""
        _, keep_s = await self._keep()
        if keep_s > REPORT_STALE:
            await asyncio.sleep(REPORT_STALE)
            if view.key in self.views and view.browser is None:
                await self._enforce(parked_only=True)
            if keep_s == float("inf"):
                return
            await asyncio.sleep(keep_s - REPORT_STALE)
        else:
            await asyncio.sleep(keep_s)
        if view.key in self.views:
            await self._enforce()

    async def _keep(self) -> tuple[int, float]:
        """How many views hage web keeps, and how long a hidden one may stay (no limit unless set)."""
        values = await asyncio.to_thread(settings.load, self.paths.web_settings)
        minutes = values.get("convKeepMinutes", "")
        return int(values["convKeepViews"]), (float(minutes) * 60 if minutes else float("inf"))

    async def memory_limit(self) -> int:
        """The owned Toad memory limit in MiB: the one given to the bridge, else `memory_limit_mb`
        with the Settings field read now."""
        if self.limit_mb:
            return self.limit_mb
        values = await asyncio.to_thread(settings.load, self.paths.web_settings)
        return memory_limit_mb(self.ram_bytes, self.env_limit, values["convMemoryMb"])

    def _worn(self, apps: dict[int, int], shown: set[str]) -> list[tuple[View, dict[str, Any]]]:
        """The hidden views whose app grew past RECYCLE_RSS times its memory after its first paint,
        or whose repaint latency ratio is over RECYCLE_LATENCY (see `_latency_cause`), each with its
        cause: the rule, and its values. A view's first measure after its first paint is its
        baseline, shown or not."""
        out = []
        for view in self.views.values():
            if not view.ready:
                continue
            cause = None
            if view.app_pid in apps:
                kib = apps[view.app_pid]
                if view.rss_base is None:
                    view.rss_base = kib
                if kib > RECYCLE_RSS * view.rss_base:
                    cause = {"rule": "rss", "unit": "KiB", "base": view.rss_base, "current": kib}
            if cause is None:
                cause = self._latency_cause(view)
            if cause is not None and view.key not in shown:
                out.append((view, cause))
        return out

    @staticmethod
    def _latency_cause(view: View) -> dict[str, Any] | None:
        ratios = view.probe.ratios
        if len(ratios) != PROBE_WINDOW or statistics.median(ratios) <= RECYCLE_LATENCY:
            return None
        return {
            "rule": "latency",
            "unit": "ms",
            "base": round(view.probe.base, 1),
            "current": round(view.probe.latency, 1),
            "ratio": round(statistics.median(ratios), 2),
        }

    def _start_round(self, shown: set[str]) -> None:
        """The spare has no session, so it is in no round."""
        now = self.clock()
        if self._round is not None or now < self._round_at:
            return
        self._round_at = now + PROBE_EVERY
        views = [
            v
            for v in self.views.values()
            if not v.spare and v.ready and v.upstream is not None and v.key not in shown
        ]
        if not views:
            return
        self._round = Round(now, views)
        for view in views:
            view.probe.sent = now
            view.probe.sample = None
            self._background(self._redraw(view, *view.size))

    def _expire_round(self) -> None:
        """Finishes the round once PROBE_TIMEOUT has passed. A view that did not answer has no
        sample in it."""
        if self._round is not None and self.clock() - self._round.sent > PROBE_TIMEOUT:
            self._finish_round()

    def _finish_round(self) -> None:
        """Gives each view that answered a ratio: its latency over the median latency of the others
        in the round, which is at least LATENCY_FLOOR_MS. A view gets no ratio when the others'
        median is a slowdown (see RECYCLE_SLOW_ROUND)."""
        round_, self._round = self._round, None
        samples = {v: v.probe.sample for v in round_.views if v.probe.sample is not None}
        if samples:
            medians = [*self._round_medians, statistics.median(samples.values())]
            self._round_medians = medians[-QUIET_ROUNDS:]
            quiet = min(self._round_medians)
            for view, ms in samples.items():
                others = [s for w, s in samples.items() if w is not view]
                if others:
                    base = statistics.median(others)
                    view.probe.latency = ms
                    view.probe.base = base
                    if base < RECYCLE_SLOW_ROUND * max(quiet, LATENCY_FLOOR_MS):
                        view.probe.ratios.append(ms / max(base, LATENCY_FLOOR_MS))
        for view in round_.views:
            view.probe.sent = None

    @staticmethod
    def _own(view: View, apps: dict[int, int]) -> dict[str, float]:
        own: dict[str, float] = {"appMb": _mb(apps[view.app_pid])}
        if view.probe.latency is not None:
            own["probeMs"] = round(view.probe.latency, 1)
        return own

    def _probed(self, view: View) -> None:
        waited = self.clock() - view.probe.sent
        if waited <= PROBE_TIMEOUT:
            view.probe.sample = waited * 1000
        view.probe.sent = None
        self._maybe_finish_round()

    def _maybe_finish_round(self) -> None:
        if self._round is not None and all(v.probe.sent is None for v in self._round.views):
            self._finish_round()

    def _leave_round(self, view: View) -> None:
        """Takes a view out of the round when it ends, or a tab attaches or shows it, and finishes
        the round if the views left have all answered."""
        if self._round is None or view not in self._round.views:
            return
        self._round.views.remove(view)
        view.probe.sent = None
        view.probe.sample = None
        self._maybe_finish_round()

    def _restart_probe(self, view: View) -> None:
        """A view a tab attaches to or shows starts its ratios again, and leaves the round."""
        self._leave_round(view)
        view.probe.reset()

    def _shown(self) -> set[str]:
        now = self.clock()
        return {r.shown for r in self.reports.values() if r.shown and now - r.at <= REPORT_STALE}

    async def _enforce(self, protect: View | None = None, parked_only: bool = False) -> None:
        """Ends the hidden views left past the age limit, then the least recently used hidden
        views past the count. A view on show, in any tab, is never ended. `parked_only`: the
        views are counted in the same order, but only a parked one ends (an attached view's tab
        is alive)."""
        keep, keep_s = await self._keep()
        shown = self._shown()
        now = self.clock()
        hidden = [
            v
            for v in self.views.values()
            if not v.spare and v.key not in shown and v is not protect and self._settled(v, now)
        ]
        expired = [v for v in hidden if now - v.used > keep_s]
        rest = sorted((v for v in hidden if v not in expired), key=View.rank)
        excess = sum(1 for v in self.views.values() if not v.spare) - len(expired) - keep
        ends = [(v, "evicted-expiry") for v in expired]
        ends += [(v, "evicted-count") for v in rest[: max(excess, 0)]]
        for view, reason in ends:
            if not parked_only or view.browser is None:
                await self._end(view, reason)

    @staticmethod
    def _settled(view: View, now: float) -> bool:
        """A view a tab has reported or a socket has attached to, a refilled one, or one past
        FRESH: a view no tab has shown yet is not ended (#744)."""
        return view.seen or view.refilled or now - view.created > FRESH

    def _may_end(self, view: View, now: float) -> bool:
        return view.spare or self._settled(view, now)
