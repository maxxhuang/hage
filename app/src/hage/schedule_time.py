"""Schedule time (#169, #712): 5-field cron expressions and their fire times, the machine's zone,
wall-clock times in a zone, and the units a schedule measures in."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DAYS = "sun mon tue wed thu fri sat".split()
# A day that matches in no 5 years (as February 30) matches never.
HORIZON_DAYS = 5 * 366


@dataclass(frozen=True)
class Spec:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    # 0 is Sunday; 7 is read as 0.
    weekdays: frozenset[int]
    # Standard cron: when both day fields are restricted, a day matches either one.
    days_star: bool
    weekdays_star: bool


def _value(text: str, names: list[str] | None, base: int) -> int:
    if names and text.lower() in names:
        return names.index(text.lower()) + base
    if not text.isdigit():
        raise ValueError(f"{text!r} is not a number")
    return int(text)


def _field(text: str, lo: int, hi: int, names: list[str] | None = None) -> frozenset[int]:
    out: set[int] = set()
    base = 1 if names is MONTHS else 0
    for part in text.split(","):
        rng, _, step_text = part.partition("/")
        step = int(step_text) if step_text.isdigit() else None
        if step_text and not step:
            raise ValueError(f"step {step_text!r} is not a number above 0")
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            x, _, y = rng.partition("-")
            a, b = _value(x, names, base), _value(y, names, base)
        else:
            a = _value(rng, names, base)
            b = hi if step else a
        if not (lo <= a <= hi and lo <= b <= hi) or a > b:
            raise ValueError(f"{part!r} is outside {lo}-{hi}")
        out.update(range(a, b + 1, step or 1))
    return frozenset(out)


def parse_cron(expr: str) -> Spec:
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"a cron expression has 5 fields, not {len(fields)}: {expr!r}")
    m, h, dom, mon, dow = fields
    try:
        weekdays = frozenset(d % 7 for d in _field(dow, 0, 7, DAYS))
        return Spec(
            minutes=_field(m, 0, 59),
            hours=_field(h, 0, 23),
            days=_field(dom, 1, 31),
            months=_field(mon, 1, 12, MONTHS),
            weekdays=weekdays,
            days_star=dom.startswith("*"),
            weekdays_star=dow.startswith("*"),
        )
    except ValueError as e:
        raise ValueError(f"cron {expr!r}: {e}") from None


def _day(spec: Spec, d: date) -> bool:
    if d.month not in spec.months:
        return False
    dom = d.day in spec.days
    dow = d.isoweekday() % 7 in spec.weekdays
    if spec.days_star or spec.weekdays_star:
        return dom and dow
    return dom or dow


def _wall(t: datetime) -> datetime:
    return datetime.fromtimestamp(t.timestamp(), t.tzinfo).replace(tzinfo=None)


def _instant(wall: datetime, zone: ZoneInfo) -> float:
    """A wall time in a spring-forward gap fires at the first valid minute after the gap; in
    the repeated autumn hour, at the first occurrence."""
    while True:
        at = wall.replace(tzinfo=zone, fold=0)
        if _wall(at) == wall:
            return at.timestamp()
        wall += timedelta(minutes=1)


def cron_fire_times(spec: Spec, zone: str, after: float) -> Iterator[float]:
    """The fire times after `after`, in order, on the wall clock of `zone`."""
    z = ZoneInfo(zone)
    first = datetime.fromtimestamp(after, z).date()
    last = after
    hours, minutes = sorted(spec.hours), sorted(spec.minutes)
    for n in range(HORIZON_DAYS):
        d = first + timedelta(days=n)
        if not _day(spec, d):
            continue
        for h in hours:
            for m in minutes:
                t = _instant(datetime(d.year, d.month, d.day, h, m), z)
                # Gap minutes share one instant; a day's start can sit before `after`.
                if t > last:
                    last = t
                    yield t


UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
MINUTE = UNIT_SECONDS["m"]
DAY = UNIT_SECONDS["d"]
WEEK = 7 * DAY


def span(seconds: int) -> str:
    """A length as the CLI and the store name it: 2d, 1h, 30m or 90s."""
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def zone_name(name: str) -> str:
    """The IANA name of a zone, as given; a name the zone database lacks is refused."""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ValueError(f"unknown timezone {name!r}: an IANA name, as Europe/Berlin") from e
    return name


def wall_time(wall: datetime, zone: str) -> float:
    """The instant of a wall-clock time in `zone`. A time in a spring-forward gap does not
    exist and is refused; in the repeated autumn hour the first one counts."""
    z = ZoneInfo(zone_name(zone))
    at = wall.replace(tzinfo=z, fold=0)
    back = datetime.fromtimestamp(at.timestamp(), z).replace(tzinfo=None)
    if back != wall.replace(tzinfo=None):
        raise ValueError(f"{wall:%Y-%m-%d %H:%M} does not exist in {zone} (a clock change)")
    return at.timestamp()


def local_zone(env: dict[str, str] | None = None, localtime: Path = Path("/etc/localtime")) -> str:
    """The machine's IANA zone name, stored at save; UTC when it has none."""
    tz = (os.environ if env is None else env).get("TZ", "").lstrip(":")
    try:
        target = str(localtime.resolve())
    except OSError:
        target = ""
    _, marker, linked = target.partition("zoneinfo/")
    for name in (tz, linked if marker else ""):
        if name:
            try:
                return zone_name(name)
            except ValueError:
                pass
    return "UTC"
