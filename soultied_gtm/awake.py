"""'When are we both awake?': the free tool behind Stage 1's opt-in.

It answers a question every long-distance couple has, gives them a shareable
pixel card, and only then offers Soultied. People who want tips can ask for
them, which is the only way we ever get to email anyone.

The maths walks a real 24-hour day minute by minute and converts each minute
into both people's local time. That's deliberately simple: it is automatically
right across daylight-saving changes, half-hour zones (India, Adelaide) and
windows that cross midnight, which are exactly where clever formulas break.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

# ~40 cities long-distance couples actually live in (students, jobs, visas).
CITIES: dict[str, str] = {
    "Mumbai": "Asia/Kolkata", "Delhi": "Asia/Kolkata", "Bengaluru": "Asia/Kolkata", "Pune": "Asia/Kolkata",
    "Chennai": "Asia/Kolkata", "Hyderabad": "Asia/Kolkata", "Kolkata": "Asia/Kolkata",
    "Dubai": "Asia/Dubai", "Singapore": "Asia/Singapore", "Manila": "Asia/Manila", "Seoul": "Asia/Seoul",
    "Tokyo": "Asia/Tokyo", "Kathmandu": "Asia/Kathmandu", "Lagos": "Africa/Lagos", "Nairobi": "Africa/Nairobi",
    "London": "Europe/London", "Dublin": "Europe/Dublin", "Manchester": "Europe/London", "Berlin": "Europe/Berlin",
    "Munich": "Europe/Berlin", "Paris": "Europe/Paris", "Madrid": "Europe/Madrid", "Amsterdam": "Europe/Amsterdam",
    "Toronto": "America/Toronto", "Montreal": "America/Toronto", "Vancouver": "America/Vancouver",
    "Calgary": "America/Edmonton", "New York": "America/New_York", "Boston": "America/New_York",
    "Chicago": "America/Chicago", "Austin": "America/Chicago", "Denver": "America/Denver",
    "San Francisco": "America/Los_Angeles", "Los Angeles": "America/Los_Angeles", "Seattle": "America/Los_Angeles",
    "Sydney": "Australia/Sydney", "Melbourne": "Australia/Melbourne", "Adelaide": "Australia/Adelaide",
    "Perth": "Australia/Perth", "Auckland": "Pacific/Auckland",
}
DEFAULT_AWAKE = (8 * 60, 23 * 60)        # 08:00 to 23:00, in minutes after local midnight


@dataclass
class Window:
    start_utc: datetime
    end_utc: datetime               # exclusive

    @property
    def minutes(self) -> int:
        return int((self.end_utc - self.start_utc).total_seconds() // 60)

    def local(self, tz: str) -> tuple[datetime, datetime]:
        z = ZoneInfo(tz)
        return self.start_utc.astimezone(z), self.end_utc.astimezone(z)


@dataclass
class Overlap:
    tz_a: str
    tz_b: str
    windows: list[Window]
    best: Window | None
    gap_hours: float                # time difference right now, B minus A
    awake_a: tuple[int, int]
    awake_b: tuple[int, int]

    @property
    def total_minutes(self) -> int:
        return sum(w.minutes for w in self.windows)


def _is_awake(local: datetime, window: tuple[int, int]) -> bool:
    m = local.hour * 60 + local.minute
    start, end = window
    return start <= m < end if start < end else (m >= start or m < end)   # handles windows past midnight


def _clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ").lower()


def overlap(tz_a: str, tz_b: str, *, day: date | None = None,
            awake_a: tuple[int, int] = DEFAULT_AWAKE, awake_b: tuple[int, int] = DEFAULT_AWAKE) -> Overlap:
    """Overlap of two people's awake hours over A's local day."""
    za, zb = ZoneInfo(tz_a), ZoneInfo(tz_b)
    day = day or datetime.now(za).date()
    start = datetime.combine(day, time(0), za).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time(0), za).astimezone(timezone.utc)   # 23-25h on DST days
    windows: list[Window] = []
    cur: datetime | None = None
    t = start
    while t < end:
        both = _is_awake(t.astimezone(za), awake_a) and _is_awake(t.astimezone(zb), awake_b)
        if both and cur is None:
            cur = t
        elif not both and cur is not None:
            windows.append(Window(cur, t))
            cur = None
        t += timedelta(minutes=1)
    if cur is not None:
        windows.append(Window(cur, end))
    # A window cut by A's midnight is really one evening for B: merge with the wrap-around.
    if len(windows) >= 2 and windows[0].start_utc == start and windows[-1].end_utc == end:
        first = windows.pop(0)
        windows[-1] = Window(windows[-1].start_utc, first.end_utc + (end - start))
    mid = start + (end - start) / 2
    gap = (mid.astimezone(zb).utcoffset() - mid.astimezone(za).utcoffset()).total_seconds() / 3600
    best = max(windows, key=lambda w: (w.minutes, -w.start_utc.timestamp())) if windows else None
    return Overlap(tz_a, tz_b, windows, best, gap, awake_a, awake_b)


def describe(o: Overlap, name_a: str = "you", name_b: str = "them") -> dict[str, str]:
    """Plain, kind sentences for the page and the card."""
    you = "you" if name_a.lower() in ("you", "") else name_a
    them = "them" if name_b.lower() in ("them", "") else name_b
    gap = o.gap_hours
    gap_txt = f"in the same time zone as {you}" if gap == 0 else (
        f"{abs(gap):g} hour{'s' if abs(gap) != 1 else ''} {'ahead of' if gap > 0 else 'behind'} {you}")
    if not o.best:
        return {"headline": "Your awake hours don't overlap today.",
                "detail": (f"{them.capitalize() if them == 'them' else them} is {gap_txt}. That's common across big gaps. "
                           "Try leaving voice notes or answering the same question in your own time, "
                           "and shift one evening a week so you can catch each other live."),
                "short": "No overlap today", "gap": gap_txt}
    a0, a1 = o.best.local(o.tz_a)
    b0, b1 = o.best.local(o.tz_b)
    h, m = divmod(o.best.minutes, 60)
    length = (f"{h} hour{'s' if h != 1 else ''}" if h else "") + (f" {m} min" if m else "")
    return {"headline": f"Your best time to talk: {_clock(a0)} to {_clock(a1)} for {you}.",
            "detail": f"That's {_clock(b0)} to {_clock(b1)} for {them}: {length.strip()} you're both awake. "
                      f"{them.capitalize() if them == 'them' else them} is {gap_txt}.",
            "short": f"{_clock(a0)}-{_clock(a1)} for {you} · {_clock(b0)}-{_clock(b1)} for {them}",
            "gap": gap_txt}


def bars(o: Overlap) -> dict[str, list[str]]:
    """48 half-hour cells per person over their own local day: 'off' | 'awake' | 'both'."""
    out = {}
    for who, tz, win in (("a", o.tz_a, o.awake_a), ("b", o.tz_b, o.awake_b)):
        z = ZoneInfo(tz)
        anchor = (o.best.start_utc if o.best else datetime.now(timezone.utc)).astimezone(z)
        day0 = datetime.combine(anchor.date(), time(0), z)
        cells = []
        for i in range(48):
            local = day0 + timedelta(minutes=30 * i + 15)       # middle of the half hour
            u = local.astimezone(timezone.utc)
            in_both = any(w.start_utc <= u < w.end_utc or w.start_utc <= u + timedelta(days=1) < w.end_utc
                          or w.start_utc <= u - timedelta(days=1) < w.end_utc for w in o.windows)
            cells.append("both" if in_both and _is_awake(local, win) else ("awake" if _is_awake(local, win) else "off"))
        out[who] = cells
    return out
