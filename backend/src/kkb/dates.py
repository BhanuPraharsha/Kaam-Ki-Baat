"""Deterministic Hinglish/English time-phrase resolver and the date validation step.

The LLM reads a phrase like "kal subah 10 se 2"; this module independently works out the
actual datetime range from the *source message's* timestamp, then compares the two.
Code, not the model, has the final say on dates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from . import IST
from .hindi import romanise
from .models import CONFIRMED, INFERRED, NEEDS_REVIEW, NO_DATE, Notice

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}
_WEEKDAYS = {
    0: ("monday", "mon", "somvar", "somwar"),
    1: ("tuesday", "tue", "tues", "mangalvar", "mangalwar"),
    2: ("wednesday", "wed", "budhvar", "budhwar"),
    3: ("thursday", "thu", "thurs", "guruvar", "guruwar", "brihaspativar", "veervar"),
    4: ("friday", "fri", "shukravar", "shukrawar"),
    5: ("saturday", "sat", "shanivar", "shaniwar"),
    6: ("sunday", "sun", "ravivar", "raviwar", "itvaar", "itwar"),
}
_WEEKDAY_WORD = {w: d for d, ws in _WEEKDAYS.items() for w in ws}

_REL_DAY = [
    (re.compile(r"\b(day\s+after\s+tomorrow|parso|parson|parsoon)\b", re.I), 2),
    (re.compile(r"\b(tomorrow|tmrw|tmr|kal|kl)\b", re.I), 1),
    (re.compile(r"\b(today|tonight|aaj|aj|abhi)\b", re.I), 0),
]
_DATE_TEXT = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\b"
    r"|\b(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b",
    re.I,
)
# "24/12", "24/12/26", "24-12-2026". A bare "10-2" is a time range, not a date.
_DATE_NUM = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b|\b(\d{1,2})[.-](\d{1,2})[.-](\d{2,4})\b")
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
# "20 se 31 Dec", "20-25 Dec", "20th to 25th December": two days sharing one month.
_SHARED_MONTH_RANGE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:se|to|till|until|-|–|—)\s*(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?(" + _MONTH_ALT + r")\b",
    re.I,
)
# What may stand between two dates for them to be one range ("20 Dec se 25 Dec", "Dec 20 - Jan 2").
_RANGE_JOIN = re.compile(r"^\s*(?:se|to|till|until|upto|-|–|—)\s*$", re.I)
_UNTIL_BEFORE = re.compile(r"\b(?:till|until|upto|up\s+to|by|before)\s*$", re.I)
_UNTIL_AFTER = re.compile(r"^\s*(?:tak|(?:ke|se)\s+pehle)\b", re.I)
_WEEKDAY_RE = re.compile(r"\b(" + "|".join(sorted(_WEEKDAY_WORD, key=len, reverse=True)) + r")\b", re.I)

_PART = [
    ("morning", re.compile(r"\b(subah|subha|savere|morning|am\b)", re.I)),
    ("afternoon", re.compile(r"\b(dopahar|dopehar|dophar|afternoon|noon)\b", re.I)),
    ("evening", re.compile(r"\b(shaam|sham|evening)\b", re.I)),
    ("night", re.compile(r"\b(raat|rat|night|tonight)\b", re.I)),
]

_T = r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.?|p\.m\.?)?"
_RANGE = re.compile(
    _T + r"\s*(?:baje\s*)?(?P<sep>\bse\b|\bto\b|\btill\b|\buntil\b|-|–|—)\s*(?:[a-z]+\s+)?" + _T + r"\s*(?:baje)?(?:\s*tak)?",
    re.I,
)
_UNTIL = re.compile(_T + r"\s*(?:baje\s*)?(?:tak|till|until)\b", re.I)
_UNTIL_PRE = re.compile(r"\b(?:till|until|upto|up\s+to)\s+" + _T, re.I)
_SINGLE = re.compile(_T + r"\s*(?:baje|o'?clock)", re.I)
_SINGLE_AMPM = re.compile(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.?|p\.m\.?)", re.I)


@dataclass
class Resolved:
    start: datetime | None
    end: datetime | None
    all_day: bool
    explicit_day: bool  # the phrase named a day (kal, 24 Dec, Friday...)


def _part_of_day(phrase: str) -> str | None:
    for name, rx in _PART:
        if rx.search(phrase):
            return name
    return None


def _hour24(h: int, m: int, ampm: str | None, part: str | None, default_pm_for_small=True) -> time:
    if ampm:
        pm = ampm.lower().startswith("p")
        if pm and h != 12:
            h += 12
        if not pm and h == 12:
            h = 0
    elif h <= 12:
        if part == "morning":
            pass  # 5-11 stay am; 12 is noon
        elif part in ("afternoon", "evening"):
            if h < 12:
                h += 12
        elif part == "night":
            if 6 <= h < 12:
                h += 12
            elif h == 12:
                h = 0
        elif default_pm_for_small and 1 <= h <= 6:
            h += 12  # "2 baje" with no hint is almost always 2 PM in a notice
    return time(h % 24, m)


def _resolve_day(phrase: str, anchor: datetime) -> tuple[date | None, bool]:
    a = anchor.date()
    m = _DATE_TEXT.search(phrase)
    if m:
        if m.group(1):
            d, mon = int(m.group(1)), _MONTHS[m.group(2).lower()]
        else:
            d, mon = int(m.group(4)), _MONTHS[m.group(3).lower()]
        return _roll_year(a, mon, d), True
    m = _DATE_NUM.search(phrase)
    g = (m.group(1), m.group(2), m.group(3)) if m and m.group(1) else (m.group(4), m.group(5), m.group(6)) if m else None
    if g and int(g[1]) <= 12 and int(g[0]) <= 31:
        d, mon = int(g[0]), int(g[1])
        if g[2]:
            y = int(g[2])
            y = y + 2000 if y < 100 else y
            try:
                return date(y, mon, d), True
            except ValueError:
                pass
        else:
            r = _roll_year(a, mon, d)
            if r:
                return r, True
    for rx, off in _REL_DAY:
        if rx.search(phrase):
            return a + timedelta(days=off), True
    m = _WEEKDAY_RE.search(phrase)
    if m:
        wd = _WEEKDAY_WORD[m.group(1).lower()]
        delta = (wd - a.weekday()) % 7
        return a + timedelta(days=delta), True
    return None, False


def _dates_in(phrase: str, anchor: date) -> list[tuple[int, int, date]]:
    """Every calendar date written in the phrase, as (start, end, date), in order of appearance."""
    found = []
    for m in _DATE_TEXT.finditer(phrase):
        d, mon = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        r = _roll_year(anchor, _MONTHS[mon.lower()], int(d))
        if r:
            found.append((m.start(), m.end(), r))
    for m in _DATE_NUM.finditer(phrase):
        g = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(4), m.group(5), m.group(6))
        if any(a <= m.start() < b for a, b, _ in found) or not (int(g[1]) <= 12 and int(g[0]) <= 31):
            continue
        try:
            r = date(int(g[2]) + (2000 if int(g[2]) < 100 else 0), int(g[1]), int(g[0])) if g[2] else \
                _roll_year(anchor, int(g[1]), int(g[0]))
        except ValueError:
            r = None
        if r:
            found.append((m.start(), m.end(), r))
    return sorted(found)


def _day_span(phrase: str, anchor: date) -> tuple[date | None, date] | None:
    """(first day, last day) for a range of days, (None, day) for "until a day", else None."""
    m = _SHARED_MONTH_RANGE.search(phrase)
    if m:
        mon = _MONTHS[m.group(3).lower()]
        d2 = _roll_year(anchor, mon, int(m.group(2)))
        d1 = _roll_year(anchor, mon, int(m.group(1)))
        if d1 and d2 and d1 < d2:
            return d1, d2
    found = _dates_in(phrase, anchor)
    if len(found) >= 2:
        (_, e1, d1), (s2, _, d2) = found[0], found[1]
        if _RANGE_JOIN.match(phrase[e1:s2]) and d1 < d2 <= d1 + timedelta(days=120):
            return d1, d2
    if len(found) == 1:
        s1, e1, d1 = found[0]
        if _UNTIL_BEFORE.search(phrase[:s1]) or _UNTIL_AFTER.match(phrase[e1:]):
            return None, d1
    return None


def _roll_year(anchor: date, month: int, day: int) -> date | None:
    try:
        d = date(anchor.year, month, day)
    except ValueError:
        return None
    if d < anchor - timedelta(days=60):  # "2 Jan" said in December means next year
        try:
            d = date(anchor.year + 1, month, day)
        except ValueError:
            return None
    return d


def _strip_dates(phrase: str) -> str:
    """Remove date expressions so '24/12' or '24 Dec' are not read as times."""
    phrase = _DATE_TEXT.sub(" ", phrase)
    return _DATE_NUM.sub(" ", phrase)


def resolve(phrase: str, anchor: datetime) -> Resolved | None:
    """Turn a time phrase into a datetime range, relative to the message timestamp."""
    if not phrase or not phrase.strip():
        return None
    phrase = romanise(phrase)  # "कल सुबह 10 से 2" -> "kal subah 10 se 2"
    anchor = anchor.astimezone(IST)
    span = _day_span(phrase, anchor.date())
    if span:
        first, last = span
        end = datetime.combine(last, time(23, 59), IST)
        if first is None:  # "31 Dec tak", "pay by 25 Dec": a deadline at the end of that day
            return Resolved(None, end, False, True)
        return Resolved(datetime.combine(first, time(0), IST), end, True, True)
    day, explicit = _resolve_day(phrase, anchor)
    part = _part_of_day(phrase)
    tp = _strip_dates(phrase)

    start_t = end_t = None
    m = _RANGE.search(tp)
    if m:
        h1, m1, ap1 = m.group(1), m.group(2), m.group(3)
        h2, m2, ap2 = m.group(5), m.group(6), m.group(7)
        h1, h2 = int(h1), int(h2)
        # Each side can carry its own part of day: "raat 11 se subah 5".
        left_part = _part_of_day(tp[: m.start("sep")]) or part
        right_part = _part_of_day(tp[m.end("sep") :]) or left_part
        if h1 <= 24 and h2 <= 24:
            # If only the end has am/pm, it usually applies to both ("10-11 am").
            if ap2 and not ap1 and h1 <= h2:
                ap1 = ap2
            start_t = _hour24(h1, int(m1 or 0), ap1, left_part)
            end_t = _hour24(h2, int(m2 or 0), ap2, right_part, default_pm_for_small=False)
            own_right_part = _part_of_day(tp[m.end("sep") :]) is not None
            if not ap2 and not own_right_part and end_t <= start_t and h2 < 12:
                end_t = time((h2 + 12) % 24, int(m2 or 0))  # "10 se 2" -> 10:00-14:00
    else:
        m = _UNTIL.search(tp) or _UNTIL_PRE.search(tp)
        if m:
            h, mi, ap = m.groups()
            end_t = _hour24(int(h), int(mi or 0), ap, part)
        else:
            m = _SINGLE_AMPM.search(tp) or _SINGLE.search(tp)
            if m:
                h, mi, ap = m.groups()
                if int(h) <= 24:
                    start_t = _hour24(int(h), int(mi or 0), ap, part)

    if day is None and start_t is None and end_t is None:
        if part is None:
            return None
        # Only a part of day ("raat ko"): today, typical hours.
        day = anchor.date()

    if day is None:
        # A time with no day: today if still ahead of the message, else tomorrow.
        day = anchor.date()
        probe = datetime.combine(day, start_t or end_t, IST)
        if probe < anchor - timedelta(minutes=30):
            day += timedelta(days=1)

    if start_t is None and end_t is None:
        if part:
            hours = {"morning": (6, 12), "afternoon": (12, 16), "evening": (16, 20), "night": (20, 23)}[part]
            return Resolved(
                datetime.combine(day, time(hours[0]), IST),
                datetime.combine(day, time(hours[1]), IST),
                False,
                explicit,
            )
        return Resolved(datetime.combine(day, time(0), IST), None, True, explicit)

    start = datetime.combine(day, start_t, IST) if start_t else None
    end_day = day
    found = _dates_in(phrase, anchor.date())
    if start_t and end_t and len(found) >= 2 and day < found[1][2] <= day + timedelta(days=120):
        end_day = found[1][2]  # "20 Dec 10 am se 22 Dec 6 pm"
    end = datetime.combine(end_day, end_t, IST) if end_t else None
    if start and end and end <= start:
        end += timedelta(days=1)  # overnight, e.g. "raat 11 se subah 5"
    return Resolved(start, end, False, explicit)


# ---------------------------------------------------------------------------
# Validation: combine the model's reading with the deterministic one.
# ---------------------------------------------------------------------------

_TOLERANCE = timedelta(minutes=30)


def _close(a: datetime | None, b: datetime | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= _TOLERANCE


def _same_day(a: datetime | None, b: datetime | None) -> bool:
    return a is not None and b is not None and a.date() == b.date()


def validate(notice: Notice, anchor: datetime) -> Notice:
    """Set notice.start/end/date_status from the resolver and the model's own values."""
    notice.anchor_ts = anchor
    det = resolve(notice.time_phrase, anchor)
    ms, me = notice.model_start, notice.model_end

    if det is None and ms is None:
        notice.start = notice.end = None
        notice.date_status = NO_DATE
        return notice

    if det is None:
        notice.start, notice.end = ms, me
        notice.date_status = INFERRED
    elif ms is None:
        notice.start, notice.end, notice.all_day = det.start, det.end, det.all_day
        notice.date_status = INFERRED
    else:
        notice.start, notice.end, notice.all_day = det.start, det.end, det.all_day
        if det.all_day:
            agree = _same_day(det.start, ms) and (det.end is None or me is None or _same_day(det.end, me))
        elif det.start is None:
            agree = _close(det.end, me)
        else:
            agree = _close(det.start, ms) and (det.end is None or me is None or _close(det.end, me))
        if agree:
            notice.date_status = CONFIRMED
        elif det.explicit_day and _same_day(det.start or det.end, ms or me):
            notice.date_status = INFERRED  # same day, the model just guessed hours differently
        else:
            notice.date_status = NEEDS_REVIEW

    # Sanity checks apply whatever the source.
    first = notice.start or notice.end
    if first is not None:
        if notice.start and notice.end and notice.end < notice.start:
            notice.date_status = NEEDS_REVIEW
        if first > anchor + timedelta(days=45) or first < anchor - timedelta(days=1):
            notice.date_status = NEEDS_REVIEW
    return notice
