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
