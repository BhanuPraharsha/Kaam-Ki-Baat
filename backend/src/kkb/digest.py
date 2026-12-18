"""Pick the notices that matter for the next couple of days and render them in English and Hindi.

All text comes from templates plus the model's short titles; no free-form LLM prose here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import IST
from .merge import area_label
from .models import CANCELLED, NEEDS_REVIEW, Notice

_HI_WEEKDAYS = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]
_HI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]


@dataclass
class Digest:
    as_of: datetime
    horizon_hours: int
    items: list[Notice] = field(default_factory=list)
    lines_en: list[str] = field(default_factory=list)
    lines_hi: list[str] = field(default_factory=list)
    more: int = 0  # relevant notices that did not fit

    @property
    def text_en(self) -> str:
        head = f"Kaam Ki Baat: {len(self.items)} thing(s) for the next {self.horizon_hours // 24} days"
        tail = [f"(+{self.more} more in the full list)"] if self.more else []
        return "\n".join([head, *[f"{i}. {l}" for i, l in enumerate(self.lines_en, 1)], *tail]) if self.items else (
            "Kaam Ki Baat: nothing important coming up in the next "
            f"{self.horizon_hours // 24} days."
        )

    @property
    def text_hi(self) -> str:
        if not self.items:
            return f"काम की बात: अगले {self.horizon_hours // 24} दिनों में कोई ज़रूरी सूचना नहीं है।"
        head = f"काम की बात: अगले {self.horizon_hours // 24} दिनों की {len(self.items)} ज़रूरी बातें"
        tail = [f"(+{self.more} और सूचनाएँ पूरी सूची में)"] if self.more else []
        return "\n".join([head, *[f"{i}. {l}" for i, l in enumerate(self.lines_hi, 1)], *tail])


# ---------------------------------------------------------------- timeline

UPCOMING, ONGOING, PAST, UNDATED = "upcoming", "ongoing", "past", "undated"
RECENT = timedelta(days=7)  # an undated notice still counts as news for this long after it was posted
FRESH = timedelta(days=3)  # a notice that is already in effect reaches the digest only if posted this recently


def _is_whole_day(n: Notice) -> bool:
    """All day, or a single day written as 00:00-23:59."""
    if n.all_day:
        return True
    s, e = n.start, n.end
    if s is None or (s.hour, s.minute) != (0, 0):
        return False
    return e is None or (e.date() == s.date() and (e.hour, e.minute) >= (23, 59))


def _is_multi_day(n: Notice) -> bool:
    """Spans days, e.g. '1 Nov to 31 Dec'. An overnight window ('raat 11 se subah 5') is not multi-day."""
    return bool(n.start and n.end and n.end.date() != n.start.date() and n.end - n.start >= timedelta(hours=20))


def window(n: Notice) -> tuple[datetime, datetime] | None:
    """(first, last) moment the notice is about, or None if it has no date."""
    first = n.start or n.end
    if first is None:
        return None
    if n.end:
        last = n.end
    elif _is_whole_day(n) or (first.hour, first.minute) == (0, 0):
        last = first.replace(hour=0, minute=0) + timedelta(days=1)
    else:
        last = first
    return first, last


def timeline(n: Notice, as_of: datetime) -> str:
    """Where a notice sits relative to `as_of`: upcoming, ongoing (in effect now), past, or undated (recent, no date).

    Old undated notices count as past: something posted months ago with no date is not news.
    """
    w = window(n)
    if w is None:
        recent = n.anchor_ts is not None and n.anchor_ts >= as_of - RECENT
        return UNDATED if recent else PAST
    first, last = w
    if last < as_of:
        return PAST
    return UPCOMING if first >= as_of else ONGOING


# ---------------------------------------------------------------- English


def _day_en(d: datetime, as_of: datetime, spoken: bool = False) -> str:
    fmt = "%A %d %B" if spoken else "%a %d %b"
    delta = (d.date() - as_of.date()).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return f"Tomorrow, {d:{fmt}}" if spoken else f"Tomorrow ({d:{fmt}})"
    return d.strftime(fmt)


def _clock_en(d: datetime) -> str:
    h = d.hour % 12 or 12
    suffix = "AM" if d.hour < 12 else "PM"
    return f"{h}:{d.minute:02d} {suffix}" if d.minute else f"{h} {suffix}"


def _when_en(n: Notice, as_of: datetime, spoken: bool = False) -> str:
    first = n.start or n.end
    dash = " to " if spoken else "–"
    if _is_multi_day(n):
        fmt = "%A %d %B" if spoken else "%a %d %b"
        return f"{n.start:{fmt}}{' to ' if spoken else ' – '}{n.end:{fmt}}"
    day = _day_en(first, as_of, spoken)
    if _is_whole_day(n):
        return day
    if n.start and n.end:
        return f"{day}, {_clock_en(n.start)}{dash}{_clock_en(n.end)}"
    if n.end:
        return f"{day}, until {_clock_en(n.end)}"
    return f"{day}, {_clock_en(n.start)}"


def line_en(n: Notice, as_of: datetime) -> str:
    parts = []
    if n.status == CANCELLED:
        parts.append("CANCELLED:")
    parts.append(f"{_when_en(n, as_of)} —")
    if area := area_label(n.affected_area):  # None for 'Society', 'all towers', 'Clubhouse'...
        parts.append(f"{area}:")
    parts.append(n.title_en)
    s = " ".join(parts)
    if n.action_en and n.status != CANCELLED:
        s += f". {n.action_en}"
    if n.date_status == NEEDS_REVIEW:
        s += " (check the original message)"
    return s


def spoken_en(n: Notice, as_of: datetime) -> str:
    """The same item as line_en, worded for listening (built from the fields, not by editing line_en)."""
    parts = ["Cancelled." if n.status == CANCELLED else "", f"{_when_en(n, as_of, spoken=True)}."]
    if area := area_label(n.affected_area):
        parts.append(f"{area}.")
    parts.append(f"{n.title_en.rstrip('.')}.")
    if n.action_en and n.status != CANCELLED:
        parts.append(f"{n.action_en.rstrip('.')}.")
    if n.date_status == NEEDS_REVIEW:
        parts.append("Please check the original message.")
    return " ".join(p for p in parts if p)


# ---------------------------------------------------------------- Hindi


def _day_hi(d: datetime, as_of: datetime) -> str:
    delta = (d.date() - as_of.date()).days
    if delta == 0:
        return "आज"
    if delta == 1:
        return "कल"
    if delta == 2:
        return "परसों"
    return f"{_HI_WEEKDAYS[d.weekday()]}, {d.day} {_HI_MONTHS[d.month - 1]}"


def _part_hi(d: datetime) -> str:
    h = d.hour
    if 4 <= h < 12:
        return "सुबह"
    if 12 <= h < 16:
        return "दोपहर"
    if 16 <= h < 20:
        return "शाम"
    return "रात"


def _clock_hi(d: datetime) -> str:
    h = d.hour % 12 or 12
    t = f"{h}:{d.minute:02d}" if d.minute else f"{h}"
    return f"{_part_hi(d)} {t} बजे"


def _date_hi(d: datetime) -> str:
    return f"{d.day} {_HI_MONTHS[d.month - 1]}"


def _when_hi(n: Notice, as_of: datetime) -> str:
    first = n.start or n.end
    day = _day_hi(first, as_of)
    if _is_multi_day(n):
        return f"{_date_hi(n.start)} से {_date_hi(n.end)} तक"
    if _is_whole_day(n):
        return day
    if n.start and n.end:
        return f"{day} {_clock_hi(n.start)} से {_clock_hi(n.end)} तक"
    if n.end:
        return f"{day} {_clock_hi(n.end)} तक"
    return f"{day} {_clock_hi(n.start)}"


def line_hi(n: Notice, as_of: datetime) -> str:
    parts = []
    if n.status == CANCELLED:
        parts.append("रद्द:")
    parts.append(f"{_when_hi(n, as_of)} —")
    if area := area_label(n.affected_area, hindi=True):
        parts.append(f"{area}:")
    parts.append(n.title_hi or n.title_en)
    s = " ".join(parts)
    if n.action_hi and n.status != CANCELLED:
        s += f"। {n.action_hi}"
    if n.date_status == NEEDS_REVIEW:
        s += " (मूल संदेश देखें)"
    return s


def spoken_hi(n: Notice, as_of: datetime) -> str:
    """The same item as line_hi, worded for listening."""
    parts = ["यह रद्द हो गया है।" if n.status == CANCELLED else "", f"{_when_hi(n, as_of)}।"]
    if area := area_label(n.affected_area, hindi=True):
        parts.append(f"{area}।")
    parts.append(f"{(n.title_hi or n.title_en).rstrip('।.')}।")
    if n.action_hi and n.status != CANCELLED:
        parts.append(f"{n.action_hi.rstrip('।.')}।")
    if n.date_status == NEEDS_REVIEW:
        parts.append("कृपया मूल संदेश देख लें।")
    return " ".join(p for p in parts if p)


# ---------------------------------------------------------------- selection


def _priority(n: Notice, as_of: datetime) -> int:
    """Lower is more important: upcoming > cancellations > deadlines > already in effect."""
    if n.status == CANCELLED:
        return 1
    if n.category == "payment":
        return 2
    return 0 if (n.start or n.end) >= as_of else 3


def _digest_worthy(n: Notice, as_of: datetime, horizon: datetime) -> bool:
    tl = timeline(n, as_of)
    if tl in (PAST, UNDATED):
        return False
    first, last = window(n)
    if tl == UPCOMING:
        if n.category == "payment":
            return first <= as_of + timedelta(days=7)  # deadlines matter a week out
        return first <= horizon
    # Already in effect: news only if it is fresh, just started, or a short event about to end.
    # Otherwise a rule announced in November ("dahi portion reduced from 1 Nov") would be in every digest.
    posted_recently = n.anchor_ts is not None and n.anchor_ts >= as_of - FRESH
    just_started = first >= as_of - timedelta(hours=24)
    ends_soon = last <= horizon and last - first <= timedelta(days=7)
    return posted_recently or just_started or ends_soon


def select(notices: list[Notice], as_of: datetime, horizon_hours: int = 48, limit: int = 6) -> tuple[list[Notice], int]:
    """Return (items to show, number of relevant items left out)."""
    horizon = as_of + timedelta(hours=horizon_hours)
    relevant = [n for n in notices if _digest_worthy(n, as_of, horizon)]
    ranked = sorted(relevant, key=lambda n: (_priority(n, as_of), n.start or n.end))
    shown = sorted(ranked[:limit], key=lambda n: (n.start or n.end, n.status == CANCELLED))
    return shown, max(0, len(ranked) - limit)


def build_digest(notices: list[Notice], as_of: datetime, horizon_hours: int = 48, limit: int = 6) -> Digest:
    as_of = as_of.astimezone(IST)
    items, more = select(notices, as_of, horizon_hours, limit)
    return Digest(
        as_of=as_of,
        horizon_hours=horizon_hours,
        items=items,
        lines_en=[line_en(n, as_of) for n in items],
        lines_hi=[line_hi(n, as_of) for n in items],
        more=more,
    )
