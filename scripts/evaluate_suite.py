"""Accuracy of the whole app on the labelled evaluation corpus (data/samples/eval/, made by make_eval_corpus.py).

Two ways to run it:

    python scripts/evaluate_suite.py                    # local pipeline, live model (LLM_PROVIDER from backend/.env)
    python scripts/evaluate_suite.py --api API_URL      # the DEPLOYED app: upload -> S3 -> Lambda -> GET /jobs/{id}
    python scripts/evaluate_suite.py --only hostel_college --only rwa_festive_hindi_zip
    python scripts/evaluate_suite.py --extra data/samples/society_dec.txt     # also score another labelled chat
    python scripts/evaluate_suite.py --cached           # local only: reuse LLM_CACHE_DIR answers (not a measurement)
    LLM_PROVIDER=none python scripts/evaluate_suite.py  # plumbing check without any model (recall ~0)

Scoring is kkb.evaluate (a found notice matches a labelled one when they cite the same source message). The API mode
converts the job's notices back with Notice.from_dict and the digest with digest_notice_ids, so it measures exactly
what a resident sees. Pre-filter recall is computed locally in both modes (same code; the API does not return the
ids of kept messages). Output: per-chat table, totals, breakdowns (category, kind, language, date form, situation,
group, distractor type), and every miss / extra / wrong field with the source message and what came back, tagged
with the most likely root cause. Everything is also written to --out (default eval-out/, JSON per chat + summary).

The model cache (LLM_CACHE_DIR in backend/.env) is ignored unless --cached: an accuracy number must come from fresh
model calls. The mode is printed at the top and stored in the JSON.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend" / "src"))

from kkb import IST  # noqa: E402
from kkb.cli import _load_env  # noqa: E402
from kkb.evaluate import evaluate  # noqa: E402
from kkb.extractor import _CANCEL  # noqa: E402
from kkb.models import CANCELLED, Notice  # noqa: E402
from kkb.parser import parse_export  # noqa: E402
from kkb.prefilter import prefilter  # noqa: E402

EVAL_DIR = ROOT / "data" / "samples" / "eval"


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.0f}%" if b else "-"


def dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s).replace(tzinfo=IST) if s else None


def fmt_when(n: Notice) -> str:
    first = n.start or n.end
    if not first:
        return "no date"
    s = first.astimezone(IST).strftime("%a %d %b %H:%M")
    if n.start and n.end:
        s += " → " + n.end.astimezone(IST).strftime("%d %b %H:%M")
    elif n.end and not n.start:
        s = "until " + s
    return s


def label_when(lab: dict) -> str:
    if not lab.get("start"):
        return "no date"
    return lab["start"].replace("T", " ") + (f" → {lab['end'].replace('T', ' ')}" if lab.get("end") else "")


# ------------------------------------------------------------------------------------------------ runners


def run_local(chat: Path, labels: dict) -> dict:
    from kkb.extractor import make_provider
    from kkb.pipeline import run

    provider = make_provider()
    as_of = dt(labels.get("as_of"))
    t0 = time.monotonic()
    res = run(chat.read_bytes(), provider, filename=chat.name, as_of=as_of)
    return {
        "notices": res.notices, "digest": res.digest.items, "stats": res.stats, "seconds": round(time.monotonic() - t0, 1),
        "as_of": res.digest.as_of.isoformat(), "digest_en": res.digest.text_en,
        "model": f"{provider.name}:{getattr(provider, 'model', getattr(provider, 'model_id', ''))}",
    }


def _http(url, data=None, headers=None, method=None, timeout=60):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _multipart(fields: dict, filename: str, content: bytes) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n\r\n'.encode()
                 + content + b"\r\n")
    return b"".join(parts) + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def check_ics(body: str) -> tuple[int, list[str]]:
    """(events, problems) - a small RFC 5545 sanity check: structure, DTSTART < DTEND, CRLF."""
    probs = []
    if not body.startswith("BEGIN:VCALENDAR") or "END:VCALENDAR" not in body:
        probs.append("not a VCALENDAR")
    if "\r\n" not in body:
        probs.append("no CRLF line endings")
    unfolded = body.replace("\r\n ", "")
    events = unfolded.split("BEGIN:VEVENT")[1:]
    for ev in events:
        s = re.search(r"^DTSTART(;VALUE=DATE)?:(\d{8})(T\d{6}Z)?", ev, re.M)
        e = re.search(r"^DTEND(;VALUE=DATE)?:(\d{8})(T\d{6}Z)?", ev, re.M)
        if not s or not e:
            probs.append("event without DTSTART/DTEND")
            continue
        if (s.group(2) + (s.group(3) or "")) >= (e.group(2) + (e.group(3) or "")) and not (s.group(1) and e.group(2) > s.group(2)):
            probs.append(f"DTSTART >= DTEND ({s.group(0)} / {e.group(0)})")
    return len(events), probs


def run_api(chat: Path, labels: dict, api: str) -> dict:
    api = api.rstrip("/")
    t0 = time.monotonic()
    st, body = _http(f"{api}/uploads", json.dumps({"filename": chat.name}).encode(), {"content-type": "application/json"})
    if st not in (200, 201):
        raise RuntimeError(f"POST /uploads -> {st}: {body[:200]!r}")
    up = json.loads(body)
    job = up["jobId"]
    data, ctype = _multipart(up["upload"]["fields"], chat.name, chat.read_bytes())
    st, body = _http(up["upload"]["url"], data, {"content-type": ctype}, "POST")
    if st not in (200, 201, 204):
        raise RuntimeError(f"S3 upload -> {st}: {body[:300]!r}")
    misses = 0
    while True:
        time.sleep(3)
        try:
            st, body = _http(f"{api}/jobs/{job}", timeout=30)
        except (urllib.error.URLError, TimeoutError):
            st = 0
        if st != 200:
            misses += 1
            if misses > 8:
                raise RuntimeError(f"GET /jobs/{job} keeps failing ({st})")
            continue
        j = json.loads(body)
        if j["status"] in ("DONE", "FAILED"):
            break
        if time.monotonic() - t0 > 15 * 60:
            raise RuntimeError(f"job {job} not finished after 15 min (status {j['status']})")
    seconds = round(time.monotonic() - t0, 1)
    if j["status"] == "FAILED":
        return {"failed": True, "job": job, "error": j.get("error"), "error_code": j.get("error_code"), "seconds": seconds}
    raw = j.get("notices") or []
    notices = [Notice.from_dict(n) for n in raw]
    digest = [notices[i] for i in j.get("digest_notice_ids") or []]
    checks = {}
    # Audio (P3): both MP3s present and non-empty.
    for lang, url in (j.get("audio") or {}).items():
        st, mp3 = _http(url, timeout=60)
        checks[f"audio_{lang}"] = (f"ok {len(mp3) // 1024} KB" if st == 200 and len(mp3) > 1000 and
                                   (mp3[:3] == b"ID3" or mp3[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))
                                   else f"BAD (HTTP {st}, {len(mp3)} bytes)")
    if not j.get("audio"):
        checks["audio"] = "MISSING"
    # Calendar (P2): the whole list, Hindi, and the first few dated notices one by one.
    cal = {}
    for q in ["", "?lang=hi"] + [f"?n={n.get('n', i)}" for i, n in enumerate(raw) if n.get("start") or n.get("end")][:3]:
        st, ics = _http(f"{api}/jobs/{job}/calendar.ics{q}", timeout=30)
        if st == 200:
            nev, probs = check_ics(ics.decode("utf-8", "replace"))
            cal[q or "all"] = f"{nev} events" + (f" PROBLEMS {probs}" if probs else "")
        else:
            cal[q or "all"] = f"HTTP {st}"
    checks["calendar"] = cal
    return {"notices": notices, "digest": digest, "stats": j.get("stats") or {}, "seconds": seconds, "job": job,
            "as_of": j.get("as_of"), "digest_en": j.get("digest_en"), "model": "deployed app", "checks": checks,
            "timelines": [n.get("timeline") for n in raw]}


# ------------------------------------------------------------------------------------------------ analysis


def analyse(chat: Path, labels: dict, out: dict) -> dict:
    msgs = parse_export(chat.read_bytes(), chat.name)
    by_id = {m.id: m for m in msgs}
    as_of = dt(labels["as_of"])
    cutoff = dt(labels.get("analysed_from")) or datetime.combine((as_of - timedelta(days=30)).date(),
                                                                 datetime.min.time(), IST)
    kept = {m.id for m in prefilter([m for m in msgs if m.ts >= cutoff]).kept}
    rep = evaluate(out["notices"], out["digest"], kept, labels)
    s = rep.summary()
    dist_type = {i: t for t, ids in (labels.get("distractors") or {}).items() for i in ids}
    label_ids = {i: lab["key"] for lab in labels["notices"] for i in lab["source_message_ids"]}
    in_digest = {id(n) for n in out["digest"]}
    errors = []

    def src(ids):
        return " | ".join(f"#{i} [{by_id[i].ts:%d %b %H:%M}] {by_id[i].text[:160]!r}" for i in ids if i in by_id)

    matched_notice_of = {m.label["key"]: m.notice for m in rep.matches}
    for m in rep.matches:
        lab, n = m.label, m.notice
        got = f"{n.title_en!r} [{n.category}, {fmt_when(n)}, {n.status}, {n.date_status}, area {n.affected_area!r}, phrase {n.time_phrase!r}]"
        want = f"[{lab['category']}, {label_when(lab)}, {lab['status']}, area {lab.get('area')!r}]"
        texts = " ".join(by_id[i].text for i in n.source_message_ids if i in by_id)
        if not m.category_ok:
            errors.append(("category", "model extraction", lab, got, want, src(lab["source_message_ids"])))
        if not m.date_ok:
            ms = n.model_start or n.model_end
            want_s = dt(lab.get("start"))
            model_ok = ms is not None and want_s is not None and (
                ms.date() == want_s.date() if (want_s.hour, want_s.minute) == (0, 0) else abs(ms - want_s) <= timedelta(minutes=30))
            cause = ("date resolver (model had it right)" if model_ok else
                     "model date" if n.date_status in ("inferred", "confirmed") else "model + resolver disagree")
            if n.status == "updated" or len(n.source_message_ids) > 1:
                cause += " / merge"
            errors.append(("date", cause, lab, got + f" model said {ms:%d %b %H:%M}" if ms else got + " model said -",
                           want, src(lab["source_message_ids"])))
        if not m.status_ok:
            if lab["status"] != "cancelled" and n.status == CANCELLED:
                cause = "cancel-word rule (_fix_kind)" if _CANCEL.search(texts) else "model kind / merge"
            else:
                cause = "merge (cancellation not applied)" if any(i in n.source_message_ids for i in lab["source_message_ids"][1:]) else "model missed the cancellation"
            errors.append(("status", cause, lab, got, want, src(sorted(set(lab["source_message_ids"]) | set(n.source_message_ids)))))
        if not m.area_ok:
            errors.append(("area", "model area / merge", lab, got, want, src(lab["source_message_ids"])))
        if bool(lab.get("in_digest")) != (id(n) in in_digest):
            field_bad = not (m.date_ok and m.status_ok)
            errors.append(("digest", "follows a wrong date/status" if field_bad else "digest selection", lab,
                           got + (" IN digest" if id(n) in in_digest else " not in digest"),
                           want + f" in_digest={lab.get('in_digest')}", src(lab["source_message_ids"][:1])))
    for lab in rep.missed:
        ids = lab["source_message_ids"]
        if not any(i in kept for i in ids):
            cause = "pre-filter dropped it"
        else:
            other = [k for k, n in matched_notice_of.items() if set(ids) & set(n.source_message_ids)]
            cause = f"merge (combined with {other[0]})" if other else "model extraction or quote not located"
        errors.append(("missed", cause, lab, "-", f"[{lab['category']}, {label_when(lab)}, {lab['status']}]", src(ids)))
        if lab.get("in_digest"):
            errors.append(("digest", "notice missed", lab, "-", "in_digest=True", ""))
    extras = []
    for n in rep.extra:
        types = sorted({dist_type.get(i) or (f"label:{label_ids[i]}" if i in label_ids else "unlabelled")
                        for i in n.source_message_ids})
        kind = ("duplicate of a labelled notice (not merged)" if any(t.startswith("label:") for t in types)
                else "distractor: " + ",".join(types))
        extras.append({"title": n.title_en, "category": n.category, "when": fmt_when(n), "status": n.status,
                       "in_digest": id(n) in in_digest, "kind": kind, "types": types,
                       "source": src(n.source_message_ids)})
    return {"report": rep, "summary": s, "errors": errors, "extras": extras}


# ------------------------------------------------------------------------------------------------ main


def discover(only: list[str], extra: list[Path], variants: bool) -> list[tuple[Path, Path]]:
    pairs = []
    for lab in sorted(EVAL_DIR.glob("*.labels.json")):
        name = lab.name[: -len(".labels.json")]
        chat = next((p for p in (EVAL_DIR / f"{name}.txt", EVAL_DIR / f"{name}.zip") if p.exists()), None)
        if chat is None or (only and name not in only):
            continue
        if not variants and json.loads(lab.read_text()).get("variant_of") and not only:
            continue
        pairs.append((chat, lab))
    for p in extra:
        pairs.append((p, p.with_suffix(".labels.json")))
    return pairs


def bucket_rows(results: list[dict]) -> dict[str, dict[str, list[int]]]:
    """dimension -> bucket -> [labels, matched, date_ok, status_ok, category_ok, area_ok]."""
    out: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0] * 6))
    for r in results:
        if r.get("variant_of"):
            continue
        matched = {m.label["key"]: m for m in r["analysis"]["report"].matches}
        for lab in r["labels"]["notices"]:
            kinds = lab.get("kinds") or ["?"]
            kind = ("has cancellation" if "cancellation" in kinds else "has update" if "update" in kinds
                    else "has repost/reminder" if "reminder" in kinds else "single announcement")
            dims = {"category": [lab["category"]], "kind": [kind], "language": [lab.get("lang", "n/a")],
                    "date form": [lab.get("form", "n/a")], "group": [r["labels"].get("group", r["name"])],
                    "situation": lab.get("situations") or ["(none)"],
                    "label status": [lab["status"]], "ambiguous": ["ambiguous" if lab.get("ambiguous") else "clear"]}
            m = matched.get(lab["key"])
            for dim, buckets in dims.items():
                for b in buckets:
                    row = out[dim][b]
                    row[0] += 1
                    if m:
                        row[1] += 1
                        row[2] += m.date_ok
                        row[3] += m.status_ok
                        row[4] += m.category_ok
                        row[5] += m.area_ok
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", metavar="URL", help="score the deployed app through its HTTP API instead of the local pipeline")
    ap.add_argument("--only", action="append", default=[], metavar="NAME", help="run only this chat (repeatable)")
    ap.add_argument("--extra", action="append", default=[], type=Path, metavar="CHAT", help="also score CHAT + its .labels.json")
    ap.add_argument("--no-variants", action="store_true", help="skip the UTF-16 / .zip copies")
    ap.add_argument("--cached", action="store_true", help="local mode: allow cached model answers (LLM_CACHE_DIR)")
    ap.add_argument("--parallel", type=int, default=1, help="chats at once (API mode: at most 2)")
    ap.add_argument("--out", type=Path, default=ROOT / "eval-out", help="where to write JSON results")
    ap.add_argument("-q", "--quiet", action="store_true", help="table and totals only")
    args = ap.parse_args()

    _load_env()
    if not args.cached:
        os.environ.pop("LLM_CACHE_DIR", None)
    if args.api:
        mode = f"DEPLOYED API {args.api} (live Bedrock + Polly inside the app)"
        args.parallel = max(1, min(args.parallel, 2))
    elif os.environ.get("LLM_CACHE_DIR"):
        mode = f"local pipeline, CACHED answers from {os.environ['LLM_CACHE_DIR']} (not a measurement)"
    else:
        mode = f"local pipeline, live model calls (LLM_PROVIDER={os.environ.get('LLM_PROVIDER', 'bedrock')})"
    pairs = discover(args.only, args.extra, not args.no_variants)
    if not pairs:
        print("no labelled chats found", file=sys.stderr)
        return 2
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = args.out / f"{'api' if args.api else 'local'}-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"MODE: {mode}\n{len(pairs)} chats, results -> {out_dir}\n")

    def one(pair):
        chat, lab_path = pair
        labels = json.loads(lab_path.read_text())
        name = lab_path.name[: -len(".labels.json")]
        try:
            out = run_api(chat, labels, args.api) if args.api else run_local(chat, labels)
        except Exception as e:  # noqa: BLE001 - report and go on with the next chat
            return {"name": name, "error": f"{type(e).__name__}: {e}", "labels": labels}
        if out.get("failed"):
            return {"name": name, "error": f"job FAILED {out.get('error_code')}: {out.get('error')}", "labels": labels, **out}
        r = {"name": name, "labels": labels, "out": out, "analysis": analyse(chat, labels, out),
             "variant_of": labels.get("variant_of")}
        print(f"  done {name} in {out['seconds']} s", flush=True)
        return r

    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        results = list(pool.map(one, pairs))

    # -------------------------------------------------------------------- table
    hdr = (f"{'chat':30} {'msgs':>5} {'lab':>4} {'pred':>4} {'P':>5} {'R':>5} {'F1':>5} {'cat':>5} {'date':>5} "
           f"{'stat':>5} {'area':>5} {'dgP':>5} {'dgR':>5} {'filt':>5} {'fail':>4} {'unloc':>5} {'secs':>6}")
    print("\n" + hdr + "\n" + "-" * len(hdr))
    T = defaultdict(int)
    for r in results:
        if "error" in r:
            print(f"{r['name']:30} ERROR {r['error']}")
            T["errors"] += 1
            continue
        rep, st = r["analysis"]["report"], r["out"]["stats"]
        nm = len(rep.matches)
        acc = {k: sum(getattr(m, k) for m in rep.matches) for k in ("category_ok", "date_ok", "status_ok", "area_ok")}
        f1 = r["analysis"]["summary"]["f1"]
        print(f"{r['name'][:30]:30} {st.get('messages', 0):5} {rep.labels:4} {rep.predicted:4} {pct(nm, rep.predicted):>5} "
              f"{pct(nm, rep.labels):>5} {f1:5.2f} {pct(acc['category_ok'], nm):>5} {pct(acc['date_ok'], nm):>5} "
              f"{pct(acc['status_ok'], nm):>5} {pct(acc['area_ok'], nm):>5} {pct(rep.digest_tp, rep.digest_predicted):>5} "
              f"{pct(rep.digest_tp, rep.digest_labelled):>5} {pct(rep.filter_kept_label_msgs, rep.filter_label_msgs):>5} "
              f"{st.get('llm_failed_chunks', 0):4} {st.get('llm_unlocated_quotes', 0):5} {r['out']['seconds']:6}")
        if r.get("variant_of"):
            continue  # same chat in another encoding: shown, not counted twice
        T["labels"] += rep.labels
        T["pred"] += rep.predicted
        T["matched"] += nm
        for k, v in acc.items():
            T[k] += v
        T["dg_tp"] += rep.digest_tp
        T["dg_pred"] += rep.digest_predicted
        T["dg_lab"] += rep.digest_labelled
        T["f_kept"] += rep.filter_kept_label_msgs
        T["f_all"] += rep.filter_label_msgs
        T["failed"] += st.get("llm_failed_chunks", 0)
        T["chunks"] += st.get("llm_chunks", 0)
        T["unloc"] += st.get("llm_unlocated_quotes", 0)
        T["unloc_n"] += st.get("llm_unlocated_notices", 0)
        T["secs"] += r["out"]["seconds"]
        T["msgs"] += st.get("messages", 0)
    P, R = (T["matched"] / T["pred"] if T["pred"] else 0), (T["matched"] / T["labels"] if T["labels"] else 0)
    F1 = 2 * P * R / (P + R) if P + R else 0
    print("-" * len(hdr))
    print(f"{'TOTAL (variants not counted)':30} {T['msgs']:5} {T['labels']:4} {T['pred']:4} {pct(T['matched'], T['pred']):>5} "
          f"{pct(T['matched'], T['labels']):>5} {F1:5.2f} {pct(T['category_ok'], T['matched']):>5} "
          f"{pct(T['date_ok'], T['matched']):>5} {pct(T['status_ok'], T['matched']):>5} {pct(T['area_ok'], T['matched']):>5} "
          f"{pct(T['dg_tp'], T['dg_pred']):>5} {pct(T['dg_tp'], T['dg_lab']):>5} {pct(T['f_kept'], T['f_all']):>5} "
          f"{T['failed']:4} {T['unloc']:5} {T['secs']:6.0f}")
    print(f"\nmodel chunks {T['chunks']}, failed {T['failed']}, quotes not found {T['unloc']}, notices dropped for no "
          f"evidence {T['unloc_n']}; errors {T['errors']}.  P/R/F1 = notices; cat/date/stat/area = on matched notices; "
          f"dgP/dgR = digest; filt = labelled notice messages kept by the pre-filter.")

    # -------------------------------------------------------------------- breakdowns
    ok_results = [r for r in results if "error" not in r]
    rows = bucket_rows(ok_results)
    print("\nBREAKDOWN (labels / recall / date / status / category / area on matched)")
    for dim in ("category", "kind", "language", "date form", "group", "label status", "ambiguous", "situation"):
        print(f"\n  by {dim}:")
        for b, (n, m, d, s, c, a) in sorted(rows[dim].items(), key=lambda kv: -kv[1][0]):
            print(f"    {b:38} {n:4}  R {pct(m, n):>5}  date {pct(d, m):>5}  status {pct(s, m):>5}  cat {pct(c, m):>5}  "
                  f"area {pct(a, m):>5}")
    fp = defaultdict(int)
    for r in ok_results:
        if r.get("variant_of"):
            continue
        for e in r["analysis"]["extras"]:
            for t in e["types"]:
                fp[t.split(":")[0] if t.startswith("label:") else t] += 1
    print("\n  extra (false-positive) notices by the type of message they came from:")
    for t, c in sorted(fp.items(), key=lambda kv: -kv[1]):
        print(f"    {t:38} {c}")

    # -------------------------------------------------------------------- error list
    causes = defaultdict(int)
    if not args.quiet:
        print("\nERRORS (field, likely cause, label, got, want, source)")
    for r in ok_results:
        if r.get("variant_of"):
            continue
        for field, cause, lab, got, want, source in r["analysis"]["errors"]:
            causes[(field, cause)] += 1
            if not args.quiet:
                amb = " (AMBIGUOUS label)" if lab.get("ambiguous") else ""
                print(f"\n  [{field}] {r['name']}/{lab['key']}{amb} — cause: {cause}\n    got : {got}\n    want: {want}"
                      + (f"\n    src : {source}" if source else ""))
        if not args.quiet:
            for e in r["analysis"]["extras"]:
                print(f"\n  [extra] {r['name']}: {e['title']!r} [{e['category']}, {e['when']}, {e['status']}"
                      f"{', IN DIGEST' if e['in_digest'] else ''}] — {e['kind']}\n    src : {e['source']}")
    print("\nERROR COUNTS BY CAUSE")
    for (field, cause), c in sorted(causes.items(), key=lambda kv: -kv[1]):
        print(f"  {c:3}  {field:9} {cause}")

    # -------------------------------------------------------------------- API extras
    if args.api:
        print("\nDEPLOYED-APP CHECKS (job, stats, audio, calendar)")
        for r in results:
            if "error" in r:
                continue
            st, ck = r["out"]["stats"], r["out"].get("checks", {})
            print(f"  {r['name']:30} job {r['out']['job'][:8]} as_of {r['out']['as_of']} (label {r['labels']['as_of']}) "
                  f"skipped_old {st.get('skipped_old')} skipped_cap {st.get('skipped_cap')} analysed_from "
                  f"{st.get('analysed_from')} failed_chunks {st.get('llm_failed_chunks')} | "
                  + " ".join(f"{k}={v}" for k, v in ck.items()))

    # -------------------------------------------------------------------- JSON
    def ser(r):
        if "error" in r:
            return {"name": r["name"], "error": r["error"]}
        rep = r["analysis"]["report"]
        return {
            "name": r["name"], "mode": mode, "model": r["out"]["model"], "seconds": r["out"]["seconds"],
            "job": r["out"].get("job"), "stats": r["out"]["stats"], "checks": r["out"].get("checks"),
            "summary": r["analysis"]["summary"], "digest_en": r["out"].get("digest_en"),
            "matches": [{"label": m.label["key"], "title": m.notice.title_en, "category": m.category_ok, "date": m.date_ok,
                         "status": m.status_ok, "area": m.area_ok, "got_when": fmt_when(m.notice),
                         "got_status": m.notice.status, "date_status": m.notice.date_status,
                         "time_phrase": m.notice.time_phrase, "area_got": m.notice.affected_area,
                         "model_start": m.notice.model_start.isoformat() if m.notice.model_start else None,
                         "msgs": m.notice.source_message_ids} for m in rep.matches],
            "missed": [lab["key"] for lab in rep.missed],
            "extras": r["analysis"]["extras"],
            "errors": [{"field": f, "cause": c, "label": lab["key"], "got": g, "want": w, "source": s}
                       for f, c, lab, g, w, s in r["analysis"]["errors"]],
            "notices": [n.to_dict() for n in r["out"]["notices"]],
            "digest_items": [n.title_en for n in r["out"]["digest"]],
        }
    for r in results:
        (out_dir / f"{r['name']}.json").write_text(json.dumps(ser(r), ensure_ascii=False, indent=1, default=str))
    (out_dir / "summary.json").write_text(json.dumps({"mode": mode, "totals": T, "f1": F1, "causes": {
        f"{f}: {c}": n for (f, c), n in causes.items()}, "buckets": {d: dict(v) for d, v in rows.items()},
        "false_positive_types": fp}, ensure_ascii=False, indent=1, default=str))
    print(f"\nMODE: {mode}\nwrote {out_dir}")
    return 1 if T["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
