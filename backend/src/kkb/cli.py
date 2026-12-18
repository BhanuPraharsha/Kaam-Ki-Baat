"""Command line: kkb path/to/chat.txt [--provider bedrock|none] [--as-of 2026-12-17T21:00] [--json]"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

from . import IST
from .extractor import make_provider
from .pipeline import run


def _load_env() -> None:
    """Read backend/.env (KEY=VALUE lines) without overriding real env vars."""
    for candidate in (Path.cwd() / ".env", Path.cwd() / "backend" / ".env", Path(__file__).parents[2] / ".env"):
        if candidate.is_file():
            for line in candidate.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return


def main(argv: list[str] | None = None) -> int:
    _load_env()
    ap = argparse.ArgumentParser(prog="kkb", description="WhatsApp society chat export -> notices digest")
    ap.add_argument("export", type=Path, help="WhatsApp export (.txt or .zip)")
    ap.add_argument("--provider", choices=["bedrock", "bedrock-converse", "none"], help="overrides LLM_PROVIDER")
    ap.add_argument("--as-of", help="digest reference time, e.g. 2026-12-17T21:00 (default: last message)")
    ap.add_argument("--hours", type=int, default=int(os.environ.get("DIGEST_HORIZON_HOURS", 48)))
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    ap.add_argument("--audio", type=Path, metavar="DIR", help="also write digest_hi.mp3 / digest_en.mp3 (Amazon Polly)")
    ap.add_argument("--ics", type=Path, metavar="FILE", help="also write upcoming notices as an .ics calendar file")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    as_of = datetime.fromisoformat(args.as_of).replace(tzinfo=IST) if args.as_of else None
    provider = make_provider(args.provider)
    if os.environ.get("LLM_CACHE_DIR"):
        print(f"note: reusing cached model answers from {os.environ['LLM_CACHE_DIR']} (unset LLM_CACHE_DIR in "
              "backend/.env for fresh calls)", file=sys.stderr)

    result = run(args.export.read_bytes(), provider, filename=args.export.name, as_of=as_of, horizon_hours=args.hours)

    if args.audio:
        from .voice import speech_text, synthesize

        args.audio.mkdir(parents=True, exist_ok=True)
        for lang in ("hi", "en"):
            out = args.audio / f"digest_{lang}.mp3"
            out.write_bytes(synthesize(speech_text(result.digest, lang), lang))
            print(f"wrote {out}", file=sys.stderr)
    if args.ics:
        from .ics import to_ics, upcoming

        picked = upcoming(result.notices, result.digest.as_of)
        args.ics.write_text(to_ics([(f"local-{i}@kaamkibaat", result.notices[i]) for i in picked]), newline="")
        print(f"wrote {args.ics} ({len(picked)} events)", file=sys.stderr)

    if args.json:
        json.dump(result.to_dict(), sys.stdout, ensure_ascii=False, indent=2)
        print()
        return 0

    s = result.stats
    print(
        f"\n{s['messages']} messages -> {s['kept_by_filter']} kept by filter -> "
        f"{s['notices']} notices -> {s['in_digest']} in digest   "
        f"[{provider.name}, {s.get('llm_seconds', 0)}s, failed chunks: {s.get('llm_failed_chunks', 0)}]"
    )
    print(f"as of {result.digest.as_of:%a %d %b %Y, %I:%M %p} IST\n")
    print(result.digest.text_en, "\n")
    print(result.digest.text_hi, "\n")
    print("All notices found:")
    for n in result.notices:
        when = (n.start or n.end).strftime("%a %d %b %H:%M") if (n.start or n.end) else "-"
        print(
            f"  [{n.status:9}] {n.category:16} {when:16} {n.date_status:12} "
            f"{n.title_en}  (msgs {', '.join(map(str, n.source_message_ids))}; phrase: {n.time_phrase!r})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
