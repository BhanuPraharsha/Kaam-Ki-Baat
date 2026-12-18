"""Run every step: parse -> pre-filter -> anonymise -> extract -> dates -> merge -> digest."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .anonymise import Anonymiser
from .dates import validate
from .digest import Digest, build_digest, timeline
from .extractor import Provider, extract_notices
from .merge import merge
from .models import Message, Notice
from .parser import parse_export
from .prefilter import FilterResult, prefilter


@dataclass
class Result:
    messages: list[Message]
    filtered: FilterResult
    notices: list[Notice]
    digest: Digest
    snippets: dict[int, str]  # anonymised source text by message id, for "see original"
    extract_stats: dict

    @property
    def stats(self) -> dict:
        return {
            "messages": len(self.messages),
            "kept_by_filter": len(self.filtered.kept),
            "dropped_by_filter": len(self.filtered.dropped),
            "drop_reasons": self.filtered.reasons,
            "notices": len(self.notices),
            "in_digest": len(self.digest.items),
            **{f"llm_{k}": v for k, v in self.extract_stats.items()},
        }

    def to_dict(self) -> dict:
        return {
            "stats": self.stats,
            "as_of": self.digest.as_of.isoformat(),
            "digest_en": self.digest.text_en,
            "digest_hi": self.digest.text_hi,
            "digest_lines_en": self.digest.lines_en,
            "digest_lines_hi": self.digest.lines_hi,
            # Which notice each digest line is (index into "notices"), so clients read flags, not text.
            "digest_notice_ids": [next(i for i, m in enumerate(self.notices) if m is n) for n in self.digest.items],
            "notices": [
                {
                    **n.to_dict(),
                    "n": i,  # stable index: used by /jobs/{id}/calendar.ics?n=
                    "timeline": timeline(n, self.digest.as_of),
                    "sources": [{"id": m, "text": self.snippets.get(m, "")} for m in n.source_message_ids],
                }
                for i, n in enumerate(self.notices)
            ],
        }


def run(
    data: bytes | str,
    provider: Provider,
    filename: str | None = None,
    as_of: datetime | None = None,
    horizon_hours: int = 48,
    chunk_size: int | None = None,
    progress: Callable[..., None] | None = None,
) -> Result:
    """`progress(stage, **info)` is called as the job moves on (used by the Lambda to update the UI)."""
    report = progress or (lambda stage, **info: None)
    chunk_size = chunk_size or int(os.environ.get("LLM_CHUNK_SIZE", 40))
    messages = parse_export(data, filename)
    if not messages:
        raise ValueError("no WhatsApp messages found; is this a chat export .txt or .zip?")
    filtered = prefilter(messages)
    candidates = Anonymiser().apply(filtered.kept)
    report("extracting", messages=len(messages), kept=len(filtered.kept), chunks_done=0,
           chunks_total=-(-len(candidates) // chunk_size))
    notices, extract_stats = extract_notices(
        candidates, provider, chunk_size=chunk_size,
        on_chunk=lambda done, total: report("extracting", chunks_done=done, chunks_total=total),
    )
    report("merging")

    ts_by_id = {m.id: m.ts for m in messages}
    for n in notices:
        validate(n, ts_by_id[min(n.source_message_ids)])
    merged = merge(notices)

    as_of = as_of or messages[-1].ts
    digest = build_digest(merged, as_of, horizon_hours, int(os.environ.get("DIGEST_LIMIT", 6)))
    snippets = {m.id: m.text for m in candidates}
    return Result(messages, filtered, merged, digest, snippets, extract_stats)
