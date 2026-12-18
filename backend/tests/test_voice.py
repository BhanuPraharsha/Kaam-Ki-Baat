import io
from datetime import datetime

from kkb import IST
from kkb.dates import validate
from kkb.digest import Digest, build_digest
from kkb.extractor import clean_notice
from kkb.models import CANCELLED, NEEDS_REVIEW
from kkb.voice import POLLY_MAX_CHARS, speech_text, synthesize

AS_OF = datetime(2026, 12, 17, 21, 0, tzinfo=IST)


def notice(**kw):
    raw = {"category": "water", "kind": "announcement", "title_en": "Water supply off", "title_hi": "पानी बंद",
           "time_phrase": "kal subah 10 se 2", "start": "2026-12-18T10:00", "end": "2026-12-18T14:00",
           "all_day": False, "affected_area": "Tower A", "action_en": "Store water", "action_hi": "पानी भर लें",
           "source_message_ids": [1], "confidence": 0.9}
    raw.update(kw)
    return validate(clean_notice(raw, {1}), AS_OF)


def test_speech_is_built_from_notice_fields():
    water = notice()
    lift = notice(category="lift", title_en="Lift maintenance", title_hi="लिफ़्ट मरम्मत", time_phrase="",
                  start="2026-12-19T00:00", end="", all_day=True, affected_area="")
    lift.status, lift.date_status = CANCELLED, NEEDS_REVIEW
    d = build_digest([water, lift], AS_OF)

    en = speech_text(d, "en")
    assert "First: Tomorrow, Friday 18 December, 10 AM to 2 PM. Tower A. Water supply off. Store water." in en
    assert "Second: Cancelled. Saturday 19 December. Lift maintenance. Please check the original message." in en
    hi = speech_text(d, "hi")
    assert "पहली बात: कल सुबह 10 बजे से दोपहर 2 बजे तक। टावर A। पानी बंद। पानी भर लें।" in hi
    assert "दूसरी बात: यह रद्द हो गया है।" in hi and "कृपया मूल संदेश देख लें।" in hi


def test_speech_text_empty_and_limit():
    assert "कोई ज़रूरी सूचना नहीं" in speech_text(Digest(as_of=AS_OF, horizon_hours=48), "hi")
    many = [notice(title_hi="क" * 900, title_en="x" * 900) for _ in range(6)]
    d = Digest(as_of=AS_OF, horizon_hours=48, items=many)
    assert len(speech_text(d, "hi")) <= POLLY_MAX_CHARS


def test_synthesize_calls_polly_with_kajal():
    calls = {}

    class FakePolly:
        def synthesize_speech(self, **kw):
            calls.update(kw)
            return {"AudioStream": io.BytesIO(b"ID3mp3")}

    assert synthesize("नमस्ते", "hi", client=FakePolly()) == b"ID3mp3"
    assert calls["VoiceId"] == "Kajal" and calls["Engine"] == "neural" and calls["LanguageCode"] == "hi-IN"
