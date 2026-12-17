"""Plain data types shared by every pipeline step."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

CATEGORIES = (
    "water",
    "power",
    "gas",
    "lift",
    "maintenance",
    "air_quality_grap",
    "school",
    "event",
    "payment",
    "security",
    "other",
)
KINDS = ("announcement", "update", "cancellation", "reminder")

# date_status values
CONFIRMED = "confirmed"  # model and deterministic resolver agree
INFERRED = "inferred"  # only one of them produced a time
NEEDS_REVIEW = "needs_review"  # they disagree, or the result fails sanity checks
NO_DATE = "no_date"  # notice has no time at all (e.g. "lost keys")

# notice status values
ACTIVE = "active"
UPDATED = "updated"
CANCELLED = "cancelled"


@dataclass
class Message:
    id: int
    ts: datetime  # timezone-aware, IST
    sender: str
    text: str
    is_system: bool = False
    is_media: bool = False


@dataclass
class Notice:
    category: str
    kind: str
    title_en: str
    title_hi: str
    time_phrase: str
    start: datetime | None
    end: datetime | None
    all_day: bool
    affected_area: str | None
    action_en: str | None
    action_hi: str | None
    source_message_ids: list[int]
    confidence: float
    date_status: str = INFERRED
    status: str = ACTIVE
    # What the model itself said, kept for debugging and for the "check original" badge.
    model_start: datetime | None = None
    model_end: datetime | None = None
    anchor_ts: datetime | None = None  # timestamp of the first source message
    history: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("start", "end", "model_start", "model_end", "anchor_ts"):
            if d[k] is not None:
                d[k] = d[k].isoformat()
        return d
