"""Cheap rules that drop obvious noise before any LLM call.

Rule of thumb: anything that *might* be a notice is kept. Recall matters more than
precision here, because the LLM makes the final call on what is kept.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .hindi import romanise
from .models import Message

# Words and patterns that suggest something a resident may need to act on.
_SIGNAL_WORDS = r"""
water|paani|pani|supply|tank|tanker|bijli|electricity|power|light\s+(nahi|band|cut)|cut|shutdown|outage|
band|bandh|closed|maintenance|repair|lift|elevator|generator|\bdg\b|gas|png|igl|geyser|plumber|
grap|aqi|pollution|smog|construction|school|holiday|chutti|chhutti|timing|timings|
meeting|agm|rwa|notice|attention|important|zaroori|jaruri|urgent|
payment|dues|charges|last\s+date|deadline|pay\b|₹|\brs\.?\s*\d|
party|celebration|function|event|registration|register|rsvp|entry\s+pass|gate\s+pass|
security|guard|parking|visitor|
cancel|cancelled|canceled|postpone|postponed|rescheduled|update|reminder|
kal|aaj|parso|parson|tomorrow|today|tonight|
monday|tuesday|wednesday|thursday|friday|saturday|sunday|
somvar|mangalvar|budhvar|guruvar|shukravar|shanivar|ravivar|itvaar
"""
_SIGNAL = re.compile(rf"\b({_SIGNAL_WORDS.replace(chr(10), '')})", re.IGNORECASE)
_TIME = re.compile(
    r"\b\d{1,2}(:\d{2})?\s*(am|pm|a\.m\.|p\.m\.|baje)\b"  # 10 am, 7 baje
    r"|\b\d{1,2}(:\d{2})?\s*(se|to|-|–)\s*\d{1,2}(:\d{2})?\b"  # 10 se 2, 10-2
    r"|\b\d{1,2}(st|nd|rd|th)?\s*(dec|december|jan|january)\b"  # 24 Dec
    r"|\b\d{1,2}/\d{1,2}\b",  # 24/12
    re.IGNORECASE,
)
_GREETING = re.compile(
    r"\b(good\s*(morning|night|evening|afternoon)|gm\b|gn\b|suprabhat|shubh\s*(prabhat|ratri|sandhya)|"
    r"merry\s*christmas|happy\s*(new\s*year|lohri|christmas|holidays|birthday|anniversary)|"
    r"jai\s*shri\s*(ram|krishna)|radhe\s*radhe|ram\s*ram|namaste|"
    r"thanks?|thank\s*you|dhanyavaad|congrat\w*|welcome|"
    r"have\s+a\s+(nice|great|blessed)\s+day)",
    re.IGNORECASE,
)
_DELETED = re.compile(r"^(this message was deleted|you deleted this message|null)$", re.IGNORECASE)
_URL_ONLY = re.compile(r"^\s*https?://\S+\s*$")
_WORD = re.compile(r"[A-Za-zऀ-ॿ]{2,}")


@dataclass
class FilterResult:
    kept: list[Message]
    dropped: list[tuple[Message, str]]

    @property
    def reasons(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for _, r in self.dropped:
            out[r] = out.get(r, 0) + 1
        return out


def has_signal(text: str) -> bool:
    text = romanise(text)  # Devanagari notices use the same signal words ("कल पानी बंद" -> "kal paani band")
    return bool(_SIGNAL.search(text) or _TIME.search(text))


def classify(msg: Message) -> str | None:
    """Return a drop reason, or None to keep the message."""
    text = msg.text.strip()
    if msg.is_system:
        return "system"
    if msg.is_media:
        return "media"
    if not text or _DELETED.match(text):
        return "deleted"
    words = _WORD.findall(text)
    if not words:
        return "emoji_only"
    if _URL_ONLY.match(text):
        return "link_only"
    if has_signal(text):
        # A greeting with a notice inside ("GM all, kal paani band") is kept.
        roman = romanise(text)
        if _GREETING.search(roman) and len(words) <= 6 and not _TIME.search(roman):
            # Short greetings that only mention "today/aaj" are still noise.
            if not re.search(r"\b(band|cut|closed|meeting|pay|cancel|maintenance|school)\b", roman, re.I):
                return "greeting"
        return None
    if _GREETING.search(text):
        return "greeting"
    if len(words) <= 3:
        return "chit_chat"
    return None  # unclear: let the model decide


def prefilter(messages: list[Message]) -> FilterResult:
    kept, dropped = [], []
    for m in messages:
        reason = classify(m)
        if reason:
            dropped.append((m, reason))
        else:
            kept.append(m)
    return FilterResult(kept, dropped)
