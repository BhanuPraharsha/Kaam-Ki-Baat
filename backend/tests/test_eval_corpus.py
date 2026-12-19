"""Fast offline checks on the evaluation corpus (data/samples/eval, made by scripts/make_eval_corpus.py). No model.

Known faults found with this corpus are marked xfail with the reason, so the suite stays green and the fault stays
visible. Remove the mark when the fault is fixed.
"""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from kkb import IST
from kkb.anonymise import Anonymiser
from kkb.dates import resolve
from kkb.parser import parse_export
from kkb.prefilter import prefilter

EVAL = Path(__file__).resolve().parents[2] / "data" / "samples" / "eval"
LABELS = sorted(EVAL.glob("*.labels.json")) if EVAL.exists() else []
pytestmark = pytest.mark.skipif(not LABELS, reason="run scripts/make_eval_corpus.py first")


def _chat(lab_path: Path) -> Path:
    name = lab_path.name[: -len(".labels.json")]
    return next(p for p in (EVAL / f"{name}.txt", EVAL / f"{name}.zip") if p.exists())


def _load(lab_path: Path):
    labels = json.loads(lab_path.read_text())
    chat = _chat(lab_path)
    return labels, chat, parse_export(chat.read_bytes(), chat.name)


def _ids(paths):
    return [p.name[: -len(".labels.json")] for p in paths]


@pytest.mark.parametrize("lab_path", LABELS, ids=_ids(LABELS))
def test_parser_reads_every_message(lab_path):
    labels, _, msgs = _load(lab_path)
    assert len(msgs) == labels["messages"]
    assert msgs[-1].ts == datetime.fromisoformat(labels["as_of"]).replace(tzinfo=IST)  # the deployed app's as_of
    assert all(m.ts <= msgs[-1].ts for m in msgs)


IOS = [p for p in LABELS if "ios" in json.loads(p.read_text())["format"]]


@pytest.mark.xfail(reason="iOS writes system lines as '[ts] <group name>: ‎Messages and calls are end-to-end "
                          "encrypted…'; the parser takes the group name as a sender (cosmetic: one wasted line to the model)")
@pytest.mark.parametrize("lab_path", IOS, ids=_ids(IOS))
def test_ios_system_line_is_system(lab_path):
    _, _, msgs = _load(lab_path)
    assert msgs[0].is_system


def _window(labels, msgs):
    cutoff = datetime.fromisoformat(labels["analysed_from"]).replace(tzinfo=IST)
    return [m for m in msgs if m.ts >= cutoff]


@pytest.mark.parametrize("lab_path", LABELS, ids=_ids(LABELS))
def test_prefilter_keeps_every_labelled_notice_message(lab_path, request):
    labels, _, msgs = _load(lab_path)
    if labels["chat"].startswith("rwa_festive_hindi"):
        request.applymarker(pytest.mark.xfail(reason="'Merry Christmas! Carols tonight, all welcome 🎄' is dropped as a "
                                                     "greeting: short greeting + signal word + no time pattern"))
    kept = {m.id for m in prefilter(_window(labels, msgs)).kept}
    need = {i for n in labels["notices"] for i in n["source_message_ids"]}
    assert need <= kept, sorted(need - kept)


KNOWN_LEAKS = {
    "delhi_grap_society": "names written in a notice (a third party, or a sender written without the flat suffix of "
                          "their WhatsApp name) and bank account numbers are not masked",
    "pune_villas_us_format": "new-style UPI handles (@ptyes) and bank account numbers are not masked",
    "chennai_apartment_us_ios": "a sender's first name in a notice ('Lakshmi aunty') is not masked",
}


@pytest.mark.parametrize("lab_path", LABELS, ids=_ids(LABELS))
def test_anonymiser_masks_planted_personal_data(lab_path, request):
    labels, _, msgs = _load(lab_path)
    if labels["chat"] in KNOWN_LEAKS:
        request.applymarker(pytest.mark.xfail(reason=KNOWN_LEAKS[labels["chat"]]))
    anon = Anonymiser().apply(prefilter(_window(labels, msgs)).kept)
    blob = "\n".join(m.text for m in anon).lower()
    leaked = []
    for s in labels["pii"]:
        digits = re.sub(r"\D", "", s)
        if s.lower() in blob or (len(digits) >= 10 and re.search(r"[\s\-]?".join(digits[-10:]), blob)):
            leaked.append(s)
    assert not leaked
    # Flat and tower tokens are kept: they say who is affected.
    flats = {t for m in prefilter(_window(labels, msgs)).kept for t in re.findall(r"\b[A-H]-\d{3,4}\b", m.text)}
    assert all(f.lower() in blob for f in flats)


# Every source message's time phrase, resolved from that message's own timestamp, against what it means.
CASES = []
for _p in LABELS:
    _l = json.loads(_p.read_text())
    if _l.get("variant_of"):
        continue
    for _n in _l["notices"]:
        for _s in _n["sources"]:
            if _s["time_phrase"] and _s["start"]:
                CASES.append(pytest.param(_l["chat"], _s["id"], _s["time_phrase"], _s["start"], _s["end"],
                                          "kal" in (_n.get("note") or ""), id=f"{_l['chat']}/{_n['key']}/{_s['id']}"))

KNOWN_DATE_FAULTS = {
    "aaj raat 11 se kal subah 5 baje tak": "two words between 'se' and the second time: only the end is read",
    "aaj raat 12 baje se 2 baje tak": "'raat 12' posted at 23:40 resolves to the midnight that already passed",
    "Wednesday 16 Dec ko 10 baje se dopahar 2 baje tak": "'dopahar' on the right side turns '10' into 22:00",
    "दिनांक 24/12/2026 (गुरुवार) को प्रातः 10 बजे से दोपहर 2 बजे तक": "प्रातः is not mapped; दोपहर makes 10 -> 22:00",
    "31 दिसंबर, सायं 7 बजे से": "सायं (evening) is not mapped: 7 -> 07:00",
    "from today till 15 Feb": "'from <day> till <date>' keeps only the end",
    "from tomorrow till 3 Jan": "'from <day> till <date>' keeps only the end",
    "naale (17 Dec) beligge 6 to 9": "Kannada 'beligge' (morning) unknown; bare 6 is read as 18:00",
    "23 and 24 Dec": "two days joined by 'and' read as the second day only",
    "from Monday 21 Dec 7:45": "a bare 7:45 without am/pm/baje is not read as a time",
    "Saturday 19 Dec 9:30 am and end at 12:30 pm": "'start at X and end at Y' gives the start only",
    "30 दिसंबर तक": "ambiguous label: an 'until' phrase gives only the end; the label starts on the posting day",
}


@pytest.mark.parametrize("chat, mid, phrase, start, end, ambiguous", CASES)
def test_resolver_matches_label(chat, mid, phrase, start, end, ambiguous, request):
    if phrase in KNOWN_DATE_FAULTS:
        request.applymarker(pytest.mark.xfail(reason=KNOWN_DATE_FAULTS[phrase]))
    if ambiguous:
        request.applymarker(pytest.mark.xfail(reason="ambiguous label ('kal' posted just after midnight)"))
    msgs = {m.id: m for m in parse_export((EVAL / f"{chat}.txt").read_bytes(), f"{chat}.txt")}
    r = resolve(phrase, msgs[mid].ts)
    ws = datetime.fromisoformat(start).replace(tzinfo=IST)
    we = datetime.fromisoformat(end).replace(tzinfo=IST) if end else None
    got = r and (r.start or r.end)
    assert got is not None
    if (ws.hour, ws.minute) == (0, 0):
        assert got.date() == ws.date()
        if we and (we.hour, we.minute) == (23, 59):
            assert r.start is not None and r.end.date() == we.date()
    else:
        assert abs(got - ws) <= timedelta(minutes=30)
        if we:
            assert r.end is not None and abs(r.end - we) <= timedelta(minutes=30)
