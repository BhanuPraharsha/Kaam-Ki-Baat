"""Lambda handler helpers (no AWS calls)."""

import json
from decimal import Decimal

from handlers.common import UUID_RE, from_dynamo, to_dynamo
from handlers.create_upload import _safe_name
from handlers.get_job import handler as get_job


def test_dynamo_round_trip():
    value = {"confidence": 0.85, "ids": [3, 4], "text": "पानी बंद", "none": None, "nested": {"x": 1.0}}
    stored = to_dynamo(value)
    assert stored["confidence"] == Decimal("0.85")
    assert from_dynamo(stored) == {"confidence": 0.85, "ids": [3, 4], "text": "पानी बंद", "none": None, "nested": {"x": 1}}


def test_safe_name():
    assert _safe_name("WhatsApp Chat with Society.txt") == "WhatsApp Chat with Society.txt"
    assert _safe_name("../../etc/passwd.TXT") == "passwd.txt"
    assert _safe_name("chat.zip") == "chat.zip"
    assert _safe_name("photo.jpg") is None
    assert _safe_name("") is None
    assert _safe_name("ग्रुप.txt") == "_.txt"


def test_get_job_rejects_bad_id():
    resp = get_job({"pathParameters": {"jobId": "../../x"}}, None)
    assert resp["statusCode"] == 400
    assert json.loads(resp["body"])["error"]
    assert UUID_RE.match("530e06bb-90c2-49b7-ada2-785df61cefbb")


def _done_job():
    from kkb import IST
    from datetime import datetime
    from kkb.dates import validate
    from kkb.extractor import clean_notice

    as_of = datetime(2026, 12, 17, 21, 0, tzinfo=IST)
    raw = {"category": "water", "kind": "announcement", "title_en": "Water off", "title_hi": "पानी बंद",
           "time_phrase": "kal subah 10 se 2", "start": "2026-12-18T10:00", "end": "2026-12-18T14:00",
           "all_day": False, "affected_area": "Tower A", "action_en": "", "action_hi": "",
           "source_message_ids": [1], "confidence": 0.9}
    dated = validate(clean_notice(raw, {1}), as_of)
    undated = validate(clean_notice({**raw, "time_phrase": "", "start": "", "end": ""}, {1}), as_of)
    meta = {"SK": "META", "status": "DONE", "as_of": as_of.isoformat()}
    notices = [{**dated.to_dict(), "n": 0, "SK": "NOTICE#000"}, {**undated.to_dict(), "n": 1, "SK": "NOTICE#001"}]
    return meta, notices


JOB = "530e06bb-90c2-49b7-ada2-785df61cefbb"


def test_get_calendar(monkeypatch):
    import handlers.get_calendar as gc

    monkeypatch.setattr(gc, "load_job", lambda job_id: _done_job())
    resp = gc.handler({"pathParameters": {"jobId": JOB}, "queryStringParameters": {"lang": "hi"}}, None)
    assert resp["statusCode"] == 200 and resp["headers"]["Content-Type"].startswith("text/calendar")
    assert resp["body"].count("BEGIN:VEVENT") == 1 and "SUMMARY:पानी बंद" in resp["body"]
    assert f"UID:{JOB}-0@kaamkibaat" in resp["body"]

    one = gc.handler({"pathParameters": {"jobId": JOB}, "queryStringParameters": {"n": "0"}}, None)
    assert "SUMMARY:Water off" in one["body"] and 'filename="kaam-ki-baat-1.ics"' in one["headers"]["Content-Disposition"]
    assert gc.handler({"pathParameters": {"jobId": JOB}, "queryStringParameters": {"n": "1"}}, None)["statusCode"] == 404
    assert gc.handler({"pathParameters": {"jobId": JOB}, "queryStringParameters": {"n": "x"}}, None)["statusCode"] == 400


def test_make_audio_survives_polly_failure(monkeypatch):
    import handlers.process_export as pe
    from kkb.digest import Digest

    put = []
    monkeypatch.setattr(pe._s3, "put_object", lambda **kw: put.append(kw["Key"]))

    def fake_synth(text, lang):
        if lang == "en":
            raise RuntimeError("polly down")
        return b"mp3"

    monkeypatch.setattr(pe, "synthesize", fake_synth)
    _, _ = _done_job()
    from datetime import datetime
    from kkb import IST

    keys = pe._make_audio("bucket", JOB, Digest(as_of=datetime(2026, 12, 17, tzinfo=IST), horizon_hours=48))
    assert keys == {"hi": f"audio/{JOB}/hi.mp3"} and put == [f"audio/{JOB}/hi.mp3"]
