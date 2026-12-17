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


# ---------------------------------------------------------------- English


def _day_en(d: datetime, as_of: datetime) -> str:
    delta = (d.date() - as_of.date()).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return f"Tomorrow ({d:%a %d %b})"
    return d.strftime("%a %d %b")


def _clock_en(d: datetime) -> str:
    h = d.hour % 12 or 12
    suffix = "AM" if d.hour < 12 else "PM"
    return f"{h}:{d.minute:02d} {suffix}" if d.minute else f"{h} {suffix}"


def _when_en(n: Notice, as_of: datetime) -> str:
    first = n.start or n.end
    day = _day_en(first, as_of)
    if n.all_day or (n.start and not n.end and n.start.hour == 0 and n.start.minute == 0):
        return day
    if n.start and n.end:
        return f"{day}, {_clock_en(n.start)}–{_clock_en(n.end)}"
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


def _when_hi(n: Notice, as_of: datetime) -> str:
    first = n.start or n.end
    day = _day_hi(first, as_of)
    if n.all_day or (n.start and not n.end and n.start.hour == 0 and n.start.minute == 0):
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


# ---------------------------------------------------------------- selection


def _priority(n: Notice, as_of: datetime) -> int:
    """Lower is more important: upcoming > cancellations > deadlines > already in effect."""
    if n.status == CANCELLED:
        return 1
    if n.category == "payment":
        return 2
    return 0 if (n.start or n.end) >= as_of else 3


def select(notices: list[Notice], as_of: datetime, horizon_hours: int = 48, limit: int = 6) -> tuple[list[Notice], int]:
    """Return (items to show, number of relevant items left out)."""
    horizon = as_of + timedelta(hours=horizon_hours)
    relevant = []
    for n in notices:
        first = n.start or n.end
        if first is None:
            continue
        last = n.end or (first + timedelta(days=1) if n.all_day or first.hour == 0 else first)
        if n.category == "payment" and as_of <= first <= as_of + timedelta(days=7):
            relevant.append(n)  # deadlines matter a week out
        elif last >= as_of and first <= horizon:
            relevant.append(n)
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
