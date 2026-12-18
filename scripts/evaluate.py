"""P4: accuracy of the whole pipeline on a labelled chat.

Runs parse -> filter -> anonymise -> Bedrock -> dates -> merge -> digest on the chat, then scores it against
the hand labels (kkb.evaluate). Usage, from any folder:

    python scripts/evaluate.py                       # sample chat + its labels, live Bedrock
    python scripts/evaluate.py --markdown            # also print a table for the README
    python scripts/evaluate.py --json eval.json      # save every number
    python scripts/evaluate.py CHAT.txt LABELS.json  # another labelled chat
    python scripts/evaluate.py --cached              # reuse LLM_CACHE_DIR answers (dev only, not a real measurement)

The model cache (LLM_CACHE_DIR in backend/.env) is ignored unless --cached is given: an accuracy number must come
from a fresh model call.
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend" / "src"))

from kkb import IST  # noqa: E402
from kkb.cli import _load_env  # noqa: E402
from kkb.evaluate import evaluate  # noqa: E402
from kkb.extractor import make_provider  # noqa: E402
from kkb.pipeline import run  # noqa: E402


def pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("chat", nargs="?", type=Path, default=ROOT / "data/samples/society_dec.txt")
    ap.add_argument("labels", nargs="?", type=Path)
    ap.add_argument("--markdown", action="store_true", help="print a results table for the README")
    ap.add_argument("--json", type=Path, metavar="FILE", help="write all numbers as JSON")
    ap.add_argument("--cached", action="store_true", help="allow cached model answers (LLM_CACHE_DIR)")
    args = ap.parse_args()
    labels_path = args.labels or args.chat.with_suffix(".labels.json")

    _load_env()
    if not args.cached:
        os.environ.pop("LLM_CACHE_DIR", None)
    mode = f"CACHED answers from {os.environ['LLM_CACHE_DIR']}" if os.environ.get("LLM_CACHE_DIR") else "live model calls"
    labels = json.loads(labels_path.read_text())
    as_of = datetime.fromisoformat(labels["as_of"]).replace(tzinfo=IST) if labels.get("as_of") else None
    provider = make_provider()
    model = getattr(provider, "model", getattr(provider, "model_id", ""))

    t0 = time.monotonic()
    res = run(args.chat.read_bytes(), provider, filename=args.chat.name, as_of=as_of)
    seconds = round(time.monotonic() - t0, 1)
    rep = evaluate(res.notices, res.digest.items, {m.id for m in res.filtered.kept}, labels)
    s = rep.summary()

    print(f"\n{args.chat.name}: {res.stats['messages']} messages, model {provider.name}:{model}, {mode}, {seconds}s, "
          f"failed chunks {res.stats.get('llm_failed_chunks', 0)}, quotes not found {res.stats.get('llm_unlocated_quotes', 0)}, "
          f"notices dropped for no evidence {res.stats.get('llm_unlocated_notices', 0)}")
    print(f"pre-filter dropped {res.stats['dropped_by_filter']} ({pct(res.stats['dropped_by_filter'] / res.stats['messages'])}), "
          f"kept {rep.filter_kept_label_msgs}/{rep.filter_label_msgs} labelled notice messages\n")
    print(f"  notices   precision {pct(s['precision'])}  recall {pct(s['recall'])}  F1 {s['f1']}"
          f"   ({len(rep.matches)} matched, {len(rep.extra)} extra, {len(rep.missed)} missed)")
    print(f"  matched   category {pct(s['category_accuracy'])}  date {pct(s['date_accuracy'])}  "
          f"status {pct(s['status_accuracy'])}  area {pct(s['area_accuracy'])}")
    print(f"  digest    precision {pct(s['digest_precision'])}  recall {pct(s['digest_recall'])}"
          f"   ({rep.digest_tp} right of {rep.digest_predicted} shown, {rep.digest_labelled} expected)\n")

    print("  label            cat  date status area  predicted")
    for m in rep.matches:
        ok = lambda b: "✓" if b else "✗"  # noqa: E731
        when = (m.notice.start or m.notice.end)
        when = when.strftime("%d %b %H:%M") if when else "-"
        print(f"  {m.label['key']:16} {ok(m.category_ok):>3}  {ok(m.date_ok):>4} {ok(m.status_ok):>6} {ok(m.area_ok):>4}  "
              f"{m.notice.title_en} [{m.notice.category}, {when}, {m.notice.status}]")
    for lab in rep.missed:
        print(f"  {lab['key']:16} MISSED")
    if rep.extra:
        print("\n  extra (not in labels):")
        for n in rep.extra:
            print(f"    - {n.title_en} [{n.category}, msgs {n.source_message_ids}]")

    if args.markdown:
        print(f"""
| Metric | Result |
|---|---|
| Notices found (recall) | **{pct(s['recall'])}** ({len(rep.matches)} of {rep.labels}) |
| Notices that are real (precision) | **{pct(s['precision'])}** ({len(rep.matches)} of {rep.predicted}) |
| Correct category / date / status / area | {pct(s['category_accuracy'])} / {pct(s['date_accuracy'])} / {pct(s['status_accuracy'])} / {pct(s['area_accuracy'])} |
| Digest: right items shown (precision / recall) | {pct(s['digest_precision'])} / {pct(s['digest_recall'])} |
| Noise removed before the model | {pct(res.stats['dropped_by_filter'] / res.stats['messages'])} of messages, no labelled notice lost ({rep.filter_kept_label_msgs}/{rep.filter_label_msgs}) |
| Time | {seconds} s for {res.stats['messages']} messages ({model}, {mode}) |""")

    if args.json:
        args.json.write_text(json.dumps({
            "chat": args.chat.name, "model": f"{provider.name}:{model}", "mode": mode, "seconds": seconds, "summary": s,
            "stats": res.stats,
            "matches": [{"label": m.label["key"], "title": m.notice.title_en, "category": m.category_ok,
                         "date": m.date_ok, "status": m.status_ok, "area": m.area_ok} for m in rep.matches],
            "missed": [lab["key"] for lab in rep.missed],
            "extra": [{"title": n.title_en, "category": n.category, "msgs": n.source_message_ids} for n in rep.extra],
        }, ensure_ascii=False, indent=2))
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
