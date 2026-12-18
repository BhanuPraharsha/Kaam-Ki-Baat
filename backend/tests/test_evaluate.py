from datetime import datetime

from kkb import IST
from kkb.dates import validate
from kkb.evaluate import evaluate
from kkb.extractor import clean_notice
from kkb.models import CANCELLED

AS_OF = datetime(2026, 12, 17, 21, 0, tzinfo=IST)


def notice(ids, **kw):
    raw = {"category": "water", "kind": "announcement", "title_en": "Water off", "title_hi": "पानी बंद",
           "time_phrase": "", "start": "2026-12-18T10:00", "end": "2026-12-18T14:00", "all_day": False,
           "affected_area": "Tower A", "action_en": "", "action_hi": "", "source_message_ids": ids, "confidence": 0.9}
    raw.update(kw)
    return validate(clean_notice(raw, set(range(1, 100))), AS_OF)


LABELS = {"notices": [
    {"key": "water", "category": "water", "area": "A", "start": "2026-12-18T10:00", "end": "2026-12-18T14:00",
     "status": "active", "in_digest": True, "source_message_ids": [10, 11]},
    {"key": "agm", "category": "event", "area": "", "start": "2026-12-20T11:00", "end": None,
     "status": "cancelled", "in_digest": False, "source_message_ids": [20, 21]},
    {"key": "dues", "category": "payment", "area": "", "start": "2026-12-20T00:00", "end": None,
     "status": "active", "in_digest": True, "source_message_ids": [30]},
]}


def test_matching_and_scores():
    water = notice([11])
    agm = notice([20], category="event", start="2026-12-20T11:00", end="", affected_area="")  # status wrong
    extra = notice([50], title_en="Complaint about lift")
    rep = evaluate([water, agm, extra], digest_items=[water, extra], kept_ids={10, 11, 20, 21}, labels=LABELS)
    s = rep.summary()
    assert (len(rep.matches), [m["key"] for m in rep.missed], rep.extra) == (2, ["dues"], [extra])
    assert s["precision"] == round(2 / 3, 3) and s["recall"] == round(2 / 3, 3)
    assert s["date_accuracy"] == 1.0 and s["status_accuracy"] == 0.5 and s["area_accuracy"] == 1.0
    assert (rep.digest_tp, rep.digest_predicted, rep.digest_labelled) == (1, 2, 2)
    assert s["filter_recall"] == 0.8  # message 30 was dropped by the filter

    agm.status = CANCELLED
    assert evaluate([water, agm], [], set(), LABELS).summary()["status_accuracy"] == 1.0


def test_whole_day_label_only_checks_the_day():
    dues = notice([30], category="payment", start="2026-12-20T09:00", end="", affected_area="")
    assert evaluate([dues], [], set(), LABELS).matches[0].date_ok
