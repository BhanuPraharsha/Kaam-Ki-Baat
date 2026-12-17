"""Collapse repeated notices and apply updates and cancellations."""

from __future__ import annotations

import re
from datetime import timedelta

from .models import CANCELLED, UPDATED, Notice

_WHOLE = {"", "all", "all towers", "all blocks", "whole society", "society", "everyone", "all residents", "entire society"}
_WORD = re.compile(r"[a-zऀ-ॿ]{3,}")


_UNIT = re.compile(r"\b([a-z]{1,2}-?\d{2,4}|[a-z])\b")
_FILLER = re.compile(r"\b(tower|towers|block|blocks|wing|wings|and|aur|&|flats?|of|in|the|only)\b")


def area_key(area: str | None) -> frozenset[str]:
    """'Tower A and Tower B', 'A, B', 'A & B' -> {'a', 'b'}; whole society -> empty set."""
    a = (area or "").strip().lower()
    if a in _WHOLE:
        return frozenset()
    a = _FILLER.sub(" ", a.replace("&", " "))
    units = {u.replace("-", "") for u in _UNIT.findall(a)}
    units |= {re.match(r"[a-z]+", u).group(0) for u in units if any(c.isdigit() for c in u)}  # D-701 is in tower D
    # Places ("Clubhouse", "Main gate", "Society-wide") don't restrict which towers are affected.
    return frozenset(units)


def area_label(area: str | None, hindi: bool = False) -> str | None:
    """Readable tower list for the digest, or None for the whole society."""
    units = area_key(area)
    towers = sorted(u.upper() for u in units if u.isalpha() and len(u) == 1)
    flats = sorted(f"{u[0].upper()}-{u[1:]}" for u in units if any(c.isdigit() for c in u))
    if flats:
        return ", ".join(flats)
    if towers:
        return ("टावर " if hindi else "Tower ") + ", ".join(towers)
    return None


def _areas_compatible(a: Notice, b: Notice) -> bool:
    ka, kb = area_key(a.affected_area), area_key(b.affected_area)
    return not ka or not kb or bool(ka & kb)


def _when(n: Notice):
    return n.start or n.end


# Words that appear in many unrelated titles and so say nothing about *which* event it is.
_GENERIC = {
    "the", "for", "and", "tower", "towers", "block", "notice", "update", "updated", "reminder", "cancelled",
    "canceled", "cancel", "postponed", "postpone", "rescheduled", "society", "all", "residents", "today",
    "tomorrow", "sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "due", "will",
    "not", "with", "from", "work",
}


def _subject_words(n: Notice) -> set[str]:
    return set(_WORD.findall(n.title_en.lower())) - _GENERIC


def _overlap(a: Notice, b: Notice) -> int:
    return len(_subject_words(a) & _subject_words(b))


def _title_overlap(a: Notice, b: Notice) -> bool:
    return _overlap(a, b) >= 2


def _same_event(existing: Notice, new: Notice) -> bool:
    if not _areas_compatible(existing, new):
        return False
    we, wn = _when(existing), _when(new)
    same_day = we is not None and wn is not None and we.date() == wn.date()
    if existing.category != new.category:
        # Models mislabel categories; allow a cancellation/update to match across categories only
        # when it is clearly about the same slot: same day and an overlapping area or subject.
        if new.kind not in ("update", "cancellation") or not same_day:
            return False
        return bool(area_key(existing.affected_area) & area_key(new.affected_area)) or _overlap(existing, new) >= 1
    if new.kind in ("update", "cancellation"):
        # Never cancel something that is already over.
        anchor = new.anchor_ts
        if we is not None and anchor is not None and we < anchor - timedelta(days=1):
            return False
        # Must be about the same thing: same day, or a shared subject word ("AGM", "IGL", "party").
        # Without this, "AGM postponed" would cancel the Christmas party.
        return same_day or _overlap(existing, new) >= 1
    if we is not None and wn is not None:
        return same_day
    return _title_overlap(existing, new)


def _best_match(out: list[Notice], n: Notice) -> Notice | None:
    candidates = [e for e in out if _same_event(e, n)]
    if not candidates:
        return None
    # Most shared subject words wins; ties go to the most recent notice.
    return max(candidates, key=lambda e: (_overlap(e, n), max(e.source_message_ids)))


def merge(notices: list[Notice]) -> list[Notice]:
    ordered = sorted(notices, key=lambda n: min(n.source_message_ids))
    out: list[Notice] = []
    for n in ordered:
        match = _best_match(out, n)
        if match is None:
            if n.kind == "cancellation":
                n.status = CANCELLED
            out.append(n)
            continue

        match.source_message_ids = sorted(set(match.source_message_ids) | set(n.source_message_ids))
        first_id = min(n.source_message_ids)
        if n.kind == "cancellation":
            match.status = CANCELLED
            match.history.append(f"Cancelled in message #{first_id}")
        elif n.kind == "update":
            if _when(n) is not None:
                match.start, match.end, match.all_day = n.start, n.end, n.all_day
                match.time_phrase, match.date_status = n.time_phrase, n.date_status
            match.title_en, match.title_hi = n.title_en, n.title_hi
            match.action_en = n.action_en or match.action_en
            match.action_hi = n.action_hi or match.action_hi
            match.status = UPDATED
            match.history.append(f"Updated in message #{first_id}")
        else:  # repeat or reminder of the same event
            match.confidence = max(match.confidence, n.confidence)
            if _when(match) is None and _when(n) is not None:
                match.start, match.end, match.all_day, match.date_status = n.start, n.end, n.all_day, n.date_status
            match.action_en = match.action_en or n.action_en
            match.action_hi = match.action_hi or n.action_hi
    return out
