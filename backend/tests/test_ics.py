from datetime import datetime, timedelta

from kkb import IST
from kkb.ics import to_ics, upcoming
from kkb.dates import validate
from kkb.extractor import clean_notice
from kkb.models import CANCELLED, Notice

AS_OF = datetime(2026, 12, 17, 21, 15, tzinfo=IST)


def notice(**kw):
    raw = {
        "category": "water", "kind": "announcement", "title_en": "Water supply off, Tower A", "title_hi": "पानी बंद",
        "time_phrase": "kal subah 10 se 2", "start": "2026-12-18T10:00", "end": "2026-12-18T14:00",
        "all_day": False, "affected_area": "Tower A", "action_en": "Store water tonight; fill buckets",
        "action_hi": "रात में पानी भर लें", "source_message_ids": [1], "confidence": 0.9,
    }
    raw.update(kw)
    return validate(clean_notice(raw, {1, 2}), AS_OF)


def unfold(ics: str) -> list[str]:
    return ics.replace("\r\n ", "").split("\r\n")


def test_timed_event_in_utc_with_night_before_reminder():
    ics = to_ics([("1@kkb", notice())])
    lines = unfold(ics)
    assert "DTSTART:20261218T043000Z" in lines  # 10:00 IST
    assert "DTEND:20261218T083000Z" in lines
    assert "TRIGGER:-PT13H" in lines  # 9 PM the night before
    assert "SUMMARY:Water supply off\\, Tower A" in lines
    assert any(line.startswith(r"DESCRIPTION:Store water tonight\; fill buckets\n") for line in lines)
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))


def test_hindi_and_folding_keeps_utf8_intact():
    n = notice(title_hi="टावर A में कल सुबह 10 बजे से दोपहर 2 बजे तक पानी की आपूर्ति बंद रहेगी, कृपया पानी भर लें")
    ics = to_ics([("1@kkb", n)], lang="hi")
    for raw_line in ics.split("\r\n"):
        assert len(raw_line.encode()) <= 75
        raw_line.encode().decode()  # no broken characters
    assert any("पानी की आपूर्ति" in line for line in unfold(ics))


def test_all_day_and_multi_day():
    day = notice(time_phrase="", start="2026-12-20T00:00", end="", all_day=True, category="payment")
    lines = unfold(to_ics([("d", day)]))
    assert "DTSTART;VALUE=DATE:20261220" in lines and "DTEND;VALUE=DATE:20261221" in lines
    assert "TRIGGER:-PT6H" in lines

    rng = notice(time_phrase="", start="2026-12-18T00:00", end="2026-12-31T23:59")
    lines = unfold(to_ics([("r", rng)]))
    assert "DTSTART;VALUE=DATE:20261218" in lines and "DTEND;VALUE=DATE:20270101" in lines


def test_upcoming_skips_past_cancelled_and_undated():
    past = notice(time_phrase="", start="2026-12-15T10:00", end="2026-12-15T12:00")
    cancelled = notice()
    cancelled.status = CANCELLED
    undated = notice(time_phrase="", start="", end="")
    assert upcoming([notice(), past, cancelled, undated], AS_OF) == [0]


def test_notice_round_trip():
    n = notice()
    d = {**n.to_dict(), "n": 0, "timeline": "upcoming", "sources": []}
    back = Notice.from_dict(d)
    assert back.start == n.start and back.end - back.start == timedelta(hours=4)
    assert back.title_hi == n.title_hi
