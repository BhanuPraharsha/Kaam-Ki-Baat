from datetime import datetime

import pytest

from kkb import IST
from kkb.anonymise import Anonymiser, mask_text
from kkb.dates import resolve, validate
from kkb.digest import build_digest, timeline
from kkb.extractor import clean_notice
from kkb.merge import merge
from kkb.models import CANCELLED, CONFIRMED, NEEDS_REVIEW, Message
from kkb.parser import parse_export
from kkb.prefilter import classify

ANCHOR = datetime(2026, 12, 17, 21, 15, tzinfo=IST)  # Thu 17 Dec 2026, 9:15 PM


def dt(day, h=0, m=0):
    return datetime(2026, 12, day, h, m, tzinfo=IST)


def msg(text, id=1, ts=ANCHOR, sender="A"):
    return Message(id, ts, sender, text)


# ---------------------------------------------------------------- parser


def test_parse_android_multiline_and_system():
    raw = (
        "17/12/26, 9:15 am - Messages and calls are end-to-end encrypted.\n"
        "17/12/26, 9:16 am - Sharma Ji C-402: Kal subah 10 se 2\npaani band rahega\n"
        "17/12/26, 9:17 pm - Neha: <Media omitted>\n"
    )
    ms = parse_export(raw)
    assert [m.is_system for m in ms] == [True, False, False]
    assert ms[1].text == "Kal subah 10 se 2\npaani band rahega"
    assert ms[1].sender == "Sharma Ji C-402"
    assert ms[2].ts == dt(17, 21, 17) and ms[2].is_media


def test_parse_ios_with_invisible_marks_and_narrow_space():
    raw = "‎[17/12/26, 9:15:32 PM] Sharma Ji: ‎Kal meeting hai\n"
    (m,) = parse_export(raw)
    assert m.ts == dt(17, 21, 15, ) .replace(second=32)
    assert m.text == "Kal meeting hai"


def test_parse_zip_bytes():
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("WhatsApp Chat with Society.txt", "17/12/26, 9:16 am - A: hello there friends\n")
    (m,) = parse_export(buf.getvalue(), "chat.zip")
    assert m.text == "hello there friends"


# ---------------------------------------------------------------- prefilter


@pytest.mark.parametrize(
    "text,reason",
    [
        ("Good morning all 🌞", "greeting"),
        ("Merry Christmas in advance 🎄", "greeting"),
        ("🙏🙏", "emoji_only"),
        ("This message was deleted", "deleted"),
        ("Haan wahi toh", "chit_chat"),
        ("https://youtu.be/abc", "link_only"),
    ],
)
def test_prefilter_drops_noise(text, reason):
    assert classify(msg(text)) == reason


@pytest.mark.parametrize(
    "text",
    [
        "Kal subah 10 se 2 paani band rahega",
        "GM all, kal paani band hai Tower A mein",
        "Maintenance dues last date 20 Dec",
        "Lift 2 Friday 10 am se 1 pm band",
        "GRAP Stage 4 lagu ho gaya hai",
    ],
)
def test_prefilter_keeps_notices(text):
    assert classify(msg(text)) is None


# ---------------------------------------------------------------- anonymiser


def test_mask_text():
    out = mask_text("Call Raju 98100 77889 or +91-9999012345, pay greenvalley@okaxis, mail a.b@x.com")
    assert "98100" not in out and "9999012345" not in out
    assert "[upi]" in out and "[email]" in out


def test_anonymiser_keeps_flat_and_replaces_names_in_text():
    ms = [msg("hi", 1, sender="Anita Kapoor B-1104"), msg("register with Anita Kapoor B-1104", 2, sender="Raj")]
    a = Anonymiser().apply(ms)
    assert a[0].sender == "Resident 1 (B-1104)"
    assert "Anita" not in a[1].text and "Resident 1 (B-1104)" in a[1].text


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    "phrase,start,end,all_day",
    [
        ("kal subah 10 se 2", dt(18, 10), dt(18, 14), False),
        ("kal 10-2", dt(18, 10), dt(18, 14), False),
        ("parso 11 to 3", dt(19, 11), dt(19, 15), False),
        ("24 Dec shaam 7 baje", dt(24, 19), None, False),
        ("24/12 7pm", dt(24, 19), None, False),
        ("Friday 10 am se 1 pm", dt(18, 10), dt(18, 13), False),
        ("10 to 11 am", dt(18, 10), dt(18, 11), False),
        ("20 Dec", dt(20), None, True),
        ("kal se", dt(18), None, True),
        ("shanivar", dt(19), None, True),
        ("kal dopahar 2 baje tak", None, dt(18, 14), False),
    ],
)
def test_resolve(phrase, start, end, all_day):
    r = resolve(phrase, ANCHOR)
    assert (r.start, r.end, r.all_day) == (start, end, all_day)


def test_resolve_overnight_and_new_year():
    r = resolve("aaj raat 11 se subah 5", ANCHOR)
    assert (r.start, r.end) == (dt(17, 23), dt(18, 5))
    assert resolve("2 Jan", ANCHOR).start == datetime(2027, 1, 2, tzinfo=IST)


def test_resolve_nothing():
    assert resolve("", ANCHOR) is None
    assert resolve("please note", ANCHOR) is None


def _notice(**kw):
    raw = {
        "category": "water", "kind": "announcement", "title_en": "Water supply off", "title_hi": "पानी बंद",
        "time_phrase": "kal subah 10 se 2", "start": "2026-12-18T10:00", "end": "2026-12-18T14:00",
        "all_day": False, "affected_area": "Tower A", "action_en": "Store water", "action_hi": "पानी भर लें",
        "source_message_ids": [1], "confidence": 0.9,
    }
    raw.update(kw)
    return clean_notice(raw, {1, 2, 3, 4})


def test_validate_agree_and_disagree():
    n = validate(_notice(), ANCHOR)
    assert n.date_status == CONFIRMED and n.start == dt(18, 10)
    wrong = validate(_notice(start="2026-12-17T10:00", end="2026-12-17T14:00"), ANCHOR)
    assert wrong.date_status == NEEDS_REVIEW and wrong.start == dt(18, 10)  # code wins


def test_clean_notice_rejects_unknown_ids_and_coerces_enums():
    assert _notice(source_message_ids=[99]) is None
    n = _notice(category="plumbing", kind="whatever")
    assert n.category == "other" and n.kind == "announcement"


# ---------------------------------------------------------------- merge + digest


def test_merge_repeat_and_cancellation():
    a = validate(_notice(source_message_ids=[1]), ANCHOR)
    b = validate(_notice(source_message_ids=[2], kind="reminder"), ANCHOR)
    c = validate(_notice(source_message_ids=[3], kind="cancellation", time_phrase="", start="", end=""), ANCHOR)
    out = merge([a, b, c])
    assert len(out) == 1
    assert out[0].source_message_ids == [1, 2, 3]
    assert out[0].status == CANCELLED


def test_digest_window_and_rendering():
    soon = validate(_notice(), ANCHOR)
    later = validate(_notice(time_phrase="24 Dec shaam 7 baje", start="2026-12-24T19:00", end="", category="event",
                             affected_area="", source_message_ids=[2]), ANCHOR)
    d = build_digest([soon, later], ANCHOR)
    assert d.items == [soon]
    assert d.lines_en[0].startswith("Tomorrow (Fri 18 Dec), 10 AM–2 PM — Tower A: Water supply off")
    assert d.lines_hi[0].startswith("कल सुबह 10 बजे से दोपहर 2 बजे तक")


def test_old_ongoing_notice_stays_out_of_digest():
    """Bug 2026-12-18: a rule posted on 30 Oct, 'from 1 Nov', with an end date after as_of was in 'Next 2 days'."""
    posted = datetime(2026, 10, 30, 18, 0, tzinfo=IST)
    old = validate(_notice(category="maintenance", time_phrase="", start="2026-11-01T00:00", end="2026-12-31T23:59",
                           affected_area="", title_en="Dahi portion reduced"), posted)
    assert timeline(old, ANCHOR) == "ongoing"
    assert build_digest([old], ANCHOR).items == []

    # The same rule posted yesterday is news.
    fresh = validate(_notice(category="maintenance", time_phrase="", start="2026-11-01T00:00", end="2026-12-31T23:59",
                             affected_area="", title_en="Dahi portion reduced"), dt(16, 20))
    d = build_digest([fresh], ANCHOR)
    assert d.items == [fresh]
    assert d.lines_en[0].startswith("Sun 01 Nov – Thu 31 Dec — Dahi portion reduced")
    assert d.lines_hi[0].startswith("1 नवंबर से 31 दिसंबर तक")


def test_timeline_and_whole_day():
    past = validate(_notice(time_phrase="", start="2026-12-15T10:00", end="2026-12-15T14:00"), dt(14, 9))
    undated_old = validate(_notice(time_phrase="", start="", end=""), datetime(2026, 7, 20, 9, 0, tzinfo=IST))
    undated_new = validate(_notice(time_phrase="", start="", end=""), dt(16, 9))
    assert timeline(past, ANCHOR) == "past"
    assert timeline(undated_old, ANCHOR) == "past"
    assert timeline(undated_new, ANCHOR) == "undated"
    assert timeline(validate(_notice(), ANCHOR), ANCHOR) == "upcoming"
    # 00:00-23:59 on one day reads as the day, not "12 AM-11:59 PM"
    gate = validate(_notice(time_phrase="", start="2026-12-18T00:00", end="2026-12-18T23:59", affected_area=""),
                    ANCHOR)
    assert build_digest([gate], ANCHOR).lines_en[0].startswith("Tomorrow (Fri 18 Dec) — Water supply off")


@pytest.mark.parametrize(
    "a,b,compatible",
    [("Tower A and Tower B", "A, B", True), ("A & B", "Tower B", True), ("Tower C", "Tower A", False),
     ("D-701", "Tower D", True), ("", "Tower C", True)],
)
def test_area_compatibility(a, b, compatible):
    from kkb.merge import _areas_compatible

    assert _areas_compatible(_notice(affected_area=a), _notice(affected_area=b)) is compatible


def test_cancellation_across_mislabelled_category():
    png = validate(_notice(category="gas", affected_area="Tower D", source_message_ids=[1],
                           time_phrase="kal 18 Dec subah 10 se 5", start="2026-12-18T10:00", end="2026-12-18T17:00"), ANCHOR)
    cancel = validate(_notice(category="maintenance", kind="cancellation", affected_area="Tower D",
                              source_message_ids=[2], time_phrase="kal", start="2026-12-18T00:00", end=""), ANCHOR)
    (out,) = merge([png, cancel])
    assert out.status == CANCELLED and out.category == "gas"


def test_postponed_agm_does_not_cancel_party():
    agm = validate(_notice(category="event", title_en="AGM Meeting", affected_area="Clubhouse", source_message_ids=[1],
                           time_phrase="Sunday 20 Dec 11 am", start="2026-12-20T11:00", end=""), ANCHOR)
    party = validate(_notice(category="event", title_en="Christmas & New Year Party", affected_area="clubhouse",
                             source_message_ids=[2], time_phrase="24 Dec shaam 7 baje", start="2026-12-24T19:00",
                             end=""), ANCHOR)
    off = validate(_notice(category="event", kind="cancellation", title_en="Sunday AGM postponed",
                           affected_area="Society-wide", source_message_ids=[3], time_phrase="", start="", end=""), ANCHOR)
    out = {n.title_en: n for n in merge([agm, party, off])}
    assert out["AGM Meeting"].status == CANCELLED
    assert out["Christmas & New Year Party"].status != CANCELLED
    assert len(out) == 2


def test_area_label():
    from kkb.merge import area_label

    assert area_label("Tower A and Tower B") == "Tower A, B"
    assert area_label("Society-wide") is None and area_label("Clubhouse") is None
    assert area_label("Tower D flats", hindi=True) == "टावर D"


def test_cancellation_needs_textual_evidence():
    from kkb.extractor import _fix_kind

    invented = _notice(kind="cancellation", title_en="Water supply interruption postponed", source_message_ids=[1])
    _fix_kind(invented, {1: "Reminder: kal 10 se 2 water supply band rahegi (Tower A & B)."})
    assert invented.kind == "reminder"
    missed = _notice(kind="announcement", title_en="IGL visit", category="gas", source_message_ids=[2])
    _fix_kind(missed, {2: "IGL ka kal ka visit cancel ho gaya hai Tower D ke liye"})
    assert missed.kind == "cancellation"


def test_locate_finds_messages_from_quotes():
    from kkb.extractor import locate

    msgs = [
        msg("Mega Winter Sale! Flat 50% off on blankets", id=221),
        msg("Attention ⚠️ GRAP Stage 4 lagu ho gaya hai. Kal se koi bhi construction allowed nahi", id=231),
        msg("Kal subah 10 se 2 paani band rahega, Tower A aur B", id=319),
        msg("FWD: Kal subah 10 se 2 paani band rahega, Tower A aur B", id=343),
        msg("कल सुबह टावर C में पानी नहीं आएगा, कृपया भर लें", id=350),
    ]
    # exact (case, punctuation and emoji ignored)
    assert locate(["GRAP stage 4 lagu ho gaya hai."], msgs) == ([231], 0)
    # a repost: the same words in two messages link both
    assert locate(["kal subah 10 se 2 paani band rahega"], msgs) == ([319, 343], 0)
    # Devanagari words stay whole
    assert locate(["टावर C में पानी नहीं आएगा"], msgs) == ([350], 0)
    # small slip by the model (one word changed) still finds the one message
    assert locate(["Kal se koi bhi construction allowed nahi hai"], msgs) == ([231], 0)
    # too short, or not in the chat at all -> nothing
    assert locate(["kal subah"], msgs) == ([], 1)
    assert locate(["water supply will be stopped tomorrow"], msgs) == ([], 1)


def test_extract_uses_quotes_not_model_ids():
    """The model used to cite neighbouring message numbers (GRAP -> a sale ad; 'AGM postponed' -> an unrelated
    message, so the postponement was not read as a cancellation). Now it only quotes; code finds the message."""
    from kkb.extractor import extract_notices

    msgs = [
        msg("Mega Winter Sale! Flat 50% off on blankets", id=221),
        msg("Dear residents, Sunday 20 Dec ko AGM hai, clubhouse mein 11 am.", id=75),
        msg("Update: Sunday ki AGM postpone ho gayi hai, nayi date jaldi batayenge.", id=369),
    ]

    class Model:
        name = "fake"

        def call(self, system, user):
            assert "#369" not in user and "369" not in user  # no message numbers in the prompt
            return [
                {**_RAW, "category": "event", "kind": "update", "title_en": "AGM postponed",
                 "quotes": ["Sunday ki AGM postpone ho gayi hai"]},
                {**_RAW, "title_en": "Invented notice", "quotes": ["paani band rahega kal subah"]},
            ]

    notices, stats = extract_notices(msgs, Model())
    assert [n.source_message_ids for n in notices] == [[369]]
    assert notices[0].kind == "cancellation"  # the located message says "postpone"
    assert stats["unlocated_notices"] == 1  # nothing in the chat backs the invented one


_RAW = {
    "category": "water", "kind": "announcement", "title_en": "x", "title_hi": "x", "time_phrase": "", "start": "",
    "end": "", "all_day": False, "affected_area": "", "action_en": "", "action_hi": "", "quotes": [],
    "confidence": 0.9,
}
