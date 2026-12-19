"""Faults found by the robustness audit (Dec 2026). Each test fails on the code before its fix. No AWS calls."""

import base64
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from kkb import IST
from kkb.anonymise import mask_text
from kkb.dates import resolve, validate
from kkb.errors import JobError
from kkb.extractor import clean_notice
from kkb.hindi import romanise
from kkb.models import CONFIRMED, Message
from kkb.parser import parse_export
from kkb.prefilter import classify

CHAT = (
    "17/12/26, 9:15 am - Ramesh: Kal subah 10 se 2 paani band rahega, Tower A\n"
    "17/12/26, 9:16 am - Sita: ok\n"
)
ANCHOR = datetime(2026, 12, 17, 9, 0, tzinfo=IST)
JOB = "530e06bb-90c2-49b7-ada2-785df61cefbb"


# ---------------------------------------------------------------- 1. encodings and broken files


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be", "utf-8-sig", "utf-8"])
def test_parse_any_notepad_encoding(encoding):
    """A chat re-saved in Windows Notepad is UTF-16 (with or without a BOM); it used to parse to zero messages."""
    ms = parse_export(CHAT.encode(encoding), "chat.txt")
    assert [m.sender for m in ms] == ["Ramesh", "Sita"]
    assert ms[0].text.startswith("Kal subah")


def test_parse_utf16_inside_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("__MACOSX/._WhatsApp Chat.txt", b"\x00\x05\x16\x07junk" * 1000)  # bigger than the chat
        zf.writestr("WhatsApp Chat.txt", CHAT.encode("utf-16"))
    assert len(parse_export(buf.getvalue(), "chat.zip")) == 2


@pytest.mark.parametrize(
    "data, code",
    [
        (b"this is not a zip", "bad_zip"),
        (b"PK\x03\x04 truncated", "bad_zip"),
    ],
)
def test_broken_zip_is_a_readable_error(data, code):
    with pytest.raises(JobError) as e:
        parse_export(data, "chat.zip")
    assert e.value.code == code and "zip" in str(e.value)


def test_zip_without_chat_and_zip_bomb(monkeypatch):
    import kkb.parser as parser

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("photo.jpg", b"x")
    with pytest.raises(JobError) as e:
        parse_export(buf.getvalue(), "chat.zip")
    assert e.value.code == "no_chat_in_zip"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("chat.txt", CHAT * 1000)
    monkeypatch.setattr(parser, "MAX_UNZIPPED_BYTES", 10_000)
    with pytest.raises(JobError) as e:
        parse_export(buf.getvalue(), "chat.zip")
    assert e.value.code == "too_large"


# ---------------------------------------------------------------- 2. phone numbers


@pytest.mark.parametrize(
    "text",
    [
        "call 098765 43210",
        "call 0124-4567890",
        "call +91-124-4567890",
        "call (011) 2345 6789",
        "call 987 654 3210",
        "call 98-765-43210",
        "call 0091 98765 43210",
        "call +91 98765-43210 now",
    ],
)
def test_phone_formats_are_masked(text):
    out = mask_text(text)
    assert "[phone]" in out and not any(ch.isdigit() for ch in out), out


@pytest.mark.parametrize(
    "text",
    ["Rs 1500 2000", "17/12/2026", "17-12-2026", "10-2 baje", "kal 10:30 se 12:30", "Flat C-402", "₹2,500 by 25 Dec",
     "1800-123-4567"],
)
def test_dates_prices_and_flats_are_not_masked(text):
    assert mask_text(text) == text


# ---------------------------------------------------------------- 3. Hindi script


def test_romanise_maps_only_known_words():
    assert romanise("कल सुबह १० से २ पानी बंद") .split() == "kal subah 10 se 2 paani band".split()
    assert romanise("फ़रवरी") .strip() == "february"  # nukta spelling
    assert romanise("नमस्ते सबको") == "नमस्ते सबको"  # unknown words untouched
    assert romanise("plain text") == "plain text"


@pytest.mark.parametrize(
    "phrase, start, end",
    [
        ("कल सुबह 10 से 2", (18, 10), (18, 14)),
        ("कल सुबह १० से २ बजे तक", (18, 10), (18, 14)),
        ("आज शाम 7 बजे", (17, 19), None),
        ("रात 11 से सुबह 5 तक", (17, 23), (18, 5)),
        ("परसों", (19, 0), None),
        ("रविवार", (20, 0), None),
        ("२५ दिसंबर", (25, 0), None),
    ],
)
def test_resolve_devanagari(phrase, start, end):
    r = resolve(phrase, ANCHOR)
    assert r is not None
    assert (r.start.day, r.start.hour) == start
    assert (end is None and r.end is None) or (r.end.day, r.end.hour) == end


def test_devanagari_notice_is_cross_checked():
    raw = {"category": "water", "kind": "announcement", "title_en": "Water off", "title_hi": "पानी बंद",
           "time_phrase": "कल सुबह 10 से 2", "start": "2026-12-18T10:00", "end": "2026-12-18T14:00",
           "all_day": False, "affected_area": "", "action_en": "", "action_hi": "", "source_message_ids": [1],
           "confidence": 0.9}
    assert validate(clean_notice(raw, {1}), ANCHOR).date_status == CONFIRMED


@pytest.mark.parametrize("text", ["कल पानी बंद", "बिजली कटौती", "कल मीटिंग", "पानी बंद", "स्कूल की छुट्टी"])
def test_prefilter_keeps_short_hindi_notices(text):
    """These were dropped as chit-chat (three words or fewer, no Latin signal word) before the model saw them."""
    assert classify(Message(1, ANCHOR, "A", text)) is None


# ---------------------------------------------------------------- 5. long chats: window, cap, deadline


def _chat(days: int, per_day: int, start: datetime) -> str:
    lines = []
    for d in range(days):
        day = start + timedelta(days=d)
        for i in range(per_day):
            lines.append(f"{day:%d/%m/%y}, {9 + i % 10}:{i % 60:02d} am - R{i}: Kal paani band rahega Tower {i}")
    return "\n".join(lines) + "\n"


class CountingModel:
    name = "fake"

    def __init__(self, fail=False):
        self.calls, self.fail = 0, fail
        self.seen = []

    def call(self, system, user):
        self.calls += 1
        self.seen.append(user)
        if self.fail:
            raise RuntimeError("model down")
        return []


@pytest.fixture
def no_cache(monkeypatch):
    for k in ("LLM_CACHE_DIR", "ANALYSE_DAYS", "MAX_CANDIDATES", "LLM_CHUNK_SIZE", "LLM_PARALLEL"):
        monkeypatch.delenv(k, raising=False)


def test_only_recent_days_go_to_the_model(no_cache):
    from kkb.pipeline import run

    data = _chat(60, 2, datetime(2026, 10, 19, tzinfo=IST))  # 19 Oct .. 17 Dec
    model = CountingModel()
    res = run(data, model)
    assert res.stats["messages"] == 120
    assert res.skipped_old == 58 and res.skipped_cap == 0  # 29 days * 2 messages before the 30-day window
    assert res.stats["kept_by_filter"] == 62
    assert res.stats["analysed_from"].startswith("2026-11-17")
    assert "19/10" not in "".join(model.seen)


def test_candidate_cap_keeps_the_newest(no_cache, monkeypatch):
    from kkb.pipeline import run

    monkeypatch.setenv("MAX_CANDIDATES", "10")
    res = run(_chat(3, 20, datetime(2026, 12, 15, tzinfo=IST)), CountingModel())
    assert res.skipped_old == 0 and res.skipped_cap == 50
    assert res.analysed_from.date().day == 17  # the 10 newest are all from the last day


def test_nothing_skipped_has_no_note(no_cache):
    from kkb.pipeline import run

    res = run(CHAT, CountingModel())
    assert res.stats["skipped_old"] == 0 and res.stats["analysed_from"] is None


def test_model_down_fails_the_job_instead_of_an_empty_digest(no_cache):
    from kkb.pipeline import run

    with pytest.raises(JobError) as e:
        run(CHAT, CountingModel(fail=True))
    assert e.value.code == "ai_unavailable"


def test_deadline_stops_new_model_calls(no_cache):
    import time

    from kkb.pipeline import run

    model = CountingModel()
    with pytest.raises(JobError):
        run(CHAT, model, deadline=time.monotonic() - 1)
    assert model.calls == 0


def test_not_a_whatsapp_export(no_cache):
    from kkb.pipeline import run

    with pytest.raises(JobError) as e:
        run(b"Dear diary,\nnothing happened today.\n", CountingModel(), filename="notes.txt")
    assert e.value.code == "not_whatsapp"


# ---------------------------------------------------------------- 6 + 7. job lifecycle (fake DynamoDB / S3)


class FakeTable:
    def __init__(self, status="PENDING"):
        self.item = {"PK": f"JOB#{JOB}", "SK": "META", "status": status, "ttl": 9999999999} if status else None
        self.writes = []

    def update_item(self, **kw):
        from botocore.exceptions import ClientError

        if "ConditionExpression" in kw and (not self.item or self.item["status"] != "PENDING"):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        names, values = kw["ExpressionAttributeNames"], kw["ExpressionAttributeValues"]
        for part in kw["UpdateExpression"].removeprefix("SET ").split(", "):
            k, v = part.split(" = ")
            self.item[names.get(k, k)] = values[v]
        self.writes.append(dict(self.item))
        return {"Attributes": dict(self.item)}

    def batch_writer(self):
        table = self

        class W:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def put_item(self, Item):
                table.writes.append(Item)

        return W()


@pytest.fixture
def lambda_env(monkeypatch, no_cache):
    import handlers.process_export as pe

    s3 = {"get": 0, "deleted": []}

    def get_object(Bucket, Key):
        s3["get"] += 1
        return {"Body": io.BytesIO(s3["body"])}

    monkeypatch.setattr(pe._s3, "get_object", get_object)
    monkeypatch.setattr(pe._s3, "delete_object", lambda Bucket, Key: s3["deleted"].append(Key))
    monkeypatch.setattr(pe, "make_provider", lambda: CountingModel())
    monkeypatch.setattr(pe, "_make_audio", lambda bucket, job_id, digest: {})
    return pe, s3


def test_job_is_claimed_once(lambda_env, monkeypatch):
    """S3 can deliver an event twice; the second delivery must not process the chat again."""
    pe, s3 = lambda_env
    table = FakeTable("PROCESSING")
    monkeypatch.setattr(pe, "table", lambda: table)
    s3["body"] = CHAT.encode()
    pe.process("b", f"uploads/{JOB}/chat.txt")
    assert s3["get"] == 0 and table.writes == []

    monkeypatch.setattr(pe, "table", lambda: FakeTable(None))  # job expired / never created
    pe.process("b", f"uploads/{JOB}/chat.txt")
    assert s3["get"] == 0


def test_job_done_with_heartbeat(lambda_env, monkeypatch):
    pe, s3 = lambda_env
    table = FakeTable()
    monkeypatch.setattr(pe, "table", lambda: table)
    s3["body"] = CHAT.encode()
    pe.process("b", f"uploads/{JOB}/chat.txt")
    assert table.item["status"] == "DONE" and "digest_en" in table.item
    assert all("updated_at" in w for w in table.writes if w.get("SK") == "META")
    assert s3["deleted"] == [f"uploads/{JOB}/chat.txt"]


@pytest.mark.parametrize(
    "body, code, shown",
    [
        (b"Dear diary,\nnothing happened.\n", "not_whatsapp", "No WhatsApp messages"),
        (b"not a zip", "bad_zip", "could not be opened"),
    ],
)
def test_job_failure_is_readable(lambda_env, monkeypatch, body, code, shown):
    pe, s3 = lambda_env
    table = FakeTable()
    monkeypatch.setattr(pe, "table", lambda: table)
    s3["body"] = body
    pe.process("b", f"uploads/{JOB}/chat.{'zip' if code == 'bad_zip' else 'txt'}")
    assert table.item["status"] == "FAILED" and table.item["error_code"] == code and shown in table.item["error"]
    assert s3["deleted"]  # the raw chat is deleted on failure too


def test_internal_errors_are_not_shown(lambda_env, monkeypatch):
    pe, s3 = lambda_env
    table = FakeTable()
    monkeypatch.setattr(pe, "table", lambda: table)

    def boom(*a, **k):
        raise ValueError("Invalid isoformat string: 'x' at /var/task/kkb/dates.py")

    monkeypatch.setattr(pe, "run", boom)
    s3["body"] = CHAT.encode()
    pe.process("b", f"uploads/{JOB}/chat.txt")
    assert table.item["error_code"] == "internal" and "isoformat" not in table.item["error"]


def test_handler_passes_a_deadline(lambda_env, monkeypatch):
    pe, _ = lambda_env
    got = []
    monkeypatch.setattr(pe, "process", lambda b, k, deadline=None: got.append((k, deadline)))

    class Ctx:
        def get_remaining_time_in_millis(self):
            return 600_000

    import time

    pe.handler({"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": "uploads/x/WhatsApp+Chat.txt"}}}]}, Ctx())
    (key, deadline), = got
    assert key == "uploads/x/WhatsApp Chat.txt"
    assert 600 - pe.RESERVE_SECONDS - 5 < deadline - time.monotonic() <= 600 - pe.RESERVE_SECONDS


def _iso(delta_minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=delta_minutes)).isoformat()


@pytest.mark.parametrize(
    "meta, status, code",
    [
        ({"status": "PROCESSING", "created_at": _iso(30), "updated_at": _iso(1)}, "PROCESSING", None),
        ({"status": "PROCESSING", "created_at": _iso(30), "updated_at": _iso(13)}, "FAILED", "timeout"),
        ({"status": "PROCESSING", "created_at": _iso(13)}, "FAILED", "timeout"),  # job written before heartbeats
        ({"status": "PENDING", "created_at": _iso(3)}, "PENDING", None),
        ({"status": "PENDING", "created_at": _iso(25)}, "FAILED", "upload_missing"),
        ({"status": "FAILED", "created_at": _iso(60), "error": "x", "error_code": "bad_zip"}, "FAILED", "bad_zip"),
        ({"status": "PROCESSING", "updated_at": "garbage"}, "PROCESSING", None),
    ],
)
def test_get_job_reports_dead_jobs(monkeypatch, meta, status, code):
    import handlers.get_job as gj

    monkeypatch.setattr(gj, "load_job", lambda job_id: ({**meta, "progress": {"stage": "extracting"}}, []))
    body = json.loads(gj.handler({"pathParameters": {"jobId": JOB}}, None)["body"])
    assert body["status"] == status and body.get("error_code") == code
    if code in ("timeout", "upload_missing"):
        assert body["error"] and "progress" not in body


# ---------------------------------------------------------------- handler input validation


@pytest.fixture
def upload_env(monkeypatch):
    import handlers.create_upload as cu

    puts = []
    monkeypatch.setattr(cu, "table", lambda: type("T", (), {"put_item": lambda self, Item: puts.append(Item)})())
    monkeypatch.setattr(cu._s3, "generate_presigned_post", lambda **kw: {"url": "https://s3", "fields": {"key": kw["Key"]}})
    return cu, puts


@pytest.mark.parametrize(
    "event",
    [
        {"body": "{not json"},
        {"body": "[]"},
        {"body": '"chat.txt"'},
        {"body": "123"},
        {"body": "null"},
        {"body": '{"filename": null}'},
        {"body": '{"filename": "photo.jpg"}'},
        {"body": '{"filename": ".txt"}'},
        {"body": "%%%", "isBase64Encoded": True},
    ],
)
def test_create_upload_rejects_bad_input(upload_env, event):
    cu, puts = upload_env
    resp = cu.handler(event, None)
    assert resp["statusCode"] == 400 and json.loads(resp["body"])["error"]
    assert puts == []


def test_create_upload_accepts_base64_body(upload_env):
    cu, puts = upload_env
    body = base64.b64encode(json.dumps({"filename": "WhatsApp Chat.zip"}).encode()).decode()
    resp = cu.handler({"body": body, "isBase64Encoded": True}, None)
    assert resp["statusCode"] == 201
    assert puts[0]["file_key"].endswith("/WhatsApp Chat.zip") and puts[0]["status"] == "PENDING"


@pytest.mark.parametrize("n, code", [("", 400), ("-1", 404), ("99999999999999999999", 404), ("1,2", 400), ("1.0", 400)])
def test_calendar_bad_n(monkeypatch, n, code):
    import handlers.get_calendar as gc
    from test_handlers import _done_job

    monkeypatch.setattr(gc, "load_job", lambda job_id: _done_job())
    assert gc.handler({"pathParameters": {"jobId": JOB}, "queryStringParameters": {"n": n}}, None)["statusCode"] == code


def test_calendar_unknown_or_unfinished_job(monkeypatch):
    import handlers.get_calendar as gc

    monkeypatch.setattr(gc, "load_job", lambda job_id: (None, []))
    assert gc.handler({"pathParameters": {"jobId": JOB}}, None)["statusCode"] == 404
    monkeypatch.setattr(gc, "load_job", lambda job_id: ({"status": "PROCESSING"}, []))
    assert gc.handler({"pathParameters": {"jobId": JOB}}, None)["statusCode"] == 404
    assert gc.handler({"pathParameters": {"jobId": "nope"}}, None)["statusCode"] == 400
    assert gc.handler({}, None)["statusCode"] == 400


# ---------------------------------------------------------------- 9. day ranges


@pytest.mark.parametrize(
    "phrase, first, last",
    [
        ("20 se 31 Dec", "2026-12-20", "2026-12-31"),  # was: 31 Dec only
        ("20-25 Dec", "2026-12-20", "2026-12-25"),  # was: 25 Dec only
        ("20 Dec to 25 Dec", "2026-12-20", "2026-12-25"),  # was: 20 Dec only
        ("1 Jan se 15 Jan tak", "2027-01-01", "2027-01-15"),
        ("28 Dec se 3 Jan", "2026-12-28", "2027-01-03"),
        ("from 20/12 to 25/12", "2026-12-20", "2026-12-25"),
        ("२० से ३१ दिसंबर तक", "2026-12-20", "2026-12-31"),
        ("31 Dec tak", None, "2026-12-31"),  # until a day: a deadline at the end of it
        ("pay by 25 Dec", None, "2026-12-25"),
    ],
)
def test_resolve_day_ranges(phrase, first, last):
    r = resolve(phrase, ANCHOR)
    assert (r.start.date().isoformat() if r.start else None) == first
    assert r.end.date().isoformat() == last and (r.end.hour, r.end.minute) == (23, 59)
    assert r.all_day == (first is not None)


def test_two_dates_without_a_range_word_are_not_a_range():
    r = resolve("25 Dec aur 1 Jan ko party", ANCHOR)
    assert r.start.date().isoformat() == "2026-12-25" and r.end is None


def test_time_range_across_two_dates():
    r = resolve("20 Dec 10 am se 22 Dec 6 pm", ANCHOR)
    assert (r.start.day, r.start.hour, r.end.day, r.end.hour) == (20, 10, 22, 18)


def test_range_notice_keeps_its_end_in_calendar_and_digest():
    from kkb.digest import line_en
    from kkb.ics import to_ics

    raw = {"category": "school", "kind": "announcement", "title_en": "Schools closed", "title_hi": "स्कूल बंद",
           "time_phrase": "20 se 31 Dec", "start": "2026-12-20T00:00", "end": "2026-12-31T23:59", "all_day": True,
           "affected_area": "", "action_en": "", "action_hi": "", "source_message_ids": [1], "confidence": 0.9}
    n = validate(clean_notice(raw, {1}), ANCHOR)
    assert n.date_status == CONFIRMED and n.end.day == 31
    assert "20 Dec – Thu 31 Dec" in line_en(n, ANCHOR)
    body = to_ics([("u@x", n)])
    assert "DTSTART;VALUE=DATE:20261220" in body and "DTEND;VALUE=DATE:20270101" in body
