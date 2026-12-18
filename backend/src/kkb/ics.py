"""iCalendar (.ics) export: one notice, or every notice that is still ahead.

Works with Google Calendar, Apple Calendar and Outlook. Times are written in UTC, so no VTIMEZONE block is needed.
Each event gets a reminder: the evening before for things that start in the morning ("store water tonight"),
otherwise two hours before.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import IST
from .digest import PAST, _is_multi_day, _is_whole_day, timeline
from .models import CANCELLED, Notice

PRODID = "-//Kaam Ki Baat//Winter Hacks 2026//EN"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def _fold(line: str) -> str:
    """RFC 5545: lines longer than 75 octets continue on the next line after a space. Never split a UTF-8 char."""
    out, current = [], b""
    for ch in line:
        b = ch.encode()
        if len(current) + len(b) > (75 if not out else 74):
            out.append(current.decode())
            current = b""
        current += b
    out.append(current.decode())
    return "\r\n ".join(out)


def _utc(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _times(n: Notice) -> tuple[list[str], timedelta] | None:
    """DTSTART/DTEND lines and the reminder offset, or None if the notice has no date."""
    first = n.start or n.end
    if first is None:
        return None
    first = first.astimezone(IST)
    whole_days = _is_whole_day(n) or (_is_multi_day(n) and _at_midnight(n.start) and _at_day_end(n.end))
    if whole_days:
        last_day = (n.end.astimezone(IST) if n.end and _is_multi_day(n) else first).date()
        if n.end and _is_multi_day(n) and (n.end.hour, n.end.minute) == (0, 0):
            last_day -= timedelta(days=1)  # "until 1 Jan 00:00" ends on 31 Dec
        nxt = last_day + timedelta(days=1)  # DTEND of an all-day event is exclusive
        # All day: remind at 6 PM the day before.
        return [f"DTSTART;VALUE=DATE:{first:%Y%m%d}", f"DTEND;VALUE=DATE:{nxt:%Y%m%d}"], timedelta(hours=6)
    if n.start and n.end:
        start, end = n.start, n.end
    elif n.start:
        start, end = n.start, n.start + timedelta(hours=1)
    else:  # only an end: "until 5 PM", "pay by 8 PM" -> a short event at the deadline
        start, end = n.end - timedelta(minutes=30), n.end
    morning = start.astimezone(IST).hour < 12
    # Morning events: remind at 9 PM the night before, so people can store water, charge phones, etc.
    if morning:
        night_before = start.astimezone(IST).replace(hour=21, minute=0) - timedelta(days=1)
        alarm = start - night_before
    else:
        alarm = timedelta(hours=2)
    return [f"DTSTART:{_utc(start)}", f"DTEND:{_utc(end)}"], alarm


def _at_midnight(d: datetime) -> bool:
    d = d.astimezone(IST)
    return (d.hour, d.minute) == (0, 0)


def _at_day_end(d: datetime) -> bool:
    d = d.astimezone(IST)
    return (d.hour, d.minute) >= (23, 59) or (d.hour, d.minute) == (0, 0)


def _duration(td: timedelta) -> str:
    minutes = int(td.total_seconds() // 60)
    return f"-PT{minutes // 60}H{minutes % 60}M" if minutes % 60 else f"-PT{minutes // 60}H"


def event(n: Notice, uid: str, lang: str = "en", stamp: datetime | None = None) -> list[str] | None:
    t = _times(n)
    if t is None:
        return None
    dt_lines, alarm = t
    hi = lang == "hi"
    title = (n.title_hi if hi else n.title_en) or n.title_en
    action = (n.action_hi if hi else n.action_en) or n.action_en
    area = n.affected_area
    details = [x for x in (action, f"{'जगह' if hi else 'Where'}: {area}" if area else None,
                           f"{'मूल शब्द' if hi else 'Original words'}: “{n.time_phrase}”" if n.time_phrase else None,
                           "Kaam Ki Baat") if x]
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{_utc(stamp or datetime.now(timezone.utc))}",
        *dt_lines,
        f"SUMMARY:{_escape(title)}",
        f"DESCRIPTION:{_escape(chr(10).join(details))}",
        f"CATEGORIES:{n.category.upper()}",
    ]
    if area:
        lines.append(f"LOCATION:{_escape(area)}")
    if n.status == CANCELLED:
        lines.append("STATUS:CANCELLED")
    else:
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_escape(title)}", f"TRIGGER:{_duration(alarm)}",
                  "END:VALARM"]
    lines.append("END:VEVENT")
    return lines


def to_ics(notices: list[tuple[str, Notice]], lang: str = "en", name: str = "Kaam Ki Baat") -> str:
    """notices: (uid, notice) pairs. Returns the whole .ics file (CRLF line endings)."""
    stamp = datetime.now(timezone.utc)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             f"X-WR-CALNAME:{_escape(name)}"]
    for uid, n in notices:
        lines += event(n, uid, lang, stamp) or []
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def upcoming(notices: list[Notice], as_of: datetime) -> list[int]:
    """Indexes of notices worth putting in a calendar: dated, not over, not cancelled."""
    return [
        i for i, n in enumerate(notices)
        if (n.start or n.end) is not None and n.status != CANCELLED and timeline(n, as_of) != PAST
    ]
