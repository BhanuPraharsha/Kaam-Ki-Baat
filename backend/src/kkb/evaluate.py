"""Score a pipeline Result against hand labels (data/samples/*.labels.json).

Matching: a predicted notice matches a labelled one when they cite at least one common source message.
Pairs are chosen greedily by the size of that overlap, one-to-one. Everything else is measured on the matched pairs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import IST
from .merge import area_key
from .models import CANCELLED, Notice

DATE_TOLERANCE = timedelta(minutes=30)


@dataclass
class Match:
    label: dict
    notice: Notice
    category_ok: bool
    date_ok: bool
    status_ok: bool
    area_ok: bool


@dataclass
class Report:
    labels: int
    predicted: int
    matches: list[Match]
    missed: list[dict]  # labels with no prediction
    extra: list[Notice]  # predictions with no label
    digest_tp: int
    digest_predicted: int
    digest_labelled: int
    filter_kept_label_msgs: int
    filter_label_msgs: int
    notes: list[str] = field(default_factory=list)

    @staticmethod
    def _ratio(a: int, b: int) -> float:
        return round(a / b, 3) if b else 1.0

    @property
    def precision(self) -> float:
        return self._ratio(len(self.matches), self.predicted)

    @property
    def recall(self) -> float:
        return self._ratio(len(self.matches), self.labels)

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return round(2 * p * r / (p + r), 3) if p + r else 0.0

    def accuracy(self, attr: str) -> float:
        return self._ratio(sum(getattr(m, attr) for m in self.matches), len(self.matches))

    def summary(self) -> dict:
        return {
            "labelled_notices": self.labels,
            "predicted_notices": self.predicted,
            "precision": self.precision,
            "recall": self.recall,
            "f1": self.f1,
            "category_accuracy": self.accuracy("category_ok"),
            "date_accuracy": self.accuracy("date_ok"),
            "status_accuracy": self.accuracy("status_ok"),
            "area_accuracy": self.accuracy("area_ok"),
            "digest_precision": self._ratio(self.digest_tp, self.digest_predicted),
            "digest_recall": self._ratio(self.digest_tp, self.digest_labelled),
            "filter_recall": self._ratio(self.filter_kept_label_msgs, self.filter_label_msgs),
        }


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value).replace(tzinfo=IST) if value else None


def _date_ok(label: dict, n: Notice) -> bool:
    want = _parse(label.get("start"))
    got = n.start or n.end
    if want is None or got is None:
        return want is None and got is None
    if (want.hour, want.minute) == (0, 0):  # labelled as a whole day: the day must match
        return got.astimezone(IST).date() == want.date()
    if abs(got - want) > DATE_TOLERANCE:
        return False
    want_end = _parse(label.get("end"))
    return want_end is None or n.end is None or abs(n.end - want_end) <= DATE_TOLERANCE


def _area_ok(label: dict, n: Notice) -> bool:
    return area_key(label.get("area") or None) == area_key(n.affected_area)


def evaluate(notices: list[Notice], digest_items: list[Notice], kept_ids: set[int], labels: dict) -> Report:
    gold = labels["notices"]
    pairs = []
    for li, lab in enumerate(gold):
        for pi, n in enumerate(notices):
            overlap = len(set(lab["source_message_ids"]) & set(n.source_message_ids))
            if overlap:
                # Prefer the same category when the overlap is equal (a cancellation message can be cited twice).
                pairs.append((overlap, lab["category"] == n.category, li, pi))
    pairs.sort(reverse=True)

    used_l, used_p, matches = set(), set(), []
    for _, _, li, pi in pairs:
        if li in used_l or pi in used_p:
            continue
        used_l.add(li)
        used_p.add(pi)
        lab, n = gold[li], notices[pi]
        matches.append(
            Match(
                label=lab,
                notice=n,
                category_ok=lab["category"] == n.category,
                date_ok=_date_ok(lab, n),
                status_ok=(lab["status"] == "cancelled") == (n.status == CANCELLED),
                area_ok=_area_ok(lab, n),
            )
        )
    matches.sort(key=lambda m: gold.index(m.label))

    in_digest = {id(n) for n in digest_items}
    digest_tp = sum(1 for m in matches if m.label.get("in_digest") and id(m.notice) in in_digest)
    label_msgs = {i for lab in gold for i in lab["source_message_ids"]}
    return Report(
        labels=len(gold),
        predicted=len(notices),
        matches=matches,
        missed=[lab for li, lab in enumerate(gold) if li not in used_l],
        extra=[n for pi, n in enumerate(notices) if pi not in used_p],
        digest_tp=digest_tp,
        digest_predicted=len(digest_items),
        digest_labelled=sum(1 for lab in gold if lab.get("in_digest")),
        filter_kept_label_msgs=len(label_msgs & kept_ids),
        filter_label_msgs=len(label_msgs),
    )
